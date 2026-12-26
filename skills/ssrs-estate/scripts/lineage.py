"""Lineage to tables and columns: what every report reads, down to the column, and what breaks if a table
or column changes.

Each dataset's query (from the report map, the shared dataset, or a procedure body passed with --sql) is
read with sql_scan, which finds the tables, aliases and column references by clause. Dataset fields are tied
to the query's output columns, and report items, groups and subreport parameters to the fields they use.
Impact runs upward: a column read by a subreport breaks every report that contains that subreport.

Standard library only.
"""
from __future__ import annotations

import re

import sql_scan
from estate_common import incoming_links, key, md


def norm_table(name: str) -> str:
    """dbo.Orders, [dbo].[Orders], Orders and SalesDW.dbo.Orders all become dbo.orders."""
    parts = [p.strip("[]") for p in name.split(".") if p]
    if len(parts) == 1:
        parts = ["dbo"] + parts
    return ".".join(parts[-2:]).lower()


def _dataset_sql(ds: dict, report_map: dict, procs: dict) -> tuple[str | None, str, str | None]:
    """(sql, source, procedure name) for a dataset."""
    if ds.get("kind") == "shared":
        shared = (report_map.get("shared_datasets") or {}).get((ds.get("reference") or "").rsplit("/", 1)[-1], {})
        ds = {**shared, **{k: v for k, v in ds.items() if v not in (None, "", [])}}
    if (ds.get("command_type") or "").lower() == "storedprocedure":
        name = (ds.get("command_text") or "").strip()
        body = procs.get(name.lower()) or procs.get(name.rsplit(".", 1)[-1].lower())
        if body:
            return body["text"], f"procedure {name}, body from {body['file']}", name
        return None, f"procedure {name}, body not given", name
    if ds.get("dynamic_query"):
        return None, "expression-built query, can't be read", None
    return ds.get("command_text"), "shared dataset query" if ds.get("kind") == "shared" else "query", None


def _field_sources(ds: dict, scan: dict | None) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not scan:
        return out
    by_name = {o["name"].lower(): o for o in scan["outputs"] if o.get("name") and o["name"] != "*"}
    star = next((o for o in scan["outputs"] if o.get("name") == "*"), None)
    fields = ds.get("fields", [])
    for f in fields:
        if f.get("calculated"):
            continue
        col = (f.get("data_field") or f["name"]).lower()
        o = by_name.get(col)
        if o:
            out[f["name"]] = o["sources"]
        elif star and star.get("table"):
            out[f["name"]] = [f"{star['table']}.{f.get('data_field') or f['name']}"]
        else:
            out[f["name"]] = []
    for f in fields:
        if f.get("calculated"):
            srcs = []
            for m in re.finditer(r"Fields!(\w+)", f["calculated"]):
                srcs += out.get(next((k for k in out if k.lower() == m.group(1).lower()), ""), [])
            out[f["name"]] = sorted(set(srcs))
    return out


def build_lineage(report_map: dict, procs: dict | None = None) -> dict:
    procs = procs or {}
    reports = report_map.get("reports") or {}
    datasets, unresolved = [], []
    tables: dict[str, dict] = {}

    def table_entry(name):
        k = norm_table(name)
        if k not in tables:
            tables[k] = {"name": name, "kind": "table", "columns": {}, "reports": set(), "datasets": set()}
        return tables[k]

    report_out = {}
    for rname, rpt in reports.items():
        ds_fields = {}
        rep_tables = []
        for ds in rpt.get("datasets", []):
            sql, source, proc = _dataset_sql(ds, report_map, procs)
            scan = sql_scan.scan(sql) if sql else None
            fields = _field_sources(ds, scan)
            ds_fields[ds["name"]] = fields
            entry = {"report": rname, "dataset": ds["name"], "source": source, "procedure": proc,
                     "tables": scan["tables"] if scan else [], "columns": scan["columns"] if scan else [],
                     "fields": fields, "unresolved": scan["unresolved"] if scan else [],
                     "complete": bool(scan) and not (scan["unresolved"] or scan["star"])}
            datasets.append(entry)
            if proc:
                p = tables.setdefault(norm_table(proc), {"name": proc, "kind": "procedure", "columns": {},
                                                         "reports": set(), "datasets": set()})
                p["reports"].add(rname)
                p["datasets"].add(f"{rname}.{ds['name']}")
                rep_tables.append(proc)
            if not scan:
                for obj in ds.get("objects") or []:
                    if not proc or norm_table(obj) != norm_table(proc):
                        t = table_entry(obj)
                        t["reports"].add(rname)
                        t["datasets"].add(f"{rname}.{ds['name']}")
                        rep_tables.append(obj)
                continue
            fed = {}
            for fname, srcs in fields.items():
                for s in srcs:
                    fed.setdefault(s.lower(), []).append(fname)
            for t in scan["tables"]:
                te = table_entry(t)
                te["reports"].add(rname)
                te["datasets"].add(f"{rname}.{ds['name']}")
                rep_tables.append(t)
            for c in scan["columns"]:
                te = table_entry(c["table"])
                col = te["columns"].setdefault(c["column"].lower(), {"name": c["column"], "reads": []})
                col["reads"].append({"report": rname, "dataset": ds["name"], "roles": c["roles"],
                                     "fields": sorted(set(fed.get(f"{c['table']}.{c['column']}".lower(), [])))})
            for u in scan["unresolved"]:
                unresolved.append({"report": rname, "dataset": ds["name"], **u})
        items = _items(rpt, ds_fields)
        report_out[rname] = {"tables": sorted({norm_table(t) for t in rep_tables}), "items": items}

    # impact flows from a subreport up to every report that contains it
    incoming = incoming_links(report_map)

    def ancestors(name, seen=()):
        out = []
        for l in incoming.get(key(name), []):
            if l["type"] == "subreport" and key(l["parent"]) not in seen:
                out.append(l["parent"])
                out += ancestors(l["parent"], seen + (key(name),))
        return out

    tables_out = {}
    for k in sorted(tables):
        t = tables[k]
        direct = sorted(t["reports"])
        via = sorted({a for r in direct for a in ancestors(r)} - set(direct))
        tables_out[k] = {
            "name": t["name"], "kind": t["kind"], "reports": direct, "affected_through_subreports": via,
            "datasets": sorted(t["datasets"]),
            "columns": [{"name": c["name"], "reads": c["reads"]} for _, c in sorted(t["columns"].items())],
        }
    for rname, r in report_out.items():
        r["contained_in"] = sorted(set(ancestors(rname)))
        r["through_subreports"] = sorted({tk for tk, t in tables_out.items() if rname in t["affected_through_subreports"]})
    n_cols = sum(len(t["columns"]) for t in tables_out.values())
    return {
        "summary": {
            "tables": sum(1 for t in tables_out.values() if t["kind"] == "table"),
            "procedures": sum(1 for t in tables_out.values() if t["kind"] == "procedure"),
            "columns": n_cols, "datasets": len(datasets),
            "datasets_complete": sum(1 for d in datasets if d["complete"]),
            "datasets_unread": sum(1 for d in datasets if "body not given" in d["source"] or "can't be read" in d["source"]),
            "unresolved": len(unresolved),
        },
        "tables": tables_out,
        "datasets": datasets,
        "reports": report_out,
        "unresolved": unresolved,
    }


def _items(rpt: dict, ds_fields: dict) -> list[dict]:
    """Report items, groups and link parameters with the columns behind the fields they show."""
    layout = rpt.get("layout") or {}
    item_ds = {i["name"]: i.get("dataset") for i in layout.get("items", []) if i.get("name")}
    for i in layout.get("items", []):
        for g in (i.get("row_groups") or []) + (i.get("column_groups") or []):
            item_ds[g["name"]] = i.get("dataset")
    calc = {f["name"] for d in rpt.get("datasets", []) for f in d.get("fields", []) if f.get("calculated")}
    link_params = {p["name"] for l in rpt.get("links", []) for p in l.get("parameters", [])}

    def columns_for(field, dataset):
        order = [dataset] if dataset in ds_fields else []
        order += [d for d in ds_fields if d != dataset]
        for d in order:
            for fname, srcs in ds_fields[d].items():
                if fname.lower() == field.lower():
                    return d, srcs
        return None, []

    out = []
    for e in layout.get("expressions", []):
        where = e.get("where") or ""
        if where.startswith("@") or where in calc or (where in link_params and where not in item_ds):
            continue  # query parameters, calculated fields and link parameters are covered elsewhere
        refs = [r.split("!", 1)[1] for r in e.get("refs", []) if r.startswith("Fields!")]
        if not refs:
            continue
        cols, dsn = [], None
        for f in refs:
            dsn, srcs = columns_for(f, item_ds.get(where))
            cols += srcs
        out.append({"item": where, "expression": e["expression"], "dataset": dsn, "fields": refs,
                    "columns": sorted(set(cols))})
    for link in rpt.get("links", []):
        for p in link.get("parameters", []):
            refs = [r["name"] for r in (p.get("source") or {}).get("refs", []) if r.get("collection") == "Fields"]
            if not refs:
                continue
            cols = []
            for f in refs:
                _, srcs = columns_for(f, link.get("dataset"))
                cols += srcs
            out.append({"item": f"{link['item']}.{p['name']}", "expression": p.get("value"),
                        "dataset": link.get("dataset"), "fields": refs, "columns": sorted(set(cols)),
                        "passes_to": f"{link.get('resolved_report') or link.get('target')} parameter {p['name']}"})
    # one entry per item and expression
    seen, uniq = set(), []
    for o in out:
        k = (o["item"], o["expression"])
        if k not in seen:
            seen.add(k)
            uniq.append(o)
    return uniq


def impact(lineage: dict, target: str) -> dict:
    """What reads a table (dbo.Orders) or a column (dbo.Orders.OrderDate), and which reports that breaks."""
    parts = target.strip().split(".")
    tables = lineage["tables"]
    tkey, col = None, None
    if norm_table(target) in tables:
        tkey = norm_table(target)
    elif len(parts) >= 2 and norm_table(".".join(parts[:-1])) in tables:
        tkey, col = norm_table(".".join(parts[:-1])), parts[-1].lower()
    if not tkey:
        return {"target": target, "found": False, "reads": [], "reports": [], "through_subreports": [], "items": []}
    t = tables[tkey]
    if col:
        c = next((c for c in t["columns"] if c["name"].lower() == col), None)
        reads = c["reads"] if c else []
        direct = sorted({r["report"] for r in reads})
    else:
        reads = [dict(r, column=c["name"]) for c in t["columns"] for r in c["reads"]]
        direct = t["reports"]
    want = f"{t['name']}.{parts[-1]}".lower() if col else t["name"].lower() + "."
    items = []
    for rname, r in lineage["reports"].items():
        for it in r["items"]:
            hit = [c for c in it["columns"] if (c.lower() == want if col else c.lower().startswith(want))]
            if hit:
                items.append({"report": rname, "item": it["item"], "fields": it["fields"], "columns": hit,
                              **({"passes_to": it["passes_to"]} if it.get("passes_to") else {})})
    via = {a for r in direct for a in lineage["reports"].get(r, {}).get("contained_in", [])}
    return {"target": target, "found": True, "kind": t["kind"], "reads": reads, "reports": direct,
            "through_subreports": sorted(via - set(direct)), "items": items}


def render_markdown(lineage: dict) -> str:
    s = lineage["summary"]
    out = ["# Lineage to tables and columns", "",
           f"{s['tables']} tables and {s['procedures']} procedures, {s['columns']} columns read by "
           f"{s['datasets']} datasets ({s['datasets_complete']} read completely). "
           f"{s['unresolved']} column references couldn't be placed.", "",
           "## Tables", "", "| Table | Columns read | Reports | Also breaks |", "|---|---|---|---|"]
    for k, t in lineage["tables"].items():
        cols = ", ".join(c["name"] for c in t["columns"]) or ("(procedure)" if t["kind"] == "procedure" else "-")
        out.append(f"| {md(t['name'])} | {md(cols)} | {md(', '.join(t['reports']))} | "
                   f"{md(', '.join(t['affected_through_subreports'])) or '-'} |")
    out += ["", "## Columns", "", "| Column | Report / dataset | Used for | Feeds fields |", "|---|---|---|---|"]
    for k, t in lineage["tables"].items():
        for c in t["columns"]:
            for r in c["reads"]:
                out.append(f"| {md(t['name'])}.{md(c['name'])} | {md(r['report'])} / {md(r['dataset'])} | "
                           f"{', '.join(r['roles'])} | {md(', '.join(r['fields'])) or '-'} |")
    out += ["", "## Report items", "", "| Report | Item | Fields | Columns |", "|---|---|---|---|"]
    for rname, r in lineage["reports"].items():
        for it in r["items"]:
            extra = f" (passes to {it['passes_to']})" if it.get("passes_to") else ""
            out.append(f"| {md(rname)} | {md(it['item'])}{md(extra)} | {md(', '.join(it['fields']))} | "
                       f"{md(', '.join(it['columns'])) or '-'} |")
    gaps = [d for d in lineage["datasets"] if not d["complete"]]
    if gaps or lineage["unresolved"]:
        out += ["", "## Gaps", ""]
        out += [f"- {d['report']} / {d['dataset']}: {d['source']}" for d in gaps]
        out += [f"- {u['report']} / {u['dataset']}: {u['column']} ({u['reason']})" for u in lineage["unresolved"]]
    return "\n".join(out) + "\n"


def render_impact(result: dict) -> str:
    if not result["found"]:
        return f"Nothing in the mapped reports reads {result['target']}.\n"
    out = [f"# Impact of changing {result['target']}", ""]
    out.append(f"Read directly by: {', '.join(result['reports']) or 'nothing'}.")
    if result["through_subreports"]:
        out.append(f"Also breaks, through subreports: {', '.join(result['through_subreports'])}.")
    out += ["", "| Report / dataset | Column | Used for | Feeds fields |", "|---|---|---|---|"]
    for r in result["reads"]:
        out.append(f"| {md(r['report'])} / {md(r['dataset'])} | {md(r.get('column', result['target'].split('.')[-1]))} | "
                   f"{', '.join(r['roles'])} | {md(', '.join(r['fields'])) or '-'} |")
    if result["items"]:
        out += ["", "Report items that show it:", ""]
        out += [f"- {i['report']} {i['item']} ({', '.join(i['fields'])})"
                + (f", passed to {i['passes_to']}" if i.get("passes_to") else "") for i in result["items"]]
    return "\n".join(out) + "\n"
