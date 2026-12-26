#!/usr/bin/env python3
"""Map SSRS reports to their subreports, datasets, queries and parameter flow.

Reads a folder of .rdl report files (plus optional .rsd shared datasets and .rds
shared data sources), follows every Subreport item and drillthrough action, and
writes the result as JSON, Markdown and a Mermaid diagram.

Standard library only. Supports RDL 2005, 2008, 2010 and 2016 namespaces.

Usage:
    python rdl_map.py PATH [PATH ...] [--root NAME] [--out DIR]
                      [--format all|json|md|mermaid] [--diagram full|reports]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

TOOL_VERSION = "1.0.0"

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


# --------------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Map SSRS reports to subreports, datasets and queries.")
    ap.add_argument("paths", nargs="+", type=Path, help=".rdl/.rsd/.rds files or folders (searched recursively)")
    ap.add_argument("--root", action="append", help="start the hierarchy at this report (repeatable)")
    ap.add_argument("--out", type=Path, help="write report-map.json/.md/.mmd here instead of printing")
    ap.add_argument("--format", choices=["all", "json", "md", "mermaid"], default="all")
    ap.add_argument("--diagram", choices=["full", "reports"], default="full",
                    help="'reports' leaves datasets out of the Mermaid diagram")
    ap.add_argument("--strict", action="store_true", help="exit 1 when any error is found")
    args = ap.parse_args(argv)

    for p in args.paths:
        if not p.exists():
            ap.error(f"{p} does not exist")
    result = build_map(args.paths, args.root)
    with_ds = args.diagram == "full"
    outputs = {
        "json": ("report-map.json", lambda: json.dumps(result, indent=2) + "\n"),
        "md": ("report-map.md", lambda: render_markdown(result, with_ds)),
        "mermaid": ("report-map.mmd", lambda: render_mermaid(result, with_ds)),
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
