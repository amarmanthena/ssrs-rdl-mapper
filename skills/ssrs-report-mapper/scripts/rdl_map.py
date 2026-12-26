#!/usr/bin/env python3
"""Map SSRS reports to their subreports, datasets, queries and parameter flow.

Reads a folder of .rdl report files (plus optional .rsd shared datasets and .rds
shared data sources), follows every Subreport item and drillthrough action, and
writes the result as JSON, Markdown, a Mermaid diagram, an SVG picture and an
interactive HTML page.

Standard library only. Supports RDL 2005, 2008, 2010 and 2016 namespaces.

Usage:
    python rdl_map.py PATH [PATH ...] [--root NAME] [--out DIR]
                      [--format all|json|md|mermaid|svg|html] [--diagram full|reports]
                      [--title TEXT] [--strict]
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

TOOL_VERSION = "1.2.0"
REPO_URL = "https://github.com/amarmanthena/ssrs-rdl-mapper"

RDL_VERSIONS = {
    "http://schemas.microsoft.com/sqlserver/reporting/2005/01/reportdefinition": "2005",
    "http://schemas.microsoft.com/sqlserver/reporting/2008/01/reportdefinition": "2008",
    "http://schemas.microsoft.com/sqlserver/reporting/2010/01/reportdefinition": "2010",
    "http://schemas.microsoft.com/sqlserver/reporting/2016/01/reportdefinition": "2016",
}

# Fields!X.Value, Parameters!X.Value / .Label, Globals!X, User!X, ReportItems!X.Value
REF_RE = re.compile(
    r"\b(Fields|Parameters|Globals|User|ReportItems|Variables)!([A-Za-z_]\w*)"
    r"(?:\.(Value|Label|IsMissing|Count))?"
)
# Explicit aggregate scope: First(Fields!X.Value, "dsName")
SCOPE_RE = re.compile(r',\s*"([^"]+)"\s*\)')
SECRET_RE = re.compile(r"(?i)\b(password|pwd)\s*=\s*[^;]*")
TABLE_RE = re.compile(r"(?i)\b(?:from|join|into|update)\s+((?:\[[^\]]+\]|[A-Za-z_#@][\w$#@]*)(?:\.(?:\[[^\]]+\]|[A-Za-z_][\w$#@]*)){0,3})")
EXEC_RE = re.compile(r"(?i)\bexec(?:ute)?\s+((?:\[[^\]]+\]|[A-Za-z_][\w$#@]*)(?:\.(?:\[[^\]]+\]|[A-Za-z_][\w$#@]*)){0,3})")
SQL_COMMENT_RE = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)
SQL_KEYWORDS = {"select", "where", "set", "values", "with", "as", "on", "lateral"}
DATA_REGIONS = {"Tablix", "Chart", "GaugePanel", "Map", "MapDataRegion", "CustomReportItem", "DataBar", "Sparkline"}


class RdlError(Exception):
    """Raised for files that cannot be read safely as RDL."""


# --------------------------------------------------------------------------- XML helpers

def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def kids(el, name: str):
    return [c for c in el if local(c.tag) == name] if el is not None else []


def kid(el, name: str):
    for c in (el if el is not None else []):
        if local(c.tag) == name:
            return c
    return None


def txt(el, *path: str, default=None):
    cur = el
    for name in path:
        cur = kid(cur, name)
        if cur is None:
            return default
    value = (cur.text or "").strip()
    return value if value else default


def flag(el, name: str, default: bool = False) -> bool:
    value = txt(el, name)
    return default if value is None else value.lower() == "true"


def load_xml(path: Path):
    data = path.read_bytes()
    # RDL never uses a DTD; refusing one blocks entity-expansion and external-entity tricks.
    if re.search(rb"<!\s*(DOCTYPE|ENTITY)", data, re.I):
        raise RdlError(f"{path.name}: refusing a file that declares a DTD or entities")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise RdlError(f"{path.name}: not well-formed XML ({exc})") from exc


# --------------------------------------------------------------------------- expressions

def describe_value(value: str | None) -> dict:
    """Classify an RDL value: constant, single field / parameter / global, or expression."""
    if value is None:
        return {"kind": "none", "value": None, "refs": []}
    if not value.startswith("="):
        return {"kind": "constant", "value": value, "refs": []}
    refs = [{"collection": m.group(1), "name": m.group(2), "property": m.group(3) or None}
            for m in REF_RE.finditer(value)]
    scope = SCOPE_RE.search(value)
    result = {"kind": "expression", "value": value, "refs": refs}
    if scope:
        result["scope"] = scope.group(1)
    simple = re.fullmatch(r"=\s*(Fields|Parameters|Globals|User)!(\w+)(\.\w+)?\s*", value)
    if simple:
        result["kind"] = {"Fields": "field", "Parameters": "parameter"}.get(simple.group(1), "global")
    return result


def redact(connect_string: str | None) -> str | None:
    return SECRET_RE.sub(lambda m: f"{m.group(1)}=***", connect_string) if connect_string else connect_string


def referenced_objects(command_type: str, command_text: str | None) -> list[str]:
    """Best-effort list of tables and procedures a query touches (regex, not a SQL parser)."""
    if not command_text or command_text.startswith("="):
        return []
    if command_type == "StoredProcedure":
        return [command_text.strip()]
    if command_type == "TableDirect":
        return [command_text.strip()]
    sql = SQL_COMMENT_RE.sub(" ", command_text)
    found: list[str] = []
    for regex in (TABLE_RE, EXEC_RE):
        for m in regex.finditer(sql):
            name = m.group(1)
            if name.lower() in SQL_KEYWORDS or name.startswith("@"):
                continue
            if name.lower() not in {f.lower() for f in found}:
                found.append(name)
    return found


# --------------------------------------------------------------------------- parsing

def parse_parameters(root) -> list[dict]:
    params = []
    for p in kids(kid(root, "ReportParameters"), "ReportParameter"):
        default_el = kid(p, "DefaultValue")
        default = None
        if default_el is not None:
            values = [v.text for v in kids(kid(default_el, "Values"), "Value")]
            ds = txt(default_el, "DataSetReference", "DataSetName")
            default = {"dataset": ds} if ds else {"values": values}
        valid_el = kid(p, "ValidValues")
        valid = None
        if valid_el is not None:
            ref = kid(valid_el, "DataSetReference")
            if ref is not None:
                valid = {"dataset": txt(ref, "DataSetName"), "value_field": txt(ref, "ValueField"),
                         "label_field": txt(ref, "LabelField")}
            else:
                valid = {"values": [txt(v, "Value") for v in kids(kid(valid_el, "ParameterValues"), "ParameterValue")]}
        nullable = flag(p, "Nullable")
        allow_blank = flag(p, "AllowBlank")
        data_type = txt(p, "DataType", default="String")
        params.append({
            "name": p.get("Name"),
            "data_type": data_type,
            "prompt": txt(p, "Prompt"),
            "nullable": nullable,
            "allow_blank": allow_blank,
            "multi_value": flag(p, "MultiValue"),
            "hidden": flag(p, "Hidden"),
            "default": default,
            "valid_values": valid,
            "required": default is None and not nullable,
        })
    return params


def parse_data_sources(root, shared_sources: dict) -> list[dict]:
    out = []
    for ds in kids(kid(root, "DataSources"), "DataSource"):
        ref = txt(ds, "DataSourceReference")
        if ref:
            entry = {"name": ds.get("Name"), "kind": "shared", "reference": ref}
            target = shared_sources.get(Path(ref.replace("\\", "/")).name.lower())
            entry["resolved"] = target is not None
            if target:
                entry["provider"] = target["provider"]
                entry["connect_string"] = target["connect_string"]
        else:
            props = kid(ds, "ConnectionProperties")
            entry = {
                "name": ds.get("Name"),
                "kind": "embedded",
                "provider": txt(props, "DataProvider"),
                "connect_string": redact(txt(props, "ConnectString")),
                "integrated_security": flag(props, "IntegratedSecurity"),
            }
        out.append(entry)
    return out


def parse_query(query_el, param_tag: str = "QueryParameter") -> dict:
    command_type = txt(query_el, "CommandType", default="Text")
    command_text = txt(query_el, "CommandText")
    qparams = []
    container = kid(query_el, "QueryParameters")
    if container is None:
        container = kid(query_el, "DataSetParameters")
    for qp in list(kids(container, "QueryParameter")) + list(kids(container, "DataSetParameter")):
        value = describe_value(txt(qp, "Value"))
        qparams.append({
            "name": qp.get("Name"),
            "value": value["value"],
            "from_parameters": [r["name"] for r in value["refs"] if r["collection"] == "Parameters"],
        })
    return {
        "data_source": txt(query_el, "DataSourceName") or txt(query_el, "DataSourceReference"),
        "command_type": command_type,
        "command_text": command_text,
        "dynamic_query": bool(command_text and command_text.startswith("=")),
        "query_parameters": qparams,
        "objects": referenced_objects(command_type, command_text),
    }


def parse_fields(ds_el) -> list[dict]:
    fields = []
    for f in kids(kid(ds_el, "Fields"), "Field"):
        data_field = txt(f, "DataField")
        calc = txt(f, "Value")
        fields.append({
            "name": f.get("Name"),
            "data_field": data_field,
            "calculated": calc if data_field is None else None,
            "type": txt(f, "TypeName"),
        })
    return fields


def parse_datasets(root, shared_datasets: dict) -> list[dict]:
    out = []
    for ds in kids(kid(root, "DataSets"), "DataSet"):
        shared = kid(ds, "SharedDataSet")
        if shared is not None:
            ref = txt(shared, "SharedDataSetReference")
            entry = {"name": ds.get("Name"), "kind": "shared", "reference": ref}
            q = parse_query(shared)
            entry["query_parameters"] = q["query_parameters"]
            target = shared_datasets.get(Path((ref or "").replace("\\", "/")).name.lower())
            entry["resolved"] = target is not None
            if target:
                for key in ("data_source", "command_type", "command_text", "dynamic_query", "objects"):
                    entry[key] = target[key]
                entry["shared_parameters"] = target["query_parameters"]
        else:
            entry = {"name": ds.get("Name"), "kind": "embedded", **parse_query(kid(ds, "Query"))}
        entry["fields"] = parse_fields(ds)
        out.append(entry)
    return out


def _parents(root) -> dict:
    return {child: parent for parent in root.iter() for child in parent}


def _scope_of(el, parents: dict) -> tuple[str | None, str | None]:
    """Nearest enclosing data region and its dataset."""
    cur = parents.get(el)
    while cur is not None:
        if local(cur.tag) in DATA_REGIONS:
            ds = txt(cur, "DataSetName")
            if ds:
                return cur.get("Name"), ds
        cur = parents.get(cur)
    return None, None


def _link_parameters(container) -> list[dict]:
    out = []
    for p in kids(container, "Parameter"):
        value = describe_value(txt(p, "Value"))
        out.append({
            "name": p.get("Name"),
            "value": value["value"],
            "source": value,
            "omitted": txt(p, "Omit") == "true",
        })
    return out


def parse_links(root) -> list[dict]:
    """Subreport items and drillthrough actions, with the data region each sits in."""
    parents = _parents(root)
    links = []
    for el in root.iter():
        tag = local(el.tag)
        if tag == "Subreport":
            region, ds = _scope_of(el, parents)
            links.append({"type": "subreport", "item": el.get("Name"), "target": txt(el, "ReportName"),
                          "region": region, "dataset": ds, "parameters": _link_parameters(kid(el, "Parameters"))})
        elif tag == "Drillthrough":
            item = parents.get(el)
            while item is not None and item.get("Name") is None:
                item = parents.get(item)
            region, ds = _scope_of(el, parents)
            links.append({"type": "drillthrough", "item": item.get("Name") if item is not None else None,
                          "target": txt(el, "ReportName"), "region": region, "dataset": ds,
                          "parameters": _link_parameters(kid(el, "Parameters"))})
    return links


# --------------------------------------------------------------------------- layout and custom code

ITEM_TYPES = {"Tablix", "Chart", "Textbox", "Image", "Rectangle", "Line", "Subreport",
              "Map", "GaugePanel", "List", "Table", "Matrix", "CustomReportItem"}
AGGREGATES = ("Sum", "Count", "CountRows", "CountDistinct", "Avg", "Min", "Max", "First",
              "Last", "RunningValue", "RowNumber", "StDev", "Var", "Aggregate")
CODE_FN_RE = re.compile(r"(?im)^\s*(?:Public|Private|Friend|Protected)?\s*(?:Shared\s+)?"
                        r"(Function|Sub)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)")


def _expr_kind(expr: str) -> str:
    if re.search(r"\bCode\.", expr):
        return "custom_code"
    if re.search(r"\b(" + "|".join(AGGREGATES) + r")\s*\(", expr):
        return "aggregate"
    if re.search(r"\b(IIf|Switch|Choose)\s*\(", expr):
        return "conditional"
    if re.search(r"\b(Globals|User)!", expr):
        return "global"
    if "Parameters!" in expr:
        return "parameter"
    if "Fields!" in expr:
        return "field"
    if "ReportItems!" in expr:
        return "report_item"
    return "other"


def _item_texts(el) -> list[str]:
    """Textbox values: TextRun values, plus the 2005 Value element."""
    out = []
    for node in el.iter():
        if local(node.tag) == "TextRun":
            value = txt(node, "Value")
            if value and value.strip():
                out.append(value.strip())
    direct = txt(el, "Value")
    if direct and direct.strip() and direct.strip() not in out:
        out.append(direct.strip())
    return out


def _groups(container) -> list[dict]:
    out = []
    if container is None:
        return out
    for member in container.iter():
        if local(member.tag) != "TablixMember":
            continue
        group = kid(member, "Group")
        if group is None:
            continue
        exprs = [e.text.strip() for e in group.iter()
                 if local(e.tag) == "GroupExpression" and e.text]
        page_break = txt(group, "PageBreak", "BreakLocation")
        out.append({"name": group.get("Name"), "expressions": exprs,
                    "page_break": page_break})
    return out


def _filters(el) -> list[dict]:
    out = []
    for f in el.iter():
        if local(f.tag) == "Filter":
            out.append({"expression": txt(f, "FilterExpression"),
                        "operator": txt(f, "Operator"),
                        "values": [v.text for v in f.iter()
                                   if local(v.tag) == "FilterValue" and v.text]})
    return out


def _sorts(el) -> list[dict]:
    out = []
    for s in el.iter():
        if local(s.tag) == "SortExpression":
            out.append({"expression": txt(s, "Value"), "direction": txt(s, "Direction")})
    return out


def parse_layout(root) -> dict:
    """Report items, tablix structure, chart series, expressions and custom code."""
    parents = _parents(root)
    items = []
    for el in root.iter():
        tag = local(el.tag)
        if tag not in ITEM_TYPES or el.get("Name") is None:
            continue
        # Skip items nested inside another item of the same kind only for rectangles,
        # which are containers; everything else is a real visual.
        item = {"name": el.get("Name"), "type": tag.lower(),
                "dataset": txt(el, "DataSetName"),
                "top": txt(el, "Top"), "left": txt(el, "Left"),
                "width": txt(el, "Width"), "height": txt(el, "Height"),
                "hidden": txt(el, "Visibility", "Hidden")}
        region, region_ds = _scope_of(el, parents)
        if region and region != item["name"]:
            item["inside"] = region
            item["dataset"] = item["dataset"] or region_ds
        if tag == "Textbox":
            item["values"] = _item_texts(el)
        elif tag == "Tablix":
            body = kid(el, "TablixBody")
            cols = [txt(c, "Width") for c in (kid(body, "TablixColumns") if kid(body, "TablixColumns") is not None else [])
                    if local(c.tag) == "TablixColumn"]
            rows = kid(body, "TablixRows")
            if not cols and rows is not None:
                cells = [len([c for c in r.iter() if local(c.tag) == "TablixCell"])
                         for r in rows if local(r.tag) == "TablixRow"]
                cols = [""] * (max(cells) if cells else 0)
            item["columns"] = len(cols)
            item["column_widths"] = [c for c in cols if c]
            item["rows"] = len([r for r in (rows if rows is not None else []) if local(r.tag) == "TablixRow"])
            item["row_groups"] = _groups(kid(el, "TablixRowHierarchy"))
            item["column_groups"] = _groups(kid(el, "TablixColumnHierarchy"))
            item["filters"] = _filters(el)
            item["sorts"] = _sorts(el)
        elif tag == "Chart":
            series = []
            for s in el.iter():
                if local(s.tag) == "ChartSeries":
                    values = [v.text.strip() for v in s.iter()
                              if local(v.tag) in ("Y", "X", "Size") and v.text]
                    series.append({"name": s.get("Name"),
                                   "type": txt(s, "Type"), "values": values})
            item["series"] = series
            item["category_groups"] = [
                {"name": g.get("Name"),
                 "expressions": [e.text.strip() for e in g.iter()
                                 if local(e.tag) == "GroupExpression" and e.text]}
                for g in el.iter() if local(g.tag) == "ChartMember" and kid(g, "Group") is not None
                for g in [kid(g, "Group")]]
            item["filters"] = _filters(el)
        elif tag == "Image":
            item["source"] = txt(el, "Source")
            item["value"] = txt(el, "Value")
        items.append({k: v for k, v in item.items() if v not in (None, [], {})})

    expressions, seen = [], set()
    for el in root.iter():
        if not el.text or not el.text.strip().startswith("="):
            continue
        expr = el.text.strip()
        # Nearest named ancestor is where the expression lives.
        cur, where = parents.get(el), None
        while cur is not None:
            if cur.get("Name"):
                where = cur.get("Name")
                break
            cur = parents.get(cur)
        key = (expr, where)
        if key in seen:
            continue
        seen.add(key)
        expressions.append({"expression": expr, "kind": _expr_kind(expr), "where": where,
                            "refs": [f"{m.group(1)}!{m.group(2)}" for m in REF_RE.finditer(expr)]})
    by_kind = {}
    for e in expressions:
        by_kind[e["kind"]] = by_kind.get(e["kind"], 0) + 1

    code_el = next((el for el in root.iter() if local(el.tag) == "Code"), None)
    code_text = (code_el.text or "").strip() if code_el is not None else ""
    functions = [{"name": m.group(2), "kind": m.group(1).lower(),
                  "parameters": m.group(3).strip()}
                 for m in CODE_FN_RE.finditer(code_text)]
    modules = [txt(m, "Module") or m.get("Name") for m in root.iter()
               if local(m.tag) == "CodeModule"]
    classes = [c.get("Name") for c in root.iter() if local(c.tag) == "Class"]

    page = {}
    for el in root.iter():
        if local(el.tag) == "Page":
            page = {"width": txt(el, "PageWidth"), "height": txt(el, "PageHeight"),
                    "margins": {side: txt(el, f"{side}Margin")
                                for side in ("Top", "Bottom", "Left", "Right")
                                if txt(el, f"{side}Margin")}}
            break
    if not page:
        page = {"width": txt(root, "PageWidth"), "height": txt(root, "PageHeight")}

    counts = {}
    for item in items:
        counts[item["type"]] = counts.get(item["type"], 0) + 1
    return {
        "page": {k: v for k, v in page.items() if v},
        "items": items,
        "item_counts": counts,
        "expressions": expressions,
        "expression_counts": by_kind,
        "custom_code": {"present": bool(code_text), "lines": len(code_text.splitlines()) if code_text else 0,
                        "functions": functions, "modules": [m for m in modules if m],
                        "classes": [c for c in classes if c],
                        "code": code_text or None},
    }


def parse_report(path: Path, base: Path, shared_sources: dict, shared_datasets: dict) -> dict:
    root = load_xml(path)
    ns = root.tag[1:].split("}")[0] if root.tag.startswith("{") else ""
    if local(root.tag) != "Report":
        raise RdlError(f"{path.name}: root element is <{local(root.tag)}>, expected <Report>")
    return {
        "name": path.stem,
        "file": _relative(path, base),
        "rdl_version": RDL_VERSIONS.get(ns, "unknown"),
        "namespace": ns or None,
        "parameters": parse_parameters(root),
        "data_sources": parse_data_sources(root, shared_sources),
        "datasets": parse_datasets(root, shared_datasets),
        "links": parse_links(root),
        "layout": parse_layout(root),
        "parameter_refs": sorted({m.group(2) for el in root.iter() if el.text and "!" in el.text
                                  for m in REF_RE.finditer(el.text) if m.group(1) == "Parameters"}),
    }


def _relative(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.name


def parse_shared_dataset(path: Path) -> dict:
    root = load_xml(path)
    ds = kid(root, "DataSet")
    q = parse_query(kid(ds, "Query"))
    return {"name": path.stem, "fields": parse_fields(ds), **q}


def parse_shared_source(path: Path) -> dict:
    root = load_xml(path)
    props = kid(root, "ConnectionProperties")
    return {"name": path.stem, "provider": txt(props, "Extension"),
            "connect_string": redact(txt(props, "ConnectString"))}


# --------------------------------------------------------------------------- analysis

def _key(report_name: str | None) -> str:
    return Path((report_name or "").replace("\\", "/")).name.removesuffix(".rdl").lower()


def resolve(reports: dict, issues: list) -> None:
    """Attach target resolution and parent/child parameter mapping to every link."""
    for rpt in reports.values():
        params = {p["name"]: p for p in rpt["parameters"]}
        fields = {d["name"]: {f["name"] for f in d["fields"]} for d in rpt["datasets"]}
        for link in rpt["links"]:
            child = reports.get(_key(link["target"]))
            link["resolved_report"] = child["name"] if child else None
            where = f"{link['type']} '{link['item']}'"
            if child is None:
                issues.append({"severity": "error", "report": rpt["name"],
                               "message": f"{where} points to '{link['target']}', which is not in the scanned files"})
            for p in link["parameters"]:
                src = p["source"]
                p["from"] = _source_label(src, link, params, fields, rpt, issues, where)
            if child is None:
                continue
            child_params = {cp["name"]: cp for cp in child["parameters"]}
            passed = {p["name"] for p in link["parameters"] if not p["omitted"]}
            for p in link["parameters"]:
                cp = child_params.get(p["name"])
                if cp is None:
                    near = [n for n in child_params if n.lower() == (p["name"] or "").lower()]
                    hint = f" (did you mean '{near[0]}'? names are case-sensitive)" if near else ""
                    issues.append({"severity": "error", "report": rpt["name"],
                                   "message": f"{where} passes '{p['name']}', but {child['name']} has no such parameter{hint}"})
                    p["child_uses"] = []
                else:
                    p["child_uses"] = _uses_of(child, cp["name"])
                    if not p["child_uses"] and not p["omitted"]:
                        issues.append({"severity": "info", "report": rpt["name"],
                                       "message": f"{where} passes '{p['name']}', but {child['name']} never uses it"})
            for cp in child["parameters"]:
                if cp["name"] in passed:
                    continue
                if cp["required"]:
                    issues.append({"severity": "error", "report": rpt["name"],
                                   "message": f"{where} does not pass required parameter '{cp['name']}' of {child['name']} "
                                              f"(no default, not nullable)"})
                else:
                    link.setdefault("defaults_used", []).append(cp["name"])


def _source_label(src, link, params, fields, rpt, issues, where) -> dict:
    kind = src["kind"]
    if kind == "field":
        ref = src["refs"][0]
        ds = src.get("scope") or link["dataset"]
        if ds and ref["name"] not in fields.get(ds, set()):
            issues.append({"severity": "warning", "report": rpt["name"],
                           "message": f"{where} uses Fields!{ref['name']}, which dataset '{ds}' does not define"})
        if ds is None:
            issues.append({"severity": "warning", "report": rpt["name"],
                           "message": f"{where} uses Fields!{ref['name']} outside any data region"})
        return {"kind": "field", "dataset": ds, "field": ref["name"]}
    if kind == "parameter":
        ref = src["refs"][0]
        if ref["name"] not in params:
            issues.append({"severity": "error", "report": rpt["name"],
                           "message": f"{where} uses Parameters!{ref['name']}, which {rpt['name']} does not define"})
        return {"kind": "parameter", "parameter": ref["name"]}
    if kind == "global":
        ref = src["refs"][0]
        return {"kind": "global", "name": f"{ref['collection']}!{ref['name']}"}
    if kind == "constant":
        return {"kind": "constant", "value": src["value"]}
    return {"kind": "expression", "refs": [f"{r['collection']}!{r['name']}" for r in src["refs"]],
            **({"dataset": src.get("scope") or link["dataset"]} if any(r["collection"] == "Fields" for r in src["refs"]) else {})}


def _uses_of(report: dict, param_name: str) -> list[str]:
    """Where a report parameter ends up: dataset query parameters, defaults, valid values."""
    uses = []
    for ds in report["datasets"]:
        for qp in ds.get("query_parameters", []):
            if param_name in qp["from_parameters"]:
                uses.append(f"{ds['name']}.{qp['name']}")
    for link in report["links"]:
        for p in link["parameters"]:
            if p["source"]["kind"] == "parameter" and p["source"]["refs"][0]["name"] == param_name:
                uses.append(f"{link['type']} {link['item']}.{p['name']}")
    if not uses and param_name in report["parameter_refs"]:
        uses.append("layout or default expressions")
    return uses


def check_report(rpt: dict, issues: list) -> None:
    ds_names = {d["name"] for d in rpt["datasets"]}
    src_names = {s["name"] for s in rpt["data_sources"]}
    params = {p["name"] for p in rpt["parameters"]}
    for ds in rpt["datasets"]:
        if ds["kind"] == "shared" and not ds["resolved"]:
            issues.append({"severity": "info", "report": rpt["name"],
                           "message": f"dataset '{ds['name']}' uses shared dataset '{ds['reference']}', which was not "
                                      f"in the scanned files, so its query is unknown"})
        if ds["kind"] == "embedded" and ds.get("data_source") and ds["data_source"] not in src_names:
            issues.append({"severity": "error", "report": rpt["name"],
                           "message": f"dataset '{ds['name']}' uses data source '{ds['data_source']}', which is not defined"})
        if ds.get("dynamic_query"):
            issues.append({"severity": "info", "report": rpt["name"],
                           "message": f"dataset '{ds['name']}' builds its query from an expression; tables listed may be incomplete"})
        for qp in ds.get("query_parameters", []):
            for name in qp["from_parameters"]:
                if name not in params:
                    issues.append({"severity": "error", "report": rpt["name"],
                                   "message": f"dataset '{ds['name']}' query parameter {qp['name']} uses "
                                              f"Parameters!{name}, which is not defined"})
    for p in rpt["parameters"]:
        for ref in (p["default"] or {}, p["valid_values"] or {}):
            if ref.get("dataset") and ref["dataset"] not in ds_names:
                issues.append({"severity": "error", "report": rpt["name"],
                               "message": f"parameter '{p['name']}' reads from dataset '{ref['dataset']}', which is not defined"})


def build_tree(reports: dict, name: str, issues: list, via=None, path=(), depth=0, max_depth=25) -> dict:
    rpt = reports[name.lower()]
    node = {"report": rpt["name"], "via": via, "children": []}
    if rpt["name"] in path:
        node["cycle"] = True
        issues.append({"severity": "error", "report": rpt["name"],
                       "message": "subreport cycle: " + " -> ".join(path + (rpt["name"],))})
        return node
    if depth >= max_depth:
        node["truncated"] = True
        return node
    for link in rpt["links"]:
        if link["type"] == "subreport" and link["resolved_report"]:
            node["children"].append(build_tree(reports, link["resolved_report"], issues, link["item"],
                                               path + (rpt["name"],), depth + 1, max_depth))
    return node


def build_map(paths: list[Path], roots: list[str] | None = None) -> dict:
    files = []
    for p in paths:
        files.extend(sorted(p.rglob("*")) if p.is_dir() else [p])
    base = paths[0] if len(paths) == 1 and paths[0].is_dir() else Path(".").resolve()
    shared_sources, shared_datasets, issues = {}, {}, []
    by_ext = lambda ext: [f for f in files if f.is_file() and f.suffix.lower() == ext]
    for f in by_ext(".rds"):
        try:
            shared_sources[f.stem.lower()] = parse_shared_source(f)
        except RdlError as exc:
            issues.append({"severity": "error", "report": f.name, "message": str(exc)})
    for f in by_ext(".rsd"):
        try:
            shared_datasets[f.stem.lower()] = parse_shared_dataset(f)
        except RdlError as exc:
            issues.append({"severity": "error", "report": f.name, "message": str(exc)})
    reports = {}
    for f in by_ext(".rdl"):
        try:
            rpt = parse_report(f.resolve(), base.resolve(), shared_sources, shared_datasets)
        except RdlError as exc:
            issues.append({"severity": "error", "report": f.name, "message": str(exc)})
            continue
        if rpt["name"].lower() in reports:
            issues.append({"severity": "warning", "report": rpt["name"],
                           "message": f"two files share the name {rpt['name']}; kept {reports[rpt['name'].lower()]['file']}"})
            continue
        reports[rpt["name"].lower()] = rpt
    for rpt in reports.values():
        check_report(rpt, issues)
    resolve(reports, issues)

    sub_targets = {l["resolved_report"].lower() for r in reports.values() for l in r["links"]
                   if l["type"] == "subreport" and l["resolved_report"]}
    if roots:
        root_keys = []
        for r in roots:
            if r.lower() in reports:
                root_keys.append(r.lower())
            else:
                issues.append({"severity": "error", "report": r, "message": "requested root report was not found"})
    else:
        root_keys = sorted(k for k in reports if k not in sub_targets)
    hierarchy = [build_tree(reports, k, issues) for k in root_keys]
    # A cycle with no entry point has no root; walk it once so it is still reported.
    reached = set()
    def walk(n):
        reached.add(n["report"].lower())
        for c in n["children"]:
            walk(c)
    for n in hierarchy:
        walk(n)
    if not roots:
        for k in sorted(reports):
            if k not in reached:
                node = build_tree(reports, k, issues)
                hierarchy.append(node)
                walk(node)

    ordered = dict(sorted(reports.items()))
    order = {"error": 0, "warning": 1, "info": 2}
    unique = {json.dumps(i, sort_keys=True): i for i in issues}
    issues = sorted(unique.values(), key=lambda i: (order[i["severity"]], i["report"], i["message"]))
    return {
        "tool": "ssrs-rdl-mapper",
        "version": TOOL_VERSION,
        "summary": {
            "reports": len(ordered),
            "datasets": sum(len(r["datasets"]) for r in ordered.values()),
            "subreport_links": sum(1 for r in ordered.values() for l in r["links"] if l["type"] == "subreport"),
            "drillthrough_links": sum(1 for r in ordered.values() for l in r["links"] if l["type"] == "drillthrough"),
            "shared_datasets": len(shared_datasets),
            "shared_data_sources": len(shared_sources),
            "report_items": sum(len(r["layout"]["items"]) for r in ordered.values()),
            "expressions": sum(len(r["layout"]["expressions"]) for r in ordered.values()),
            "custom_code_reports": sum(1 for r in ordered.values() if r["layout"]["custom_code"]["present"]),
            "errors": sum(1 for i in issues if i["severity"] == "error"),
            "warnings": sum(1 for i in issues if i["severity"] == "warning"),
        },
        "hierarchy": hierarchy,
        "reports": {r["name"]: r for r in ordered.values()},
        "shared_datasets": {v["name"]: v for _, v in sorted(shared_datasets.items())},
        "shared_data_sources": {v["name"]: v for _, v in sorted(shared_sources.items())},
        "issues": issues,
    }


# --------------------------------------------------------------------------- rendering

def _node_id(prefix: str, *parts: str) -> str:
    return prefix + "_" + "_".join(re.sub(r"\W", "_", p).lower() for p in parts)


def _mm(text: str) -> str:
    return text.replace('"', "#quot;").replace("|", "#124;").replace("<", "#lt;").replace(">", "#gt;")


def _from_text(src: dict) -> str:
    kind = src["kind"]
    if kind == "field":
        return f"Fields!{src['field']}" + (f" ({src['dataset']})" if src.get("dataset") else "")
    if kind == "parameter":
        return f"Parameters!{src['parameter']}"
    if kind == "global":
        return src["name"]
    if kind == "constant":
        return f'"{src["value"]}"'
    return "expression: " + (", ".join(src["refs"]) or "no references")


def render_mermaid(result: dict, include_datasets: bool = True) -> str:
    lines = ["flowchart LR"]
    for rpt in result["reports"].values():
        lines.append(f'    {_node_id("r", rpt["name"])}["{_mm(rpt["name"])}<br/>RDL {rpt["rdl_version"]}"]')
    missing = set()
    for rpt in result["reports"].values():
        rid = _node_id("r", rpt["name"])
        if include_datasets:
            for ds in rpt["datasets"]:
                cmd = ds.get("command_type") or "shared"
                detail = ds.get("command_text") if cmd == "StoredProcedure" else ("shared: " + (ds.get("reference") or "")
                                                                                  if ds["kind"] == "shared" else cmd.lower())
                lines.append(f'    {rid} --- {_node_id("d", rpt["name"], ds["name"])}[("{_mm(ds["name"])}<br/>{_mm(detail or "")}")]')
        for link in rpt["links"]:
            target = link["resolved_report"]
            if target:
                tid = _node_id("r", target)
            else:
                tid = _node_id("missing", link["target"] or "unknown")
                if tid not in missing:
                    missing.add(tid)
                    lines.append(f'    {tid}["{_mm(link["target"] or "?")}<br/>NOT FOUND"]:::missing')
            label = "<br/>".join(_mm(f'{p["name"]} = {_from_text(p["from"])}') for p in link["parameters"] if not p["omitted"])
            label = label or link["type"]
            arrow = "-->" if link["type"] == "subreport" else "-.->"
            lines.append(f'    {rid} {arrow}|"{label}"| {tid}')
    lines.append("    classDef missing fill:#fdd,stroke:#c00")
    return "\n".join(lines) + "\n"


def _md(text) -> str:
    return "" if text is None else str(text).replace("|", "\\|").replace("\n", " ")


def _tree_lines(node: dict, depth: int = 0) -> list[str]:
    via = f" (via `{node['via']}`)" if node["via"] else ""
    mark = " **cycle**" if node.get("cycle") else (" (truncated)" if node.get("truncated") else "")
    out = [f"{'  ' * depth}- **{node['report']}**{via}{mark}"]
    for c in node["children"]:
        out.extend(_tree_lines(c, depth + 1))
    return out


def render_markdown(result: dict, include_datasets: bool = True) -> str:
    s = result["summary"]
    out = ["# SSRS report map", "",
           f"{s['reports']} reports, {s['datasets']} datasets, {s['subreport_links']} subreport links, "
           f"{s['drillthrough_links']} drillthrough links. {s['errors']} errors, {s['warnings']} warnings.", "",
           "## Hierarchy", ""]
    for node in result["hierarchy"]:
        out.extend(_tree_lines(node))
    out += ["", "## Diagram", "", "Solid arrows are subreports, dotted arrows are drillthroughs.", "",
            "```mermaid", render_mermaid(result, include_datasets).rstrip(), "```", "", "## Issues", ""]
    if result["issues"]:
        out += ["| Severity | Report | Issue |", "|---|---|---|"]
        out += [f"| {i['severity']} | {_md(i['report'])} | {_md(i['message'])} |" for i in result["issues"]]
    else:
        out.append("None found.")
    out += ["", "## Reports", ""]
    for rpt in result["reports"].values():
        out += [f"### {rpt['name']}", "", f"`{rpt['file']}`, RDL {rpt['rdl_version']}", ""]
        if rpt["parameters"]:
            out += ["**Parameters**", "", "| Name | Type | Required | Default | Valid values |", "|---|---|---|---|---|"]
            for p in rpt["parameters"]:
                d = p["default"]
                default = ("dataset " + d["dataset"]) if d and d.get("dataset") else (", ".join(v or "(null)" for v in d["values"]) if d else "")
                v = p["valid_values"]
                valid = (f"dataset {v['dataset']} ({v['value_field']})" if v and v.get("dataset")
                         else (", ".join(x or "" for x in v["values"]) if v else ""))
                req = "yes" if p["required"] else "no"
                out.append(f"| {_md(p['name'])} | {p['data_type']}{' (multi)' if p['multi_value'] else ''} | {req} | {_md(default)} | {_md(valid)} |")
            out.append("")
        if rpt["data_sources"]:
            out += ["**Data sources**", "", "| Name | Kind | Detail |", "|---|---|---|"]
            for d in rpt["data_sources"]:
                if d["kind"] == "shared":
                    detail = d["reference"] + (f" (found: {d.get('provider')}: {d.get('connect_string')})" if d.get("resolved") else "")
                else:
                    detail = f"{d.get('provider')}: {d.get('connect_string')}"
                out.append(f"| {_md(d['name'])} | {d['kind']} | {_md(detail)} |")
            out.append("")
        for ds in rpt["datasets"]:
            kind = "shared dataset " + (ds.get("reference") or "") if ds["kind"] == "shared" else "embedded"
            out += [f"**Dataset `{ds['name']}`**: {kind}, {ds.get('command_type', 'unknown')} on {ds.get('data_source') or 'unknown source'}", ""]
            if ds.get("objects"):
                out += ["Touches: " + ", ".join(f"`{o}`" for o in ds["objects"]), ""]
            if ds.get("query_parameters"):
                out += ["| Query parameter | Value | From report parameter |", "|---|---|---|"]
                out += [f"| {_md(q['name'])} | `{_md(q['value'])}` | {_md(', '.join(q['from_parameters']))} |" for q in ds["query_parameters"]]
                out.append("")
            if ds["fields"]:
                out += ["Fields: " + ", ".join(f"`{f['name']}`" + (" (calculated)" if f["calculated"] else "") for f in ds["fields"]), ""]
            if ds.get("command_type") == "StoredProcedure":
                out += [f"Stored procedure: `{ds['command_text']}`", ""]
            elif ds.get("command_text"):
                out += ["```sql", ds["command_text"], "```", ""]
        layout = rpt.get("layout") or {}
        if layout.get("items"):
            counts = ", ".join(f"{n} {kind}" for kind, n in sorted(layout["item_counts"].items()))
            out += [f"**Layout**: {counts}", ""]
            out += ["| Item | Type | Dataset | Detail |", "|---|---|---|---|"]
            for item in layout["items"]:
                detail = ""
                if item["type"] == "tablix":
                    groups = [g["name"] for g in item.get("row_groups", []) + item.get("column_groups", [])]
                    detail = f"{item.get('columns', 0)} columns, {item.get('rows', 0)} rows"
                    if groups:
                        detail += ", groups: " + ", ".join(groups)
                elif item["type"] == "chart":
                    detail = "series: " + ", ".join(s["name"] or "" for s in item.get("series", []))
                elif item["type"] == "textbox":
                    detail = "; ".join(item.get("values", []))[:80]
                out.append(f"| {_md(item['name'])} | {item['type']} | {_md(item.get('dataset') or '')} | {_md(detail)} |")
            out.append("")
        code = layout.get("custom_code") or {}
        if code.get("present"):
            fns = ", ".join(f["name"] for f in code["functions"]) or "no functions found"
            out += [f"**Custom code**: {code['lines']} lines, functions: {fns}", ""]
        if layout.get("expression_counts"):
            kinds = ", ".join(f"{n} {kind}" for kind, n in sorted(layout["expression_counts"].items()))
            out += [f"**Expressions**: {kinds}", ""]
        for link in rpt["links"]:
            target = link["resolved_report"] or f"{link['target']} (not found)"
            scope = f" inside `{link['region']}` over dataset `{link['dataset']}`" if link["region"] else ""
            out += [f"**{link['type'].capitalize()} `{link['item']}`** → {target}{scope}", ""]
            if link["parameters"]:
                out += ["| Child parameter | Value | Comes from | Child uses it in |", "|---|---|---|---|"]
                for p in link["parameters"]:
                    uses = ", ".join(p.get("child_uses", [])) or ("omitted" if p["omitted"] else "")
                    out.append(f"| {_md(p['name'])} | `{_md(p['value'])}` | {_md(_from_text(p['from']))} | {_md(uses)} |")
                out.append("")
            if link.get("defaults_used"):
                out += ["Not passed, child default used: " + ", ".join(link["defaults_used"]), ""]
    return "\n".join(out).rstrip() + "\n"


# --------------------------------------------------------------------------- visual map (SVG + HTML)

CARD_W, HEAD_H, ROW_H, COL_GAP, ROW_GAP, MARGIN = 230, 46, 26, 380, 36, 40
LABEL_CHARS = 32


def _h(text) -> str:
    return html.escape("" if text is None else str(text), quote=True)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def _ds_kind(ds: dict) -> str:
    if ds["kind"] == "shared":
        return "shared"
    return {"StoredProcedure": "proc", "TableDirect": "table"}.get(ds.get("command_type"), "sql")


def _link_issues(rpt_name: str, link: dict, issues: list) -> list[dict]:
    prefix = f"{link['type']} '{link['item']}'"
    return [i for i in issues if i["report"] == rpt_name and i["message"].startswith(prefix)]


def _arrow_text(p: dict) -> str:
    src = p["from"]
    if src["kind"] == "field":
        right = f"Fields!{src['field']}"
    elif src["kind"] == "expression":
        right = "expr(" + ", ".join(src["refs"]) + ")" if src["refs"] else "expression"
    else:
        right = _from_text(src)
    return f"{p['name']} \u2190 {right}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _link_order(rpt: dict) -> list[dict]:
    """Subreports first, ordered by the dataset row they repeat over (report-level ones on top), then drillthroughs.

    Laying children out in this order keeps arrows from the same card from crossing.
    """
    rows = [d["name"] for d in rpt["datasets"]]
    return sorted(rpt["links"], key=lambda l: (l["type"] != "subreport",
                                               rows.index(l["dataset"]) if l["dataset"] in rows else -1))


def _not_passed(link: dict, reports: dict) -> list[str]:
    child = reports.get(link["resolved_report"] or "")
    if not child:
        return []
    passed = {p["name"] for p in link["parameters"] if not p["omitted"]}
    return [cp["name"] for cp in child["parameters"] if cp["required"] and cp["name"] not in passed]


def layout_map(result: dict) -> dict:
    """Place every report (and every missing target) on a left-to-right grid of columns.

    Columns follow link depth from the top-level reports. A report is placed once, the first time a walk
    reaches it, so shared subreports and cycles don't repeat. Returns nodes and edges with coordinates.
    """
    reports = result["reports"]
    issues = result["issues"]
    nodes, edges, col_bottom = {}, [], {}

    def height(name):
        rpt = reports.get(name)
        return HEAD_H + (ROW_H * len(rpt["datasets"]) + 8 if rpt and rpt["datasets"] else 0)

    def place(key, col, y_min):
        top = max(y_min, col_bottom.get(col, MARGIN + 30))
        nodes[key]["x"] = MARGIN + col * (CARD_W + COL_GAP)
        nodes[key]["y"] = top
        nodes[key]["col"] = col
        col_bottom[col] = top + nodes[key]["h"] + ROW_GAP

    def visit(name, col, y_cursor):
        """Place name and everything it links to that isn't placed yet. Returns the next free y."""
        rpt = reports[name]
        nodes[name] = {"id": f"n{len(nodes)}", "name": name, "missing": False, "h": height(name),
                       "errors": sum(1 for i in issues if i["report"] == name and i["severity"] == "error"),
                       "warnings": sum(1 for i in issues if i["report"] == name and i["severity"] == "warning")}
        ordered = _link_order(rpt)
        start, cursor, placed_kids = y_cursor, y_cursor, []
        for link in ordered:
            target = link["resolved_report"]
            key = target if target else "?" + (link["target"] or "unknown")
            if key in nodes:
                continue
            if target:
                cursor = visit(target, col + 1, cursor)
            else:
                nodes[key] = {"id": f"n{len(nodes)}", "name": link["target"] or "(no name)", "missing": True,
                              "h": HEAD_H, "errors": 0, "warnings": 0}
                place(key, col + 1, cursor)
                cursor = nodes[key]["y"] + HEAD_H + ROW_GAP
            placed_kids.append(key)
        if placed_kids:
            first, last = nodes[placed_kids[0]], nodes[placed_kids[-1]]
            centre = (first["y"] + last["y"] + last["h"]) / 2
            place(name, col, max(start, round(centre - nodes[name]["h"] / 2)))
        else:
            place(name, col, start)
        return max(cursor, col_bottom[col])

    y = MARGIN + 30
    for root in result["hierarchy"]:
        if root["report"] not in nodes:
            y = visit(root["report"], 0, y)
    for name in reports:
        if name not in nodes:
            y = visit(name, 0, y)

    incoming = {}
    for name, rpt in reports.items():
        src = nodes[name]
        rows = [d["name"] for d in rpt["datasets"]]
        for link in _link_order(rpt):
            key = link["resolved_report"] or "?" + (link["target"] or "unknown")
            dst = nodes[key]
            row = rows.index(link["dataset"]) if link["dataset"] in rows else None
            sy = src["y"] + (HEAD_H + ROW_H * row + ROW_H / 2 + 4 if row is not None else HEAD_H / 2)
            lane = incoming.get(key, 0)
            incoming[key] = lane + 1
            found = _link_issues(name, link, issues)
            edges.append({
                "id": f"e{len(edges)}", "source": name, "target": key, "link": link,
                "sx": src["x"] + CARD_W, "sy": sy, "tx": dst["x"], "ty": dst["y"] + HEAD_H / 2 + lane * 6,
                "lane": lane, "error": dst["missing"] or any(i["severity"] == "error" for i in found),
                "issues": found,
                "labels": [_clip(_arrow_text(p), LABEL_CHARS) for p in link["parameters"] if not p["omitted"]],
                "not_passed": [_clip(f"{n} \u2190 not passed", LABEL_CHARS) for n in _not_passed(link, reports)],
            })
    width = max((n["x"] + CARD_W for n in nodes.values()), default=CARD_W) + MARGIN
    height_ = max((n["y"] + n["h"] for n in nodes.values()), default=HEAD_H) + MARGIN
    return {"nodes": nodes, "edges": edges, "width": width, "height": height_}


SVG_STYLE = """
.bg{fill:#ffffff}
.card rect.body{fill:#ffffff;stroke:#5b6b82;stroke-width:1.2}
.card rect.head{fill:#eef3fb}
.card.root rect.head{fill:#dbe7fb}
.card.missing rect.body{fill:#fff4f4;stroke:#c62828;stroke-dasharray:6 4}
.card.missing rect.head{fill:#fde3e3}
.card.has-error rect.body{stroke:#c62828;stroke-width:2}
.name{font:600 14px system-ui,-apple-system,Segoe UI,Roboto,sans-serif;fill:#1b2533}
.sub{font:11px system-ui,-apple-system,Segoe UI,Roboto,sans-serif;fill:#5b6b82}
.ds{font:12px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;fill:#1b2533}
.dskind{font:10px system-ui,-apple-system,Segoe UI,Roboto,sans-serif;fill:#5b6b82}
.rowline{stroke:#e3e8ef}
.badge{fill:#c62828}
.badge-text{font:700 11px system-ui,sans-serif;fill:#fff}
.edge path.hit{fill:none;stroke:transparent;stroke-width:14}
.edge path.line{fill:none;stroke:#3d6fb6;stroke-width:1.6}
.edge.drillthrough path.line{stroke:#7a5cb8;stroke-dasharray:6 4}
.edge.error path.line{stroke:#c62828;stroke-width:2}
.edge rect.lbl{fill:#ffffff;stroke:#c9d3e0}
.edge.error rect.lbl{fill:#fff4f4;stroke:#e8a5a5}
.edge text{font:11px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;fill:#1b2533}
.edge text.missing{fill:#c62828;font-weight:700}
.edge text.kind{font:italic 10px system-ui,sans-serif;fill:#5b6b82}
.legend text{font:11px system-ui,-apple-system,Segoe UI,Roboto,sans-serif;fill:#5b6b82}
"""


def _edge_svg(e: dict) -> list[str]:
    sx, sy, tx, ty = e["sx"], e["sy"], e["tx"], e["ty"]
    if tx > sx:
        bend = sx + 100
        d = f"M{sx:.0f},{sy:.0f} C{sx + 55:.0f},{sy:.0f} {sx + 55:.0f},{ty:.0f} {bend:.0f},{ty:.0f} L{tx - 2:.0f},{ty:.0f}"
        lx, ly = (bend + tx) / 2, ty
    else:  # cycle or link back to an earlier column
        d = f"M{sx:.0f},{sy:.0f} C{sx + 160:.0f},{sy:.0f} {tx - 160:.0f},{ty:.0f} {tx - 2:.0f},{ty:.0f}"
        lx, ly = (sx + tx) / 2 + 80, (sy + ty) / 2
    link = e["link"]
    cls = f"edge {link['type']}" + (" error" if e["error"] else "")
    title = f"{link['type']} {link['item']} \u2192 {link['resolved_report'] or (link['target'] or '?') + ' (not found)'}"
    out = [f'<g class="{cls}" id="{e["id"]}" data-detail="d-{e["id"]}" data-ends="{e["src_id"]} {e["dst_id"]}"'
           f' tabindex="0" role="button" aria-label="{_h(title)}">',
           f"<title>{_h(title)}</title>",
           f'<path class="hit" d="{d}"/>',
           f'<path class="line" d="{d}" marker-end="url(#{"arrow-err" if e["error"] else "arrow"})"/>']
    lines = e["labels"]
    kind = f"{link['type']} {link['item']}"
    if not lines and not e["not_passed"]:
        lines = ["no parameters"]
    rows = 1 + len(lines) + len(e["not_passed"])
    w = max(len(s) for s in lines + e["not_passed"] + [kind]) * 6.7 + 14
    h = rows * 14 + 8
    x0, y0 = lx - w / 2, ly - h / 2
    out.append(f'<rect class="lbl" x="{x0:.0f}" y="{y0:.0f}" width="{w:.0f}" height="{h:.0f}" rx="4"/>')
    y = y0 + 15
    out.append(f'<text class="kind" x="{x0 + 7:.0f}" y="{y:.0f}">{_h(_clip(kind, LABEL_CHARS + 6))}</text>')
    y += 14
    for s in lines:
        out.append(f'<text x="{x0 + 7:.0f}" y="{y:.0f}">{_h(s)}</text>')
        y += 14
    for s in e["not_passed"]:
        out.append(f'<text class="missing" x="{x0 + 7:.0f}" y="{y:.0f}">{_h(s)}</text>')
        y += 14
    out.append("</g>")
    return out


def render_svg(result: dict, interactive: bool = False) -> str:
    """A self-contained SVG of reports, their datasets and the parameters passed along each link."""
    lay = layout_map(result)
    nodes, edges = lay["nodes"], lay["edges"]
    roots = {n["report"] for n in result["hierarchy"]}
    for e in edges:
        e["src_id"], e["dst_id"] = nodes[e["source"]]["id"], nodes[e["target"]]["id"]
    W, H = lay["width"], lay["height"]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.0f} {H:.0f}" width="{W:.0f}" height="{H:.0f}"'
           f' role="img" aria-label="SSRS report map">',
           "<title>SSRS report map</title>", f"<style>{SVG_STYLE}</style>",
           "<defs>",
           '<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
           '<path d="M0,0 L10,5 L0,10 z" fill="#3d6fb6"/></marker>',
           '<marker id="arrow-err" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
           '<path d="M0,0 L10,5 L0,10 z" fill="#c62828"/></marker>',
           "</defs>",
           f'<rect class="bg" x="0" y="0" width="{W:.0f}" height="{H:.0f}"/>']
    # legend
    lx = MARGIN
    out.append(f'<g class="legend" transform="translate({lx},{MARGIN - 18})">')
    out.append('<line x1="0" y1="0" x2="30" y2="0" stroke="#3d6fb6" stroke-width="1.6"/><text x="36" y="4">subreport</text>')
    out.append('<line x1="110" y1="0" x2="140" y2="0" stroke="#7a5cb8" stroke-width="1.6" stroke-dasharray="6 4"/>'
               '<text x="146" y="4">drillthrough</text>')
    out.append('<line x1="232" y1="0" x2="262" y2="0" stroke="#c62828" stroke-width="2"/>'
               '<text x="268" y="4">broken link or missing parameter</text>')
    out.append('<text x="470" y="4">labels read: child parameter \u2190 where the parent gets it</text>')
    out.append("</g>")
    for e in edges:
        out.extend(_edge_svg(e))
    for key, n in nodes.items():
        x, y, h = n["x"], n["y"], n["h"]
        cls = "card" + (" missing" if n["missing"] else "") + (" root" if key in roots else "") + \
              (" has-error" if n["errors"] else "")
        extra = f' data-detail="d-{n["id"]}" tabindex="0" role="button" aria-label="{_h(n["name"])}"'
        out.append(f'<g class="{cls}" id="{n["id"]}"{extra}>')
        if n["missing"]:
            out.append(f"<title>{_h(n['name'])}: not found in the scanned files</title>")
            sub = "not found in scanned files"
        else:
            rpt = result["reports"][key]
            out.append(f"<title>{_h(rpt['name'])} ({_h(rpt['file'])})</title>")
            sub = f"RDL {rpt['rdl_version']} \u00b7 {_plural(len(rpt['parameters']), 'parameter')}" + \
                  (" \u00b7 main report" if key in roots else "")
        out.append(f'<rect class="body" x="{x}" y="{y}" width="{CARD_W}" height="{h}" rx="8"/>')
        out.append(f'<rect class="head" x="{x + 1}" y="{y + 1}" width="{CARD_W - 2}" height="{HEAD_H - 2}" rx="7"/>')
        out.append(f'<text class="name" x="{x + 12}" y="{y + 20}">{_h(_clip(n["name"], 24))}</text>')
        out.append(f'<text class="sub" x="{x + 12}" y="{y + 36}">{_h(sub)}</text>')
        if n["errors"] or n["warnings"]:
            count = n["errors"] or n["warnings"]
            fill = "" if n["errors"] else ' style="fill:#d98200"'
            out.append(f'<circle class="badge" cx="{x + CARD_W - 16}" cy="{y + 16}" r="10"{fill}/>'
                       f'<text class="badge-text" x="{x + CARD_W - 16}" y="{y + 20}" text-anchor="middle">{count}</text>')
        if not n["missing"]:
            for i, ds in enumerate(result["reports"][key]["datasets"]):
                ry = y + HEAD_H + i * ROW_H + 4
                out.append(f'<line class="rowline" x1="{x + 8}" y1="{ry}" x2="{x + CARD_W - 8}" y2="{ry}"/>')
                out.append(f'<text class="ds" x="{x + 12}" y="{ry + 17}">{_h(_clip(ds["name"], 22))}</text>')
                out.append(f'<text class="dskind" x="{x + CARD_W - 12}" y="{ry + 17}" text-anchor="end">'
                           f'{_h(_ds_kind(ds))}</text>')
        out.append("</g>")
    out.append("</svg>")
    svg = "\n".join(out) + "\n"
    if not interactive:
        svg = re.sub(r' (?:data-detail|data-ends)="[^"]*"| tabindex="0" role="button" aria-label="[^"]*"', "", svg)
    return svg


def _table(headers: list[str], rows: list[list]) -> str:
    if not rows:
        return ""
    head = "".join(f"<th>{_h(x)}</th>" for x in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _code(text) -> str:
    return f"<code>{_h(text)}</code>" if text not in (None, "") else ""


def _issue_list(items: list[dict], with_report: bool = False) -> str:
    if not items:
        return '<p class="ok">No issues found.</p>'
    lis = "".join(f'<li class="{_h(i["severity"])}"><span class="sev">{_h(i["severity"])}</span> '
                  + (f'<b>{_h(i["report"])}</b>: ' if with_report else "") + f"{_h(i['message'])}</li>" for i in items)
    return f'<ul class="issues">{lis}</ul>'


def _tree_html(node: dict, ids: dict) -> str:
    via = f' <span class="muted">via {_h(node["via"])}</span>' if node["via"] else ""
    mark = ' <span class="sev">cycle</span>' if node.get("cycle") else ""
    kids_ = "".join(_tree_html(c, ids) for c in node["children"])
    target = ids.get(node["report"], "")
    return (f'<li><a href="#" data-go="{target}">{_h(node["report"])}</a>{via}{mark}'
            + (f"<ul>{kids_}</ul>" if kids_ else "") + "</li>")


def _report_detail(rpt: dict, issues: list) -> str:
    parts = [f"<h2>{_h(rpt['name'])}</h2>",
             f'<p class="muted">{_code(rpt["file"])} \u00b7 RDL {_h(rpt["rdl_version"])}</p>']
    mine = [i for i in issues if i["report"] == rpt["name"]]
    if mine:
        parts.append(_issue_list(mine))
    if rpt["parameters"]:
        rows = []
        for p in rpt["parameters"]:
            d, v = p["default"], p["valid_values"]
            default = ("dataset " + d["dataset"]) if d and d.get("dataset") else (", ".join(x or "(null)" for x in d["values"]) if d else "")
            valid = (f"dataset {v['dataset']}" if v and v.get("dataset") else (", ".join(x or "" for x in v["values"]) if v else ""))
            rows.append([_h(p["name"]), _h(p["data_type"] + (" (multi)" if p["multi_value"] else "")),
                         "yes" if p["required"] else "no", _code(default), _h(valid)])
        parts += ["<h3>Parameters</h3>", _table(["Name", "Type", "Required", "Default", "Valid values"], rows)]
    if rpt["data_sources"]:
        rows = [[_h(d["name"]), _h(d["kind"]),
                 _h(d.get("reference") or "") + (" " if d.get("reference") else "") + _code(d.get("connect_string"))]
                for d in rpt["data_sources"]]
        parts += ["<h3>Data sources</h3>", _table(["Name", "Kind", "Detail"], rows)]
    for ds in rpt["datasets"]:
        kind = f"shared dataset {ds.get('reference') or ''}" if ds["kind"] == "shared" else "embedded"
        parts.append(f"<h3>Dataset {_code(ds['name'])}</h3>")
        parts.append(f'<p class="muted">{_h(kind)}, {_h(ds.get("command_type") or "unknown")} on '
                     f'{_h(ds.get("data_source") or "unknown source")}</p>')
        if ds.get("objects"):
            parts.append("<p>Touches " + ", ".join(_code(o) for o in ds["objects"]) + "</p>")
        if ds.get("command_type") == "StoredProcedure":
            parts.append(f"<p>Stored procedure {_code(ds['command_text'])}</p>")
        elif ds.get("command_text"):
            parts.append(f'<pre class="sql">{_h(ds["command_text"])}</pre>')
        if ds.get("query_parameters"):
            parts.append(_table(["Query parameter", "Value", "From report parameter"],
                                [[_code(q["name"]), _code(q["value"]), _h(", ".join(q["from_parameters"]))]
                                 for q in ds["query_parameters"]]))
        if ds["fields"]:
            parts.append('<p class="muted">Fields: ' + ", ".join(
                _h(f["name"]) + (" (calculated)" if f["calculated"] else "") for f in ds["fields"]) + "</p>")
    if rpt["links"]:
        rows = [[_h(l["type"]), _code(l["item"]),
                 _h(l["resolved_report"] or f"{l['target']} (not found)"), _code(l.get("dataset") or "")]
                for l in rpt["links"]]
        parts += ["<h3>Links out</h3>", _table(["Type", "Item", "Target", "Repeats over"], rows)]
    return "".join(parts)


def _link_detail(e: dict) -> str:
    link = e["link"]
    target = link["resolved_report"] or f"{link['target']} (not found in the scanned files)"
    parts = [f"<h2>{_h(e['source'])} \u2192 {_h(target)}</h2>",
             f'<p class="muted">{_h(link["type"])} {_code(link["item"])}'
             + (f" inside {_code(link['region'])}, once per row of {_code(link['dataset'])}" if link["region"] else "")
             + "</p>"]
    if e["issues"]:
        parts.append(_issue_list(e["issues"]))
    if link["parameters"]:
        rows = [[_h(p["name"]), f'<span title="{_h(p["value"])}">{_h(_from_text(p["from"]))}</span>',
                 _h(", ".join(p.get("child_uses", [])) or ("omitted" if p["omitted"] else ""))]
                for p in link["parameters"]]
        rows += [[_h(n), '<b class="bad">not passed</b>', "required by the child, with no default"]
                 for n in _not_passed(link, e["reports"])]
        parts += ["<h3>Parameter mapping</h3>", _table(["Child parameter", "Comes from", "Child uses it in"], rows),
                  '<p class="hint">Hover a source to see the exact expression from the RDL.</p>']
    else:
        parts.append("<p>No parameters are passed.</p>")
    if link.get("defaults_used"):
        parts.append("<p>Not passed, child default used: " + ", ".join(_code(x) for x in link["defaults_used"]) + "</p>")
    return "".join(parts)


HTML_STYLE = """
*{box-sizing:border-box}
body{margin:0;font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#1b2533;background:#f5f7fa}
header{padding:16px 24px;background:#1b2533;color:#fff}
header h1{margin:0;font-size:20px}
header p{margin:4px 0 0;color:#c6d0dd}
header a{color:#9cc3ff}
.stats{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}
.stat{background:#2b3a4f;border-radius:6px;padding:4px 10px;font-size:13px}
.stat b{font-size:15px}
.stat.err{background:#8e1f1f}
main{display:flex;min-height:calc(100vh - 120px)}
#map{flex:1;overflow:auto;padding:12px;background:#fff;border-right:1px solid #d8dee8}
#map{position:relative}
#map svg{display:block;height:auto}
.zoom{position:sticky;left:0;top:0;display:flex;gap:4px;margin-bottom:6px;z-index:2}
.zoom button{border:1px solid #c9d3e0;background:#fff;border-radius:6px;min-width:34px;padding:3px 8px;cursor:pointer;font:13px system-ui,sans-serif}
#panel{width:440px;max-width:100%;overflow:auto;padding:16px 20px;max-height:calc(100vh - 120px);position:sticky;top:0}
#panel h2{margin:0 0 4px;font-size:18px}
#panel h3{margin:18px 0 6px;font-size:14px}
table{border-collapse:collapse;width:100%;font-size:12.5px;margin:6px 0;background:#fff}
th,td{border:1px solid #d8dee8;padding:4px 6px;text-align:left;vertical-align:top}
th{background:#eef3fb}
code{font:12px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;background:#eef1f5;padding:1px 4px;border-radius:3px;overflow-wrap:anywhere}
.bad{color:#c62828}
pre.sql{font:12px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;background:#1b2533;color:#e6edf3;padding:10px;border-radius:6px;overflow:auto;white-space:pre}
.muted{color:#5b6b82}
ul.issues{list-style:none;padding:0;margin:8px 0}
ul.issues li{padding:6px 8px;border-radius:6px;margin-bottom:6px;background:#fff;border-left:4px solid #8aa0bd}
ul.issues li.error{border-color:#c62828;background:#fff4f4}
ul.issues li.warning{border-color:#d98200;background:#fff8ec}
.sev{font-size:11px;text-transform:uppercase;font-weight:700;color:#5b6b82;margin-right:4px}
li.error .sev{color:#c62828}
.ok{color:#2e7d32}
.tree{padding-left:18px}
.tree ul{padding-left:18px}
.hint{font-size:12.5px;color:#5b6b82}
[data-detail]{cursor:pointer}
[data-detail]:focus{outline:none}
.card:hover rect.body,.card:focus rect.body{stroke:#1b2533;stroke-width:2}
.edge:hover path.line,.edge:focus path.line{stroke-width:3}
svg.focus .card,svg.focus .edge{opacity:.25}
svg.focus .on{opacity:1}
.card.selected rect.body{stroke:#f0a000;stroke-width:3}
.edge.selected path.line{stroke-width:3.5}
button.back{border:1px solid #c9d3e0;background:#fff;border-radius:6px;padding:3px 10px;cursor:pointer;margin-bottom:10px}
@media (max-width:900px){main{flex-direction:column}#panel{width:auto;max-height:none;position:static}}
"""

HTML_SCRIPT = """
(function(){
  var svg=document.querySelector('#map svg'), panel=document.getElementById('panel'), map=document.getElementById('map');
  var natural=svg.viewBox.baseVal.width, zoom=1;
  function setZoom(z){zoom=Math.max(0.3,Math.min(2.5,z));svg.style.width=(natural*zoom)+'px';svg.removeAttribute('height');}
  function fit(){setZoom(Math.min(1,(map.clientWidth-24)/natural));}
  document.querySelectorAll('.zoom button').forEach(function(b){
    b.addEventListener('click',function(){var a=b.getAttribute('data-zoom');
      if(a==='in')setZoom(zoom*1.2);else if(a==='out')setZoom(zoom/1.2);else if(a==='fit')fit();else setZoom(1);});
  });
  setZoom(1);
  function show(id, el){
    panel.querySelectorAll('section').forEach(function(s){s.hidden=s.id!==id;});
    svg.querySelectorAll('.on,.selected').forEach(function(n){n.classList.remove('on','selected');});
    if(!el){svg.classList.remove('focus');return;}
    svg.classList.add('focus'); el.classList.add('on','selected');
    if(el.classList.contains('card')){
      svg.querySelectorAll('.edge').forEach(function(e){
        var ends=e.getAttribute('data-ends').split(' ');
        if(ends.indexOf(el.id)>=0){e.classList.add('on');ends.forEach(function(x){document.getElementById(x).classList.add('on');});}
      });
    } else {
      el.getAttribute('data-ends').split(' ').forEach(function(x){document.getElementById(x).classList.add('on');});
    }
    panel.scrollTop=0;
    if(window.innerWidth<900){panel.scrollIntoView({block:'start'});}
  }
  svg.querySelectorAll('[data-detail]').forEach(function(el){
    el.addEventListener('click',function(ev){ev.stopPropagation();show(el.getAttribute('data-detail'),el);});
    el.addEventListener('keydown',function(ev){if(ev.key==='Enter'||ev.key===' '){ev.preventDefault();show(el.getAttribute('data-detail'),el);}});
  });
  svg.addEventListener('click',function(){show('overview',null);});
  panel.addEventListener('click',function(ev){
    var t=ev.target.closest('[data-go]');
    if(t){ev.preventDefault();var el=document.getElementById(t.getAttribute('data-go'));if(el){show('d-'+el.id,el);el.scrollIntoView({block:'nearest',inline:'nearest'});}}
    if(ev.target.closest('button.back')){show('overview',null);}
  });
})();
"""


def render_html(result: dict, title: str = "SSRS report map", links: list[tuple[str, str]] | None = None) -> str:
    """One self-contained page: the map, an overview panel and a detail panel per report and per link."""
    lay = layout_map(result)
    nodes = lay["nodes"]
    for e in lay["edges"]:
        e["src_id"], e["dst_id"] = nodes[e["source"]]["id"], nodes[e["target"]]["id"]
    s = result["summary"]
    stats = [("report", s["reports"]), ("dataset", s["datasets"]), ("subreport link", s["subreport_links"]),
             ("drillthrough", s["drillthrough_links"]), ("error", s["errors"]), ("warning", s["warnings"])]
    stat_html = "".join(f'<span class="stat{" err" if label == "error" and n else ""}">'
                        f'<b>{n}</b> {_h(_plural(n, label).split(" ", 1)[1])}</span>' for label, n in stats)
    ids = {k: n["id"] for k, n in nodes.items() if not n["missing"]}
    tree = "".join(_tree_html(n, ids) for n in result["hierarchy"])
    sections = [f'<section id="overview"><h2>Overview</h2>'
                f'<p class="hint">Click a report to see its parameters, datasets and SQL. Click an arrow to see '
                f'exactly which parent field or parameter feeds each subreport parameter, and where the child uses it.</p>'
                f"<h3>Issues</h3>{_issue_list(result['issues'], with_report=True)}"
                f'<h3>Hierarchy</h3><ul class="tree">{tree}</ul></section>']
    back = '<button class="back" type="button">\u2190 Overview</button>'
    for key, n in nodes.items():
        if n["missing"]:
            body = (f"<h2>{_h(n['name'])}</h2><p>This report is linked to but its .rdl file was not in the "
                    f"scanned files, so its parameters and datasets are unknown.</p>")
        else:
            body = _report_detail(result["reports"][key], result["issues"])
        sections.append(f'<section id="d-{n["id"]}" hidden>{back}{body}</section>')
    for e in lay["edges"]:
        e["reports"] = result["reports"]
        sections.append(f'<section id="d-{e["id"]}" hidden>{back}{_link_detail(e)}</section>')
    svg = render_svg(result, interactive=True)
    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{_h(title)}</title>\n<style>{HTML_STYLE}</style>\n</head>\n<body>\n"
        f"<header><h1>{_h(title)}</h1>"
        f'<p>Generated by <a href="{REPO_URL}">ssrs-rdl-mapper</a> {_h(result["version"])} from '
        f"{_plural(s['reports'], 'report file')}."
        + "".join(f' \u00b7 <a href="{_h(url)}">{_h(label)}</a>' for label, url in (links or []))
        + "</p>"
        f'<div class="stats">{stat_html}</div></header>\n'
        '<main><div id="map"><div class="zoom" role="toolbar" aria-label="Zoom">'
        '<button type="button" data-zoom="out" aria-label="Zoom out">\u2212</button>'
        '<button type="button" data-zoom="in" aria-label="Zoom in">+</button>'
        '<button type="button" data-zoom="fit">Fit</button>'
        '<button type="button" data-zoom="reset">100%</button></div>\n'
        f'{svg}</div>\n<aside id="panel">\n' + "\n".join(sections) +
        f"\n</aside></main>\n<script>{HTML_SCRIPT}</script>\n</body>\n</html>\n"
    )


# --------------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Map SSRS reports to subreports, datasets and queries.")
    ap.add_argument("paths", nargs="+", type=Path, help=".rdl/.rsd/.rds files or folders (searched recursively)")
    ap.add_argument("--root", action="append", help="start the hierarchy at this report (repeatable)")
    ap.add_argument("--out", type=Path, help="write report-map.json/.md/.mmd/.svg/.html here instead of printing")
    ap.add_argument("--format", choices=["all", "json", "md", "mermaid", "svg", "html"], default="all")
    ap.add_argument("--diagram", choices=["full", "reports"], default="full",
                    help="'reports' leaves datasets out of the Mermaid diagram")
    ap.add_argument("--title", default="SSRS report map", help="page title for the HTML map")
    ap.add_argument("--link", action="append", default=[], metavar="LABEL=URL",
                    help="add a link to the HTML map's header, e.g. 'Performance traces=perf/' (repeatable)")
    ap.add_argument("--strict", action="store_true", help="exit 1 when any error is found")
    args = ap.parse_args(argv)

    for p in args.paths:
        if not p.exists():
            ap.error(f"{p} does not exist")
    links = []
    for item in args.link:
        label, sep, url = item.partition("=")
        if not sep or not label.strip() or not url.strip():
            ap.error(f"--link expects LABEL=URL, got {item!r}")
        links.append((label.strip(), url.strip()))
    result = build_map(args.paths, args.root)
    with_ds = args.diagram == "full"
    outputs = {
        "json": ("report-map.json", lambda: json.dumps(result, indent=2) + "\n"),
        "md": ("report-map.md", lambda: render_markdown(result, with_ds)),
        "mermaid": ("report-map.mmd", lambda: render_mermaid(result, with_ds)),
        "svg": ("report-map.svg", lambda: render_svg(result)),
        "html": ("report-map.html", lambda: render_html(result, args.title, links)),
    }
    chosen = list(outputs) if args.format == "all" else [args.format]
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        for key in chosen:
            name, make = outputs[key]
            (args.out / name).write_text(make(), encoding="utf-8")
        s = result["summary"]
        print(f"Mapped {s['reports']} reports: {s['errors']} errors, {s['warnings']} warnings -> {args.out}")
    else:
        sys.stdout.write("\n".join(outputs[k][1]() for k in chosen))
    return 1 if args.strict and result["summary"]["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
