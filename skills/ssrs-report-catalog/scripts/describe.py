"""Facts and plain-English sentences for every report in an SSRS estate.

Every sentence comes from a fixed template filled with facts that the other skills already read: the report map
(ssrs-report-mapper), usage and status (ssrs-estate usage), lineage and procedure bodies (ssrs-estate lineage),
tuning hints (ssrs-estate tuning) and security findings (ssrs-security). Each sentence lists the ids of the facts
it used, so a reader can see where every word came from. No model is called and nothing leaves the machine, so
the same inputs always give the same words.

Standard library only.
"""
from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ESTATE = HERE.parents[1] / "ssrs-estate" / "scripts"
SECURITY = HERE.parents[1] / "ssrs-security" / "scripts"
for _p in (ESTATE, SECURITY):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import estate_common as ec  # noqa: E402
import lineage as lineage_tool  # noqa: E402
import sql_scan  # noqa: E402
from glossary import split_words  # noqa: E402

TOOL = "ssrs-report-catalog"
VERSION = "1.1.0"

STATUS = {"active": "active", "used through parent": "active", "low use": "rarely used",
          "subscription only": "rarely used", "unused": "retirement candidate",
          "unused drillthrough": "retirement candidate", "retire with parent": "retirement candidate",
          "never runs": "retirement candidate"}
STATUS_ORDER = ["active", "rarely used", "retirement candidate", "unknown"]
DATA_REGIONS = {"tablix", "chart", "list", "table", "matrix", "map", "gaugepanel"}
MEASURE_WORDS = {"count", "total", "amount", "value", "price", "quantity", "sum", "average", "revenue", "sales",
                 "cost", "margin", "balance", "percent", "rate", "score", "hours", "days", "units"}
NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine",
                10: "ten", 11: "eleven", 12: "twelve"}
INTERVALS = {"d": "day", "dd": "day", "day": "day", "dayofyear": "day", "w": "week", "ww": "week", "wk": "week",
             "week": "week", "weekofyear": "week", "m": "month", "mm": "month", "month": "month", "q": "quarter",
             "qq": "quarter", "quarter": "quarter", "yyyy": "year", "yy": "year", "year": "year", "h": "hour",
             "hour": "hour"}
SECURITY_FLAG = {"critical": "error", "high": "error", "medium": "warning"}


# --------------------------------------------------------------------------- small helpers

def and_join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return items[0] if items else ""
    return ", ".join(items[:-1]) + " and " + items[-1]


def nice_date(value) -> str | None:
    if not value:
        return None
    if isinstance(value, datetime):
        d = value
    else:
        try:
            d = datetime.fromisoformat(str(value).strip().replace("T", " ")[:19])
        except ValueError:
            return str(value)
    return f"{d:%b} {d.day}, {d.year}"


def plural(word: str) -> str:
    if not word or word.endswith("s"):
        return word
    if word.endswith("y") and word[-2:-1] not in "aeiou":
        return word[:-1] + "ies"
    return word + "s"


def _dedupe(items):
    seen, out = set(), []
    for i in items:
        if i and i.lower() not in seen:
            seen.add(i.lower())
            out.append(i)
    return out


class Facts:
    """The facts one entry rests on. Each gets an id that sentences point to."""

    def __init__(self) -> None:
        self.items: list[dict] = []
        self._ids: dict[tuple, str] = {}

    def add(self, source: str, where: str, text: str) -> str:
        k = (source, where, text)
        if k not in self._ids:
            self._ids[k] = f"f{len(self.items) + 1}"
            self.items.append({"id": self._ids[k], "source": source, "where": where, "text": text})
        return self._ids[k]


def sentence(kind: str, text: str, facts: list[str], links: list[dict] | None = None) -> dict:
    out = {"kind": kind, "text": text, "facts": _dedupe(facts)}
    if links:
        out["links"] = links
    return out


# --------------------------------------------------------------------------- parameter defaults

def default_words(param: dict) -> str | None:
    """=DateAdd("m", -3, Today()) -> three months ago."""
    values = ((param.get("default") or {}).get("values") or [])
    if not values:
        return None
    v = str(values[0]).strip()
    if not v.startswith("="):
        return v.strip('"') or None
    e = v[1:].strip()
    if re.fullmatch(r"(?i)today\(\)|now\(\)|date\.today|datetime\.today", e):
        return "today"
    m = re.fullmatch(r'(?i)dateadd\(\s*"?(?:dateinterval\.)?(\w+)"?\s*,\s*(-?\d+)\s*,\s*(?:today\(\)|now\(\))\s*\)', e)
    if m:
        unit = INTERVALS.get(m.group(1).lower())
        n = int(m.group(2))
        if unit and n:
            count = NUMBER_WORDS.get(abs(n), str(abs(n)))
            unit_text = unit if abs(n) == 1 else unit + "s"
            return f"{count} {unit_text} {'ago' if n < 0 else 'from today'}"
    m = re.fullmatch(r'"([^"]*)"|(-?\d+(?:\.\d+)?)|(true|false)', e, re.I)
    if m:
        return next(g for g in m.groups() if g is not None)
    return "a calculated value"


# --------------------------------------------------------------------------- WHERE clause predicates

def _strip_parens(s: str) -> str:
    s = s.strip()
    while s.startswith("(") and s.endswith(")"):
        depth, ok = 0, True
        for i, ch in enumerate(s):
            depth += {"(": 1, ")": -1}.get(ch, 0)
            if depth == 0 and i < len(s) - 1:
                ok = False
                break
        if not ok:
            break
        s = s[1:-1].strip()
    return s


def _split_top(s: str, word: str) -> list[str]:
    """Split at a top-level AND or OR, keeping BETWEEN x AND y together."""
    d = sql_scan._depths(s)
    parts, last, between = [], 0, False
    for m in re.finditer(r"\b(between|" + word + r")\b", s, re.I):
        if d[m.start()] != 0:
            continue
        if m.group(1).lower() == "between":
            between = True
            continue
        if between and word == "and":
            between = False
            continue
        parts.append(s[last:m.start()])
        last = m.end()
    parts.append(s[last:])
    return [p.strip() for p in parts if p.strip()]


def _column(expr: str) -> tuple[str | None, str] | None:
    refs = sql_scan.column_refs(expr)
    return refs[-1] if refs else None


def _literal(expr: str) -> str | None:
    e = expr.strip()
    if re.fullmatch(r"-?\d+(?:\.\d+)?", e):
        return e
    if re.fullmatch(r"'[^']*'", e):
        return "text"
    if e.lower() in ("getdate()", "sysdatetime()", "current_timestamp"):
        return "now"
    return None


def predicates(where: str) -> list[dict]:
    """Classify each top-level condition of a WHERE clause."""
    out = []
    for raw in _split_top(_strip_parens(where), "and"):
        p = _strip_parens(raw)
        alts = _split_top(p, "or")
        if len(alts) == 2:
            a, b = (_strip_parens(x) for x in alts)
            for x, y in ((a, b), (b, a)):
                m = re.fullmatch(r"(@\w+)\s+is\s+null", x, re.I)
                n = re.fullmatch(r"(.+?)\s*(=|like)\s*(@\w+)", y, re.I | re.S)
                if m and n and n.group(3).lower() == m.group(1).lower() and _column(n.group(1)):
                    out.append({"kind": "optional", "param": m.group(1), "column": _column(n.group(1)), "text": raw})
                    break
                m = re.fullmatch(r"(@\w+)\s*=\s*(-?\d+)", x)
                n = re.fullmatch(r"(.+?)\s*=\s*(-?\d+)", y, re.S)
                if m and n and _column(n.group(1)):
                    out.append({"kind": "toggle", "param": m.group(1), "on": m.group(2), "column": _column(n.group(1)),
                                "value": n.group(2), "text": raw})
                    break
            else:
                out.append({"kind": "complex", "text": raw})
            continue
        if len(alts) > 2:
            out.append({"kind": "complex", "text": raw})
            continue
        m = re.fullmatch(r"(.+?)\s+between\s+(\S+)\s+and\s+(\S+)", p, re.I | re.S)
        if m and _column(m.group(1)):
            out.append({"kind": "between", "column": _column(m.group(1)), "low": m.group(2), "high": m.group(3),
                        "text": raw})
            continue
        m = re.fullmatch(r"(.+?)\s+(not\s+)?in\s*\((.*)\)", p, re.I | re.S)
        if m and _column(m.group(1)):
            inner = m.group(3).strip()
            params = re.findall(r"@\w+", inner)
            kind = "in_query" if inner.lower().startswith("select") else ("in" if params else "in_values")
            out.append({"kind": kind, "column": _column(m.group(1)), "param": params[0] if params else None,
                        "negated": bool(m.group(2)), "text": raw})
            continue
        m = re.fullmatch(r"(.+?)\s+is\s+(not\s+)?null", p, re.I | re.S)
        if m and _column(m.group(1)):
            out.append({"kind": "null", "column": _column(m.group(1)), "negated": bool(m.group(2)), "text": raw})
            continue
        m = re.fullmatch(r"(.+?)\s*(>=|<=|<>|!=|=|>|<|\blike\b)\s*(.+)", p, re.I | re.S)
        if m:
            left, op, right = m.group(1).strip(), m.group(2).lower(), m.group(3).strip()
            if left.startswith("@") and not right.startswith("@"):
                flip = {">=": "<=", "<=": ">=", ">": "<", "<": ">"}
                left, right, op = right, left, flip.get(op, op)
            col = _column(left)
            if col and re.fullmatch(r"@\w+", right):
                out.append({"kind": "compare", "op": op, "column": col, "param": right, "text": raw})
                continue
            if col and _literal(right):
                out.append({"kind": "fixed", "op": op, "column": col, "value": _literal(right), "text": raw})
                continue
        out.append({"kind": "complex", "text": raw})
    return out


def row_statement(sql: str) -> tuple[str, dict] | None:
    """The last SELECT that returns rows, and its clauses."""
    found = None
    for stmt in sql_scan.select_statements(sql):
        branch = sql_scan.branches(stmt)
        first = branch[0] if branch else stmt
        parts = sql_scan.clauses(first)
        if re.search(r"\binto\s+[#\w]", parts.get("select", ""), re.I):
            continue
        found = (first, parts)
    return found


# --------------------------------------------------------------------------- the catalog

class Catalog:
    def __init__(self, report_map: dict, glossary, usage: dict | None = None, lineage: dict | None = None,
                 tuning: dict | None = None, security: list[dict] | None = None, procs: dict | None = None,
                 estate_url: str | None = None, map_url: str | None = None) -> None:
        self.map = report_map
        self.g = glossary
        self.usage = usage
        self.lineage = lineage or lineage_tool.build_lineage(report_map, procs)
        self.tuning = tuning
        self.security = security or []
        self.procs = procs or {}
        self.estate_url = estate_url
        self.map_url = map_url
        self.reports = report_map.get("reports") or {}
        self.incoming = ec.incoming_links(report_map)
        self.usage_by = {}
        for it in (usage or {}).get("items", []):
            if it["type"] in ("report", "linked report"):
                self.usage_by.setdefault(ec.key(it["name"]), it)
        self.table_anchor = {k: f"lt-{i}" for i, k in enumerate(self.lineage["tables"])}

    # ---------------------------------------------------------------- names

    def title(self, name: str, used: list) -> str:
        return self.g.title(name, used)

    def report_title(self, name: str) -> str:
        return self.g.title(name, [])

    def col_label(self, name: str, used: list) -> str:
        """A column for a list: IsReturn -> return flag."""
        text = self.g.plain(name, used)
        words = split_words(name)
        if len(words) > 1 and words[0].lower() in ("is", "has") and not text.endswith("flag"):
            text += " flag"
        return text

    # ---------------------------------------------------------------- build

    def build(self) -> dict:
        entries = [self.describe(name, rpt) for name, rpt in sorted(self.reports.items(), key=lambda kv: kv[0].lower())]
        for it in (self.usage or {}).get("items", []):
            if it["type"] in ("report", "linked report") and not it.get("in_folder") \
                    and ec.key(it["name"]) not in {ec.key(n) for n in self.reports}:
                entries.append(self.describe_deployed_only(it))
        entries.sort(key=lambda e: (STATUS_ORDER.index(e["status"]), e["name"].lower()))
        u = (self.usage or {}).get("summary") or {}
        by_status = {s: sum(1 for e in entries if e["status"] == s) for s in STATUS_ORDER}
        return {
            "tool": TOOL,
            "version": VERSION,
            "summary": {
                "reports": len(entries),
                "described_from_definition": sum(1 for e in entries if e["from_definition"]),
                "from_name_only": sum(1 for e in entries if not e["from_definition"]),
                "by_status": {k: v for k, v in by_status.items() if v},
                "flags": sum(len(e["flags"]) for e in entries),
                "log_from": u.get("from"), "log_to": u.get("to"), "log_days": u.get("days"),
                "glossary": {"sources": self.g.sources, "entries": self.g.size},
            },
            "reports": entries,
        }

    # ---------------------------------------------------------------- one report

    def describe(self, name: str, rpt: dict) -> dict:
        f = Facts()
        used: list[dict] = []
        title = self.title(name, used)
        u = self.usage_by.get(ec.key(name))
        parents = self.incoming.get(ec.key(name), [])
        sentences = []
        summary = self._summary(name, rpt, f, used, parents)
        sentences.append(summary)
        nav = self._navigation(name, rpt, f, used, parents)
        if nav:
            sentences.append(nav)
        sentences.append(self._usage_sentence(name, u, f, parents))
        data, tables = self._data_sentence(name, rpt, f)
        sentences.append(data)
        status, status_sentence = self._status(name, u, f)
        sentences.append(status_sentence)
        flags = self._flags(name, rpt, u, f)
        fields = _dedupe([fl["name"] for ds in rpt.get("datasets", []) for fl in ds.get("fields", [])])
        params = [p["name"] for p in rpt.get("parameters", [])]
        return self._entry(name, title, rpt.get("file"), (u or {}).get("path"), u, status, sentences, flags, f, used,
                           tables, fields, params, True)

    def describe_deployed_only(self, it: dict) -> dict:
        f = Facts()
        used: list[dict] = []
        name = it["name"]
        title = self.title(name, used)
        folder = it["path"].rsplit("/", 1)[0].strip("/") or "root"
        fc = f.add("catalog", it["path"], "listed in the report server catalog, no .rdl in the scanned folder")
        text = f"Only the report server catalog lists it, so this comes from its name: {title.lower()}, in the " \
               f"{folder} folder."
        facts = [fc]
        base = re.sub(r"\s*\((?:[^)]*)\)$", "", self.g.plain(name)).strip()
        twin = next((n for n in self.reports if self.g.plain(n).lower() == base.lower() and n != name), None)
        if twin and base.lower() != self.g.plain(name).lower():
            text += f" It looks like a copy of {self.report_title(twin)}."
            facts.append(f.add("report map", twin, f"a report named {twin} is in the scanned folder"))
        sentences = [sentence("summary", text, facts)]
        sentences.append(self._usage_sentence(name, it, f, []))
        sentences.append(sentence("data", "Data sources unknown: its report definition wasn't in the scanned folder.",
                                  [fc]))
        status, status_sentence = self._status(name, it, f)
        sentences.append(status_sentence)
        flags = self._flags(name, {}, it, f)
        return self._entry(name, title, None, it["path"], it, status, sentences, flags, f, used, [], [], [], False)

    def _entry(self, name, title, file, path, u, status, sentences, flags, f, used, tables, fields, params,
               from_definition) -> dict:
        runs = (u or {}).get("runs")
        days = ((self.usage or {}).get("summary") or {}).get("days") or 0
        path = path or (u or {}).get("path")
        folder = (path.rsplit("/", 1)[0].strip("/") or "root") if path else None
        glossary_used = _dedupe([f"{g['term']} -> {g['plain'] or '(dropped)'}" for g in used])
        for g in used:
            f.add("glossary", g["term"], f"{g['term']} -> {g['plain'] or '(dropped)'} ({g['source']}, {g['kind']})")
        return {
            "name": name,
            "title": title,
            "path": path,
            "folder": folder,
            "file": file,
            "from_definition": from_definition,
            "status": status,
            "usage_status": (u or {}).get("status"),
            "action": (u or {}).get("action"),
            "summary": sentences[0]["text"],
            "description": " ".join(s["text"] for s in sentences),
            "sentences": sentences,
            "flags": flags,
            "runs": runs,
            "runs_per_week": round(runs * 7 / days) if runs and days else (0 if runs == 0 else None),
            "users": (u or {}).get("users"),
            "last_run": (u or {}).get("last_run"),
            "tables": tables,
            "fields": fields,
            "parameters": params,
            "glossary": glossary_used,
            "facts": f.items,
        }

    # ---------------------------------------------------------------- summary sentence

    def _datasets(self, rpt: dict) -> list[dict]:
        out = []
        for ds in rpt.get("datasets", []):
            sql, source, proc = lineage_tool._dataset_sql(ds, self.map, self.procs)
            scan = sql_scan.scan(sql) if sql else None
            stmt = row_statement(sql) if sql else None
            out.append({"ds": ds, "sql": sql, "source": source, "proc": proc, "scan": scan,
                        "clauses": stmt[1] if stmt else {}})
        return out

    def _main_dataset(self, rpt: dict, analysed: list[dict]) -> dict | None:
        by_name = {a["ds"]["name"]: a for a in analysed}
        items = (rpt.get("layout") or {}).get("items") or []
        regions = [i for i in items if (i.get("type") or "").lower() in DATA_REGIONS and i.get("dataset") in by_name]
        top = [i for i in regions if not i.get("inside")]
        for i in top + regions:
            return by_name[i["dataset"]]
        lookups = {(p.get("valid_values") or {}).get("dataset") for p in rpt.get("parameters", [])} | \
                  {((p.get("default") or {}).get("dataset")) for p in rpt.get("parameters", [])}
        rest = [a for a in analysed if a["ds"]["name"] not in lookups]
        return (rest or analysed or [None])[0]

    def _param_for(self, rpt: dict, ds: dict, query_param: str | None) -> dict | None:
        if not query_param:
            return None
        params = {p["name"].lower(): p for p in rpt.get("parameters", [])}
        for qp in ds.get("query_parameters") or []:
            if qp["name"].lower() in (query_param.lower(), "@" + query_param.lstrip("@").lower()):
                for name in qp.get("from_parameters") or []:
                    if name.lower() in params:
                        return params[name.lower()]
                return None
        return params.get(query_param.lstrip("@").lower())

    def _passed_by(self, parents: list[dict], param: dict) -> str | None:
        """The parent that passes this parameter in, when the report is a subreport."""
        for link in parents:
            if link["type"] != "subreport":
                continue
            prpt = self.reports.get(link["parent"]) or {}
            for pl in prpt.get("links", []):
                if pl.get("item") == link["item"] and any(
                        x["name"].lower() == param["name"].lower() and not x.get("omitted")
                        for x in pl.get("parameters", [])):
                    return link["parent"]
        return None

    def _filters(self, rpt, a, f, used, parents, where_label) -> tuple[list[dict], set[str]]:
        """Phrases for each condition, and the things a filter pins to one value."""
        phrases, pinned = [], set()
        where = a["clauses"].get("where")
        if not where:
            return phrases, pinned
        ds = a["ds"]
        for p in predicates(where):
            fid = f.add("query" if not a["proc"] else "procedure body", where_label, re.sub(r"\s+", " ", p["text"]))
            facts = [fid]
            col = p.get("column")
            col_plain = self.g.plain(col[1], used) if col else ""
            thing = self.g.base(col[1], used) if col else ""
            param = self._param_for(rpt, ds, p.get("param"))
            if param:
                facts.append(f.add("report map", f"parameter {param['name']}",
                                   f"prompt '{param.get('prompt') or param['name']}', {param.get('data_type')}"
                                   + (", hidden" if param.get("hidden") else "")
                                   + (", multi-value" if param.get("multi_value") else "")
                                   + (f", default {(param.get('default') or {}).get('values', [''])[0]}"
                                      if (param.get("default") or {}).get("values") else "")))
            passer = self._passed_by(parents, param) if param else None
            if passer:
                facts.append(f.add("report map", f"{passer} subreport link", f"passes {param['name']}"))
            kind = p["kind"]
            is_key = col_plain != thing
            if kind in ("compare", "in", "optional") and p.get("op", "=") in ("=", "like") and param or kind == "in":
                multi = kind == "in" or (param or {}).get("multi_value")
                if passer:
                    phrases.append({"group": "passed", "by": passer, "thing": thing, "facts": facts})
                elif param and param.get("hidden"):
                    phrases.append({"group": "for", "text": f"the {thing} set by a hidden parameter", "facts": facts})
                else:
                    word = plural(thing) if multi else thing
                    det = "the" if multi or not is_key else "one"
                    if p.get("op") == "like":
                        phrases.append({"group": "with", "text": f"{col_plain} matching the text you enter",
                                        "facts": facts})
                    elif kind == "optional":
                        phrases.append({"group": "for", "text": f"{det} {word} you pick (or all {plural(thing)})",
                                        "facts": facts})
                    else:
                        phrases.append({"group": "for", "text": f"{det} {word} you pick", "facts": facts})
                if not multi and kind != "optional":
                    pinned.add(thing.lower())
            elif kind == "compare" and param:
                rel = {">=": "on or after", ">": "after", "<=": "on or before", "<": "before",
                       "<>": "other than", "!=": "other than"}.get(p["op"], "equal to")
                is_date = (param.get("data_type") or "").lower().startswith("date")
                what = "the date" if is_date else "the value"
                src = f"{what} passed in\x00{passer}" if passer else \
                    (f"{what} set by a hidden parameter" if param.get("hidden") else f"{what} you pick")
                dflt = default_words(param) if not passer else None
                text = f"{plural(col_plain)} {rel} {src}" + (f" ({dflt} by default)" if dflt else "")
                phrases.append({"group": "with", "text": text, "facts": facts})
            elif kind == "between":
                lo = self._param_for(rpt, ds, p["low"]) if p["low"].startswith("@") else None
                hi = self._param_for(rpt, ds, p["high"]) if p["high"].startswith("@") else None
                if lo and hi:
                    phrases.append({"group": "with", "text": f"{plural(col_plain)} between the "
                                    f"{self.g.plain(lo.get('prompt') or lo['name'], used)} and "
                                    f"{self.g.plain(hi.get('prompt') or hi['name'], used)} you pick", "facts": facts})
                else:
                    phrases.append({"group": "with", "text": f"{plural(col_plain)} in a set range", "facts": facts})
            elif kind == "toggle" and param:
                label = param.get("prompt") or param["name"]
                if p["value"] == "0":
                    text = f"leaves out {plural(col_plain)} unless {label} is set"
                else:
                    text = f"shows only {plural(col_plain)} unless {label} is set"
                phrases.append({"group": "and", "text": text, "facts": facts})
            elif kind == "fixed":
                tname = self._table_of(a, col[0]) if col[0] else \
                    ((a["scan"] or {}).get("tables") or [None])[0] if len((a["scan"] or {}).get("tables") or []) == 1 \
                    else None
                noun = plural(self.g.plain(tname.rsplit(".", 1)[-1], used)) if tname else "rows"
                raw_tokens = [t.lower() for t in split_words(col[1])]
                if raw_tokens[:1] in (["is"], ["has"]) and p["value"] in ("1", "0") and p["op"] == "=":
                    if p["value"] == "0":
                        phrases.append({"group": "excl", "text": f"{col_plain} {noun}", "facts": facts})
                        continue
                    text = f"only {col_plain} {noun}"
                elif p["value"] == "text":
                    text = f"one fixed {col_plain}"
                else:
                    text = f"{col_plain} {p['op']} {p['value']}"
                phrases.append({"group": "for", "text": text, "facts": facts})
            elif kind == "null":
                phrases.append({"group": "with", "text": f"{'a' if p['negated'] else 'no'} {col_plain}",
                                "facts": facts})
            elif kind == "in_values":
                phrases.append({"group": "for", "text": f"a fixed list of {plural(thing)}", "facts": facts})
            elif kind == "in_query":
                phrases.append({"group": "for", "text": f"{plural(thing)} chosen by a subquery", "facts": facts})
            else:
                phrases.append({"group": "and", "text": "has one more condition the catalog doesn't put into words",
                                "facts": facts})
        return phrases, pinned

    def _table_of(self, a: dict, alias: str) -> str | None:
        frm = a["clauses"].get("from", "")
        for t in sql_scan.tables_in(frm):
            if (t.get("alias") or "").lower() == alias.lower() or t["name"].lower().endswith(alias.lower()):
                return t["name"]
        return None

    def _summary(self, name, rpt, f, used, parents) -> dict:
        analysed = self._datasets(rpt)
        main = self._main_dataset(rpt, analysed)
        if not main:
            return self._no_data_summary(name, rpt, f, used, parents)
        ds = main["ds"]
        where_label = f"{rpt.get('file') or name} dataset {ds['name']}" + (f", {main['proc']}" if main["proc"] else "")
        facts = [f.add("report map", f"{rpt.get('file') or name} dataset {ds['name']}",
                       f"fields {', '.join(x['name'] for x in ds.get('fields', []))}; {main['source']}")]
        outputs = {(o.get("name") or "").lower(): o for o in ((main["scan"] or {}).get("outputs") or [])}
        fields = [x for x in ds.get("fields", [])]
        measures, others = [], []
        for x in fields:
            o = outputs.get((x.get("data_field") or x["name"]).lower())
            if main["scan"] is not None:
                is_measure = bool(o and o["aggregate"])
                if is_measure and o:
                    facts.append(f.add("query" if not main["proc"] else "procedure body", where_label,
                                       f"{o['name']} = " + re.sub(r"\s+", " ", o["expression"])))
            else:
                is_measure = self.g.plain(x["name"]).split(" ")[-1].lower() in MEASURE_WORDS
            (measures if is_measure else others).append(x)
        if main["scan"] is None:
            facts.append(f.add("report map", f"dataset {ds['name']}",
                               "query not readable, so measures are guessed from field names"))
        group = main["clauses"].get("group by")
        if group:
            group_text = re.sub(r"\s+", " ", group)
            facts.append(f.add("query" if not main["proc"] else "procedure body", where_label,
                               f"GROUP BY {group_text}"))
        phrases, pinned = self._filters(rpt, main, f, used, parents, where_label)
        for p in phrases:
            facts += p["facts"]
        # row groups on the main data region come first in "by"
        group_things = []
        for it in (rpt.get("layout") or {}).get("items") or []:
            if it.get("dataset") == ds["name"] and it.get("row_groups"):
                for g in it["row_groups"]:
                    for e in g.get("expressions") or []:
                        for m in re.finditer(r"Fields!(\w+)", e):
                            group_things.append(self.g.base(m.group(1), used))
                    facts.append(f.add("report map", f"{it['name']} row group {g['name']}",
                                       ", ".join(g.get("expressions") or [])))
        ds_noun = self.g.plain(ds["name"], used)
        if measures and (group or main["scan"] is None or group_things):
            dims = _dedupe(group_things + [self.g.base(x["name"], used) for x in others])
            dims = [d for d in dims if d.lower() not in pinned]
            what = and_join([self.g.plain(x["name"], used) for x in measures])
            text = f"Shows {what}" + (f" by {and_join(dims)}" if dims else "")
        elif measures:
            text = f"Shows {and_join([self.g.plain(x['name'], used) for x in measures])}"
            details = [self.col_label(x["name"], used) for x in others if not _is_id(self.g.plain(x["name"]))]
            if details:
                text += f" with {and_join(details)}"
        else:
            cols = [self.col_label(x["name"], used) for x in fields if not _is_id(self.g.plain(x["name"]))]
            cols = [c for c in cols if c.lower() not in pinned] or cols
            shown = cols[:6]
            more = len(cols) - len(shown)
            text = f"Lists {ds_noun}" + (f" with {and_join(shown + ([f'{more} more columns'] if more else []))}"
                                         if shown else "")
        fors = [p for p in phrases if p["group"] == "for"]
        passed = [p for p in phrases if p["group"] == "passed"]
        withs = [p for p in phrases if p["group"] == "with"]
        ands = [p for p in phrases if p["group"] == "and"]
        excl = [p for p in phrases if p["group"] == "excl"]
        scope = [p["text"] for p in fors]
        by_parent: dict[str, list[str]] = {}
        for p in passed:
            by_parent.setdefault(p["by"], []).append(p["thing"])
        for parent, things in by_parent.items():
            scope.append(f"the {and_join(_dedupe(things))} passed in by {self.report_title(parent)}")
        if scope:
            text += f" for {and_join(scope)}"
        if withs:
            named = set(by_parent)
            wtexts = []
            for p in withs:
                t = p["text"]
                if "\x00" in t:
                    head, _, parent = t.partition("\x00")
                    t = head if parent in named else f"{head} by {self.report_title(parent)}"
                    named.add(parent)
                wtexts.append(t)
            text += f", with {and_join(wtexts)}"
        if excl:
            text += f", leaving out {and_join([p['text'] for p in excl])}"
        if ands:
            text += f", and {and_join([p['text'] for p in ands])}"
        text = text.rstrip(".") + "."
        by_ds = {a["ds"]["name"]: a for a in analysed}
        for prm in rpt.get("parameters", []):
            vv = (prm.get("valid_values") or {}).get("dataset")
            look = by_ds.get(vv)
            if not look or look is main:
                continue
            thing = self.g.base(prm.get("prompt") or prm["name"], used)
            facts.append(f.add("report map", f"parameter {prm['name']}", f"available values from dataset {vv}"))
            lphr, _ = self._filters(rpt, look, f, used, [], f"{rpt.get('file') or name} dataset {vv}")
            fixed = [p for p in lphr if p["group"] == "for"]
            facts += [x for p in lphr for x in p["facts"]]
            src = and_join(look["scan"]["tables"]) if look["scan"] else self.g.plain(vv, used)
            if fixed:
                text += f" Its {thing} list shows {and_join([p['text'] for p in fixed])}, from {src}."
            else:
                text += f" Its {thing} list comes from {src}."
        return sentence("summary", text, facts)

    def _no_data_summary(self, name, rpt, f, used, parents) -> dict:
        facts = [f.add("report map", rpt.get("file") or name, "no datasets")]
        shown = []
        for it in (rpt.get("layout") or {}).get("items") or []:
            for v in it.get("values") or []:
                for m in re.finditer(r"Parameters!(\w+)", v):
                    p = next((x for x in rpt.get("parameters", []) if x["name"].lower() == m.group(1).lower()), None)
                    shown.append(self.g.plain((p or {}).get("prompt") or m.group(1), used))
                if "Parameters!" in v:
                    facts.append(f.add("report map", f"{it['name']} value", v))
        shown = _dedupe(shown)
        title = self.g.plain(name, used)
        subs = _dedupe([p["parent"] for p in parents if p["type"] == "subreport"])
        if shown and subs:
            text = f"A {title} with no data of its own: it shows the {and_join(shown)} that " \
                   f"{and_join([self.report_title(s) for s in subs])} passes in."
        elif shown:
            text = f"A {title} with no data of its own: it shows the {and_join(shown)} you enter."
        else:
            text = f"A {title} with no data of its own."
        return sentence("summary", text, facts)

    # ---------------------------------------------------------------- how it connects

    def _item_field(self, rpt: dict, item_name: str) -> str | None:
        for it in (rpt.get("layout") or {}).get("items") or []:
            if it.get("name") == item_name:
                for v in it.get("values") or []:
                    m = re.search(r"Fields!(\w+)", v)
                    if m:
                        return m.group(1)
        return None

    def _row_thing(self, rpt: dict, region: str | None, used) -> str | None:
        for it in (rpt.get("layout") or {}).get("items") or []:
            if it.get("name") == region:
                for g in it.get("row_groups") or []:
                    for e in g.get("expressions") or []:
                        m = re.search(r"Fields!(\w+)", e)
                        if m:
                            return self.g.base(m.group(1), used)
                return "row"
        return None

    def _navigation(self, name, rpt, f, used, parents) -> dict | None:
        parts, facts = [], []
        for link in rpt.get("links", []):
            target = link.get("resolved_report") or (link.get("target") or "").rsplit("/", 1)[-1]
            if not target:
                continue
            tt = self.report_title(target)
            facts.append(f.add("report map", f"{rpt.get('file') or name} {link['type']} {link['item']}",
                               f"{link['type']} to {link.get('target')}"))
            if link["type"] == "drillthrough":
                field = self._item_field(rpt, link["item"])
                what = self.g.plain(field, used) if field else "an item"
                parts.append(("click", f"clicking a {what} opens {tt}" if field else f"{link['item']} opens {tt}"))
            else:
                thing = self._row_thing(rpt, link.get("region"), used) if link.get("region") else None
                if thing and thing != "row":
                    parts.append(("sub", f"runs {tt} once for each {thing}"))
                elif thing:
                    parts.append(("sub", f"runs {tt} once for each row"))
                else:
                    parts.append(("sub", f"includes {tt}"))
        inc = []
        for p in parents:
            pt = self.report_title(p["parent"])
            facts.append(f.add("report map", f"{p['parent']} {p['type']} {p['item']}", f"points to {name}"))
            if p["type"] == "drillthrough":
                field = self._item_field(self.reports.get(p["parent"]) or {}, p["item"])
                inc.append(f"{pt} opens it when you click a {self.g.plain(field, used)}" if field else
                           f"{pt} opens it as a drillthrough")
            else:
                inc.append(f"it runs inside {pt}")
        if not parts and not inc:
            return None
        clicks = [t for k, t in parts if k == "click"]
        subs = [t for k, t in parts if k == "sub"]
        bits = []
        if clicks:
            bits.append(_cap(and_join(clicks)) + ".")
        if subs:
            bits.append("It " + and_join(subs) + ".")
        if inc:
            bits.append(_cap(and_join(_dedupe(inc))) + ".")
        return sentence("navigation", " ".join(bits), facts)

    # ---------------------------------------------------------------- usage

    def _usage_sentence(self, name, u, f, parents) -> dict:
        s = (self.usage or {}).get("summary") or {}
        if not self.usage:
            return sentence("usage", "Usage unknown: no execution log was given.", [])
        days = s.get("days") or 0
        window = f"the {days} day{'s' if days != 1 else ''} of log"
        if not u:
            return sentence("usage", f"No runs in {window}.", [f.add("execution log", "window",
                                                                         f"{s.get('from')} to {s.get('to')}")])
        fid = f.add("execution log", f"{name} runs",
                    f"{u['runs']} runs ({u.get('interactive_runs', 0)} interactive, {u.get('subscription_runs', 0)} "
                    f"subscription), {u.get('users', 0)} people, last run {u.get('last_run') or 'none'}, "
                    f"usage status {u['status']}")
        wid = f.add("execution log", "window", f"{s.get('from')} to {s.get('to')}, {days} days")
        runs = u["runs"]
        if runs:
            per_week = round(runs * 7 / days) if days else None
            bits = []
            if u.get("interactive_runs"):
                bits.append(f"{u['interactive_runs']} opened by {u['users']} "
                            f"{'person' if u['users'] == 1 else 'people'}")
            if u.get("subscription_runs"):
                bits.append(f"{u['subscription_runs']} by subscription")
            text = f"Ran {runs} time{'s' if runs != 1 else ''} in {window}" \
                   + (f", about {per_week} a week" if per_week and days < 7 else
                      (f", about {per_week} a week" if per_week else "")) \
                   + (f": {and_join(bits)}" if bits else "") + "."
            if u.get("last_run"):
                text += f" Last run {nice_date(u['last_run'])}."
            return sentence("usage", text, [fid, wid])
        subs = [p for p in parents if p["type"] == "subreport"]
        if u["status"] == "used through parent" and subs:
            parent = subs[0]["parent"]
            pu = self.usage_by.get(ec.key(parent)) or {}
            root = parent
            while pu.get("status") == "used through parent":
                nxt = [p for p in self.incoming.get(ec.key(root), []) if p["type"] == "subreport"]
                if not nxt:
                    break
                root = nxt[0]["parent"]
                pu = self.usage_by.get(ec.key(root)) or {}
            pid = f.add("execution log", f"{root} runs", f"{pu.get('runs', 0)} runs")
            text = f"No runs of its own: it runs inside {self.report_title(parent)}"
            if root != parent:
                text += f", which runs inside {self.report_title(root)}"
            text += f", and {self.report_title(root)} ran {pu.get('runs', 0)} times in {window}."
            return sentence("usage", text, [fid, wid, pid])
        if u["status"] == "never runs":
            reason = next((r for r in u.get("reasons", []) if "never retrieved" in r), None)
            text = "It never ran in " + window + (f": {reason[0].lower() + reason[1:]}" if reason else "") + "."
            return sentence("usage", text, [fid, wid])
        text = f"No runs in {window}."
        if u.get("modified"):
            text += f" Last changed {nice_date(u['modified'])}."
            return sentence("usage", text, [fid, wid, f.add("catalog", u.get("path") or name,
                                                             f"modified {u['modified']}")])
        return sentence("usage", text, [fid, wid])

    # ---------------------------------------------------------------- data

    def _table_link(self, key: str) -> str | None:
        if not self.estate_url:
            return None
        return f"{self.estate_url}#{self.table_anchor[key]}" if key in self.table_anchor else f"{self.estate_url}#lineage"

    def _data_sentence(self, name, rpt, f) -> tuple[dict, list[str]]:
        lr = self.lineage["reports"].get(name) or {}
        tdefs = self.lineage["tables"]
        tables = [k for k in lr.get("tables", []) if tdefs.get(k, {}).get("kind") != "procedure"]
        procs = [k for k in lr.get("tables", []) if tdefs.get(k, {}).get("kind") == "procedure"]
        through = [k for k in lr.get("through_subreports", []) if tdefs.get(k, {}).get("kind") != "procedure"]
        facts, links = [], []

        def label(k):
            return tdefs.get(k, {}).get("name", k)

        for k in tables + procs + through:
            facts.append(f.add("lineage", label(k), f"{tdefs.get(k, {}).get('kind', 'table')} read by "
                               + ", ".join(sorted(set(tdefs.get(k, {}).get("reports", []))
                                                  | set(tdefs.get(k, {}).get("affected_through_subreports", []))))))
            url = self._table_link(k)
            if url:
                links.append({"label": label(k), "url": url})
        if not rpt.get("datasets"):
            text = "Reads no tables."
        elif not tables and not procs:
            text = "Its tables couldn't be read from the report definition."
        else:
            text = f"Reads {and_join([label(k) for k in tables])}" if tables else "Reads its data"
            if procs:
                text += f" through the procedure{'s' if len(procs) > 1 else ''} {and_join([label(k) for k in procs])}"
            text += "."
        if through:
            text += f" Its subreports also read {and_join([label(k) for k in through])}."
        gaps = [d for d in self.lineage["datasets"] if d["report"] == name and not d["complete"]]
        if gaps:
            text += f" Some columns couldn't be traced in {and_join([d['dataset'] for d in gaps])}."
            facts += [f.add("lineage", d["dataset"], d["source"]) for d in gaps]
        return sentence("data", text, facts, links), [label(k) for k in tables + procs]

    # ---------------------------------------------------------------- status and flags

    def _status(self, name, u, f) -> tuple[str, dict]:
        if not self.usage:
            return "unknown", sentence("status", "Status unknown without an execution log.", [])
        if not u:
            return "retirement candidate", sentence("status", "Status: retirement candidate, no runs in the log.", [])
        status = STATUS.get(u["status"], "active")
        fid = f.add("usage", name, f"status {u['status']}: {'; '.join(u.get('reasons', []))}")
        action = (u.get("action") or "").strip()
        text = f"Status: {status}" + (f" ({u['status']})" if u["status"] not in (status,) else "") + "."
        if action:
            text += f" {action}" + ("" if action.endswith(".") else ".")
        return status, sentence("status", text, [fid])

    def _flags(self, name, rpt, u, f) -> list[dict]:
        flags = []

        def add(sev, text, fact):
            flags.append({"severity": sev, "text": text, "facts": [fact]})

        for issue in self.map.get("issues") or []:
            if issue.get("report") == name and issue["severity"] in ("error", "warning"):
                add(issue["severity"], _cap(issue["message"]) + ".",
                    f.add("report map", "issues", issue["message"]))
        if u:
            if u.get("errors"):
                add("warning", f"{u['errors']} of {u['runs']} runs failed in the log.",
                    f.add("execution log", f"{name} errors", f"{u['errors']} runs with an error status"))
            if any("looks like a copy" in r for r in u.get("reasons", [])):
                add("info", "Its name looks like a copy or an old version.",
                    f.add("usage", name, "name looks like a copy or an old version"))
            if u.get("hidden"):
                add("info", "Hidden in the report server, so people only reach it from another report.",
                    f.add("catalog", u.get("path") or name, "Hidden = True"))
        for d in (self.tuning or {}).get("datasets", []):
            if d["report"] != name:
                continue
            for hint in d.get("hints", []):
                if hint["severity"] == "warning":
                    add("warning", f"{d['dataset']}: {hint['title']}.".replace("..", "."),
                        f.add("tuning", f"{name}.{d['dataset']}", hint.get("detail") or hint["title"]))
        lows = 0
        for s in self.security:
            if s.get("report") != name:
                continue
            sev = SECURITY_FLAG.get(s["severity"])
            if sev:
                add(sev, f"Security ({s['severity']}): {s['detail'].split('. ')[0].rstrip('.')}.",
                    f.add("security audit", s["rule"], s["detail"]))
            elif s["rule"] == "custom-code":
                add("info", "Uses custom code, which most migration targets can't run as is.",
                    f.add("security audit", s["rule"], s["detail"]))
            elif s["severity"] == "low":
                lows += 1
        if lows:
            add("info", f"{lows} low security note{'s' if lows > 1 else ''}, such as hidden parameters without "
                        "defaults.", f.add("security audit", name, f"{lows} low findings"))
        order = {"error": 0, "warning": 1, "info": 2}
        flags.sort(key=lambda x: order.get(x["severity"], 3))
        return flags


def _is_id(plain: str) -> bool:
    return bool(re.search(r"(^|\s)(ID|IDs|key)$", plain))


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text
