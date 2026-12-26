"""Usage and retirement finder: which reports people open, which they don't, and what can be cut first.

Joins three things: the execution log (who ran what, when, in which format), the report map (which reports
are subreports or drillthrough targets of others) and, when given, an export of the report server catalog
(everything deployed, including reports with no .rdl in the folder). Each report and shared dataset gets a
status and a suggested action. User names are counted, never written out.

Standard library only.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from estate_common import incoming_links, key, md

STATUS_ORDER = ["unused", "unused drillthrough", "retire with parent", "never runs", "subscription only",
                "low use", "used through parent", "active"]
RETIRE = {"unused", "unused drillthrough", "retire with parent"}
COPY_HINT = (" - copy", "_copy", "_old", "_bak", "_backup", "_test", "_v1", "_v2", "archive/", "_2015", "_2016",
             "_2017", "_2018", "_2019", "_2020")


def _looks_like_copy(path: str) -> bool:
    p = path.lower()
    return any(h in p for h in COPY_HINT)


def _subreport_runs(perf: dict | None) -> dict[str, dict]:
    """Report name (lower) -> {status, parent, executions_ran} from the perf trace's subreport table."""
    out = {}
    for parent, st in ((perf or {}).get("reports") or {}).items():
        for sub in st.get("subreports", []):
            k = key(sub["report"])
            prev = out.get(k)
            if prev and prev["status"] == "ran":
                continue
            out[k] = {"status": sub["status"], "parent": parent, "path": sub["path"],
                      "executions_ran": sub["executions_ran"], "map_issues": sub.get("map_issues", [])}
    return out


def build_usage(rows: list[dict], report_map: dict, catalog: list[dict] | None = None, perf: dict | None = None,
                days: int | None = None, low_runs: int = 5) -> dict:
    """Status and counts for every report and shared dataset seen in the map, the catalog or the log."""
    catalog = catalog or []
    starts = [r["start"] for r in rows]
    as_of = max(starts) if starts else None
    if days and as_of:
        cut = as_of - timedelta(days=days)
        rows = [r for r in rows if r["start"] >= cut]
        starts = [r["start"] for r in rows]
    window_from = min(starts) if starts else None
    window_days = ((as_of - window_from).days + 1) if as_of and window_from else 0

    items: dict[str, dict] = {}

    def item(name, kind, path=None):
        k = (kind, key(name))
        if k not in items:
            items[k] = {"name": name, "type": kind, "path": path, "in_folder": False, "in_catalog": False,
                        "hidden": None, "created": None, "modified": None, "runs": 0, "interactive_runs": 0,
                        "subscription_runs": 0, "users": 0, "errors": 0, "formats": {}, "first_run": None,
                        "last_run": None, "days_since_last_run": None, "reached_from": [], "used_by": [],
                        "status": None, "reasons": [], "action": None}
        elif path and not items[k]["path"]:
            items[k]["path"] = path
        return items[k]

    shared_refs = defaultdict(list)
    for name, rpt in (report_map.get("reports") or {}).items():
        it = item(name, "report")
        it["in_folder"] = True
        it["file"] = rpt.get("file")
        for ds in rpt.get("datasets", []):
            if ds.get("kind") == "shared" and ds.get("reference"):
                shared_refs[key(ds["reference"])].append(name)
    for name in (report_map.get("shared_datasets") or {}):
        item(name, "shared dataset")["in_folder"] = True
    for c in catalog:
        if c["type"] == "data source":
            continue
        kind = "shared dataset" if c["type"] == "shared dataset" else "report"
        it = item(c["name"], kind, c["path"])
        it["path"] = c["path"]
        it.update(in_catalog=True, hidden=c["hidden"],
                  created=c["created"].date().isoformat() if c["created"] else None,
                  modified=c["modified"].date().isoformat() if c["modified"] else None)

    by_item = defaultdict(list)
    for r in rows:
        if r["source"].lower() == "session":
            continue  # page turns of an execution already counted
        kind = "shared dataset" if r["item_action"].lower() == "execute" or "/shared datasets/" in r["item_path"].lower() \
            else "report"
        by_item[(kind, key(r["name"]))].append(r)
        item(r["name"], kind, r["item_path"])
    for k, rs in by_item.items():
        it = items[k]
        ids = {r["execution_id"] or f"row{i}" for i, r in enumerate(rs)}
        it["runs"] = len(ids)
        it["interactive_runs"] = len({r["execution_id"] for r in rs if r["request_type"].lower() == "interactive"})
        it["subscription_runs"] = len({r["execution_id"] for r in rs if r["request_type"].lower() == "subscription"})
        it["users"] = len({r["user"].lower() for r in rs if r["user"] and r["request_type"].lower() == "interactive"})
        it["errors"] = sum(1 for r in rs if r["status"] != "rsSuccess")
        it["formats"] = dict(sorted(Counter(r["format"] for r in rs if r["format"]).items()))
        if k[0] == "shared dataset":
            it["cache_hits"] = sum(1 for r in rs if r["source"].lower() == "cache")
        first, last = min(r["start"] for r in rs), max(r["start"] for r in rs)
        it["first_run"] = first.isoformat(sep=" ", timespec="seconds")
        it["last_run"] = last.isoformat(sep=" ", timespec="seconds")
        it["days_since_last_run"] = (as_of.date() - last.date()).days

    incoming = incoming_links(report_map)
    sub_runs = _subreport_runs(perf)
    for (kind, k), it in items.items():
        if kind == "report":
            it["reached_from"] = [{"report": l["parent"], "type": l["type"], "item": l["item"]} for l in incoming.get(k, [])]
        else:
            it["used_by"] = sorted(set(shared_refs.get(k, [])))

    def direct_use(it):
        return it["runs"] > 0

    # Resolve reports in an order where parents come first: status of a subreport depends on its parents.
    reports = {k: it for (kind, k), it in items.items() if kind == "report"}

    def used(k, seen=()):
        it = reports.get(k)
        if not it or k in seen:
            return False
        if direct_use(it):
            return True
        return any(l["type"] == "subreport" and used(key(l["report"]), seen + (k,)) for l in it["reached_from"])

    for k, it in reports.items():
        subs = [l for l in it["reached_from"] if l["type"] == "subreport"]
        drills = [l for l in it["reached_from"] if l["type"] == "drillthrough"]
        live_parents = [l for l in subs if used(key(l["report"]))]
        if it["runs"]:
            if it["interactive_runs"] == 0 and it["subscription_runs"]:
                it["status"] = "subscription only"
                it["reasons"].append(f"{it['subscription_runs']} subscription runs and no one opened it in the window")
                it["action"] = "Ask whether anyone reads the delivered copies before migrating it."
            elif it["runs"] <= low_runs or (it["interactive_runs"] and it["users"] <= 1 and not it["subscription_runs"]):
                it["status"] = "low use"
                who = "one person" if it["users"] == 1 else f"{it['users']} people"
                it["reasons"].append(f"{it['runs']} runs by {who} in {window_days} days")
                it["action"] = "Confirm with whoever runs it whether it still needs to exist."
            else:
                it["status"] = "active"
                it["reasons"].append(f"{it['runs']} runs: {it['interactive_runs']} opened by {it['users']} "
                                     + ("person" if it["users"] == 1 else "people")
                                     + (f", {it['subscription_runs']} by subscription" if it["subscription_runs"] else ""))
                it["action"] = "Migrate."
            if drills:
                it["reasons"].append("opened by drillthrough from " + ", ".join(sorted({l["report"] for l in drills})))
            continue
        sr = sub_runs.get(k)
        if live_parents:
            parents = sorted({l["report"] for l in live_parents})
            if sr and sr["status"] == "never ran":
                it["status"] = "never runs"
                top = items.get(("report", key(sr["parent"])), {}).get("runs") or 0
                it["reasons"].append(f"subreport of {', '.join(parents)}, but it never retrieved data in "
                                     + (f"{top} executions of {sr['parent']}" if top else "the log"))
                it["reasons"] += sr["map_issues"]
                it["action"] = "Fix the subreport link or remove it, then decide whether the report is needed."
            else:
                it["status"] = "used through parent"
                ran = f", ran in {sr['executions_ran']} executions" if sr and sr["status"] == "ran" else ""
                it["reasons"].append(f"subreport of {', '.join(parents)}{ran}")
                it["action"] = "Migrate with its parent."
            continue
        if subs:
            it["status"] = "retire with parent"
            it["reasons"].append("only used as a subreport of " + ", ".join(sorted({l["report"] for l in subs}))
                                 + ", which nobody runs")
            it["action"] = "Retire together with its parent."
            continue
        if drills and any(used(key(l["report"])) for l in drills):
            it["status"] = "unused drillthrough"
            it["reasons"].append("reachable by drillthrough from " + ", ".join(sorted({l["report"] for l in drills}))
                                 + ", but nobody followed the link in the window")
            it["action"] = "Remove the drillthrough link and retire the report, or check it with the owner."
            continue
        it["status"] = "unused"
        it["reasons"].append(f"no runs in the {window_days} days of log" if window_days else "no runs in the log")
        if _looks_like_copy(it["path"] or it["name"]):
            it["reasons"].append("the name looks like a copy or an old version")
        if it["modified"]:
            it["reasons"].append(f"last changed {it['modified']}")
        if it["in_catalog"] and not it["in_folder"]:
            it["reasons"].append("deployed, but no .rdl in the scanned folder")
        it["action"] = "Retire: hide it for a cycle, then delete it, and skip it in the migration."

    for (kind, k), it in items.items():
        if kind != "shared dataset":
            continue
        users = it["used_by"]
        if it["runs"]:
            hits = it.get("cache_hits", 0)
            it["status"] = "active"
            it["reasons"].append(f"{it['runs']} runs, {round(100 * hits / it['runs'])}% from cache"
                                 + (f", used by {', '.join(users)}" if users else ""))
            it["action"] = "Convert once and reuse."
        elif users and any(used(key(u)) for u in users):
            it["status"] = "used through parent"
            it["reasons"].append("used by " + ", ".join(users))
            it["action"] = "Convert once and reuse."
        elif users:
            it["status"] = "retire with parent"
            it["reasons"].append("only used by " + ", ".join(users) + ", which nobody runs")
            it["action"] = "Retire with the reports that use it."
        else:
            it["status"] = "unused"
            it["reasons"].append("no report in the folder uses it and it has no runs in the log")
            it["action"] = "Retire."

    out_items = sorted(items.values(), key=lambda i: (STATUS_ORDER.index(i["status"]), i["type"], i["name"].lower()))
    counts = Counter(i["status"] for i in out_items if i["type"] == "report")
    retire = [i for i in out_items if i["status"] in RETIRE]
    return {
        "summary": {
            "from": window_from.isoformat(sep=" ", timespec="seconds") if window_from else None,
            "to": as_of.isoformat(sep=" ", timespec="seconds") if as_of else None,
            "days": window_days,
            "reports": sum(1 for i in out_items if i["type"] == "report"),
            "shared_datasets": sum(1 for i in out_items if i["type"] == "shared dataset"),
            "by_status": {s: counts[s] for s in STATUS_ORDER if counts[s]},
            "retire_candidates": len(retire),
            "retire_reports": sum(1 for i in retire if i["type"] == "report"),
            "catalog": bool(catalog),
            "low_runs": low_runs,
        },
        "items": out_items,
    }


def retire_set(usage: dict | None) -> set[str]:
    """Lower-case names of reports the usage finder says can be retired."""
    return {key(i["name"]) for i in (usage or {}).get("items", []) if i["type"] == "report" and i["status"] in RETIRE}


def render_markdown(usage: dict) -> str:
    s = usage["summary"]
    out = ["# Report usage", "",
           f"{s['reports']} reports and {s['shared_datasets']} shared datasets, log from {s['from']} to {s['to']} "
           f"({s['days']} days). {s['retire_reports']} reports can be retired before the migration starts.", ""]
    if not s["catalog"]:
        out += ["No catalog export was given, so reports that are deployed but not in the folder are not listed.", ""]
    out += ["| Item | Type | Status | Runs | People | Last run | Why | Suggested action |", "|---|---|---|---|---|---|---|---|"]
    for i in usage["items"]:
        out.append(f"| {md(i['path'] or i['name'])} | {i['type']} | **{i['status']}** | {i['runs']} | {i['users']} | "
                   f"{md(i['last_run'] or '-')} | {md('; '.join(i['reasons']))} | {md(i['action'])} |")
    return "\n".join(out) + "\n"
