#!/usr/bin/env python3
"""Trace SSRS report executions the way an APM tool traces requests.

Reads rows exported from the ReportServer ExecutionLog3 view (CSV, JSON or JSON lines) and, with the
report map from ssrs-report-mapper, turns each execution into a trace: time before SSRS starts on the
request, data retrieval broken down by connection, dataset, shared dataset and subreport, processing and
rendering. Across executions it computes percentiles per report, phase, dataset, subreport and rendering
format, and writes JSON, Markdown, a static SVG waterfall and a single-file interactive HTML page.

ExecutionLog3 records durations, not start times inside a request, so the waterfall is reconstructed:
spans are placed in the order SSRS runs them and grouped by the phase SSRS counts their time in.

Standard library only. Python 3.11 or newer.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl

VERSION = "1.0.0"
TOOL = "ssrs-perf-trace"
REPO_URL = "https://github.com/amarmanthena/ssrs-rdl-mapper"
MAPPER = Path(__file__).resolve().parents[2] / "ssrs-report-mapper" / "scripts"

DOT = " \u00b7 "
PHASES = ("wait", "data", "processing", "rendering")
PHASE_LABEL = {"wait": "Before execution", "data": "Data retrieval", "processing": "Processing",
               "rendering": "Rendering"}
FORMAT_LABEL = {"RPL": "web viewer (RPL)", "PDF": "PDF", "EXCELOPENXML": "Excel", "WORDOPENXML": "Word",
                "CSV": "CSV", "XML": "XML", "IMAGE": "image", "MHTML": "MHTML", "HTML4.0": "HTML 4.0",
                "HTML5": "HTML5", "ATOM": "Atom", "PPTX": "PowerPoint"}

# Canonical column names, matched case-insensitively and with or without spaces or underscores.
COLUMNS = {
    "instancename": "instance", "itempath": "item_path", "username": "user", "executionid": "execution_id",
    "requesttype": "request_type", "format": "format", "parameters": "parameters", "itemaction": "item_action",
    "timestart": "start", "timeend": "end", "timedataretrieval": "data_ms", "timeprocessing": "processing_ms",
    "timerendering": "rendering_ms", "source": "source", "status": "status", "bytecount": "bytes",
    "rowcount": "rows", "additionalinfo": "additional_info",
}


class TraceError(Exception):
    """A log file that can't be read."""


# --------------------------------------------------------------------------- reading the log

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _int(value, default=0) -> int:
    if value is None:
        return default
    s = str(value).strip()
    if s == "" or s.upper() == "NULL":
        return default
    try:
        return int(float(s))
    except ValueError:
        return default


def _time(value) -> datetime | None:
    s = str(value or "").strip()
    if not s or s.upper() == "NULL":
        return None
    s = s.replace("T", " ").rstrip("Z")
    m = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:\.(\d+))?", s)
    if not m:
        return None
    frac = (m.group(2) or "0")[:6].ljust(6, "0")
    try:
        return datetime.fromisoformat(f"{m.group(1)}.{frac}")
    except ValueError:
        return None


def parse_additional_info(text) -> dict:
    """Read the AdditionalInfo property bag. Unknown elements are ignored."""
    out = {"connections": [], "scalability": {}, "memory_kb": {}, "external_images": {}}
    s = str(text or "").strip()
    if not s or s.upper() == "NULL":
        return out
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", s, re.I):
        raise TraceError("refusing AdditionalInfo that declares a DTD or entities")
    try:
        root = ET.fromstring(s)
    except ET.ParseError as exc:
        raise TraceError(f"AdditionalInfo is not well-formed XML ({exc})") from exc
    for el in root:
        name = _local(el.tag)
        if name == "ScalabilityTime":
            out["scalability"] = {_local(c.tag).lower(): _int(c.text) for c in el}
        elif name == "EstimatedMemoryUsageKB":
            out["memory_kb"] = {_local(c.tag).lower(): _int(c.text) for c in el}
        elif name == "ExternalImages":
            out["external_images"] = {_local(c.tag): _int(c.text) for c in el}
        elif name == "Connections":
            for conn in el:
                if _local(conn.tag) != "Connection":
                    continue
                entry = {"open_ms": 0, "data_source": None, "datasets": []}
                for c in conn:
                    cn = _local(c.tag)
                    if cn == "ConnectionOpenTime":
                        entry["open_ms"] = _int(c.text)
                    elif cn == "DataSource":
                        for d in c:
                            if _local(d.tag) == "Name":
                                entry["data_source"] = (d.text or "").strip() or None
                    elif cn == "DataSets":
                        for ds in c:
                            if _local(ds.tag) != "DataSet":
                                continue
                            vals = {_local(x.tag): (x.text or "").strip() for x in ds}
                            entry["datasets"].append({
                                "name": vals.get("Name") or "(unnamed)",
                                "rows": _int(vals.get("RowsRead")),
                                "ms": _int(vals.get("TotalTimeDataRetrieval")),
                                "execute_reader_ms": _int(vals.get("ExecuteReaderTime"), None),
                                "prepare_execute_ms": _int(vals.get("QueryPrepareAndExecutionTime"), None),
                                "reader_mapping_ms": _int(vals.get("DataReaderMappingTime"), None),
                            })
                out["connections"].append(entry)
    return out


def _canon(key: str) -> str | None:
    return COLUMNS.get(re.sub(r"[\s_]", "", str(key or "")).lower().lstrip("\ufeff"))


def read_rows(path: Path) -> list[dict]:
    """Return raw rows as dicts of canonical column name to value."""
    data = path.read_text(encoding="utf-8-sig")
    suffix = path.suffix.lower()
    if suffix == ".csv" or suffix == ".tsv":
        delim = "\t" if suffix == ".tsv" else ","
        raw = list(csv.DictReader(data.splitlines(keepends=True), delimiter=delim))
    elif suffix in (".json", ".jsonl", ".ndjson"):
        if suffix == ".json":
            obj = json.loads(data)
            raw = obj.get("rows", []) if isinstance(obj, dict) else obj
        else:
            raw = [json.loads(line) for line in data.splitlines() if line.strip()]
    else:
        raise TraceError(f"{path.name}: expected a .csv, .tsv, .json or .jsonl export of ExecutionLog3")
    rows = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        rows.append({c: v for k, v in item.items() if (c := _canon(k))})
    if raw and not any("item_path" in r for r in rows):
        raise TraceError(f"{path.name}: no ItemPath column, so this doesn't look like ExecutionLog3")
    return rows


def normalize(raw: dict, source_name: str, line: int, issues: list) -> dict | None:
    start, end = _time(raw.get("start")), _time(raw.get("end"))
    path = str(raw.get("item_path") or "").strip()
    if not path or start is None:
        issues.append({"severity": "warning", "report": None,
                       "message": f"{source_name} row {line}: skipped, no ItemPath or TimeStart"})
        return None
    try:
        info = parse_additional_info(raw.get("additional_info"))
    except TraceError as exc:
        issues.append({"severity": "warning", "report": None,
                       "message": f"{source_name} row {line}: {exc}; timings kept, dataset detail dropped"})
        info = parse_additional_info(None)
    data, proc, rend = (_int(raw.get(k)) for k in ("data_ms", "processing_ms", "rendering_ms"))
    elapsed = int(round((end - start).total_seconds() * 1000)) if end else data + proc + rend
    return {
        "item_path": path, "name": path.rstrip("/").rsplit("/", 1)[-1], "start": start,
        "execution_id": str(raw.get("execution_id") or "").strip(),
        "request_type": str(raw.get("request_type") or "").strip(),
        "format": str(raw.get("format") or "").strip(), "parameters": str(raw.get("parameters") or "").strip(),
        "item_action": str(raw.get("item_action") or "").strip(), "source": str(raw.get("source") or "").strip(),
        "status": str(raw.get("status") or "").strip() or "rsSuccess",
        "instance": str(raw.get("instance") or "").strip(), "user": str(raw.get("user") or "").strip(),
        "data_ms": data, "processing_ms": proc, "rendering_ms": rend, "elapsed_ms": max(0, elapsed),
        "bytes": _int(raw.get("bytes")), "rows": _int(raw.get("rows")), "info": info,
    }


# --------------------------------------------------------------------------- the report map

def load_map(map_path: Path | None, reports_dir: Path | None) -> dict | None:
    if map_path:
        return json.loads(map_path.read_text(encoding="utf-8"))
    if reports_dir:
        sys.path.insert(0, str(MAPPER))
        try:
            import rdl_map  # noqa: WPS433 (sibling skill, imported only when asked)
        except ImportError as exc:
            raise TraceError("--reports needs the ssrs-report-mapper skill beside this one; "
                             "run it yourself and pass --map report-map.json instead") from exc
        return rdl_map.build_map([reports_dir])
    return None


def _key(name: str | None) -> str:
    return (name or "").strip().rstrip("/").rsplit("/", 1)[-1].lower()


class ReportIndex:
    """Looks up reports, shared datasets and subreport trees in the mapper's output."""

    def __init__(self, report_map: dict | None):
        self.map = report_map or {}
        self.reports = {_key(k): v for k, v in (self.map.get("reports") or {}).items()}
        self.shared = {_key(k): v for k, v in (self.map.get("shared_datasets") or {}).items()}
        self.issues = self.map.get("issues") or []
        self._trees: dict[str, dict] = {}

    def report(self, name: str) -> dict | None:
        return self.reports.get(_key(name))

    def tree(self, name: str) -> dict:
        """Subreport tree under a report: node = {report, item, path, datasets, children}."""
        k = _key(name)
        if k not in self._trees:
            self._trees[k] = self._build(name, None, "", ())
        return self._trees[k]

    def _build(self, name: str, item: str | None, path: str, seen: tuple) -> dict:
        rpt = self.report(name)
        node = {"report": rpt["name"] if rpt else name, "item": item, "path": path, "found": rpt is not None,
                "datasets": [d["name"] for d in (rpt or {}).get("datasets", [])], "children": []}
        if not rpt or _key(name) in seen or len(seen) > 25:
            return node
        for link in rpt.get("links", []):
            if link.get("type") != "subreport":
                continue
            target = link.get("resolved_report") or link.get("target")
            child_path = f"{path}/{link['item']}" if path else link["item"]
            node["children"].append(self._build(target, link["item"], child_path, seen + (_key(name),)))
        return node

    def map_issues_for(self, report: str, item: str) -> list[str]:
        return [i["message"] for i in self.issues
                if _key(i.get("report")) == _key(report) and f"'{item}'" in i.get("message", "")]

    def dataset_detail(self, report: str, ds_name: str) -> dict:
        for ds in (self.report(report) or {}).get("datasets", []):
            if ds["name"].lower() == ds_name.lower():
                what = ds.get("command_text") if ds.get("command_type") == "StoredProcedure" else None
                return {"command_type": ds.get("command_type"), "procedure": what,
                        "objects": ds.get("objects") or [], "data_source": ds.get("data_source"),
                        "shared_reference": ds.get("reference") if ds.get("kind") == "shared" else None}
        return {}

    def shared_alias(self, report: str, shared_name: str) -> str | None:
        """The report dataset that points at a shared dataset, e.g. dsRegions for RegionList."""
        for ds in (self.report(report) or {}).get("datasets", []):
            if ds.get("kind") == "shared" and _key(ds.get("reference")) == _key(shared_name):
                return ds["name"]
        return None


def _owners(tree: dict) -> tuple[dict, set]:
    """Dataset name (lower) -> the shallowest tree node that defines it, plus names defined twice."""
    owners, dupes, queue = {}, set(), [tree]
    while queue:
        node = queue.pop(0)
        for ds in node["datasets"]:
            k = ds.lower()
            if k in owners:
                dupes.add(k)
            else:
                owners[k] = node
        queue.extend(node["children"])
    return owners, dupes


# --------------------------------------------------------------------------- statistics

def pct(values, p: float):
    """Nearest-rank percentile, or None for an empty list."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    k = max(0, math.ceil(p / 100 * len(vals)) - 1)
    return vals[k]


def dist(values) -> dict:
    vals = [v for v in values if v is not None]
    if not vals:
        return {"n": 0, "avg": None, "p50": None, "p90": None, "p95": None, "p99": None, "max": None}
    return {"n": len(vals), "avg": round(sum(vals) / len(vals)), "p50": pct(vals, 50), "p90": pct(vals, 90),
            "p95": pct(vals, 95), "p99": pct(vals, 99), "max": max(vals)}


def fmt_ms(ms) -> str:
    if ms is None:
        return "-"
    if ms >= 60_000:
        return f"{ms / 60_000:.1f} min"
    if ms >= 1000:
        return f"{ms / 1000:.2f} s" if ms < 10_000 else f"{ms / 1000:.1f} s"
    return f"{int(ms)} ms"


def fmt_bytes(n) -> str:
    if not n:
        return "-"
    for unit, size in (("MB", 1_048_576), ("KB", 1024)):
        if n >= size:
            return f"{n / size:.1f} {unit}"
    return f"{n} B"


def fmt_label(fmt: str) -> str:
    return FORMAT_LABEL.get(fmt.upper(), fmt) if fmt else "no format"


# --------------------------------------------------------------------------- traces

class SpanBuilder:
    def __init__(self):
        self.spans: list[dict] = []

    def add(self, parent, kind, label, start, ms, **extra) -> str:
        sid = f"s{len(self.spans)}"
        depth = 0 if parent is None else self.get(parent)["depth"] + 1
        span = {"id": sid, "parent": parent, "depth": depth, "kind": kind, "label": label,
                "start_ms": int(start), "ms": int(ms)}
        span.update({k: v for k, v in extra.items() if v not in (None, [], {})})
        self.spans.append(span)
        return sid

    def get(self, sid):
        return self.spans[int(sid[1:])]


def build_trace(ex: dict, index: ReportIndex, issues: list) -> None:
    """Fill ex['spans'], ex['dataset_runs'] and ex['subreport_runs'] for one execution."""
    row = ex["row"]
    report = ex["report"]
    tree = index.tree(report)
    owners, _dupes = _owners(tree)
    sb = SpanBuilder()
    total = ex["total_ms"]
    wait = ex["wait_ms"]
    root = sb.add(None, "request", report, 0, total, status=row["status"])
    if wait:
        sb.add(root, "wait", PHASE_LABEL["wait"], 0, wait,
               note="Elapsed time not counted as data, processing or rendering: queueing, sign-in, "
                    "loading the report definition, or a report server starting up.")

    # Which tree node each logged dataset run belongs to.
    main_runs, sub_runs, stray = [], defaultdict(list), []
    for c_i, conn in enumerate(row["info"]["connections"]):
        for ds in conn["datasets"]:
            node = owners.get(ds["name"].lower()) if index.reports else tree
            run = dict(ds, connection=c_i)
            if node is None:
                stray.append(run)
            elif node["item"] is None:
                main_runs.append(run)
            else:
                sub_runs[node["path"]].append(run)
    ex["dataset_runs"] = [{"report": report, "path": "", "dataset": r["name"], "ms": r["ms"], "rows": r["rows"]}
                          for r in main_runs]

    data_start = wait
    data_id = None
    if ex["data_ms"] or row["info"]["connections"] or ex["shared_rows"]:
        data_id = sb.add(root, "data", PHASE_LABEL["data"], data_start, ex["data_ms"])
    cursor_end = data_start
    if data_id:
        # Main report datasets: connections open in parallel, each one's datasets run in order.
        conns = defaultdict(list)
        for r in main_runs:
            conns[r["connection"]].append(r)
        for c_i in sorted(conns):
            conn = row["info"]["connections"][c_i]
            t = data_start
            source = conn["data_source"]
            if conn["open_ms"]:
                if not source:
                    source = index.dataset_detail(report, conns[c_i][0]["name"]).get("data_source")
                sb.add(data_id, "connect", f"Open connection{f' to {source}' if source else ''}", t, conn["open_ms"])
                t += conn["open_ms"]
            for r in conns[c_i]:
                detail = index.dataset_detail(report, r["name"])
                sb.add(data_id, "dataset", r["name"], t, r["ms"], report=report, rows=r["rows"],
                       execute_reader_ms=r.get("execute_reader_ms"), prepare_execute_ms=r.get("prepare_execute_ms"),
                       procedure=detail.get("procedure"), objects=detail.get("objects"))
                t += r["ms"]
            cursor_end = max(cursor_end, t)
        # Shared datasets log their own rows under the same ExecutionId.
        for s in ex["shared_rows"]:
            alias = index.shared_alias(report, s["name"])
            label = f"{alias} \u2190 {s['name']}" if alias else s["name"]
            offset = max(0, min(total, int((s["start"] - row["start"]).total_seconds() * 1000)))
            ms = s["data_ms"] or s["elapsed_ms"]
            sb.add(data_id, "shared", label, max(data_start, offset), ms,
                   note=f"shared dataset, served from {s['source'].lower() or 'unknown source'}", source=s["source"])
            ex["dataset_runs"].append({"report": report, "path": "", "dataset": alias or s["name"],
                                       "ms": ms, "rows": s["rows"], "shared": s["name"], "source": s["source"]})
        # Subreports: grouped where SSRS counts their time (data retrieval), one after another.
        cursor = cursor_end
        ex["subreport_runs"] = []
        for child in tree["children"]:
            cursor = _subreport_span(sb, data_id, child, cursor, sub_runs, ex, index)
        for r in stray:
            sb.add(data_id, "dataset", f"{r['name']} (not in the report map)", cursor, r["ms"], rows=r["rows"],
                   unmapped=True)
            ex["dataset_runs"].append({"report": None, "path": "?", "dataset": r["name"], "ms": r["ms"],
                                       "rows": r["rows"]})
            cursor += r["ms"]
    else:
        ex["subreport_runs"] = []
        for child in tree["children"]:
            _subreport_markers(sb, root, child, wait, ex, index)

    t = wait + ex["data_ms"]
    if ex["processing_ms"]:
        proc_id = sb.add(root, "processing", PHASE_LABEL["processing"], t, ex["processing_ms"])
        scal = row["info"]["scalability"].get("processing", 0)
        if scal:
            sb.add(proc_id, "scalability", "Memory pressure (processing)", t + ex["processing_ms"] - scal, scal,
                   note="Time SSRS spent reacting to memory pressure while grouping, sorting and aggregating.")
        t += ex["processing_ms"]
    if ex["rendering_ms"]:
        size = fmt_bytes(row["bytes"])
        label = f"{PHASE_LABEL['rendering']} \u00b7 {fmt_label(row['format'])}"
        rend_id = sb.add(root, "rendering", label, t, ex["rendering_ms"],
                         note=f"output {size}" if row["bytes"] else None)
        scal = row["info"]["scalability"].get("pagination", 0)
        if scal:
            sb.add(rend_id, "scalability", "Memory pressure (pagination)", t + ex["rendering_ms"] - scal, scal)
    ex["spans"] = sb.spans


def _subreport_label(node: dict) -> str:
    return f"{node['item']} \u2192 {node['report']}"


def _subreport_span(sb, parent, node, cursor, sub_runs, ex, index) -> int:
    runs = sub_runs.get(node["path"], [])
    by_ds = defaultdict(list)
    for r in runs:
        by_ds[r["name"]].append(r)
    instances = max((len(v) for v in by_ds.values()), default=0)
    own_ms = sum(r["ms"] for r in runs)
    note = None
    if not node["found"]:
        note = "report not in the map"
    elif not node["datasets"]:
        note = "no datasets, so the log can't separate its time; it is inside Processing"
    elif not runs:
        note = "no runs logged in this execution"
    sid = sb.add(parent, "subreport", _subreport_label(node), cursor, 0, report=node["report"], path=node["path"],
                 instances=instances, note=note, missing=not runs and bool(node["datasets"]))
    start = cursor
    for name in node["datasets"]:
        group = by_ds.get(name, [])
        if not group:
            continue
        ms = sum(r["ms"] for r in group)
        times = [r["ms"] for r in group]
        detail = index.dataset_detail(node["report"], name)
        sb.add(sid, "runs", f"{name} \u00d7{len(group)}" if len(group) > 1 else name, cursor, ms,
               report=node["report"], runs=len(group), rows=sum(r["rows"] for r in group),
               p50_ms=pct(times, 50), max_ms=max(times), run_ms=times[:500], procedure=detail.get("procedure"),
               objects=detail.get("objects"))
        cursor += ms
        for r in group:
            ex["dataset_runs"].append({"report": node["report"], "path": node["path"], "dataset": name,
                                       "ms": r["ms"], "rows": r["rows"]})
    for child in node["children"]:
        cursor = _subreport_span(sb, sid, child, cursor, sub_runs, ex, index)
    span = sb.get(sid)
    span["ms"] = cursor - start
    ex["subreport_runs"].append({"path": node["path"], "item": node["item"], "report": node["report"],
                                 "instances": instances, "own_ms": own_ms, "ms": cursor - start,
                                 "has_datasets": bool(node["datasets"]), "found": node["found"]})
    return cursor


def _subreport_markers(sb, parent, node, at, ex, index) -> None:
    note = ("no datasets, so the log can't separate its time; it is inside Processing" if not node["datasets"]
            else "no data retrieved in this request")
    sid = sb.add(parent, "subreport", _subreport_label(node), at, 0, report=node["report"], path=node["path"],
                 note=note)
    ex["subreport_runs"].append({"path": node["path"], "item": node["item"], "report": node["report"],
                                 "instances": 0, "own_ms": 0, "ms": 0, "has_datasets": bool(node["datasets"]),
                                 "found": node["found"]})
    for child in node["children"]:
        _subreport_markers(sb, sid, child, at, ex, index)


# --------------------------------------------------------------------------- grouping rows into executions

def group_executions(rows: list[dict], index: ReportIndex, issues: list) -> tuple[list, list]:
    rows = sorted(rows, key=lambda r: (r["start"], r["item_path"]))
    have_map = bool(index.reports)
    reports, shared = [], []
    for r in rows:
        is_shared = (index.shared.get(_key(r["name"])) is not None
                     or (not index.report(r["name"]) and r["item_action"].lower() == "execute" and not r["format"]))
        (shared if is_shared else reports).append(r)

    executions, last_by_id = [], {}
    unknown = set()
    for r in reports:
        prev = last_by_id.get((r["execution_id"], _key(r["name"])))
        if r["source"].lower() == "session" and prev is not None:
            prev["follow_ups"].append({"start": r["start"].isoformat(sep=" ", timespec="milliseconds"),
                                       "item_action": r["item_action"], "format": r["format"],
                                       "processing_ms": r["processing_ms"], "rendering_ms": r["rendering_ms"],
                                       "total_ms": max(r["elapsed_ms"], r["processing_ms"] + r["rendering_ms"]),
                                       "status": r["status"], "bytes": r["bytes"]})
            continue
        rpt = index.report(r["name"])
        if have_map and rpt is None and r["name"] not in unknown:
            unknown.add(r["name"])
            issues.append({"severity": "warning", "report": r["name"],
                           "message": f"'{r['item_path']}' is in the log but not in the report map, so its datasets "
                                      f"and subreports can't be attributed"})
        phase_sum = r["data_ms"] + r["processing_ms"] + r["rendering_ms"]
        total = max(r["elapsed_ms"], phase_sum)
        ex = {"row": r, "report": rpt["name"] if rpt else r["name"], "total_ms": total,
              "wait_ms": total - phase_sum, "data_ms": r["data_ms"], "processing_ms": r["processing_ms"],
              "rendering_ms": r["rendering_ms"], "follow_ups": [], "shared_rows": []}
        executions.append(ex)
        if r["execution_id"]:
            last_by_id[(r["execution_id"], _key(r["name"]))] = ex

    by_id = defaultdict(list)
    for ex in executions:
        if ex["row"]["execution_id"]:
            by_id[ex["row"]["execution_id"]].append(ex)
    standalone = []
    for s in shared:
        host = None
        for ex in by_id.get(s["execution_id"], []):
            r = ex["row"]
            if (r["start"] - _seconds(1)) <= s["start"] <= r["start"] + _seconds(max(1, ex["total_ms"] / 1000)):
                host = ex
                break
        (host["shared_rows"] if host else standalone).append(s)
    return executions, shared


def _seconds(n: float) -> timedelta:
    return timedelta(seconds=n)


# --------------------------------------------------------------------------- aggregation

def aggregate(executions: list[dict], shared_rows: list[dict], index: ReportIndex, issues: list) -> dict:
    by_report = defaultdict(list)
    for ex in executions:
        by_report[ex["report"]].append(ex)
    reports = {}
    for name in sorted(by_report, key=lambda n: (-len(by_report[n]), n.lower())):
        exs = by_report[name]
        reports[name] = _report_stats(name, exs, index)
    for st in reports.values():
        for d in st["drillthroughs"]:
            target = next((v for k, v in reports.items() if _key(k) == _key(d["report"])), None)
            d["executions"] = target["executions"] if target else 0
            d["p95_ms"] = target["duration"]["p95"] if target else None
    first_day = _first_of_day(executions)
    insights = []
    for name, st in reports.items():
        insights.extend(_insights(name, st, by_report[name], index, first_day))
    shared = {}
    groups = defaultdict(list)
    for s in shared_rows:
        groups[s["name"]].append(s)
    for name in sorted(groups, key=str.lower):
        g = groups[name]
        src = defaultdict(int)
        for s in g:
            src[s["source"] or "unknown"] += 1
        shared[name] = {"runs": len(g), "by_source": dict(sorted(src.items())),
                        "ms": dist([s["data_ms"] or s["elapsed_ms"] for s in g])}
    return {"reports": reports, "shared_datasets": shared, "insights": insights}


def _first_of_day(executions) -> set:
    seen, first = set(), set()
    for ex in sorted(executions, key=lambda e: e["row"]["start"]):
        d = ex["row"]["start"].date()
        if d not in seen:
            seen.add(d)
            first.add(id(ex))
    return first


def _report_stats(name: str, exs: list[dict], index: ReportIndex) -> dict:
    ok = [e for e in exs if e["row"]["status"] == "rsSuccess"]
    src, statuses, req = defaultdict(int), defaultdict(int), defaultdict(int)
    for e in exs:
        src[e["row"]["source"] or "unknown"] += 1
        statuses[e["row"]["status"]] += 1
        req[e["row"]["request_type"] or "unknown"] += 1
    totals = {p: sum(e[f"{p}_ms"] for e in exs) for p in PHASES}
    grand = sum(totals.values()) or 1
    phases = {p: dict(dist([e[f"{p}_ms"] for e in exs]), share=round(totals[p] / grand, 3)) for p in PHASES}

    data_total = totals["data"] or 1
    ds_groups = defaultdict(list)
    for e in exs:
        for run in e.get("dataset_runs", []):
            ds_groups[(run["path"], run["dataset"], run["report"])].append((id(e), run))
    datasets = []
    for (path, ds, rpt), runs in ds_groups.items():
        times = [r["ms"] for _, r in runs]
        execs = len({i for i, _ in runs})
        detail = index.dataset_detail(rpt, ds) if rpt else {}
        datasets.append({
            "dataset": ds, "report": rpt, "path": path, "runs": len(runs), "executions": execs,
            "runs_per_execution": round(len(runs) / execs, 1) if execs else 0,
            "ms": dist(times), "total_ms": sum(times), "share_of_data": round(sum(times) / data_total, 3),
            "rows_avg": round(sum(r["rows"] for _, r in runs) / len(runs)) if runs else 0,
            "procedure": detail.get("procedure"), "objects": detail.get("objects") or [],
            "shared": next((r.get("shared") for _, r in runs if r.get("shared")), None),
        })
    datasets.sort(key=lambda d: (-d["total_ms"], d["path"], d["dataset"].lower()))

    sub_groups = defaultdict(list)
    for e in exs:
        for s in e.get("subreport_runs", []):
            sub_groups[s["path"]].append(s)
    subreports = []
    for path in sorted(sub_groups):
        g = sub_groups[path]
        ran = [s for s in g if s["instances"] > 0]
        first = g[0]
        status = ("not in map" if not first["found"] else "no datasets" if not first["has_datasets"]
                  else "never ran" if not ran else "ran")
        subreports.append({
            "path": path, "item": first["item"], "report": first["report"], "depth": path.count("/"),
            "status": status, "executions_ran": len(ran),
            "instances": dist([s["instances"] for s in ran]),
            "ms_per_execution": dist([s["ms"] for s in ran]),
            "share_of_data": round(sum(s["ms"] for s in ran) / data_total, 3),
            "map_issues": index.map_issues_for(_parent_report(index, name, path), first["item"]),
        })

    drill = []
    for link in (index.report(name) or {}).get("links", []):
        if link.get("type") == "drillthrough":
            drill.append({"item": link["item"], "report": link.get("resolved_report") or link.get("target")})
    fmt_groups = defaultdict(list)
    for e in ok:
        if e["rendering_ms"]:
            fmt_groups[e["row"]["format"]].append(e)
    rendering = [{"format": f, "label": fmt_label(f), "n": len(g), "ms": dist([e["rendering_ms"] for e in g]),
                  "bytes_avg": round(sum(e["row"]["bytes"] for e in g) / len(g))}
                 for f, g in sorted(fmt_groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))]

    days = defaultdict(list)
    for e in exs:
        days[e["row"]["start"].date().isoformat()].append(e["total_ms"])
    timeline = [{"day": d, "n": len(v), "p50": pct(v, 50), "p95": pct(v, 95)} for d, v in sorted(days.items())]
    slowest = sorted(exs, key=lambda e: (-e["total_ms"], e["row"]["start"]))[:10]
    follow = [f for e in exs for f in e["follow_ups"]]
    return {
        "executions": len(exs), "errors": len(exs) - len(ok), "error_rate": round((len(exs) - len(ok)) / len(exs), 3),
        "statuses": dict(sorted(statuses.items())), "by_source": dict(sorted(src.items())),
        "by_request_type": dict(sorted(req.items())), "duration": dist([e["total_ms"] for e in exs]),
        "duration_ok": dist([e["total_ms"] for e in ok]), "phases": phases, "datasets": datasets,
        "subreports": subreports, "drillthroughs": drill, "rendering": rendering, "timeline": timeline,
        "follow_ups": {"n": len(follow), "ms": dist([f["total_ms"] for f in follow])},
        "slowest": [e["id"] for e in slowest],
    }


def _parent_report(index: ReportIndex, root: str, path: str) -> str:
    node = index.tree(root)
    for item in path.split("/")[:-1]:
        node = next((c for c in node["children"] if c["item"] == item), node)
    return node["report"]


def _pct_text(x: float) -> str:
    return f"{round(x * 100)}%"


def _insights(name, st, exs, index, first_day) -> list[dict]:
    out = []
    n = st["executions"]

    def add(severity, kind, message):
        out.append({"report": name, "severity": severity, "kind": kind, "message": message})

    for sub in st["subreports"]:
        inst = sub["instances"]
        if sub["status"] == "ran" and (inst["avg"] or 0) >= 10 and sub["share_of_data"] >= 0.3:
            ds = next((d for d in st["datasets"] if d["path"] == sub["path"]), None)
            add("warning", "subreport_per_row",
                f"{sub['item']} runs {sub['report']} {inst['avg']} times per execution on average (up to "
                f"{inst['max']}), once per row of its parent, and those runs take "
                f"{_pct_text(sub['share_of_data'])} of data retrieval time"
                + (f" ({ds['dataset']} p50 {fmt_ms(ds['ms']['p50'])} per run)" if ds else "")
                + ". One query in the parent report, grouped the same way, would replace them.")
        if sub["status"] == "never ran" and n >= 3:
            why = sub["map_issues"]
            add("error" if why else "warning", "subreport_never_ran",
                f"{sub['item']} ({sub['report']}) never retrieved data in {n} executions."
                + (f" The report map says: {why[0]}, so SSRS most likely shows an error in its place."
                   if why else " Check whether it is hidden, or failing before its query runs."))
    ok = [r for r in st["rendering"] if r["n"] >= 3 and r["ms"]["p95"]]
    if len(ok) >= 2:
        fast = min(ok, key=lambda r: r["ms"]["p95"])
        for r in ok:
            if r is not fast and r["ms"]["p95"] >= 1000 and r["ms"]["p95"] >= 3 * fast["ms"]["p95"]:
                add("info", "rendering_format",
                    f"{r['label']} rendering is p95 {fmt_ms(r['ms']['p95'])}, against "
                    f"{fmt_ms(fast['ms']['p95'])} for {fast['label']} ({r['n']} and {fast['n']} executions).")
    waits = [e for e in exs if e["wait_ms"] >= 1000]
    if waits:
        firsts = sum(1 for e in waits if id(e) in first_day)
        add("info", "wait_before_execution",
            f"{len(waits)} of {n} executions waited over 1 s before SSRS started on them (up to "
            f"{fmt_ms(max(e['wait_ms'] for e in waits))})"
            + (f", and {firsts} of those were the first request of the day, which usually points to the "
               f"report server starting up after a recycle." if firsts else "."))
    scal = [e for e in exs if any(e["row"]["info"]["scalability"].values())]
    if scal:
        add("info", "memory_pressure",
            f"{len(scal)} executions spent time on memory pressure (ScalabilityTime above 0), up to "
            f"{fmt_ms(max(sum(e['row']['info']['scalability'].values()) for e in scal))}.")
    for d in st["datasets"]:
        p50, mx = d["ms"]["p50"], d["ms"]["max"]
        if d["runs"] >= 10 and p50 and mx >= 500 and mx >= 10 * p50:
            add("info", "dataset_outlier",
                f"The slowest {d['dataset']} run took {fmt_ms(mx)} against a median of {fmt_ms(p50)}. "
                f"A plan built for unusual parameter values is a common cause.")
    if st["errors"]:
        codes = ", ".join(f"{k} \u00d7{v}" for k, v in st["statuses"].items() if k != "rsSuccess")
        add("warning", "errors", f"{st['errors']} of {n} executions failed ({codes}).")
    return out


# --------------------------------------------------------------------------- top level

def build_result(log_paths: list[Path], report_map: dict | None, only: list[str] | None = None) -> dict:
    issues: list[dict] = []
    index = ReportIndex(report_map)
    if not index.reports:
        issues.append({"severity": "warning", "report": None,
                       "message": "no report map given, so subreport datasets can't be told apart from the "
                                  "main report's; pass --map or --reports"})
    rows, sources = [], []
    for p in log_paths:
        raw = read_rows(p)
        sources.append({"file": p.name, "rows": len(raw)})
        for i, r in enumerate(raw, start=2):
            n = normalize(r, p.name, i, issues)
            if n:
                rows.append(n)
    if only:
        wanted = {_key(o) for o in only}
        keep_ids = {r["execution_id"] for r in rows if _key(r["name"]) in wanted}
        rows = [r for r in rows if _key(r["name"]) in wanted or r["execution_id"] in keep_ids]
    executions, shared_rows = group_executions(rows, index, issues)
    for i, ex in enumerate(executions, start=1):
        ex["id"] = f"e{i:03d}"
        build_trace(ex, index, issues)
    stats = aggregate(executions, shared_rows, index, issues)
    starts = [r["start"] for r in rows]
    users = {r["user"] for r in rows if r["user"]}
    return {
        "tool": TOOL, "version": VERSION,
        "summary": {
            "log_rows": len(rows), "executions": len(executions), "reports": len(stats["reports"]),
            "follow_up_requests": sum(len(e["follow_ups"]) for e in executions),
            "shared_dataset_rows": len(shared_rows),
            "errors": sum(1 for e in executions if e["row"]["status"] != "rsSuccess"),
            "users": len(users),
            "from": min(starts).isoformat(sep=" ", timespec="seconds") if starts else None,
            "to": max(starts).isoformat(sep=" ", timespec="seconds") if starts else None,
            "report_map": bool(index.reports),
        },
        "sources": sources,
        "reports": stats["reports"],
        "shared_datasets": stats["shared_datasets"],
        "insights": stats["insights"],
        "issues": issues,
        "executions": [_execution_out(e) for e in executions],
    }


def _execution_out(ex: dict) -> dict:
    r = ex["row"]
    return {
        "id": ex["id"], "execution_id": r["execution_id"], "report": ex["report"], "item_path": r["item_path"],
        "start": r["start"].isoformat(sep=" ", timespec="milliseconds"), "request_type": r["request_type"],
        "item_action": r["item_action"], "format": r["format"], "source": r["source"], "status": r["status"],
        "instance": r["instance"], "parameters": dict(parse_qsl(r["parameters"], keep_blank_values=True)),
        "total_ms": ex["total_ms"], "wait_ms": ex["wait_ms"], "data_ms": ex["data_ms"],
        "processing_ms": ex["processing_ms"], "rendering_ms": ex["rendering_ms"], "bytes": r["bytes"],
        "rows": r["rows"], "scalability_ms": r["info"]["scalability"], "memory_kb": r["info"]["memory_kb"],
        "follow_ups": ex["follow_ups"], "spans": ex["spans"],
    }


# --------------------------------------------------------------------------- JSON

def render_json(result: dict) -> str:
    """Indented JSON with lists of plain numbers kept on one line, so run timings stay readable."""
    text = json.dumps(result, indent=1)
    return re.sub(r"\[\s+(-?\d+(?:\s*,\s+-?\d+)*)\s+\]",
                  lambda m: "[" + ", ".join(m.group(1).replace(",", " ").split()) + "]", text) + "\n"


# --------------------------------------------------------------------------- Markdown

def _md(text) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ")


def text_waterfall(ex: dict, width: int = 40) -> list[str]:
    total = ex["total_ms"] or 1
    lines = []
    for s in ex["spans"]:
        a = int(s["start_ms"] / total * width)
        b = max(a + (1 if s["ms"] else 0), int((s["start_ms"] + s["ms"]) / total * width))
        bar = " " * a + "\u2588" * (b - a) + " " * (width - b)
        label = ("  " * s["depth"] + s["label"])[:44]
        lines.append(f"{label:<44} |{bar}| {fmt_ms(s['ms']) if s['ms'] else s.get('note', '')}")
    return lines


def render_markdown(result: dict) -> str:
    s = result["summary"]
    out = ["# SSRS performance traces", "",
           f"{s['executions']} executions of {s['reports']} reports from {s['log_rows']} log rows, "
           f"{s['from']} to {s['to']}. {s['follow_up_requests']} follow-up page requests and "
           f"{s['shared_dataset_rows']} shared dataset runs are folded into the executions they belong to.", ""]
    if result["insights"]:
        out += ["## What stands out", ""]
        out += [f"- **{i['severity']}** ({_md(i['report'])}): {_md(i['message'])}" for i in result["insights"]]
        out.append("")
    if result["issues"]:
        out += ["## Issues reading the log", ""] + [f"- {i['severity']}: {_md(i['message'])}"
                                                     for i in result["issues"]] + [""]
    by_id = {e["id"]: e for e in result["executions"]}
    for name, st in result["reports"].items():
        d = st["duration"]
        out += [f"## {_md(name)}", "",
                f"{st['executions']} executions, {st['errors']} failed. Duration p50 {fmt_ms(d['p50'])}, "
                f"p95 {fmt_ms(d['p95'])}, p99 {fmt_ms(d['p99'])}, max {fmt_ms(d['max'])}.", "",
                "| Phase | Share of time | p50 | p95 | max |", "|---|---|---|---|---|"]
        for p in PHASES:
            ph = st["phases"][p]
            out.append(f"| {PHASE_LABEL[p]} | {_pct_text(ph['share'])} | {fmt_ms(ph['p50'])} | "
                       f"{fmt_ms(ph['p95'])} | {fmt_ms(ph['max'])} |")
        if st["datasets"]:
            out += ["", "| Dataset | Runs in | Runs per execution | p50 per run | p95 per run | Share of data time |",
                    "|---|---|---|---|---|---|"]
            for ds in st["datasets"]:
                where = f"{ds['report']} via {ds['path']}" if ds["path"] else (ds["report"] or "unmapped")
                out.append(f"| {_md(ds['dataset'])} | {_md(where)} | {ds['runs_per_execution']} | "
                           f"{fmt_ms(ds['ms']['p50'])} | {fmt_ms(ds['ms']['p95'])} | {_pct_text(ds['share_of_data'])} |")
        if st["subreports"]:
            out += ["", "| Subreport | Report | Status | Runs per execution (avg / max) | p95 per execution |",
                    "|---|---|---|---|---|"]
            for sub in st["subreports"]:
                inst = sub["instances"]
                runs = f"{inst['avg']} / {inst['max']}" if inst["n"] else "-"
                out.append(f"| {_md(sub['path'])} | {_md(sub['report'])} | {sub['status']} | {runs} | "
                           f"{fmt_ms(sub['ms_per_execution']['p95'])} |")
        for dt in st["drillthroughs"]:
            out += ["", f"Drillthrough {_md(dt['item'])} opens {_md(dt['report'])} as its own request: "
                        f"{dt['executions']} executions, p95 {fmt_ms(dt['p95_ms'])}."]
        if st["rendering"]:
            out += ["", "| Rendering format | Executions | p50 | p95 | Average size |", "|---|---|---|---|---|"]
            for r in st["rendering"]:
                out.append(f"| {_md(r['label'])} | {r['n']} | {fmt_ms(r['ms']['p50'])} | {fmt_ms(r['ms']['p95'])} | "
                           f"{fmt_bytes(r['bytes_avg'])} |")
        if st["slowest"]:
            ex = by_id[st["slowest"][0]]
            out += ["", f"Slowest execution: {ex['id']}, {ex['start']}, {fmt_label(ex['format'])}, "
                        f"{fmt_ms(ex['total_ms'])}, {ex['status']}.", "", "```"] + text_waterfall(ex) + ["```"]
        out.append("")
    return "\n".join(out).rstrip() + "\n"


# --------------------------------------------------------------------------- SVG and HTML

COLORS = {"request": "#334155", "wait": "#94a3b8", "data": "#3b82f6", "connect": "#93c5fd", "dataset": "#2563eb",
          "shared": "#0891b2", "subreport": "#f59e0b", "runs": "#d97706", "processing": "#8b5cf6",
          "scalability": "#c026d3", "rendering": "#10b981"}
PHASE_COLORS = {"wait": COLORS["wait"], "data": COLORS["data"], "processing": COLORS["processing"],
                "rendering": COLORS["rendering"]}


def _h(text) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def pick_trace(result: dict, trace_id: str | None = None) -> dict | None:
    by_id = {e["id"]: e for e in result["executions"]}
    if trace_id:
        return by_id.get(trace_id)
    for name, st in result["reports"].items():
        for eid in st["slowest"]:
            ex = by_id[eid]
            if ex["status"] == "rsSuccess" and ex["wait_ms"] < ex["total_ms"] / 4:
                return ex
        return by_id[st["slowest"][0]] if st["slowest"] else None
    return None


def render_svg(result: dict, trace_id: str | None = None) -> str:
    """A static waterfall of one execution, for READMEs and tickets."""
    ex = pick_trace(result, trace_id)
    if ex is None:
        return '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="40"><text x="10" y="25">No executions</text></svg>\n'
    spans = ex["spans"]
    label_w, bar_w, row_h, top = 300, 560, 24, 74
    width, height = label_w + bar_w + 110, top + row_h * len(spans) + 46
    total = ex["total_ms"] or 1
    params = ", ".join(f"{k}={v}" for k, v in ex["parameters"].items())
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
           f'font-family="system-ui,-apple-system,Segoe UI,Roboto,sans-serif" role="img" '
           f'aria-label="Trace waterfall of one {_h(ex["report"])} execution">',
           f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
           f'<text x="16" y="26" font-size="16" font-weight="700" fill="#0f172a">{_h(ex["report"])} '
           f'\u00b7 {_h(fmt_ms(ex["total_ms"]))} \u00b7 {_h(fmt_label(ex["format"]))}</text>',
           f'<text x="16" y="46" font-size="12" fill="#475569">{_h(ex["start"])} \u00b7 {_h(ex["request_type"])} '
           f'\u00b7 {_h(ex["status"])}{(DOT + _h(params)) if params else ""}</text>']
    for i in range(5):
        x = label_w + bar_w * i / 4
        out.append(f'<line x1="{x:.1f}" y1="{top - 8}" x2="{x:.1f}" y2="{height - 34}" stroke="#e2e8f0"/>')
        out.append(f'<text x="{x:.1f}" y="{top - 12}" font-size="11" fill="#64748b" text-anchor="middle">'
                   f'{_h(fmt_ms(total * i / 4))}</text>')
    for i, s in enumerate(spans):
        y = top + i * row_h
        if i % 2:
            out.append(f'<rect x="0" y="{y}" width="{width}" height="{row_h}" fill="#f8fafc"/>')
        label = s["label"] if len(s["label"]) <= 34 else s["label"][:33] + "\u2026"
        out.append(f'<text x="{16 + s["depth"] * 14}" y="{y + 16}" font-size="12.5" fill="#0f172a">{_h(label)}</text>')
        x = label_w + bar_w * s["start_ms"] / total
        w = bar_w * s["ms"] / total
        color = COLORS.get(s["kind"], "#64748b")
        if s.get("missing") or (not s["ms"] and s["kind"] == "subreport"):
            red = s.get("missing")
            out.append(f'<rect x="{x:.1f}" y="{y + 5}" width="40" height="{row_h - 10}" rx="3" fill="none" '
                       f'stroke="{"#c62828" if red else "#94a3b8"}" stroke-dasharray="4 3"/>')
            out.append(f'<text x="{x + 46:.1f}" y="{y + 16}" font-size="11" fill="{"#c62828" if red else "#64748b"}">'
                       f'{_h("never ran" if red else "time inside processing")}</text>')
            continue
        out.append(f'<rect x="{x:.1f}" y="{y + 5}" width="{max(w, 1.5):.1f}" height="{row_h - 10}" rx="3" '
                   f'fill="{color}"><title>{_h(s["label"])}: {_h(fmt_ms(s["ms"]))}</title></rect>')
        if s["kind"] == "runs" and s.get("run_ms") and w > 20:
            for off in _offsets(s["run_ms"]):
                sx = x + bar_w * off / total
                out.append(f'<line x1="{sx:.1f}" y1="{y + 5}" x2="{sx:.1f}" y2="{y + row_h - 5}" '
                           f'stroke="#fff7ed" stroke-width="0.8"/>')
        out.append(f'<text x="{x + max(w, 1.5) + 6:.1f}" y="{y + 16}" font-size="11.5" fill="#334155">'
                   f'{_h(fmt_ms(s["ms"]))}</text>')
    ly = height - 16
    lx = 16
    for kind, text in (("wait", "before execution"), ("dataset", "dataset"), ("shared", "shared dataset"),
                       ("runs", "subreport runs"), ("processing", "processing"), ("rendering", "rendering")):
        out.append(f'<rect x="{lx}" y="{ly - 9}" width="12" height="10" rx="2" fill="{COLORS[kind]}"/>')
        out.append(f'<text x="{lx + 16}" y="{ly}" font-size="11" fill="#475569">{_h(text)}</text>')
        lx += 30 + len(text) * 6.2
    out.append(f'<text x="{width - 16}" y="{ly}" font-size="10.5" fill="#94a3b8" text-anchor="end">'
               f'reconstructed from ExecutionLog3 durations</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _offsets(run_ms: list[int]) -> list[int]:
    """Where each run after the first starts, measured from the first."""
    out, t = [], 0
    for ms in run_ms[:-1]:
        t += ms
        out.append(t)
    return out


def _bar(segments: list[tuple[str, float, str]]) -> str:
    """A stacked horizontal bar: (css color, fraction, title)."""
    parts = "".join(f'<span style="width:{max(0.0, f) * 100:.2f}%;background:{c}" title="{_h(t)}"></span>'
                    for c, f, t in segments if f > 0)
    return f'<div class="stack">{parts}</div>'


def _scatter(name: str, exs: list[dict], width=760, height=200) -> str:
    if not exs:
        return ""
    t0 = min(datetime.fromisoformat(e["start"]) for e in exs)
    t1 = max(datetime.fromisoformat(e["start"]) for e in exs)
    span = max(1.0, (t1 - t0).total_seconds())
    top = max(e["total_ms"] for e in exs) or 1
    pad_l, pad_b, pad_t = 56, 24, 10
    w, h = width - pad_l - 10, height - pad_b - pad_t
    out = [f'<svg class="scatter" viewBox="0 0 {width} {height}" role="img" '
           f'aria-label="Duration of each {_h(name)} execution over time">']
    for i in range(5):
        v = top * i / 4
        y = pad_t + h - h * i / 4
        out.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - 10}" y2="{y:.1f}" stroke="#e2e8f0"/>')
        out.append(f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" font-size="10.5" fill="#64748b">'
                   f'{_h(fmt_ms(v))}</text>')
    days = sorted({e["start"][:10] for e in exs})
    for d in days:
        x = pad_l + w * (datetime.fromisoformat(d + " 00:00:00") - t0).total_seconds() / span
        x = min(max(x, pad_l), pad_l + w)
        out.append(f'<text x="{x + 2:.1f}" y="{height - 6}" font-size="10.5" fill="#64748b">{_h(d[5:])}</text>')
    for e in exs:
        x = pad_l + w * (datetime.fromisoformat(e["start"]) - t0).total_seconds() / span
        y = pad_t + h - h * e["total_ms"] / top
        bad = e["status"] != "rsSuccess"
        out.append(f'<a href="#t-{e["id"]}"><circle cx="{x:.1f}" cy="{y:.1f}" r="{4 if bad else 3.2}" '
                   f'fill="{"#dc2626" if bad else COLORS["data"]}" fill-opacity="{0.9 if bad else 0.6}">'
                   f'<title>{_h(e["start"])} \u00b7 {_h(fmt_ms(e["total_ms"]))} \u00b7 {_h(fmt_label(e["format"]))}'
                   f' \u00b7 {_h(e["status"])}</title></circle></a>')
    out.append("</svg>")
    return "".join(out)


def _waterfall_html(ex: dict) -> str:
    total = ex["total_ms"] or 1
    ticks = "".join(f'<span style="left:{i * 25}%">{_h(fmt_ms(total * i / 4))}</span>' for i in range(5))
    rows = []
    for s in ex["spans"]:
        left = s["start_ms"] / total * 100
        width = s["ms"] / total * 100
        color = COLORS.get(s["kind"], "#64748b")
        tip = [f"{s['label']}: {fmt_ms(s['ms'])}", f"starts at {fmt_ms(s['start_ms'])}"]
        for key, text in (("runs", "runs"), ("rows", "rows read"), ("instances", "subreport runs")):
            if s.get(key):
                tip.append(f"{text}: {s[key]}")
        if s.get("p50_ms") is not None:
            tip.append(f"per run p50 {fmt_ms(s['p50_ms'])}, max {fmt_ms(s['max_ms'])}")
        if s.get("procedure"):
            tip.append(f"procedure {s['procedure']}")
        elif s.get("objects"):
            tip.append("tables " + ", ".join(s["objects"]))
        if s.get("note"):
            tip.append(s["note"])
        if s.get("missing") or (not s["ms"] and s["kind"] == "subreport"):
            bar = (f'<span class="ghost{" miss" if s.get("missing") else ""}" style="left:{left:.2f}%">'
                   f'{_h("never ran" if s.get("missing") else "inside processing")}</span>')
        else:
            segs = ""
            if s["kind"] == "runs" and s.get("run_ms") and s["ms"]:
                segs = "".join(f'<i style="left:{off / s["ms"] * 100:.2f}%"></i>' for off in _offsets(s["run_ms"]))
            bar = (f'<span class="bar k-{_h(s["kind"])}" style="left:{left:.2f}%;width:{max(width, 0.25):.2f}%;'
                   f'background:{color}">{segs}</span><span class="ms" style="left:calc({left + width:.2f}% + 6px)">'
                   f'{_h(fmt_ms(s["ms"]))}</span>')
        rows.append(f'<div class="wrow" title="{_h(" | ".join(tip))}"><div class="wl" style="padding-left:'
                    f'{8 + s["depth"] * 16}px"><span class="dot" style="background:{color}"></span>{_h(s["label"])}'
                    f'</div><div class="wt">{bar}</div></div>')
    return (f'<div class="waterfall"><div class="wrow axis"><div class="wl">Span</div><div class="wt ticks">{ticks}'
            f'</div></div>{"".join(rows)}</div>')


def _trace_section(ex: dict, rid: str) -> str:
    params = "".join(f"<li><code>{_h(k)}</code> = <code>{_h(v)}</code></li>" for k, v in ex["parameters"].items())
    facts = [("Started", ex["start"]), ("Request", f"{ex['request_type']} {ex['item_action']}".strip()),
             ("Format", fmt_label(ex["format"])), ("Source", ex["source"]), ("Status", ex["status"]),
             ("Server", ex["instance"]), ("Output", fmt_bytes(ex["bytes"])), ("Rows read", ex["rows"])]
    fact_html = "".join(f"<div><b>{_h(k)}</b><span{' class=bad' if k == 'Status' and v != 'rsSuccess' else ''}>"
                        f"{_h(v)}</span></div>" for k, v in facts if v not in ("", None))
    split = _bar([(PHASE_COLORS[p], ex[f"{p}_ms"] / (ex["total_ms"] or 1), f"{PHASE_LABEL[p]} {fmt_ms(ex[f'{p}_ms'])}")
                  for p in PHASES])
    legend = " ".join(f'<span class="lg"><span class="dot" style="background:{PHASE_COLORS[p]}"></span>'
                      f'{_h(PHASE_LABEL[p])} {_h(fmt_ms(ex[f"{p}_ms"]))}</span>' for p in PHASES)
    follow = ""
    if ex["follow_ups"]:
        rows = "".join(f"<tr><td>{_h(f['start'])}</td><td>{_h(fmt_label(f['format']))}</td>"
                       f"<td>{_h(fmt_ms(f['processing_ms']))}</td><td>{_h(fmt_ms(f['rendering_ms']))}</td>"
                       f"<td>{_h(fmt_ms(f['total_ms']))}</td></tr>" for f in ex["follow_ups"])
        follow = (f"<h3>Follow-up requests in the same session</h3><p class=hint>Paging or exporting reuses the "
                  f"session's data, so these have no data retrieval.</p><table><tr><th>Started</th><th>Format</th>"
                  f"<th>Processing</th><th>Rendering</th><th>Total</th></tr>{rows}</table>")
    return (f'<section class="view" id="t-{ex["id"]}" hidden><a class="back" href="#{rid}">\u2190 {_h(ex["report"])}</a>'
            f'<h2>{_h(ex["report"])} <span class="muted">\u00b7 {_h(fmt_ms(ex["total_ms"]))} \u00b7 {_h(ex["id"])}</span></h2>'
            f'<div class="facts">{fact_html}</div>{split}<div class="legend">{legend}</div>'
            f'{"<h3>Parameters</h3><ul class=params>" + params + "</ul>" if params else ""}'
            f'<h3>Trace</h3><p class="hint">ExecutionLog3 records how long each part took, not when it started, so '
            f'this waterfall is rebuilt in the order SSRS runs a report. Subreport runs sit under data retrieval, '
            f'where SSRS counts their query time. Hover a row for detail.</p>{_waterfall_html(ex)}{follow}</section>')


def _issue_items(items, with_report=True) -> str:
    if not items:
        return '<p class="ok">Nothing stands out.</p>'
    return '<ul class="issues">' + "".join(
        f'<li class="{_h(i["severity"])}"><span class="sev">{_h(i["severity"])}</span>'
        f'{("<b>" + _h(i["report"]) + ":</b> ") if with_report and i.get("report") else ""}{_h(i["message"])}</li>'
        for i in items) + "</ul>"


def _report_section(name: str, rid: str, st: dict, exs: list[dict], insights: list[dict],
                    rids_by_name: dict) -> str:
    d = st["duration"]
    tiles = [("Executions", str(st["executions"])), ("p50", fmt_ms(d["p50"])), ("p95", fmt_ms(d["p95"])),
             ("p99", fmt_ms(d["p99"])), ("Error rate", _pct_text(st["error_rate"]))]
    tile_html = "".join(f'<div class="tile{" bad" if k == "Error rate" and st["errors"] else ""}"><span>{_h(k)}</span>'
                        f'<b>{_h(v)}</b></div>' for k, v in tiles)
    split = _bar([(PHASE_COLORS[p], st["phases"][p]["share"], f"{PHASE_LABEL[p]} {_pct_text(st['phases'][p]['share'])}")
                  for p in PHASES])
    phase_rows = "".join(
        f'<tr><td><span class="dot" style="background:{PHASE_COLORS[p]}"></span>{_h(PHASE_LABEL[p])}</td>'
        f'<td>{_h(_pct_text(st["phases"][p]["share"]))}</td><td>{_h(fmt_ms(st["phases"][p]["p50"]))}</td>'
        f'<td>{_h(fmt_ms(st["phases"][p]["p95"]))}</td><td>{_h(fmt_ms(st["phases"][p]["max"]))}</td></tr>'
        for p in PHASES)
    ds_rows = "".join(
        f'<tr><td><code>{_h(x["dataset"])}</code>{" <span class=muted>shared " + _h(x["shared"]) + "</span>" if x["shared"] else ""}'
        f'</td><td>{_h(x["report"] or "not in map")}{(" <span class=muted>via " + _h(x["path"]) + "</span>") if x["path"] else ""}</td>'
        f'<td>{_h(x["runs_per_execution"])}</td><td>{_h(fmt_ms(x["ms"]["p50"]))}</td><td>{_h(fmt_ms(x["ms"]["p95"]))}</td>'
        f'<td class="sharecell"><span style="width:{min(1, x["share_of_data"]) * 100:.1f}%"></span>'
        f'{_h(_pct_text(x["share_of_data"]))}</td></tr>' for x in st["datasets"])
    sub_rows = "".join(
        f'<tr><td style="padding-left:{6 + x["depth"] * 16}px"><code>{_h(x["item"])}</code> \u2192 {_h(x["report"])}</td>'
        f'<td class="{"bad" if x["status"] == "never ran" else ""}">{_h(x["status"])}</td>'
        f'<td>{_h(x["instances"]["avg"] if x["instances"]["n"] else "-")}'
        f'{(" / " + _h(x["instances"]["max"])) if x["instances"]["n"] else ""}</td>'
        f'<td>{_h(fmt_ms(x["ms_per_execution"]["p50"]))}</td><td>{_h(fmt_ms(x["ms_per_execution"]["p95"]))}</td>'
        f'<td>{_h(_pct_text(x["share_of_data"])) if x["executions_ran"] else "-"}</td></tr>' for x in st["subreports"])
    rend_rows = "".join(
        f'<tr><td>{_h(x["label"])}</td><td>{_h(x["n"])}</td><td>{_h(fmt_ms(x["ms"]["p50"]))}</td>'
        f'<td>{_h(fmt_ms(x["ms"]["p95"]))}</td><td>{_h(fmt_ms(x["ms"]["max"]))}</td><td>{_h(fmt_bytes(x["bytes_avg"]))}</td></tr>'
        for x in st["rendering"])
    ordered = sorted(exs, key=lambda e: (-e["total_ms"], e["start"]))
    ex_rows = "".join(
        f'<tr><td><a href="#t-{e["id"]}">{_h(e["start"])}</a></td><td>{_h(fmt_label(e["format"]))}</td>'
        f'<td>{_h(e["request_type"])}</td><td>{_h(fmt_ms(e["total_ms"]))}</td><td class="mini">'
        + _bar([(PHASE_COLORS[p], e[f"{p}_ms"] / (ordered[0]["total_ms"] or 1), f"{PHASE_LABEL[p]} {fmt_ms(e[f'{p}_ms'])}")
                for p in PHASES])
        + f'</td><td class="{"bad" if e["status"] != "rsSuccess" else ""}">{_h(e["status"])}</td></tr>' for e in ordered)
    legend = " ".join(f'<span class="lg"><span class="dot" style="background:{PHASE_COLORS[p]}"></span>{_h(PHASE_LABEL[p])}'
                      f'</span>' for p in PHASES)
    table = lambda head, body: (f"<table><tr>{''.join(f'<th>{_h(h)}</th>' for h in head)}</tr>{body}</table>"
                                if body else '<p class="muted">None logged.</p>')
    return (f'<section class="view" id="{rid}" hidden><h2>{_h(name)}</h2><div class="tiles">{tile_html}</div>'
            f'<h3>Where the time goes</h3>{split}<div class="legend">{legend}</div>'
            + table(["Phase", "Share", "p50", "p95", "max"], phase_rows)
            + f'<h3>Duration of each execution</h3><p class="hint">Each dot is one execution; red ones failed. '
              f'Click one to open its trace.</p>{_scatter(name, exs)}'
            + f"<h3>What stands out</h3>{_issue_items(insights, with_report=False)}"
            + "<h3>Datasets</h3>" + table(["Dataset", "Runs in", "Runs per execution", "p50 per run", "p95 per run",
                                           "Share of data time"], ds_rows)
            + "<h3>Subreports</h3>" + table(["Subreport", "Status", "Runs per execution (avg / max)",
                                             "p50 per execution", "p95 per execution", "Share of data time"], sub_rows)
            + "".join(f'<p class="hint">Drillthrough <code>{_h(d["item"])}</code> opens {_h(d["report"])} as its own '
                      f'request: {d["executions"]} executions, p95 {_h(fmt_ms(d["p95_ms"]))}'
                      + (f' (<a href="#{rids_by_name[d["report"]]}">see it</a>)' if d["report"] in rids_by_name else "")
                      + ".</p>" for d in st["drillthroughs"])
            + "<h3>Rendering by format</h3>" + table(["Format", "Executions", "p50", "p95", "max", "Average size"],
                                                     rend_rows)
            + "<h3>Executions, slowest first</h3>"
            + table(["Started", "Format", "Request", "Duration", "Split", "Status"], ex_rows) + "</section>")


def render_html(result: dict, title: str = "SSRS performance traces", map_url: str | None = None,
                links: list[tuple[str, str]] | None = None) -> str:
    s = result["summary"]
    exs_by_report = defaultdict(list)
    for e in result["executions"]:
        exs_by_report[e["report"]].append(e)
    rids = {name: f"r{i}" for i, name in enumerate(result["reports"])}
    nav = "".join(
        f'<a class="svc" href="#{rids[n]}"><b>{_h(n)}</b><span>{st["executions"]} runs \u00b7 p95 '
        f'{_h(fmt_ms(st["duration"]["p95"]))}{(DOT + "<em>" + str(st["errors"]) + " failed</em>") if st["errors"] else ""}'
        f'</span></a>' for n, st in result["reports"].items())
    insights_by = defaultdict(list)
    for i in result["insights"]:
        insights_by[i["report"]].append(i)
    over_rows = "".join(
        f'<tr><td><a href="#{rids[n]}">{_h(n)}</a></td><td>{st["executions"]}</td><td>{_h(fmt_ms(st["duration"]["p50"]))}</td>'
        f'<td>{_h(fmt_ms(st["duration"]["p95"]))}</td><td>{_h(fmt_ms(st["duration"]["max"]))}</td>'
        f'<td class="mini">' + _bar([(PHASE_COLORS[p], st["phases"][p]["share"], f"{PHASE_LABEL[p]} {_pct_text(st['phases'][p]['share'])}")
                                     for p in PHASES]) + f'</td><td>{_h(_pct_text(st["error_rate"]))}</td></tr>'
        for n, st in result["reports"].items())
    shared_rows = "".join(
        f'<tr><td><code>{_h(n)}</code></td><td>{v["runs"]}</td><td>{_h(", ".join(f"{k} {c}" for k, c in v["by_source"].items()))}</td>'
        f'<td>{_h(fmt_ms(v["ms"]["p50"]))}</td><td>{_h(fmt_ms(v["ms"]["p95"]))}</td></tr>'
        for n, v in result["shared_datasets"].items())
    legend = " ".join(f'<span class="lg"><span class="dot" style="background:{PHASE_COLORS[p]}"></span>{_h(PHASE_LABEL[p])}'
                      f'</span>' for p in PHASES)
    overview = (f'<section class="view" id="overview"><h2>Overview</h2>'
                f'<p class="hint">Pick a report for its percentiles, where its time goes and every execution. '
                f'Open an execution for its trace, broken down by dataset, shared dataset, subreport, processing and '
                f'rendering.</p><h3>What stands out</h3>{_issue_items(result["insights"])}'
                f'<h3>Reports</h3><div class="legend">{legend}</div><table><tr><th>Report</th><th>Executions</th>'
                f'<th>p50</th><th>p95</th><th>max</th><th>Where the time goes</th><th>Errors</th></tr>{over_rows}</table>'
                + (f'<h3>Shared datasets</h3><table><tr><th>Shared dataset</th><th>Runs</th><th>Served from</th>'
                   f'<th>p50</th><th>p95</th></tr>{shared_rows}</table>' if shared_rows else "")
                + (f'<h3>Reading the log</h3>{_issue_items(result["issues"])}' if result["issues"] else "")
                + "</section>")
    sections = [overview]
    for name, st in result["reports"].items():
        sections.append(_report_section(name, rids[name], st, exs_by_report[name], insights_by[name], rids))
    for e in result["executions"]:
        sections.append(_trace_section(e, rids.get(e["report"], "overview")))
    stats = [("execution", s["executions"]), ("report", s["reports"]), ("follow-up request", s["follow_up_requests"]),
             ("failed", s["errors"])]
    stat_html = "".join(f'<span class="stat{" err" if label == "failed" and n else ""}"><b>{n}</b> '
                        f'{_h(label if label == "failed" or n == 1 else label + "s")}</span>' for label, n in stats)
    link = f' \u00b7 <a href="{_h(map_url)}">Report map</a>' if map_url else ""
    link += "".join(f' \u00b7 <a href="{_h(url)}">{_h(label)}</a>' for label, url in (links or []))
    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{_h(title)}</title>\n<style>{HTML_STYLE}</style>\n</head>\n<body>\n"
        f"<header><h1>{_h(title)}</h1><p>Generated by <a href=\"{REPO_URL}\">{TOOL}</a> {_h(result['version'])} "
        f"from {s['log_rows']} ExecutionLog3 rows, {_h(s['from'])} to {_h(s['to'])}{link}</p>"
        f'<div class="stats">{stat_html}</div></header>\n'
        f'<main><nav><a class="svc" href="#overview"><b>Overview</b><span>all reports</span></a>{nav}</nav>\n'
        f'<div id="content">\n' + "\n".join(sections) + "\n</div></main>\n"
        f"<script>{HTML_SCRIPT}</script>\n</body>\n</html>\n"
    )


HTML_STYLE = """
*{box-sizing:border-box}
body{margin:0;font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#0f172a;background:#f1f5f9}
header{padding:16px 24px;background:#0f172a;color:#fff}
header h1{margin:0;font-size:20px}
header p{margin:4px 0 0;color:#cbd5e1}
header a{color:#93c5fd}
.stats{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}
.stat{background:#1e293b;border-radius:6px;padding:4px 10px;font-size:13px}
.stat b{font-size:15px}
.stat.err{background:#991b1b}
main{display:flex;align-items:flex-start}
nav{width:230px;flex:none;padding:12px;position:sticky;top:0;max-height:100vh;overflow:auto}
a.svc{display:block;padding:8px 10px;border-radius:8px;color:inherit;text-decoration:none;margin-bottom:4px}
a.svc span{display:block;font-size:12px;color:#64748b}
a.svc em{color:#b91c1c;font-style:normal}
a.svc:hover,a.svc.on{background:#e2e8f0}
#content{flex:1;min-width:0;padding:16px 24px 40px;background:#fff;min-height:100vh;border-left:1px solid #e2e8f0}
h2{margin:4px 0 10px;font-size:20px}
h3{margin:22px 0 8px;font-size:14.5px}
.muted{color:#64748b;font-weight:400}
.hint{font-size:12.5px;color:#64748b;margin:4px 0 8px}
.tiles{display:flex;flex-wrap:wrap;gap:10px}
.tile{border:1px solid #e2e8f0;border-radius:10px;padding:8px 14px;min-width:110px;background:#f8fafc}
.tile span{display:block;font-size:12px;color:#64748b}
.tile b{font-size:20px}
.tile.bad b{color:#b91c1c}
.stack{display:flex;height:14px;border-radius:7px;overflow:hidden;background:#e2e8f0;margin:6px 0}
.stack span{display:block;height:100%}
td.mini{width:180px}
td.mini .stack{height:10px;margin:3px 0}
.legend{display:flex;flex-wrap:wrap;gap:12px;font-size:12px;color:#475569;margin:4px 0 6px}
.dot{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px}
table{border-collapse:collapse;width:100%;font-size:12.5px;margin:6px 0}
th,td{border-bottom:1px solid #e2e8f0;padding:5px 8px;text-align:left;vertical-align:top}
th{background:#f8fafc;font-weight:600;color:#334155}
td.sharecell{position:relative;min-width:120px}
td.sharecell span{position:absolute;left:0;top:4px;bottom:4px;background:#dbeafe;z-index:0;border-radius:3px}
td.sharecell{z-index:0}
code{font:12px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;background:#f1f5f9;padding:1px 4px;border-radius:3px}
.bad{color:#b91c1c}
.ok{color:#15803d}
ul.issues{list-style:none;padding:0;margin:8px 0}
ul.issues li{padding:7px 10px;border-radius:8px;margin-bottom:6px;background:#f8fafc;border-left:4px solid #94a3b8}
ul.issues li.error{border-color:#dc2626;background:#fef2f2}
ul.issues li.warning{border-color:#d97706;background:#fffbeb}
.sev{font-size:11px;text-transform:uppercase;font-weight:700;color:#64748b;margin-right:6px}
li.error .sev{color:#dc2626}
li.warning .sev{color:#b45309}
svg.scatter{width:100%;max-width:820px;height:auto;display:block;font-family:system-ui,sans-serif}
.facts{display:flex;flex-wrap:wrap;gap:6px 18px;margin:6px 0 10px;font-size:13px}
.facts b{display:block;font-size:11px;color:#64748b;font-weight:600}
ul.params{margin:4px 0;padding-left:18px}
a.back{display:inline-block;margin-bottom:8px;font-size:13px;color:#2563eb;text-decoration:none}
.waterfall{border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;font-size:12.5px}
.wrow{display:flex;border-bottom:1px solid #f1f5f9;min-height:26px}
.wrow:hover{background:#f8fafc}
.wrow.axis{background:#f8fafc;font-weight:600;color:#475569;min-height:24px}
.wl{width:300px;flex:none;padding:4px 8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;border-right:1px solid #e2e8f0}
.wt{position:relative;flex:1;margin-right:70px}
.ticks span{position:absolute;top:4px;font-size:11px;transform:translateX(-50%);font-weight:400;white-space:nowrap}
.ticks span:last-child{transform:translateX(-100%)}
.bar{position:absolute;top:6px;height:14px;border-radius:3px;overflow:hidden}
.bar i{position:absolute;top:0;bottom:0;width:1px;background:rgba(255,255,255,.55)}
.ms{position:absolute;top:5px;font-size:11.5px;color:#334155;white-space:nowrap}
.ghost{position:absolute;top:5px;font-size:11px;color:#64748b;border:1px dashed #94a3b8;border-radius:3px;padding:0 6px;white-space:nowrap}
.ghost.miss{color:#b91c1c;border-color:#dc2626}
.lg{white-space:nowrap}
@media (max-width:900px){main{flex-direction:column}nav{width:auto;position:static;max-height:none;display:flex;flex-wrap:wrap}
.wl{width:150px}}
"""

HTML_SCRIPT = """
(function(){
  var views=document.querySelectorAll('section.view');
  var links=document.querySelectorAll('nav a.svc');
  function show(){
    var id=(location.hash||'#overview').slice(1);
    var target=document.getElementById(id);
    if(!target||!target.classList.contains('view')){target=document.getElementById('overview');id='overview';}
    for(var i=0;i<views.length;i++){views[i].hidden=views[i]!==target;}
    var owner=id;
    if(id.charAt(0)==='t'){var b=target.querySelector('a.back');if(b){owner=b.getAttribute('href').slice(1);}}
    for(var j=0;j<links.length;j++){links[j].classList.toggle('on',links[j].getAttribute('href')==='#'+owner);}
    window.scrollTo(0,0);
  }
  window.addEventListener('hashchange',show);
  show();
})();
"""


# --------------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Trace SSRS report executions from ExecutionLog3 rows.")
    ap.add_argument("logs", nargs="+", type=Path, help="ExecutionLog3 exports (.csv, .tsv, .json or .jsonl)")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--map", type=Path, help="report-map.json from ssrs-report-mapper")
    group.add_argument("--reports", type=Path, help="folder of .rdl files to map on the fly")
    ap.add_argument("--report", action="append", help="only trace this report (repeatable)")
    ap.add_argument("--out", type=Path, help="write perf-trace.json/.md/.svg/.html here instead of printing")
    ap.add_argument("--format", choices=["all", "json", "md", "svg", "html"], default="all")
    ap.add_argument("--trace", help="execution id (e.g. e012) for the SVG waterfall; default is the slowest")
    ap.add_argument("--title", default="SSRS performance traces", help="heading of the HTML page")
    ap.add_argument("--map-url", help="link the HTML page to an interactive report map at this URL")
    ap.add_argument("--link", action="append", default=[], metavar="LABEL=URL",
                    help="add another link to the page header, e.g. 'Estate dashboard=../estate/' (repeatable)")
    args = ap.parse_args(argv)
    links = []
    for item in args.link:
        label, sep, url = item.partition("=")
        if not sep or not label.strip() or not url.strip():
            ap.error(f"--link expects LABEL=URL, got {item!r}")
        links.append((label.strip(), url.strip()))
    for p in args.logs + [x for x in (args.map, args.reports) if x]:
        if not p.exists():
            ap.error(f"{p} does not exist")
    try:
        result = build_result(args.logs, load_map(args.map, args.reports), args.report)
    except TraceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    outputs = {
        "json": ("perf-trace.json", lambda: render_json(result)),
        "md": ("perf-trace.md", lambda: render_markdown(result)),
        "svg": ("perf-trace.svg", lambda: render_svg(result, args.trace)),
        "html": ("perf-trace.html", lambda: render_html(result, args.title, args.map_url, links)),
    }
    chosen = list(outputs) if args.format == "all" else [args.format]
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        for key in chosen:
            name, make = outputs[key]
            (args.out / name).write_text(make(), encoding="utf-8")
        s = result["summary"]
        print(f"Traced {s['executions']} executions of {s['reports']} reports, {len(result['insights'])} findings "
              f"-> {args.out}")
    else:
        sys.stdout.write("\n".join(outputs[k][1]() for k in chosen))
    return 0


if __name__ == "__main__":
    sys.exit(main())
