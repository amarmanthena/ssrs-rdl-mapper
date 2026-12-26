"""Migration effort estimator: score each report by what makes it hard to move, and turn the scores into a
sized backlog.

Reads the layout, expression and custom code inventory in the report map, the blockers that ssrs-to-bi's
classifier finds, and, when given, the usage finder's statuses (retire candidates are cut, not migrated) and
the tuning hints. Every report gets two estimates: rebuilt as an interactive report (Power BI, Tableau or
Looker) and moved as a paginated report (Power BI paginated or another RDL host). The recommendation follows
how people use the report: mostly exported or delivered by subscription means paginated.

The points are a documented heuristic, listed in reference/estimate-model.md, so a team can argue with
them line by line. They size the work; they don't replace a team's own estimate.

Standard library only.
"""
from __future__ import annotations

import csv
import io

from estate_common import convert, incoming_links, key, md
from usage_finder import RETIRE

SIZES = [("XS", 3, (0.5, 1), 1), ("S", 8, (1, 2), 2), ("M", 20, (3, 5), 5), ("L", 35, (6, 10), 8),
         ("XL", None, (10, 20), 13)]
EXPORT_FORMATS = {"PDF", "EXCELOPENXML", "EXCEL", "WORDOPENXML", "WORD", "CSV", "XML", "IMAGE", "MHTML", "PPTX"}

# (factor, interactive points, paginated points)
WEIGHTS = {
    "report": (2, 0.5),
    "dataset": (2, 0.5),
    "stored_procedure": (2, 0),
    "dynamic_query": (5, 0.5),
    "shared_dataset": (1, 0.25),
    "parameter": (0.5, 0.25),
    "parameter_from_query": (1, 0),
    "multi_value_parameter": (1, 0),
    "tablix": (3, 0.5),
    "group": (1, 0),
    "page_break": (1, 0),
    "chart": (3, 0.5),
    "chart_series": (0.5, 0),
    "textbox": (0.25, 0),
    "other_item": (1, 0.25),
    "aggregate_expression": (0.5, 0),
    "other_expression": (0.5, 0),
    "conditional_expression": (0.5, 0),
    "report_item_expression": (1, 0),
    "custom_code_expression": (1, 0),
    "custom_code": (3, 1),
    "custom_code_function": (1, 0),
    "subreport": (3, 1),
    "drillthrough": (1, 1),
    "map_error": (2, 2),
    "per_row_query": (0, 2),
}
LABEL = {
    "report": "report shell and validation", "dataset": "datasets", "stored_procedure": "stored procedures to turn "
    "into views or native queries", "dynamic_query": "expression-built queries", "shared_dataset": "shared datasets",
    "parameter": "parameters", "parameter_from_query": "parameters with values from a query",
    "multi_value_parameter": "multi-value parameters", "tablix": "tables and matrices", "group": "row and column "
    "groups", "page_break": "page breaks", "chart": "charts", "chart_series": "chart series", "textbox": "free-standing "
    "textboxes", "other_item": "images, maps, gauges and other items", "aggregate_expression": "aggregate expressions",
    "other_expression": "other expressions",
    "conditional_expression": "conditional expressions", "report_item_expression": "expressions reading other "
    "report items", "custom_code_expression": "expressions calling custom code",
    "custom_code": "custom VB code", "custom_code_function": "custom code functions", "subreport": "subreports",
    "drillthrough": "drillthrough links", "map_error": "broken links to fix first",
    "per_row_query": "per-row subreport query to fix",
}


def size_of(points: float) -> dict:
    for name, top, days, sp in SIZES:
        if top is None or points <= top:
            return {"points": round(points, 2), "size": name, "days_low": days[0], "days_high": days[1],
                    "story_points": sp}
    raise AssertionError("unreachable")


def factors(rpt: dict, report_map: dict, issues_by: dict, per_row: bool) -> dict[str, float]:
    f: dict[str, float] = {"report": 1}
    for ds in rpt.get("datasets", []):
        f["dataset"] = f.get("dataset", 0) + 1
        if (ds.get("command_type") or "").lower() == "storedprocedure":
            f["stored_procedure"] = f.get("stored_procedure", 0) + 1
        if ds.get("dynamic_query"):
            f["dynamic_query"] = f.get("dynamic_query", 0) + 1
        if ds.get("kind") == "shared":
            f["shared_dataset"] = f.get("shared_dataset", 0) + 1
    for p in rpt.get("parameters", []):
        f["parameter"] = f.get("parameter", 0) + 1
        vv = p.get("valid_values")
        if isinstance(vv, dict) and vv.get("dataset"):
            f["parameter_from_query"] = f.get("parameter_from_query", 0) + 1
        if p.get("multi_value"):
            f["multi_value_parameter"] = f.get("multi_value_parameter", 0) + 1
    layout = rpt.get("layout") or {}
    for item in layout.get("items", []):
        t = item.get("type")
        if t == "tablix":
            f["tablix"] = f.get("tablix", 0) + 1
            groups = (item.get("row_groups") or []) + (item.get("column_groups") or [])
            if groups:
                f["group"] = f.get("group", 0) + len(groups)
                breaks = sum(1 for g in groups if g.get("page_break"))
                if breaks:
                    f["page_break"] = f.get("page_break", 0) + breaks
        elif t == "chart":
            f["chart"] = f.get("chart", 0) + 1
            if item.get("series"):
                f["chart_series"] = f.get("chart_series", 0) + len(item["series"])
        elif t == "textbox":
            if not item.get("inside"):
                f["textbox"] = f.get("textbox", 0) + 1
        elif t not in ("subreport", "line"):
            f["other_item"] = f.get("other_item", 0) + 1
    counts = layout.get("expression_counts") or {}
    for kind, factor in (("aggregate", "aggregate_expression"), ("other", "other_expression"),
                         ("conditional", "conditional_expression"), ("report_item", "report_item_expression"),
                         ("custom_code", "custom_code_expression")):
        if counts.get(kind):
            f[factor] = counts[kind]
    code = layout.get("custom_code") or {}
    if code.get("present"):
        f["custom_code"] = 1
        if code.get("functions"):
            f["custom_code_function"] = len(code["functions"])
    for link in rpt.get("links", []):
        f[link["type"]] = f.get(link["type"], 0) + 1
    errors = sum(1 for i in issues_by.get(key(rpt["name"]), []) if i["severity"] == "error")
    if errors:
        f["map_error"] = errors
    if per_row:
        f["per_row_query"] = 1
    return f


def score(f: dict[str, float], target: int) -> tuple[float, list[dict]]:
    total, drivers = 0.0, []
    for name, n in f.items():
        pts = WEIGHTS[name][target] * n
        if pts:
            total += pts
            drivers.append({"factor": name, "label": LABEL[name], "count": n, "points": round(pts, 2)})
    drivers.sort(key=lambda d: -d["points"])
    return total, drivers


def _export_share(u: dict | None) -> float | None:
    if not u or not u.get("runs"):
        return None
    exported = sum(n for fmt, n in (u.get("formats") or {}).items() if fmt.upper() in EXPORT_FORMATS)
    return min(1.0, max(exported, u.get("subscription_runs") or 0) / u["runs"])


def build_estimate(report_map: dict, usage: dict | None = None, tuning: dict | None = None) -> dict:
    conv = convert()
    reports = report_map.get("reports") or {}
    incoming = incoming_links(report_map)
    issues_by: dict[str, list] = {}
    for i in report_map.get("issues", []):
        issues_by.setdefault(key(i.get("report")), []).append(i)
    usage_by = {key(i["name"]): i for i in (usage or {}).get("items", []) if i["type"] == "report"}
    per_row = {key(d["report"]) for d in (tuning or {}).get("datasets", [])
               if any(h["kind"] == "per_row_subreport" for h in d["hints"])}

    def parent_of(name):
        subs = sorted(l["parent"] for l in incoming.get(key(name), []) if l["type"] == "subreport")
        return subs[0] if subs else None

    # A subreport moves with the top report that contains it.
    def owner(name, seen=()):
        subs = [l for l in incoming.get(key(name), []) if l["type"] == "subreport"]
        if not subs or key(name) in seen:
            return None
        parent = sorted(subs, key=lambda l: l["parent"])[0]["parent"]
        return owner(parent, seen + (key(name),)) or parent

    rows = []
    for name, rpt in reports.items():
        u = usage_by.get(key(name))
        status = u["status"] if u else None
        top = owner(name)
        verdict, reasons, blockers = conv.classify(rpt, bool(top))
        f = factors(rpt, report_map, issues_by, key(name) in per_row)
        ip, idrivers = score(f, 0)
        pp, pdrivers = score(f, 1)
        share = _export_share(usage_by.get(key(top or name)))
        exports = f"{round(share * 100)}% of runs are exports or subscriptions" if share else None
        if verdict == "embed" and top:
            direct = parent_of(name)
            target = "with parent"
            why = f"subreport of {direct}, built as part of {top}" if direct != top else f"subreport of {top}, built as part of it"
        elif share is not None and share >= 0.4:
            target, why = "paginated", f"{exports}, so keep the page layout"
        elif (rpt.get("layout") or {}).get("custom_code", {}).get("present") and ip > 2 * pp + 10:
            target = "paginated"
            why = "custom code and layout make a rebuild far bigger than a move" + (
                f", and {exports}" if share and share >= 0.25 else "")
        else:
            target, why = "interactive", "used on screen, so a rebuild as an interactive report pays off"
        hard = [b for b in blockers if "Custom VB code" in b or "dynamic" in b]
        if target == "paginated":
            kept = [b for b in hard if "Custom VB code" in b]
            hard = [b for b in hard if b not in kept]
            blockers = [b for b in blockers if b not in kept]
            if kept:
                blockers.append("Custom code stays as it is in a paginated report; test each function after the move.")
        rows.append({
            "report": name, "file": rpt.get("file"), "usage_status": status,
            "retire": status in RETIRE, "migrate_with": top, "verdict": verdict,
            "recommended_target": target, "why_target": why, "export_share": share,
            "interactive": {**size_of(ip), "drivers": idrivers},
            "paginated": {**size_of(pp), "drivers": pdrivers},
            "factors": f, "blockers": hard, "conversion_notes": [b for b in blockers if b not in hard],
            "map_issues": [i["message"] for i in issues_by.get(key(name), []) if i["severity"] in ("error", "warning")],
        })

    by = {key(r["report"]): r for r in rows}
    backlog, n = [], 0

    def new_id():
        nonlocal n
        n += 1
        return f"MIG-{n:02d}"

    retire = [i for i in (usage or {}).get("items", []) if i["status"] in RETIRE]
    if retire:
        nr = sum(1 for i in retire if i["type"] == "report")
        nd = len(retire) - nr
        what = " and ".join(x for x in (f"{nr} report{'s' if nr != 1 else ''}" if nr else "",
                                        f"{nd} shared dataset{'s' if nd != 1 else ''}" if nd else "") if x)
        backlog.append({"id": new_id(), "title": f"Retire {what} nobody uses",
                        "kind": "retire", "reports": [i["path"] or i["name"] for i in retire], "size": "XS",
                        "story_points": 1, "days_low": 0.5, "days_high": 1, "depends_on": [],
                        "notes": ["Hide each item for one reporting cycle and tell its owner, then delete it.",
                                  "Nothing here is migrated."]})
    shared = sorted({d["reference"].rsplit("/", 1)[-1] for r in reports.values() for d in r.get("datasets", [])
                     if d.get("kind") == "shared" and d.get("reference") and key(r["name"]) not in
                     {k for k, v in by.items() if v["retire"]}})
    procs = sorted({d["command_text"].strip() for r in reports.values() for d in r.get("datasets", [])
                    if (d.get("command_type") or "").lower() == "storedprocedure" and not by[key(r["name"])]["retire"]})
    foundation = None
    if shared or procs:
        pts = 2 * len(shared) + 2 * len(procs)
        sz = size_of(pts)
        foundation = new_id()
        backlog.append({"id": foundation, "title": "Build the shared data layer", "kind": "foundation",
                        "reports": [], "size": sz["size"], "story_points": sz["story_points"],
                        "days_low": sz["days_low"], "days_high": sz["days_high"], "depends_on": [],
                        "notes": ([f"Shared datasets, converted once: {', '.join(shared)}."] if shared else [])
                        + ([f"Procedures to expose as views or parameterised queries: {', '.join(procs)}."]
                           if procs else [])})

    units = [r for r in rows if not r["migrate_with"] and not r["retire"]]
    units.sort(key=lambda r: (-(usage_by.get(key(r["report"]), {}).get("runs") or 0), r["report"].lower()))
    for r in units:
        members = [r] + [x for x in rows if x["migrate_with"] == r["report"] and not x["retire"]]
        target = r["recommended_target"]
        side = "paginated" if target == "paginated" else "interactive"
        pts = sum(m[side]["points"] for m in members)
        sz = size_of(pts)
        other = "interactive" if side == "paginated" else "paginated"
        alt = size_of(sum(m[other]["points"] for m in members))
        notes = [f"{m['report']}: {m['why_target']}" for m in members[1:]]
        for m in members:
            notes += [f"{m['report']}: fix first: {x}" for x in m["map_issues"]]
            notes += [f"{m['report']}: blocker: {b}" for b in m["blockers"]]
            if m["usage_status"] == "never runs":
                notes.append(f"{m['report']}: never runs today, so decide whether to rebuild it at all")
        title_target = "a paginated report" if side == "paginated" else "an interactive report"
        backlog.append({
            "id": new_id(), "title": f"Move {r['report']} to {title_target}", "kind": "report",
            "reports": [m["report"] for m in members], "target": target, "why_target": r["why_target"],
            "size": sz["size"], "story_points": sz["story_points"], "days_low": sz["days_low"],
            "days_high": sz["days_high"], "points": round(pts, 2),
            "alternative": {"target": other, "size": alt["size"], "points": alt["points"],
                            "days_low": alt["days_low"], "days_high": alt["days_high"]},
            "depends_on": [foundation] if foundation and any(
                m["factors"].get("stored_procedure") or m["factors"].get("shared_dataset") for m in members) else [],
            "notes": notes,
        })
    for item in backlog:
        if item["kind"] == "report":
            r = by[key(item["reports"][0])]
            drill_targets = [l["target"] for l in reports[r["report"]].get("links", []) if l["type"] == "drillthrough"]
            for t in drill_targets:
                dep = next((b["id"] for b in backlog if b["kind"] == "report" and key(t) in map(key, b["reports"])), None)
                if dep and dep != item["id"] and dep not in item["depends_on"]:
                    item["depends_on"].append(dep)
                    item["notes"].append(f"drillthrough to {t}, built in {dep}")
    total_low = sum(b["days_low"] for b in backlog)
    total_high = sum(b["days_high"] for b in backlog)
    sizes: dict[str, int] = {}
    for b in backlog:
        if b["kind"] == "report":
            sizes[b["size"]] = sizes.get(b["size"], 0) + 1
    return {
        "summary": {
            "reports": len(rows), "to_migrate": sum(1 for r in rows if not r["retire"]),
            "retire": sum(1 for r in rows if r["retire"]) + sum(
                1 for i in retire if i["type"] == "report" and key(i["name"]) not in by),
            "backlog_items": len(backlog), "days_low": total_low, "days_high": total_high,
            "story_points": sum(b["story_points"] for b in backlog), "report_items_by_size": sizes,
            "blockers": sum(len(r["blockers"]) for r in rows if not r["retire"]),
            "usage": bool(usage),
        },
        "reports": rows,
        "backlog": backlog,
    }


def render_csv(estimate: dict) -> str:
    """The backlog as CSV, ready to import into a tracker."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["ID", "Summary", "Kind", "Reports", "Target", "Size", "Story points", "Days (low)", "Days (high)",
                "Depends on", "Notes"])
    for b in estimate["backlog"]:
        w.writerow([b["id"], b["title"], b["kind"], "; ".join(b["reports"]), b.get("target", ""), b["size"],
                    b["story_points"], b["days_low"], b["days_high"], "; ".join(b["depends_on"]),
                    " | ".join(b["notes"])])
    return buf.getvalue()


def render_markdown(estimate: dict) -> str:
    s = estimate["summary"]
    out = ["# Migration estimate", "",
           f"{s['to_migrate']} reports to migrate and {s['retire']} to retire, in {s['backlog_items']} backlog items: "
           f"{s['days_low']:g} to {s['days_high']:g} days, {s['story_points']} story points.", "",
           "## Backlog", "", "| ID | Item | Size | Days | Depends on | Notes |", "|---|---|---|---|---|---|"]
    for b in estimate["backlog"]:
        out.append(f"| {b['id']} | {md(b['title'])} | {b['size']} | {b['days_low']:g}-{b['days_high']:g} | "
                   f"{', '.join(b['depends_on']) or '-'} | {md('; '.join(b['notes']))} |")
    out += ["", "## Reports", "",
            "| Report | Usage | Recommended | Interactive | Paginated | Biggest drivers | Blockers |",
            "|---|---|---|---|---|---|---|"]
    for r in estimate["reports"]:
        side = "paginated" if r["recommended_target"] == "paginated" else "interactive"
        drivers = ", ".join(f"{d['label']} {d['points']:g}" for d in r[side]["drivers"][:3])
        out.append(f"| {md(r['report'])} | {r['usage_status'] or '-'} | {r['recommended_target']} "
                   f"({md(r['why_target'])}) | {r['interactive']['size']} ({r['interactive']['points']:g}) | "
                   f"{r['paginated']['size']} ({r['paginated']['points']:g}) | {md(drivers)} | "
                   f"{md('; '.join(r['blockers'])) or '-'} |")
    return "\n".join(out) + "\n"
