"""One estate dashboard: the report map, performance, usage, tuning, migration and lineage views joined per
report, with a short list of what to do first. Writes estate.json, estate.md and a single self-contained
HTML page (no outside scripts or fonts).

Standard library only.
"""
from __future__ import annotations

from collections import Counter

from estate_common import REPO_URL, TOOL, VERSION, fmt_ms, h, key, md, perf_trace
import lineage as lineage_mod
import migration_estimate
import query_tuning
import usage_finder

STATUS_CLASS = {"unused": "bad", "unused drillthrough": "bad", "retire with parent": "bad", "never runs": "bad",
                "subscription only": "warn", "low use": "warn", "used through parent": "", "active": "ok"}
PHASES = ("wait", "data", "processing", "rendering")
PHASE_LABEL = {"wait": "Before execution", "data": "Data retrieval", "processing": "Processing", "rendering": "Rendering"}
PHASE_COLORS = {"wait": "#94a3b8", "data": "#3b82f6", "processing": "#f59e0b", "rendering": "#10b981"}


def build_estate(report_map: dict, perf: dict | None, rows: list[dict] | None, catalog: list[dict] | None = None,
                 procs: dict | None = None, days: int | None = None, low_runs: int = 5) -> dict:
    usage = usage_finder.build_usage(rows or [], report_map, catalog, perf, days, low_runs) if rows is not None else None
    retire = usage_finder.retire_set(usage)
    tuning = query_tuning.build_tuning(report_map, perf, procs, retire)
    estimate = migration_estimate.build_estimate(report_map, usage, tuning)
    lineage = lineage_mod.build_lineage(report_map, procs)
    reports = _join(report_map, perf, usage, tuning, estimate, lineage)
    actions = _actions(usage, tuning, estimate, lineage, report_map)
    ms = report_map.get("summary") or {}
    ps = (perf or {}).get("summary") or {}
    us = (usage or {}).get("summary") or {}
    es = estimate["summary"]
    ls = lineage["summary"]
    return {
        "tool": TOOL, "version": VERSION,
        "summary": {
            "reports": len(reports), "in_folder": ms.get("reports", 0), "deployed": us.get("reports"),
            "retire_candidates": us.get("retire_candidates"), "retire_reports": us.get("retire_reports"),
            "executions": ps.get("executions"), "log_from": ps.get("from"), "log_to": ps.get("to"),
            "tuning_warnings": tuning["summary"]["warnings"], "migrate": es["to_migrate"],
            "days_low": es["days_low"], "days_high": es["days_high"], "story_points": es["story_points"],
            "tables": ls["tables"], "columns": ls["columns"], "map_errors": ms.get("errors", 0),
        },
        "actions": actions,
        "reports": reports,
        "map_summary": ms,
        "perf_summary": ps,
        "perf_insights": (perf or {}).get("insights", []),
        "perf_reports": {n: {"executions": st["executions"], "errors": st["errors"], "duration": st["duration"],
                             "phases": {p: st["phases"][p]["share"] for p in PHASES}}
                         for n, st in ((perf or {}).get("reports") or {}).items()},
        "perf_anchor": {n: f"r{i}" for i, n in enumerate(((perf or {}).get("reports") or {}))},
        "perf_slowest": {n: (st.get("slowest") or [None])[0] for n, st in ((perf or {}).get("reports") or {}).items()},
        "usage": usage, "tuning": tuning, "estimate": estimate, "lineage": lineage,
    }


def _join(report_map, perf, usage, tuning, estimate, lineage) -> list[dict]:
    usage_by = {key(i["name"]): i for i in (usage or {}).get("items", []) if i["type"] == "report"}
    est_by = {key(r["report"]): r for r in estimate["reports"]}
    perf_by = {key(n): st for n, st in ((perf or {}).get("reports") or {}).items()}
    tune_by: dict[str, list] = {}
    for d in tuning["datasets"]:
        tune_by.setdefault(key(d["report"]), []).append(d)
    lin_by = {key(n): r for n, r in lineage["reports"].items()}
    issues = Counter(key(i["report"]) for i in report_map.get("issues", []) if i["severity"] == "error")
    names = {key(n): n for n in (report_map.get("reports") or {})}
    for i in (usage or {}).get("items", []):
        if i["type"] == "report":
            names.setdefault(key(i["name"]), i["name"])
    backlog_of = {}
    for b in estimate["backlog"]:
        for r in b["reports"]:
            backlog_of.setdefault(key(r), b)
    out = []
    for k, name in names.items():
        u, e, p, lin = usage_by.get(k), est_by.get(k), perf_by.get(k), lin_by.get(k)
        hints = [x for d in tune_by.get(k, []) for x in d["hints"]]
        b = backlog_of.get(k)
        out.append({
            "report": name, "path": (u or {}).get("path"), "in_folder": k in {key(n) for n in report_map.get("reports", {})},
            "status": (u or {}).get("status"), "action": (u or {}).get("action"), "runs": (u or {}).get("runs"),
            "users": (u or {}).get("users"), "last_run": (u or {}).get("last_run"),
            "p50_ms": p["duration"]["p50"] if p else None, "p95_ms": p["duration"]["p95"] if p else None,
            "errors": p["errors"] if p else None,
            "tuning_warnings": sum(1 for x in hints if x["severity"] == "warning"),
            "top_hint": next((x["title"] for x in hints if x["severity"] == "warning"), None),
            "target": e["recommended_target"] if e else ("retire" if u and u["status"] in usage_finder.RETIRE else None),
            "size": (b or {}).get("size") if b and b["kind"] == "report" else None,
            "backlog_item": (b or {}).get("id"), "migrate_with": e["migrate_with"] if e else None,
            "tables": len([t for t in (lin or {}).get("tables", []) if lineage["tables"].get(t, {}).get("kind") == "table"]),
            "map_errors": issues.get(k, 0),
        })
    order = {s: i for i, s in enumerate(usage_finder.STATUS_ORDER)}
    out.sort(key=lambda r: (order.get(r["status"], 99), -(r["runs"] or 0), r["report"].lower()))
    return out


def _actions(usage, tuning, estimate, lineage, report_map) -> list[dict]:
    acts = []
    retire = [i for i in (usage or {}).get("items", []) if i["status"] in usage_finder.RETIRE]
    if retire:
        names = ", ".join(i["path"] or i["name"] for i in retire[:6]) + (" and more" if len(retire) > 6 else "")
        acts.append({"view": "usage", "severity": "warning",
                     "title": f"Retire {len(retire)} items nobody uses before migrating anything",
                     "detail": f"{names}. Hide them for one cycle, tell the owners, then delete them."})
    broken = [i for i in (usage or {}).get("items", []) if i["status"] == "never runs"]
    for i in broken:
        detail = "; ".join(i["reasons"])
        acts.append({"view": "usage", "severity": "error", "title": f"Fix or drop {i['name']}: it never runs",
                     "detail": detail[:1].upper() + detail[1:] + "."})
    if not usage:
        for i in report_map.get("issues", []):
            if i["severity"] == "error":
                acts.append({"view": "map", "severity": "error", "title": f"Fix {i['report']}", "detail": i["message"]})
    warns = [(d, x) for d in tuning["datasets"] if not d["retire_candidate"] for x in d["hints"] if x["severity"] == "warning"]
    for d, x in warns[:3]:
        acts.append({"view": "tuning", "severity": "warning", "title": f"{d['report']} / {d['dataset']}: {x['title']}",
                     "detail": x["fix"]})
    es = estimate["summary"]
    if es["to_migrate"]:
        first = next((b for b in estimate["backlog"] if b["kind"] == "report"), None)
        acts.append({"view": "migration", "severity": "info",
                     "title": f"Plan {es['days_low']:g} to {es['days_high']:g} days for {es['to_migrate']} reports "
                              f"in {es['backlog_items']} backlog items",
                     "detail": (f"Start with {first['id']}: {first['title']} ({first['size']}, {first['why_target']})."
                                if first else "")})
    shared = sorted(((t, v) for t, v in lineage["tables"].items() if v["kind"] == "table"),
                    key=lambda tv: (-len(set(tv[1]["reports"]) | set(tv[1]["affected_through_subreports"])),
                                    -len(tv[1]["reports"]), -len(tv[1]["columns"]), tv[0]))
    if shared and len(set(shared[0][1]["reports"]) | set(shared[0][1]["affected_through_subreports"])) >= 2:
        t = shared[0][1]
        n = len(set(t["reports"]) | set(t["affected_through_subreports"]))
        acts.append({"view": "lineage", "severity": "info",
                     "title": f"{t['name']} feeds {n} reports, {len(t['reports'])} of them directly",
                     "detail": f"Check the lineage view before changing any of its {len(t['columns'])} columns."})
    return acts


# --------------------------------------------------------------------------- Markdown

def render_markdown(est: dict) -> str:
    s = est["summary"]
    out = ["# SSRS estate", "",
           f"{s['reports']} reports ({s['in_folder']} in the folder). "
           + (f"{s['retire_reports']} can be retired. " if s["retire_reports"] is not None else "")
           + f"{s['migrate']} to migrate in {s['days_low']:g} to {s['days_high']:g} days. "
           f"{s['tuning_warnings']} tuning warnings. {s['tables']} tables and {s['columns']} columns read.", "",
           "## What to do first", ""]
    out += [f"{n}. **{md(a['title'])}** {md(a['detail'])}" for n, a in enumerate(est["actions"], start=1)]
    out += ["", "## Reports", "",
            "| Report | Usage | Runs | People | p95 | Tuning warnings | Migration | Tables | Map errors |",
            "|---|---|---|---|---|---|---|---|---|"]
    for r in est["reports"]:
        mig = r["target"] or "-"
        if r["migrate_with"]:
            mig = f"with {r['migrate_with']}"
        elif r["size"]:
            mig += f" ({r['size']}, {r['backlog_item']})"
        out.append(f"| {md(r['path'] or r['report'])} | {r['status'] or '-'} | {r['runs'] if r['runs'] is not None else '-'} | "
                   f"{r['users'] if r['users'] is not None else '-'} | {fmt_ms(r['p95_ms'])} | {r['tuning_warnings']} | "
                   f"{md(mig)} | {r['tables']} | {r['map_errors']} |")
    out += ["", "Detail: `usage.md`, `tuning.md`, `estimate.md` (and `backlog.csv`) and `lineage.md`.", ""]
    return "\n".join(out)


# --------------------------------------------------------------------------- HTML

def _bar(parts) -> str:
    return '<div class="stack">' + "".join(
        f'<span style="width:{max(0.0, share) * 100:.1f}%;background:{color}" title="{h(label)}"></span>'
        for color, share, label in parts) + "</div>"


def _pill(status) -> str:
    if not status:
        return '<span class="pill">-</span>'
    return f'<span class="pill {STATUS_CLASS.get(status, "")}">{h(status)}</span>'


def _issues(items) -> str:
    if not items:
        return '<p class="muted">Nothing to report.</p>'
    return '<ul class="issues">' + "".join(
        f'<li class="{h(a["severity"])}"><span class="sev">{h(a["severity"])}</span><b>{h(a["title"])}</b>'
        + (f'<div>{h(a["detail"])}</div>' if a.get("detail") else "")
        + (f' <a href="#{h(a["view"])}">open</a>' if a.get("view") and a["view"] != "map" else "")
        + "</li>" for a in items) + "</ul>"


def _overview(est, perf_url) -> str:
    s = est["summary"]
    tiles = [("reports", s["reports"], False), ("retire first", s["retire_reports"] or 0, bool(s["retire_reports"])),
             ("to migrate", s["migrate"], False),
             ("migration days", f"{s['days_low']:g}-{s['days_high']:g}", False),
             ("tuning warnings", s["tuning_warnings"], bool(s["tuning_warnings"])),
             ("tables read", s["tables"], False)]
    tile_html = "".join(f'<div class="tile{" bad" if bad else ""}"><span>{h(label)}</span><b>{h(v)}</b></div>'
                        for label, v, bad in tiles)
    rows = []
    for r in est["reports"]:
        mig = h(r["target"] or "-")
        if r["migrate_with"]:
            mig = f'with {h(r["migrate_with"])}'
        elif r["size"]:
            mig += f' <span class="size">{h(r["size"])}</span> <a href="#b-{h(r["backlog_item"])}">{h(r["backlog_item"])}</a>'
        perf_cell = "-"
        if r["p95_ms"] is not None:
            anchor = est["perf_anchor"].get(r["report"])
            perf_cell = h(fmt_ms(r["p95_ms"]))
            if perf_url and anchor:
                perf_cell = f'<a href="{h(perf_url)}#{h(anchor)}">{perf_cell}</a>'
        rows.append(
            f'<tr><td><b>{h(r["report"])}</b>' + (f'<div class="muted">{h(r["path"])}</div>' if r["path"] else "")
            + f'</td><td>{_pill(r["status"])}</td><td>{h(r["runs"] if r["runs"] is not None else "-")}</td>'
            f'<td>{h(r["users"] if r["users"] is not None else "-")}</td><td>{perf_cell}</td>'
            f'<td>{(str(r["tuning_warnings"]) + " " + h(r["top_hint"] or "")) if r["tuning_warnings"] else "-"}</td>'
            f'<td>{mig}</td><td>{r["tables"] or "-"}</td>'
            f'<td class="{"bad" if r["map_errors"] else ""}">{r["map_errors"] or "-"}</td></tr>')
    return (f'<section class="view" id="overview"><h2>Estate overview</h2><div class="tiles">{tile_html}</div>'
            f'<h3>What to do first</h3>{_issues(est["actions"])}'
            '<h3>Every report</h3><p class="hint">Usage from the execution log and the catalog, p95 from the '
            'performance traces, tuning warnings from the dataset checks, the migration target and backlog item, '
            'and the number of tables each report reads.</p>'
            '<table><tr><th>Report</th><th>Usage</th><th>Runs</th><th>People</th><th>p95</th><th>Tuning</th>'
            '<th>Migration</th><th>Tables</th><th>Map errors</th></tr>' + "".join(rows) + "</table></section>")


def _usage_view(est) -> str:
    u = est["usage"]
    if not u:
        return ('<section class="view" id="usage" hidden><h2>Usage</h2><p class="muted">No execution log was given.'
                '</p></section>')
    s = u["summary"]
    rows = "".join(
        f'<tr><td><b>{h(i["name"])}</b><div class="muted">{h(i["path"] or "")}</div></td><td>{h(i["type"])}</td>'
        f'<td>{_pill(i["status"])}</td><td>{i["runs"]}</td><td>{i["users"]}</td><td>{h(i["last_run"] or "-")}</td>'
        f'<td>{h("; ".join(i["reasons"]))}</td><td>{h(i["action"])}</td></tr>' for i in u["items"])
    note = "" if s["catalog"] else ('<p class="hint">No catalog export was given, so reports deployed on the server '
                                    'but missing from the folder are not listed.</p>')
    return (f'<section class="view" id="usage" hidden><h2>Usage and retirement</h2>'
            f'<p class="hint">{s["days"]} days of execution log, {h(s["from"])} to {h(s["to"])}. People counts only '
            f'interactive runs; names are never shown. Reports with {s["low_runs"]} runs or fewer count as low use.</p>'
            f'{note}<table><tr><th>Item</th><th>Type</th><th>Status</th><th>Runs</th><th>People</th><th>Last run</th>'
            f'<th>Why</th><th>Suggested action</th></tr>{rows}</table></section>')


def _perf_view(est, perf_url) -> str:
    pr = est["perf_reports"]
    if not pr:
        return ('<section class="view" id="performance" hidden><h2>Performance</h2><p class="muted">No execution '
                'log was given.</p></section>')
    legend = " ".join(f'<span class="lg"><span class="dot" style="background:{PHASE_COLORS[p]}"></span>'
                      f'{h(PHASE_LABEL[p])}</span>' for p in PHASES)
    rows = []
    for n, st in pr.items():
        link = h(n)
        if perf_url:
            link = f'<a href="{h(perf_url)}#{h(est["perf_anchor"][n])}">{h(n)}</a>'
        slow = est["perf_slowest"].get(n)
        slow_link = f'<a href="{h(perf_url)}#t-{h(slow)}">slowest trace</a>' if perf_url and slow else ""
        rows.append(f'<tr><td>{link}</td><td>{st["executions"]}</td><td>{h(fmt_ms(st["duration"]["p50"]))}</td>'
                    f'<td>{h(fmt_ms(st["duration"]["p95"]))}</td><td class="mini">'
                    + _bar([(PHASE_COLORS[p], st["phases"][p], f"{PHASE_LABEL[p]} {round(st['phases'][p] * 100)}%")
                            for p in PHASES]) + f'</td><td>{st["errors"]}</td><td>{slow_link}</td></tr>')
    ins = [{"severity": i["severity"], "title": i["report"], "detail": i["message"]} for i in est["perf_insights"]]
    more = (f'<p><a href="{h(perf_url)}">Open the performance traces</a> for every execution\'s waterfall.</p>'
            if perf_url else "")
    s = est["perf_summary"]
    return (f'<section class="view" id="performance" hidden><h2>Performance</h2>'
            f'<p class="hint">{s.get("executions")} executions from {h(s.get("from"))} to {h(s.get("to"))}.</p>{more}'
            f'<div class="legend">{legend}</div><table><tr><th>Report</th><th>Executions</th><th>p50</th><th>p95</th>'
            f'<th>Where the time goes</th><th>Failed</th><th></th></tr>{"".join(rows)}</table>'
            f'<h3>Findings</h3>{_issues(ins)}</section>')


def _tuning_view(est) -> str:
    t = est["tuning"]
    cards = []
    for d in t["datasets"]:
        tm = d["timing"]
        facts = [("Source", d["source"])]
        if tm:
            facts += [("Runs", tm["runs"]), ("Per execution of " + tm["root"], f"{tm['runs_per_execution']:g}"),
                      ("p50", fmt_ms(tm["p50_ms"])), ("p95", fmt_ms(tm["p95_ms"])),
                      ("Cost per execution", fmt_ms(tm["ms_per_execution"]))]
        else:
            facts.append(("Timings", "none in the log"))
        fact_html = "".join(f'<div><b>{h(k)}</b><span>{h(v)}</span></div>' for k, v in facts)
        hints = "".join(f'<li class="{h(x["severity"])}"><span class="sev">{h(x["severity"])}</span><b>{h(x["title"])}</b>'
                        f'<div>{h(x["detail"])}</div><div class="fix">Try: {h(x["fix"])}</div></li>' for x in d["hints"])
        sql = f'<details><summary>SQL</summary><pre>{h(d["sql"])}</pre></details>' if d["sql"] else ""
        retire = ' <span class="pill bad">retire candidate</span>' if d["retire_candidate"] else ""
        cards.append(f'<div class="card"><h3>{h(d["report"])} / <code>{h(d["dataset"])}</code>{retire}</h3>'
                     f'<div class="facts">{fact_html}</div>'
                     + (f'<ul class="issues">{hints}</ul>' if hints else '<p class="muted">Nothing to change.</p>')
                     + sql + "</div>")
    s = t["summary"]
    return (f'<section class="view" id="tuning" hidden><h2>Query tuning hints</h2>'
            f'<p class="hint">{s["datasets"]} datasets, slowest first by time spent per execution. {s["warnings"]} '
            f'warnings and {s["infos"]} notes. Hints are starting points: check the actual plan before changing a '
            f'query.</p>{"".join(cards)}</section>')


def _migration_view(est) -> str:
    e = est["estimate"]
    s = e["summary"]
    rows = []
    for b in e["backlog"]:
        alt = b.get("alternative")
        alt_html = (f'<div class="muted">as {h(alt["target"])}: {h(alt["size"])}, {alt["days_low"]:g}-'
                    f'{alt["days_high"]:g} days</div>') if alt else ""
        notes = "".join(f"<li>{h(n)}</li>" for n in b["notes"])
        rows.append(f'<tr id="b-{h(b["id"])}"><td><b>{h(b["id"])}</b></td><td>{h(b["title"])}'
                    + (f'<div class="muted">{h(b["why_target"])}</div>' if b.get("why_target") else "")
                    + f'</td><td><span class="size">{h(b["size"])}</span>{alt_html}</td>'
                    f'<td>{b["days_low"]:g}-{b["days_high"]:g}</td><td>{b["story_points"]}</td>'
                    f'<td>{h(", ".join(b["depends_on"]) or "-")}</td><td><ul class="notes">{notes}</ul></td></tr>')
    rep_rows = []
    for r in e["reports"]:
        side = "paginated" if r["recommended_target"] == "paginated" else "interactive"
        drivers = ", ".join(f"{d['label']} {d['points']:g}" for d in r[side]["drivers"][:4])
        rep_rows.append(f'<tr><td><b>{h(r["report"])}</b></td><td>{_pill(r["usage_status"])}</td>'
                        f'<td>{h(r["recommended_target"])}<div class="muted">{h(r["why_target"])}</div></td>'
                        f'<td>{h(r["interactive"]["size"])} ({r["interactive"]["points"]:g})</td>'
                        f'<td>{h(r["paginated"]["size"])} ({r["paginated"]["points"]:g})</td><td>{h(drivers)}</td>'
                        f'<td>{h("; ".join(r["blockers"])) or "-"}</td></tr>')
    return (f'<section class="view" id="migration" hidden><h2>Migration estimate</h2>'
            f'<div class="tiles"><div class="tile"><span>backlog items</span><b>{s["backlog_items"]}</b></div>'
            f'<div class="tile"><span>days</span><b>{s["days_low"]:g}-{s["days_high"]:g}</b></div>'
            f'<div class="tile"><span>story points</span><b>{s["story_points"]}</b></div>'
            f'<div class="tile"><span>retired, not moved</span><b>{s["retire"]}</b></div></div>'
            '<p class="hint">Each report is scored twice, rebuilt as an interactive report and moved as a paginated '
            'report, from its layout, expressions, custom code, datasets, parameters and links. Subreports move with '
            'the report that contains them. The points are a heuristic to argue with, not a quote.</p>'
            '<h3>Backlog</h3><table><tr><th>ID</th><th>Item</th><th>Size</th><th>Days</th><th>Points</th>'
            f'<th>Depends on</th><th>Notes</th></tr>{"".join(rows)}</table>'
            '<h3>Per report</h3><table><tr><th>Report</th><th>Usage</th><th>Recommended</th><th>Interactive</th>'
            f'<th>Paginated</th><th>Biggest drivers</th><th>Blockers</th></tr>{"".join(rep_rows)}</table></section>')


def _lineage_view(est) -> tuple[str, list[str]]:
    li = est["lineage"]
    ids = {k: f"lt-{i}" for i, k in enumerate(li["tables"])}
    rows, details = [], []
    for k, t in li["tables"].items():
        cols = ", ".join(c["name"] for c in t["columns"]) or ("procedure" if t["kind"] == "procedure" else "-")
        rows.append(f'<tr><td><a href="#{ids[k]}"><code>{h(t["name"])}</code></a></td><td>{h(t["kind"])}</td>'
                    f'<td>{h(cols)}</td><td>{h(", ".join(t["reports"]))}</td>'
                    f'<td>{h(", ".join(t["affected_through_subreports"])) or "-"}</td></tr>')
        col_rows = "".join(
            f'<tr><td><code>{h(c["name"])}</code></td><td>{h(r["report"])} / <code>{h(r["dataset"])}</code></td>'
            f'<td>{h(", ".join(r["roles"]))}</td><td>{h(", ".join(r["fields"])) or "-"}</td></tr>'
            for c in t["columns"] for r in c["reads"])
        want = t["name"].lower() + "."
        shows = "".join(
            f'<li>{h(rn)} <code>{h(it["item"])}</code> shows {h(", ".join(c for c in it["columns"] if c.lower().startswith(want)))}'
            + (f', passed to {h(it["passes_to"])}' if it.get("passes_to") else "") + "</li>"
            for rn, r in li["reports"].items() for it in r["items"]
            if any(c.lower().startswith(want) for c in it["columns"]))
        breaks = sorted(set(t["reports"]) | set(t["affected_through_subreports"]))
        details.append(
            f'<section class="view" id="{ids[k]}" data-owner="lineage" hidden><a class="back" href="#lineage">'
            f'\u2190 Lineage</a><h2><code>{h(t["name"])}</code> <span class="muted">{h(t["kind"])}</span></h2>'
            f'<p>Changing it affects <b>{h(", ".join(breaks))}</b>'
            + (f', {h(", ".join(t["affected_through_subreports"]))} through subreports' if t["affected_through_subreports"] else "")
            + ".</p>"
            + (f'<table><tr><th>Column</th><th>Report / dataset</th><th>Used for</th><th>Feeds fields</th></tr>{col_rows}</table>'
               if col_rows else '<p class="muted">Columns unknown: pass the procedure body with --sql.</p>')
            + (f'<h3>Report items</h3><ul class="params">{shows}</ul>' if shows else "") + "</section>")
    gaps = [d for d in li["datasets"] if not d["complete"]]
    gap_html = ("<h3>Gaps</h3><ul class=\"params\">" + "".join(
        f'<li>{h(d["report"])} / <code>{h(d["dataset"])}</code>: {h(d["source"])}</li>' for d in gaps)
        + "".join(f'<li>{h(u["report"])} / <code>{h(u["dataset"])}</code>: {h(u["column"])} ({h(u["reason"])})</li>'
                  for u in li["unresolved"]) + "</ul>") if gaps or li["unresolved"] else ""
    s = li["summary"]
    view = (f'<section class="view" id="lineage" hidden><h2>Lineage to tables and columns</h2>'
            f'<p class="hint">{s["tables"]} tables, {s["procedures"]} procedures and {s["columns"]} columns, read from '
            f'each dataset\'s SQL. Click a table for every column, the dataset fields it feeds and the report items '
            f'that show it. "Also breaks" lists reports that reach the table through a subreport.</p>'
            f'<table><tr><th>Table</th><th>Kind</th><th>Columns read</th><th>Reports</th><th>Also breaks</th></tr>'
            f'{"".join(rows)}</table>{gap_html}</section>')
    return view, details


def render_html(est: dict, title: str = "SSRS estate", links: list[tuple[str, str]] | None = None,
                perf_url: str | None = None) -> str:
    style = perf_trace().HTML_STYLE
    s = est["summary"]
    lineage_view, lineage_details = _lineage_view(est)
    sections = [_overview(est, perf_url), _usage_view(est), _perf_view(est, perf_url), _tuning_view(est),
                _migration_view(est), lineage_view] + lineage_details
    u = est["usage"]
    nav_items = [("overview", "Overview", f"{s['reports']} reports"),
                 ("usage", "Usage", f"{s['retire_reports']} to retire" if u else "no log"),
                 ("performance", "Performance", f"{s['executions']} executions" if s["executions"] else "no log"),
                 ("tuning", "Tuning", f"{s['tuning_warnings']} warnings"),
                 ("migration", "Migration", f"{s['days_low']:g}-{s['days_high']:g} days"),
                 ("lineage", "Lineage", f"{s['tables']} tables")]
    nav = "".join(f'<a class="svc" href="#{i}"><b>{h(label)}</b><span>{h(sub)}</span></a>' for i, label, sub in nav_items)
    link_html = "".join(f' \u00b7 <a href="{h(url)}">{h(label)}</a>' for label, url in (links or []))
    when = f", log {h(s['log_from'])} to {h(s['log_to'])}" if s["log_from"] else ""
    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{h(title)}</title>\n<style>{style}{EXTRA_STYLE}</style>\n</head>\n<body>\n"
        f"<header><h1>{h(title)}</h1><p>Generated by <a href=\"{REPO_URL}\">{TOOL}</a> {h(est['version'])} from "
        f"{s['in_folder']} report definitions{when}{link_html}</p></header>\n"
        f'<main><nav>{nav}</nav>\n<div id="content">\n' + "\n".join(sections) + "\n</div></main>\n"
        f"<script>{SCRIPT}</script>\n</body>\n</html>\n")


EXTRA_STYLE = """
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;background:#e2e8f0;color:#334155;white-space:nowrap}
.pill.ok{background:#dcfce7;color:#166534}
.pill.warn{background:#fef3c7;color:#92400e}
.pill.bad{background:#fee2e2;color:#991b1b}
.size{display:inline-block;min-width:26px;text-align:center;padding:1px 6px;border-radius:6px;background:#0f172a;color:#fff;font-size:12px;font-weight:600}
.card{border:1px solid #e2e8f0;border-radius:10px;padding:10px 14px;margin:10px 0}
.card h3{margin:2px 0 6px}
.fix{color:#334155;margin-top:3px}
pre{background:#0f172a;color:#e2e8f0;padding:10px;border-radius:8px;overflow:auto;font-size:12px}
ul.notes{margin:0;padding-left:16px}
tr:target{background:#fef9c3}
.tile.bad b{color:#b91c1c}
"""

SCRIPT = """
(function(){
  var views=document.querySelectorAll('section.view');
  var links=document.querySelectorAll('nav a.svc');
  function show(){
    var id=(location.hash||'#overview').slice(1);
    var target=document.getElementById(id);
    var row=null;
    if(target&&!target.classList.contains('view')){row=target;target=target.closest('section.view');}
    if(!target){target=document.getElementById('overview');}
    for(var i=0;i<views.length;i++){views[i].hidden=views[i]!==target;}
    var owner=target.getAttribute('data-owner')||target.id;
    for(var j=0;j<links.length;j++){links[j].classList.toggle('on',links[j].getAttribute('href')==='#'+owner);}
    if(row){row.scrollIntoView();}else{window.scrollTo(0,0);}
  }
  window.addEventListener('hashchange',show);
  show();
})();
"""
