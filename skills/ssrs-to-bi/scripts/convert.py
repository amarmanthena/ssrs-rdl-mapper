#!/usr/bin/env python3
"""Convert an SSRS report map into migration artefacts for Power BI, Tableau and Looker.

Input is report-map.json from the ssrs-report-mapper skill. Output is a folder with a
conversion plan plus, per target, starter artefacts a person finishes in the target tool:
Power BI semantic model (TMDL) and report spec, paginated-report compatibility checklist,
Tableau data sources (.tds) and workbook spec, Looker views and explore (LookML).
Standard library only. Nothing here connects to a database or a BI service.
"""
import argparse
import json
import re
import sys
import xml.sax.saxutils as sax
from pathlib import Path

TARGETS = ("powerbi", "paginated", "tableau", "looker")
NUMERIC = ("int", "decimal", "double", "float", "money", "single", "long", "short")
DATE = ("datetime", "date")


def slug(name):
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_") or "report"


def field_kind(field):
    t = (field.get("type") or "").lower()
    if any(k in t for k in NUMERIC):
        return "number"
    if any(k in t for k in DATE):
        return "date"
    if "bool" in t:
        return "boolean"
    name = field["name"].lower()
    if name.endswith(("id", "count", "qty", "quantity", "amount", "total", "price", "cost")):
        return "number"
    if name.endswith(("date", "at", "time")):
        return "date"
    return "string"


def classify(report, incoming):
    """Return (verdict, reasons, blockers). Verdict: paginated, interactive, embed, retire-check."""
    reasons, blockers = [], []
    datasets = report["datasets"]
    links = report["links"]
    subs = [l for l in links if l["type"] == "subreport"]
    drills = [l for l in links if l["type"] == "drillthrough"]
    if not datasets:
        return "embed", ["No datasets: header, footer or label-only report."], blockers
    if incoming and not drills:
        reasons.append("Only reached as a subreport: becomes a drillthrough page, tooltip page "
                       "or a section of the parent page, not a standalone report.")
        verdict = "embed"
    else:
        verdict = "interactive"
    if subs:
        reasons.append(f"{len(subs)} subreport(s) repeat per row: in interactive BI these become "
                       "drillthrough pages filtered by the row key.")
    if drills:
        reasons.append(f"{len(drills)} drillthrough link(s) map directly to drillthrough pages.")
    for ds in datasets:
        if ds.get("dynamic_query"):
            blockers.append(f"{ds['name']}: dynamic or expression-built query, rewrite by hand.")
        if (ds.get("command_type") or "").lower() == "storedprocedure":
            blockers.append(f"{ds['name']}: stored procedure {ds.get('command_text', '').strip()!r} "
                            "needs a view, a table-valued function or a native query with parameters.")
        if ds.get("kind") == "shared":
            reasons.append(f"{ds['name']} is a shared dataset: convert once, reuse everywhere.")
    layout = report.get("layout") or {}
    code = layout.get("custom_code") or {}
    if code.get("present"):
        fns = ", ".join(f["name"] for f in code.get("functions", [])) or "unnamed code"
        blockers.append(f"Custom VB code ({code.get('lines', 0)} lines: {fns}) must be rewritten "
                        "in DAX, a calculated field or SQL; paginated reports can keep it.")
    counts = layout.get("item_counts") or {}
    if counts.get("chart"):
        reasons.append(f"{counts['chart']} chart(s) in layout: recreate as chart visuals "
                       "from the series in the map.")
    if counts.get("textbox", 0) >= 10:
        reasons.append(f"{counts['textbox']} textboxes: free-form layout, check whether this "
                       "is a form that should stay paginated.")
    expr_counts = layout.get("expression_counts") or {}
    if expr_counts.get("aggregate"):
        reasons.append(f"{expr_counts['aggregate']} aggregate expression(s): become measures, "
                       "watch the group scope.")
    for p in report["parameters"]:
        if p.get("multi_value"):
            reasons.append(f"Parameter {p['name']} is multi-value: slicer with multi-select, "
                           "check the SQL IN-list handling.")
        if p.get("hidden"):
            reasons.append(f"Parameter {p['name']} is hidden: keep as a report-level filter, not a slicer.")
    if len(datasets) >= 4:
        reasons.append("Four or more datasets: model them as separate tables with relationships, "
                       "do not flatten into one query.")
    reasons.append("Print-perfect layout, custom VB code and free-form textboxes do not convert; "
                   "if this report is a form or invoice, keep it paginated instead.")
    return verdict, reasons, blockers


def dax_expression(expr, table):
    """Best-effort SSRS expression to DAX. Returns (dax, confident)."""
    if not expr:
        return None, False
    e = expr.strip().lstrip("=")
    confident = True
    e = re.sub(r"Fields!(\w+)\.Value", rf"{table}[\1]", e)
    e = re.sub(r"Parameters!(\w+)\.Value", r"SELECTEDVALUE(Param[\1])", e)
    for ssrs, dax in [("Sum(", "SUM("), ("Count(", "COUNTROWS("), ("Avg(", "AVERAGE("),
                      ("Min(", "MIN("), ("Max(", "MAX("), ("IIf(", "IF("),
                      ("Today()", "TODAY()"), ("Now()", "NOW()"), ("IsNothing(", "ISBLANK(")]:
        e = e.replace(ssrs, dax)
    if re.search(r"\b(Code\.|Globals!|User!|ReportItems!)", e) or "VbCrLf" in e:
        confident = False
    return e, confident


def m_query(ds):
    sql = (ds.get("command_text") or "").strip()
    if (ds.get("command_type") or "").lower() == "storedprocedure":
        sql = f"EXEC {sql}"
    sql_esc = sql.replace('"', '""')
    return ('let\n'
            '    Source = Sql.Database("SERVER", "DATABASE"),\n'
            f'    Data = Value.NativeQuery(Source, "{sql_esc}", null, [EnableFolding = false])\n'
            'in\n'
            '    Data')


def tmdl_table(report, ds):
    table = slug(ds["name"].removeprefix("ds") or ds["name"])
    lines = [f"table {table}", ""]
    for f in ds["fields"]:
        kind = field_kind(f)
        dtype = {"number": "double", "date": "dateTime", "boolean": "boolean"}.get(kind, "string")
        lines += [f"\tcolumn {f['name']}",
                  f"\t\tdataType: {dtype}",
                  f"\t\tsourceColumn: {f.get('data_field') or f['name']}",
                  ""]
        if f.get("calculated"):
            dax, ok = dax_expression(f["calculated"], table)
            lines += [f"\t// calculated in SSRS: {f['calculated']}",
                      f"\t// DAX draft{' (check by hand)' if not ok else ''}: {dax}", ""]
    for f in ds["fields"]:
        if field_kind(f) == "number" and not f["name"].lower().endswith("id"):
            lines += [f"\tmeasure 'Total {f['name']}' = SUM({table}[{f['name']}])", ""]
    lines += [f"\tpartition {table} = m",
              "\t\tmode: import",
              "\t\tsource =",
              *[f"\t\t\t\t{line}" for line in m_query(ds).splitlines()],
              ""]
    return table, "\n".join(lines)


def powerbi(report_map, out):
    out.mkdir(parents=True, exist_ok=True)
    tables, spec = [], ["# Power BI report spec", "",
                        "One page per top-level report. Subreports become drillthrough pages, "
                        "parameters become slicers, drillthrough links become drillthrough pages.", ""]
    seen = {}
    for name, report in report_map["reports"].items():
        for ds in report["datasets"]:
            key = (ds["name"], (ds.get("command_text") or "")[:200])
            if key in seen:
                continue
            seen[key] = True
            table, tmdl = tmdl_table(report, ds)
            tables.append((table, tmdl))
        spec += [f"## {name}", ""]
        for p in report["parameters"]:
            kind = "hidden filter" if p.get("hidden") else "slicer"
            vv = p.get("valid_values") or {}
            src = f" from {vv['dataset']}.{vv.get('label_field')}" if vv.get("dataset") else ""
            spec.append(f"- Parameter {p['name']} ({p.get('data_type')}) -> {kind}{src}"
                        + (f", default {p['default']}" if p.get("default") else ""))
        for link in report["links"]:
            passed = ", ".join(f"{x['name']} from {(x.get('from') or {}).get('kind', 'expression')}"
                               for x in link["parameters"])
            spec.append(f"- {link['type']} {link['item']} -> page {link['target']} "
                        f"(drillthrough filters: {passed})")
        layout_items = (report.get("layout") or {}).get("items") or []
        for item in layout_items:
            if item["type"] == "tablix":
                groups = [g["name"] for g in item.get("row_groups", []) + item.get("column_groups", [])]
                spec.append(f"- Tablix {item['name']} on {item.get('dataset')}: table or matrix, "
                            f"{item.get('columns', 0)} columns"
                            + (f", groups {', '.join(groups)}" if groups else ""))
            elif item["type"] == "chart":
                series = ", ".join(s["name"] or "" for s in item.get("series", []))
                spec.append(f"- Chart {item['name']} on {item.get('dataset')}: chart visual, series {series}")
        for ds in report["datasets"]:
            spec.append(f"- Visuals from {ds['name']}: table or matrix over "
                        + ", ".join(f["name"] for f in ds["fields"][:8]))
        spec.append("")
    (out / "model.tmdl").write_text(
        "// Starter semantic model. Replace SERVER and DATABASE, fix native queries,\n"
        "// add relationships between tables on shared key columns, then paste into a\n"
        "// PBIP semantic model (definition/tables) or recreate in Power BI Desktop.\n\n"
        + "\n".join(t for _, t in tables), encoding="utf-8")
    (out / "report-spec.md").write_text("\n".join(spec), encoding="utf-8")
    return [f"powerbi/model.tmdl ({len(tables)} tables)", "powerbi/report-spec.md"]


def paginated(report_map, out):
    out.mkdir(parents=True, exist_ok=True)
    lines = ["# Power BI paginated report migration", "",
             "RDL uploads to the Power BI service as a paginated report. Work report by report:", ""]
    for name, report in report_map["reports"].items():
        lines += [f"## {name} (RDL {report.get('rdl_version')})", "",
                  "- [ ] Upload the .rdl to a workspace with paginated report capacity.",
                  "- [ ] Rebind each data source and set credentials; shared data sources "
                  "become gateway data sources.",
                  "- [ ] Check custom code, unsupported expressions and report parts; "
                  "the mapper does not read layout or code, so open the RDL and look."]
        for ds in report["datasets"]:
            if ds.get("kind") == "shared":
                lines.append(f"- [ ] Shared dataset {ds['name']}: paginated reports do not use "
                             "SSRS shared datasets, embed the query or point at a semantic model.")
            if ds.get("dynamic_query"):
                lines.append(f"- [ ] {ds['name']} has a dynamic query: test every parameter case.")
        for link in report["links"]:
            if link["type"] == "subreport":
                lines.append(f"- [ ] Subreport {link['item']} -> {link['target']}: upload the "
                             "subreport first and fix its path.")
        lines.append("")
    (out / "compatibility-checklist.md").write_text("\n".join(lines), encoding="utf-8")
    return ["paginated/compatibility-checklist.md"]


def tableau(report_map, out):
    out.mkdir(parents=True, exist_ok=True)
    made, spec = [], ["# Tableau workbook spec", "",
                      "One data source per dataset, one worksheet per data region, "
                      "parameters become Tableau parameters or filters, subreports become "
                      "dashboard actions to a detail sheet.", ""]
    seen = set()
    for name, report in report_map["reports"].items():
        spec += [f"## {name}", ""]
        for p in report["parameters"]:
            spec.append(f"- Parameter {p['name']} ({p.get('data_type')}) -> "
                        + ("hidden filter" if p.get("hidden") else "filter or parameter control"))
        for link in report["links"]:
            passed = ", ".join(x["name"] for x in link["parameters"])
            spec.append(f"- {link['type']} {link['item']} -> dashboard action to {link['target']} "
                        f"passing {passed}")
        spec.append("")
        for ds in report["datasets"]:
            if ds["name"] in seen:
                continue
            seen.add(ds["name"])
            datatypes = {"number": "real", "date": "datetime", "boolean": "boolean"}
            col_lines = []
            for f in ds["fields"]:
                role = ("measure" if field_kind(f) == "number"
                        and not f["name"].lower().endswith("id") else "dimension")
                col_lines.append(
                    f'    <column caption="{sax.escape(f["name"])}" '
                    f'datatype="{datatypes.get(field_kind(f), "string")}" '
                    f'name="[{sax.escape(f["name"])}]" role="{role}" />')
            cols = "\n".join(col_lines)
            sql = sax.escape((ds.get("command_text") or "").strip())
            tds = f"""<?xml version='1.0' encoding='utf-8' ?>
<!-- Starter data source for {ds['name']}. Set the server, database and credentials in Tableau. -->
<datasource caption='{sax.escape(ds['name'])}' inline='true' name='federated.{slug(ds['name'])}' version='18.1'>
  <connection class='federated'>
    <named-connections>
      <named-connection caption='SERVER' name='sqlserver.SERVER'>
        <connection class='sqlserver' dbname='DATABASE' server='SERVER' />
      </named-connection>
    </named-connections>
    <relation connection='sqlserver.SERVER' name='Custom SQL Query' type='text'>{sql}</relation>
  </connection>
  <aliases enabled='yes' />
{cols}
</datasource>
"""
            path = out / f"{slug(ds['name'])}.tds"
            path.write_text(tds, encoding="utf-8")
            made.append(f"tableau/{path.name}")
    (out / "workbook-spec.md").write_text("\n".join(spec), encoding="utf-8")
    return made + ["tableau/workbook-spec.md"]


def looker(report_map, out):
    (out / "views").mkdir(parents=True, exist_ok=True)
    made, explores = [], []
    seen = set()
    for name, report in report_map["reports"].items():
        joins = []
        for ds in report["datasets"]:
            view = slug(ds["name"].removeprefix("ds") or ds["name"]).lower()
            joins.append(view)
            if ds["name"] in seen:
                continue
            seen.add(ds["name"])
            lines = [f"view: {view} {{"]
            objects = ds.get("objects") or []
            if len(objects) == 1 and (ds.get("command_type") or "").lower() == "text" \
                    and "join" not in (ds.get("command_text") or "").lower():
                lines.append(f"  sql_table_name: {objects[0]} ;;")
            else:
                sql = (ds.get("command_text") or "").strip().replace(";;", ";")
                if (ds.get("command_type") or "").lower() == "storedprocedure":
                    sql = f"EXEC {sql}"
                lines += ["  derived_table: {", "    sql:", *[f"      {l}" for l in sql.splitlines()],
                          "      ;;", "  }",
                          "  # Query parameters from SSRS become Liquid filters or explore filters."]
            for f in ds["fields"]:
                kind = field_kind(f)
                col = slug(f["name"]).lower()
                if kind == "number" and not f["name"].lower().endswith("id"):
                    lines += [f"  measure: total_{col} {{", "    type: sum",
                              f"    sql: ${{TABLE}}.{f.get('data_field') or f['name']} ;;", "  }"]
                elif kind == "date":
                    lines += [f"  dimension_group: {col} {{", "    type: time",
                              "    timeframes: [date, week, month, quarter, year]",
                              f"    sql: ${{TABLE}}.{f.get('data_field') or f['name']} ;;", "  }"]
                else:
                    lines += [f"  dimension: {col} {{",
                              f"    type: {'number' if kind == 'number' else 'string'}",
                              f"    sql: ${{TABLE}}.{f.get('data_field') or f['name']} ;;", "  }"]
            lines.append("}")
            path = out / "views" / f"{view}.view.lkml"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            made.append(f"looker/views/{path.name}")
        if joins:
            explores += [f"explore: {slug(name).lower()} {{",
                         f"  from: {joins[0]}",
                         "  # Add joins on shared key columns; SSRS subreport parameters "
                         "show which keys link reports."]
            for link in report["links"]:
                passed = ", ".join(x["name"] for x in link["parameters"])
                explores.append(f"  # {link['type']} to {link['target']} passing {passed}: "
                                "use a drill link or a linked explore.")
            explores += ["}", ""]
    (out / "model.lkml").write_text(
        'connection: "YOUR_CONNECTION"\n\ninclude: "/views/*.view.lkml"\n\n' + "\n".join(explores),
        encoding="utf-8")
    return made + ["looker/model.lkml"]


def plan(report_map, verdicts, out):
    lines = ["# SSRS conversion plan", "",
             f"{report_map['summary']['reports']} reports, "
             f"{report_map['summary']['datasets']} datasets, "
             f"{report_map['summary']['subreport_links']} subreport links, "
             f"{report_map['summary']['drillthrough_links']} drillthrough links.", ""]
    for name, (verdict, reasons, blockers) in verdicts.items():
        lines += [f"## {name}: {verdict}", ""]
        lines += [f"- {r}" for r in reasons]
        lines += [f"- BLOCKER: {b}" for b in blockers]
        lines.append("")
    if report_map.get("issues"):
        lines += ["## Mapper issues to fix first", ""]
        lines += [f"- {i['severity']}: {i['report']}: {i['message']}" for i in report_map["issues"]]
        lines.append("")
    lines += ["## Validation, every target", "",
              "- [ ] Same parameters in, same row count and totals out, for at least three cases "
              "including an empty result.",
              "- [ ] Every subreport parameter still filters the child the same way.",
              "- [ ] Multi-value, hidden and defaulted parameters behave the same.",
              "- [ ] Row-level security and data source credentials reviewed; SSRS permissions "
              "do not carry over by themselves.",
              "- [ ] Owners sign off before the SSRS report is retired.", ""]
    (out / "conversion-plan.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--map", required=True, help="report-map.json from ssrs-report-mapper")
    ap.add_argument("--target", default="all", choices=("all",) + TARGETS)
    ap.add_argument("--out", default="conversion")
    args = ap.parse_args(argv)
    report_map = json.loads(Path(args.map).read_text(encoding="utf-8"))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    incoming = {l["target"] for r in report_map["reports"].values()
                for l in r["links"] if l["type"] == "subreport"}
    verdicts = {name: classify(r, name in incoming) for name, r in report_map["reports"].items()}
    plan(report_map, verdicts, out)
    (out / "conversion-plan.json").write_text(json.dumps(
        {n: {"verdict": v, "reasons": r, "blockers": b} for n, (v, r, b) in verdicts.items()},
        indent=2), encoding="utf-8")
    made = ["conversion-plan.md", "conversion-plan.json"]
    builders = {"powerbi": powerbi, "paginated": paginated, "tableau": tableau, "looker": looker}
    for target in TARGETS:
        if args.target in ("all", target):
            made += builders[target](report_map, out / target)
    print("\n".join(made))
    return 0


if __name__ == "__main__":
    sys.exit(main())
