"""Shared input handling for the ssrs-estate tools: the report map, the execution log, the report server
catalog export and procedure bodies. The map and the log are read by the sibling skills, so nothing is
parsed twice.

Standard library only.
"""
from __future__ import annotations

import csv
import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
MAPPER = SKILLS / "ssrs-report-mapper" / "scripts"
PERF = SKILLS / "ssrs-perf-trace" / "scripts"
CONVERT = SKILLS / "ssrs-to-bi" / "scripts"
REPO_URL = "https://github.com/amarmanthena/ssrs-rdl-mapper"
TOOL = "ssrs-estate"
VERSION = "1.0.0"

# ReportServer.dbo.Catalog item types
CATALOG_TYPES = {"1": "folder", "2": "report", "3": "resource", "4": "linked report", "5": "data source",
                 "6": "report model", "7": "report part", "8": "shared dataset", "11": "KPI",
                 "13": "Power BI report"}


class EstateError(Exception):
    """An input that can't be read."""


def _import(folder: Path, name: str, skill: str):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
    try:
        return __import__(name)
    except ImportError as exc:
        raise EstateError(f"the {skill} skill must sit beside ssrs-estate (looked in {folder})") from exc


def rdl_map():
    return _import(MAPPER, "rdl_map", "ssrs-report-mapper")


def perf_trace():
    return _import(PERF, "perf_trace", "ssrs-perf-trace")


def convert():
    return _import(CONVERT, "convert", "ssrs-to-bi")


def key(name: str | None) -> str:
    """Report or dataset name from a path, lower case: /Sales/CustomerOrders -> customerorders."""
    return (name or "").strip().rstrip("/").rsplit("/", 1)[-1].lower()


def load_map(map_path: Path | None = None, reports_dir: Path | None = None) -> dict:
    if map_path:
        return json.loads(Path(map_path).read_text(encoding="utf-8"))
    if reports_dir:
        return rdl_map().build_map([Path(reports_dir)])
    raise EstateError("pass --map report-map.json or --reports folder")


def read_log(paths: list[Path]) -> tuple[list[dict], list[dict]]:
    """Normalized ExecutionLog3 rows (perf-trace's reader) and any reading issues."""
    pt = perf_trace()
    rows, issues = [], []
    for p in paths:
        try:
            raw = pt.read_rows(Path(p))
        except pt.TraceError as exc:
            raise EstateError(str(exc)) from exc
        for i, r in enumerate(raw, start=2):
            n = pt.normalize(r, Path(p).name, i, issues)
            if n:
                rows.append(n)
    return rows, issues


def build_perf(paths: list[Path], report_map: dict) -> dict:
    pt = perf_trace()
    try:
        return pt.build_result([Path(p) for p in paths], report_map)
    except pt.TraceError as exc:
        raise EstateError(str(exc)) from exc


def _date(value) -> datetime | None:
    s = str(value or "").strip().replace("T", " ").rstrip("Z")
    if not s or s.upper() == "NULL":
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})(?: (\d{2}:\d{2}(?::\d{2})?))?", s)
    if not m:
        return None
    try:
        return datetime.fromisoformat(m.group(1) + (" " + m.group(2) if m.group(2) else ""))
    except ValueError:
        return None


def read_catalog(path: Path | None) -> list[dict]:
    """Items from an export of ReportServer.dbo.Catalog (CSV or JSON). Folders and resources are dropped."""
    if not path:
        return []
    p = Path(path)
    text = p.read_text(encoding="utf-8-sig")
    if p.suffix.lower() == ".json":
        obj = json.loads(text)
        raw = obj.get("rows", []) if isinstance(obj, dict) else obj
    elif p.suffix.lower() in (".csv", ".tsv"):
        raw = list(csv.DictReader(text.splitlines(keepends=True), delimiter="\t" if p.suffix.lower() == ".tsv" else ","))
    else:
        raise EstateError(f"{p.name}: expected a .csv, .tsv or .json export of the Catalog table")
    items = []
    for r in raw:
        if not isinstance(r, dict):
            continue
        low = {re.sub(r"[\s_]", "", str(k)).lower().lstrip("\ufeff"): v for k, v in r.items()}
        path_v = str(low.get("path") or "").strip()
        if not path_v:
            continue
        kind = CATALOG_TYPES.get(str(low.get("type") or "2").strip(), str(low.get("type")))
        if kind not in ("report", "linked report", "shared dataset", "data source"):
            continue
        hidden = str(low.get("hidden") or "").strip().lower() in ("1", "true", "yes")
        items.append({"path": path_v, "name": str(low.get("name") or path_v.rsplit("/", 1)[-1]).strip(),
                      "type": kind, "hidden": hidden, "created": _date(low.get("creationdate")),
                      "modified": _date(low.get("modifieddate"))})
    if raw and not items:
        raise EstateError(f"{p.name}: no Path column with reports or datasets, so this doesn't look like the Catalog table")
    return items


def read_sql_dir(folder: Path | None) -> dict[str, dict]:
    """Procedure name (lower, with and without schema) -> {name, file, text} from .sql files."""
    from sql_scan import procedure_name  # noqa: E402 (same folder)
    out: dict[str, dict] = {}
    if not folder:
        return out
    for f in sorted(Path(folder).rglob("*.sql")):
        text = f.read_text(encoding="utf-8-sig", errors="replace")
        name = procedure_name(text)
        if not name:
            continue
        entry = {"name": name, "file": f.name, "text": text}
        out.setdefault(name.lower(), entry)
        out.setdefault(name.rsplit(".", 1)[-1].lower(), entry)
    return out


def incoming_links(report_map: dict) -> dict[str, list[dict]]:
    """Child report (lower) -> links that point at it: {parent, type, item}."""
    out: dict[str, list[dict]] = {}
    for name, rpt in (report_map.get("reports") or {}).items():
        for link in rpt.get("links", []):
            target = link.get("resolved_report") or link.get("target")
            if target:
                out.setdefault(key(target), []).append({"parent": name, "type": link["type"], "item": link["item"]})
    return out


def h(text) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def md(text) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ")


def dump(obj) -> str:
    return json.dumps(obj, indent=1, default=str) + "\n"


def fmt_ms(ms) -> str:
    if ms is None:
        return "-"
    return f"{ms / 1000:.2f} s" if ms >= 1000 else f"{int(ms)} ms"
