"""Query tuning hints: the slowest datasets, the SQL behind them and what to change.

Puts the dataset timings from ssrs-perf-trace next to each dataset's query from the report map (or the
procedure body, when a CREATE PROCEDURE script is given) and checks both: subreport queries that run once
per row, slow or spiky queries, shared datasets that miss the cache, and SQL patterns that stop SQL Server
using an index or that fetch more than the report shows. The hints are starting points for a person who can
read the query plan, not rewrites.

Standard library only.
"""
from __future__ import annotations

import re

import sql_scan
from estate_common import fmt_ms, key, md

SEVERITY = {"warning": 0, "info": 1}
FUNCS = ("convert", "cast", "isnull", "coalesce", "year", "month", "day", "datepart", "datediff", "dateadd",
         "upper", "lower", "ltrim", "rtrim", "trim", "substring", "left", "right", "replace", "format", "len")


def _call_args(text: str, start: int) -> str:
    depth, i = 1, start
    while i < len(text) and depth:
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        i += 1
    return text[start:i - 1]


def lint_sql(sql: str) -> list[dict]:
    """SQL pattern checks on one query or procedure body."""
    hints = []
    norm = sql_scan.normalize(sql)
    seen = set()

    def add(kind, severity, title, detail, fix):
        if kind in seen:
            return
        seen.add(kind)
        hints.append({"kind": kind, "severity": severity, "title": title, "detail": detail, "fix": fix})

    for stmt in sql_scan.select_statements(sql):
        masked, _ = sql_scan._subqueries(stmt)
        parts = sql_scan.clauses(masked)
        sel = parts.get("select", "")
        if re.search(r"(^|,)\s*(\w+\.)?\*\s*(,|$)", sel.strip()):
            add("select_star", "warning", "SELECT * returns every column",
                "The query asks for all columns, so it reads and sends columns the report never shows, and it "
                "changes shape whenever the table does.",
                "List the columns the report uses.")
        if re.match(r"\s*distinct\b", sel, re.I) and re.search(r"\bjoin\b", parts.get("from", ""), re.I):
            add("distinct_join", "info", "DISTINCT over a join",
                "DISTINCT after a join usually hides duplicate rows from a join that fans out.",
                "Check the join keys, or aggregate before joining, so DISTINCT isn't needed.")
        if re.search(r"\(\s*select\b", stmt[:stmt.lower().find(" from ")] if " from " in stmt.lower() else "", re.I):
            add("scalar_subquery", "info", "Subquery in the select list",
                "A subquery per output row runs once for every row unless SQL Server can flatten it.",
                "Join to a grouped derived table or use OUTER APPLY.")
        filters = [parts.get("where", ""), parts.get("having", "")]
        filters += [m.group(1) for m in re.finditer(r"\bon\b(.*?)(?=\b(?:inner|left|right|full|cross|join)\b|$)",
                                                    parts.get("from", ""), re.I | re.S)]
        for text in filters:
            for m in re.finditer(r"\b(" + "|".join(FUNCS) + r")\s*\(", text, re.I):
                args = _call_args(text, m.end())
                cols = [f"{q}.{c}" if q else c for q, c in sql_scan.column_refs(args)
                        if not (q is None and c.lower() in sql_scan.KEYWORDS)]
                cols = [c for c in cols if not re.fullmatch(r"(?i)(date|day|month|year|week|hour|minute|second|"
                                                             r"dd|mm|yy|yyyy|m|d|q|quarter|dw|weekday)", c)]
                if cols:
                    add("non_sargable", "warning", f"{m.group(1).upper()}() on a column in a filter",
                        f"{m.group(1).upper()}({args.strip()}) wraps {cols[0]}, so SQL Server can't seek an index "
                        "on it and reads every row to apply the filter.",
                        "Leave the column bare and adjust the parameter instead, e.g. OrderDate >= @StartDate "
                        "rather than CONVERT(date, OrderDate) >= @StartDate.")
            if re.search(r"@\w+\s*(?:=\s*[^()]+?|is\s+null)\s+or\b", text, re.I) or \
                    re.search(r"\bor\s+@\w+\s+is\s+null", text, re.I):
                add("catch_all", "warning", "Catch-all parameter filter",
                    "A filter like (@Param = 1 OR column = 0) gets one cached plan for every value, which is "
                    "usually wrong for some of them.",
                    "Add OPTION (RECOMPILE) to the statement, or split the two cases into separate queries.")
            if re.search(r"\bnot\s+in\s*\(\s*(select|@@sub)", text, re.I):
                add("not_in_subquery", "info", "NOT IN with a subquery",
                    "NOT IN returns nothing if the subquery yields a NULL, and it often plans worse than NOT EXISTS.",
                    "Use NOT EXISTS.")
        if len(re.findall(r"\bjoin\b", parts.get("from", ""), re.I)) >= 6:
            add("many_joins", "info", "Six or more joins",
                "Large joins in a report query are hard to plan well and slow to change.",
                "Check whether a view or a summary table already holds this shape.")
    if re.search(r"\blike\s+N?'%", sql_scan.strip_comments(sql), re.I):
        add("leading_wildcard", "warning", "LIKE with a leading %",
            "A pattern that starts with % can't use an index, so every row is read.",
            "Search on a prefix, or use full-text search for contains-style searches.")
    if re.search(r"\bwith\s*\(\s*nolock\s*\)|\bread\s+uncommitted\b", norm, re.I):
        add("nolock", "info", "NOLOCK or READ UNCOMMITTED",
            "Dirty reads can return rows twice or not at all while the table is changing.",
            "Use read committed snapshot isolation on the database instead, if the owner agrees.")
    return hints


def _field_refs(rpt: dict) -> set[str]:
    refs = set()
    layout = rpt.get("layout") or {}
    for e in layout.get("expressions", []):
        for r in e.get("refs", []):
            if r.startswith("Fields!"):
                refs.add(r.split("!", 1)[1].lower())
    for link in rpt.get("links", []):
        for p in link.get("parameters", []):
            for r in (p.get("source") or {}).get("refs", []):
                if r.get("collection") == "Fields":
                    refs.add(r["name"].lower())
    for ds in rpt.get("datasets", []):
        for f in ds.get("fields", []):
            for m in re.finditer(r"Fields!(\w+)", f.get("calculated") or ""):
                refs.add(m.group(1).lower())
    return refs


def _timings(perf: dict | None) -> dict[tuple, dict]:
    """(report lower, dataset lower) -> timing row from the perf trace, with the top report it ran under."""
    out = {}
    for root, st in ((perf or {}).get("reports") or {}).items():
        execs = st.get("executions") or 0
        for d in st.get("datasets", []):
            k = (key(d["report"]), d["dataset"].lower())
            row = dict(d, root=root, root_executions=execs,
                       ms_per_execution=round(d["total_ms"] / execs) if execs else None)
            if k not in out or (row["total_ms"] or 0) > (out[k]["total_ms"] or 0):
                out[k] = row
    return out


def _source(ds: dict, report_map: dict, procs: dict) -> tuple[str | None, str]:
    if ds.get("kind") == "shared" and not ds.get("command_text"):
        shared = (report_map.get("shared_datasets") or {}).get(key(ds.get("reference")) or "", {})
        ds = {**ds, **shared}
    if (ds.get("command_type") or "").lower() == "storedprocedure":
        name = (ds.get("command_text") or "").strip()
        body = procs.get(name.lower()) or procs.get(name.rsplit(".", 1)[-1].lower())
        if body:
            return body["text"], f"procedure body from {body['file']}"
        return None, "procedure, body not given"
    return ds.get("command_text"), "query in the report" if ds.get("kind") != "shared" else "shared dataset query"


def build_tuning(report_map: dict, perf: dict | None = None, procs: dict | None = None,
                 skip: set[str] | None = None) -> dict:
    procs = procs or {}
    skip = skip or set()
    timings = _timings(perf)
    rows = []
    for name, rpt in (report_map.get("reports") or {}).items():
        used_fields = _field_refs(rpt)
        for ds in rpt.get("datasets", []):
            sql, source = _source(ds, report_map, procs)
            t = timings.get((key(name), ds["name"].lower()))
            hints = []
            if t:
                rpe = t.get("runs_per_execution") or 0
                if t.get("path") and rpe >= 5:
                    hints.append({
                        "kind": "per_row_subreport", "severity": "warning",
                        "title": f"Runs {rpe:g} times per execution of {t['root']}",
                        "detail": f"{ds['name']} sits in subreport {t['path']}, which repeats once per row of its "
                                  f"parent. Its runs take {round(100 * (t.get('share_of_data') or 0))}% of "
                                  f"{t['root']}'s data time, about {fmt_ms(t['ms_per_execution'])} per execution.",
                        "fix": "Fetch the rows for every parent row in one query (join it into the parent dataset, "
                               "or pass the parent keys as one multi-value parameter) and group the tablix by the "
                               "parent key, or use LookupSet. That turns the round trips into one."})
                ms = t.get("ms") or {}
                if (ms.get("p95") or 0) >= 1000:
                    hints.append({"kind": "slow_query", "severity": "warning",
                                  "title": f"p95 {fmt_ms(ms['p95'])} per run",
                                  "detail": f"Half the runs take {fmt_ms(ms.get('p50'))} or more, and one in twenty "
                                            f"takes {fmt_ms(ms['p95'])}.",
                                  "fix": "Look at the actual plan for a scan on a large table and an index on the "
                                         "filter and join columns below."})
                if (ms.get("max") or 0) >= 300 and (ms.get("p50") or 0) and ms["max"] >= 5 * ms["p50"]:
                    hints.append({"kind": "plan_variance", "severity": "info",
                                  "title": f"Slowest run {fmt_ms(ms['max'])} against a median of {fmt_ms(ms['p50'])}",
                                  "detail": "A few runs take many times longer than the rest. A plan compiled for "
                                            "unusual parameter values (parameter sniffing) is a common cause.",
                                  "fix": "Compare the fast and slow plans in Query Store, then consider OPTION "
                                         "(RECOMPILE) or OPTIMIZE FOR on the statement."})
                if (t.get("rows_avg") or 0) >= 5000:
                    hints.append({"kind": "many_rows", "severity": "info",
                                  "title": f"{t['rows_avg']} rows per run",
                                  "detail": "The report reads thousands of rows per run, which costs network and "
                                            "processing time.",
                                  "fix": "Filter or aggregate in SQL rather than with report filters and groups."})
            if sql:
                hints += lint_sql(sql)
            elif source == "procedure, body not given":
                hints.append({"kind": "procedure_body_missing", "severity": "info",
                              "title": "Procedure body not checked",
                              "detail": f"{ds.get('command_text')} is a stored procedure, and its body isn't in the "
                                        "report definition.",
                              "fix": "Pass its CREATE PROCEDURE script with --sql to check the query inside."})
            fields = [f for f in ds.get("fields", []) if not f.get("calculated")]
            unused = [f["name"] for f in fields if f["name"].lower() not in used_fields]
            if used_fields & {f["name"].lower() for f in fields} and unused:
                verb = "comes" if len(unused) == 1 else "come"
                hints.append({"kind": "unused_columns", "severity": "info",
                              "title": f"{len(unused)} returned column{'s' if len(unused) > 1 else ''} not used",
                              "detail": f"{', '.join(unused)} {verb} back from the query, but no expression, group or "
                                        "subreport parameter in the report reads them.",
                              "fix": "Drop them from the query, and any join or GROUP BY that exists only to "
                                     "produce them."})
            hints.sort(key=lambda x: SEVERITY[x["severity"]])
            rows.append({
                "report": name, "dataset": ds["name"], "kind": ds.get("kind"),
                "command_type": ds.get("command_type"),
                "procedure": ds.get("command_text") if (ds.get("command_type") or "").lower() == "storedprocedure" else None,
                "shared": ds.get("reference") if ds.get("kind") == "shared" else None,
                "source": source, "sql": sql.strip() if sql else None,
                "objects": ds.get("objects") or [],
                "timing": None if not t else {
                    "root": t["root"], "path": t.get("path") or "", "runs": t["runs"],
                    "runs_per_execution": t.get("runs_per_execution"), "p50_ms": (t.get("ms") or {}).get("p50"),
                    "p95_ms": (t.get("ms") or {}).get("p95"), "max_ms": (t.get("ms") or {}).get("max"),
                    "total_ms": t["total_ms"], "ms_per_execution": t["ms_per_execution"],
                    "share_of_data": t.get("share_of_data"), "rows_avg": t.get("rows_avg")},
                "retire_candidate": key(name) in skip,
                "hints": hints,
            })
    rows.sort(key=lambda r: (-(r["timing"]["total_ms"] if r["timing"] else -1),
                             -sum(1 for x in r["hints"] if x["severity"] == "warning"), r["report"], r["dataset"]))
    return {
        "summary": {
            "datasets": len(rows),
            "with_timings": sum(1 for r in rows if r["timing"]),
            "warnings": sum(1 for r in rows for x in r["hints"] if x["severity"] == "warning"),
            "infos": sum(1 for r in rows for x in r["hints"] if x["severity"] == "info"),
            "procedure_bodies": len({v["name"] for v in procs.values()}),
            "perf": bool(perf),
        },
        "datasets": rows,
    }


def render_markdown(tuning: dict) -> str:
    s = tuning["summary"]
    out = ["# Query tuning hints", "",
           f"{s['datasets']} datasets, {s['with_timings']} with timings from the execution log. "
           f"{s['warnings']} warnings and {s['infos']} notes, slowest datasets first.", ""]
    for r in tuning["datasets"]:
        t = r["timing"]
        head = f"## {r['report']} / {r['dataset']}"
        out += [head, ""]
        facts = [f"source: {r['source']}"]
        if t:
            facts.append(f"{t['runs']} runs, {t['runs_per_execution']:g} per execution of {t['root']}, p50 "
                         f"{fmt_ms(t['p50_ms'])}, p95 {fmt_ms(t['p95_ms'])}, {fmt_ms(t['ms_per_execution'])} per execution")
        else:
            facts.append("no timings in the log")
        out += ["- " + f for f in facts] + [""]
        if r["sql"]:
            out += ["```sql", r["sql"], "```", ""]
        if r["hints"]:
            out += ["| Severity | Hint | Why | Try |", "|---|---|---|---|"]
            out += [f"| {x['severity']} | {md(x['title'])} | {md(x['detail'])} | {md(x['fix'])} |" for x in r["hints"]]
        else:
            out.append("Nothing to change.")
        out.append("")
    return "\n".join(out)
