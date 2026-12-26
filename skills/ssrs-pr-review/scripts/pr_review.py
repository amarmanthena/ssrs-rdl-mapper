#!/usr/bin/env python3
"""Review a change to SSRS report files the way a careful reviewer would, and write it as a PR comment.

Maps the reports before and after the change with ssrs-report-mapper and compares the two maps, so the
comment says what changed in plain words (a parameter is now required, a query reads a new table, a
subreport passes one more value) instead of an XML diff. It also lists the wiring problems and security
findings the change adds or fixes, and the parent reports to retest because they contain a changed
subreport.

    # two folders
    pr_review.py --base old-reports/ --head reports/ [--out review/] [--format md|json]

    # two git commits (what the GitHub Action runs)
    pr_review.py --git BASE HEAD [--repo .] [--path reports/] [--out review/]

    --fail-on-wiring error|warning      exit 1 if the change adds a wiring problem this bad or worse
    --fail-on-security critical|...     exit 1 if the change adds a security finding this bad or worse

Nothing in the report files is run: the files are parsed as XML (DTDs and entities refused) and their SQL
is read as text. Standard library only, Python 3.11 or newer.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
for _sub in ("ssrs-report-mapper", "ssrs-estate", "ssrs-security"):
    _p = str(SKILLS / _sub / "scripts")
    if _p not in sys.path:
        sys.path.insert(0, _p)

import rdl_map  # noqa: E402
import lineage as lineage_mod  # noqa: E402
import audit  # noqa: E402

TOOL = "ssrs-pr-review"
VERSION = "1.0.0"
MARKER = "<!-- ssrs-rdl-mapper:pr-review -->"
REPORT_EXT = (".rdl", ".rsd", ".rds")
WIRING = ("error", "warning", "info")
SECURITY = tuple(audit.SEV_ORDER)
PARAM_ATTRS = ("data_type", "required", "hidden", "multi_value", "nullable", "allow_blank", "default",
               "valid_values", "prompt")
MAX_COMMENT = 60_000
MAX_DIFF_LINES = 60


class ReviewError(Exception):
    """An input that can't be reviewed."""


# --------------------------------------------------------------------------- inputs

def _git(repo: Path, *args: str, binary: bool = False):
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if proc.returncode != 0:
        raise ReviewError(f"git {' '.join(args)} failed: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout if binary else proc.stdout.decode("utf-8", errors="replace")


def extract(repo: Path, ref: str, path: str, dest: Path) -> Path:
    """The report files under path at ref, written to dest. Only .rdl, .rsd and .rds files are taken."""
    dest.mkdir(parents=True, exist_ok=True)
    spec = path.strip("/") or "."
    listing = _git(repo, "ls-tree", "-r", "-z", "--name-only", ref, "--", spec)
    names = [n for n in listing.split("\0") if n and n.lower().endswith(REPORT_EXT)]
    if not names:
        return dest
    data = _git(repo, "archive", "--format=tar", ref, "--", spec, binary=True)
    tmp = dest.parent / (dest.name + ".tar")
    tmp.write_bytes(data)
    with tarfile.open(tmp) as tar:
        members = [m for m in tar.getmembers() if m.isfile() and m.name.lower().endswith(REPORT_EXT)]
        tar.extractall(dest, members=members, filter="data")
    tmp.unlink()
    return dest / spec if spec != "." else dest


def changed_files(repo: Path, base: str, head: str, path: str) -> list[dict]:
    out = _git(repo, "diff", "--name-status", "-z", "-M", base, head, "--", path.strip("/") or ".")
    parts = [p for p in out.split("\0") if p]
    files, i = [], 0
    while i < len(parts):
        status = parts[i]
        if status.startswith(("R", "C")):
            files.append({"status": status[0], "old": parts[i + 1], "path": parts[i + 2]})
            i += 3
        else:
            files.append({"status": status[0], "path": parts[i + 1]})
            i += 2
    return [f for f in files if f["path"].lower().endswith(REPORT_EXT)
            or f.get("old", "").lower().endswith(REPORT_EXT)]


def merge_base(repo: Path, base: str, head: str) -> str:
    try:
        return _git(repo, "merge-base", base, head).strip()
    except ReviewError:
        return base  # shallow clone or unrelated histories: compare with the base commit itself


def build_map(folder: Path | None) -> dict:
    if folder is None or not folder.exists() or not any(f.suffix.lower() in REPORT_EXT for f in folder.rglob("*")):
        return {"reports": {}, "shared_datasets": {}, "shared_data_sources": {}, "issues": [], "hierarchy": []}
    return rdl_map.build_map([folder])


# --------------------------------------------------------------------------- comparing two maps

def _k(name: str | None) -> str:
    return (name or "").lower()


def _show(v) -> str:
    if v is None or v == "":
        return "none"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, dict):
        if v.get("kind") == "dataset" or v.get("dataset"):
            return f"from dataset {v.get('dataset')}" + (f" ({v.get('value_field')})" if v.get("value_field") else "")
        vals = v.get("values")
        if vals is not None:
            return ", ".join(_show(x.get("value") if isinstance(x, dict) else x) for x in vals) or "none"
        if "value" in v:
            return str(v["value"])
        return json.dumps(v, sort_keys=True)
    if isinstance(v, list):
        return ", ".join(_show(x) for x in v) or "none"
    return str(v)


def _sql_diff(old: str | None, new: str | None) -> list[str]:
    a = (old or "").strip().splitlines()
    b = (new or "").strip().splitlines()
    lines = list(difflib.unified_diff(a, b, "before", "after", lineterm="", n=2))[2:]
    if len(lines) > MAX_DIFF_LINES:
        lines = lines[:MAX_DIFF_LINES] + [f"... {len(lines) - MAX_DIFF_LINES} more lines"]
    return lines


def _param_changes(old: list[dict], new: list[dict], report: str, parents: list[dict]) -> list[dict]:
    out = []
    o = {p["name"]: p for p in old}
    n = {p["name"]: p for p in new}
    callers = sorted({p["parent"] for p in parents})
    for name in sorted(n.keys() - o.keys()):
        p = n[name]
        if p.get("required"):
            why = ("required with no default, so every report that links here must now pass it"
                   + (f" ({', '.join(callers)})" if callers else ""))
            out.append({"kind": "parameter_added", "severity": "warning", "parameter": name,
                        "text": f"Parameter `{name}` added ({p.get('data_type') or 'String'}), {why}."})
        else:
            out.append({"kind": "parameter_added", "severity": "info", "parameter": name,
                        "text": f"Parameter `{name}` added ({p.get('data_type') or 'String'}, default "
                                f"{_show(p.get('default'))})."})
    for name in sorted(o.keys() - n.keys()):
        out.append({"kind": "parameter_removed", "severity": "warning" if callers else "info", "parameter": name,
                    "text": f"Parameter `{name}` removed"
                            + (f"; links from {', '.join(callers)} that still pass it will fail." if callers else ".")})
    for name in sorted(o.keys() & n.keys()):
        diffs = [a for a in PARAM_ATTRS if o[name].get(a) != n[name].get(a)]
        if not diffs:
            continue
        parts = [f"{a.replace('_', ' ')} {_show(o[name].get(a))} → {_show(n[name].get(a))}" for a in diffs]
        sev = "warning" if ("required" in diffs and n[name].get("required")) or "data_type" in diffs else "info"
        out.append({"kind": "parameter_changed", "severity": sev, "parameter": name,
                    "text": f"Parameter `{name}`: " + "; ".join(parts) + "."})
    return out


def _dataset_changes(old: list[dict], new: list[dict]) -> list[dict]:
    out = []
    o = {d["name"]: d for d in old}
    n = {d["name"]: d for d in new}
    for name in sorted(n.keys() - o.keys()):
        d = n[name]
        what = d.get("command_text") if d.get("command_type") == "StoredProcedure" else (
            f"shared dataset {d['reference']}" if d.get("kind") == "shared" else "a query")
        out.append({"kind": "dataset_added", "severity": "info", "dataset": name,
                    "text": f"Dataset `{name}` added, reading {what}.", "sql_diff": _sql_diff(None, d.get("command_text"))
                    if d.get("command_type") != "StoredProcedure" and d.get("kind") != "shared" else []})
    for name in sorted(o.keys() - n.keys()):
        out.append({"kind": "dataset_removed", "severity": "info", "dataset": name,
                    "text": f"Dataset `{name}` removed."})
    for name in sorted(o.keys() & n.keys()):
        a, b = o[name], n[name]
        if a.get("command_type") != b.get("command_type"):
            out.append({"kind": "dataset_command_type", "severity": "info", "dataset": name,
                        "text": f"Dataset `{name}`: command type {_show(a.get('command_type'))} → "
                                f"{_show(b.get('command_type'))}."})
        if (a.get("command_text") or "").strip() != (b.get("command_text") or "").strip():
            if b.get("command_type") == "StoredProcedure" and a.get("command_type") == "StoredProcedure":
                out.append({"kind": "procedure_changed", "severity": "info", "dataset": name,
                            "text": f"Dataset `{name}` now calls `{b.get('command_text')}` instead of "
                                    f"`{a.get('command_text')}`."})
            else:
                out.append({"kind": "query_changed", "severity": "info", "dataset": name,
                            "text": f"Dataset `{name}`: query changed.",
                            "sql_diff": _sql_diff(a.get("command_text"), b.get("command_text"))})
        if a.get("data_source") != b.get("data_source") or a.get("reference") != b.get("reference"):
            out.append({"kind": "dataset_source", "severity": "info", "dataset": name,
                        "text": f"Dataset `{name}`: source {_show(a.get('data_source') or a.get('reference'))} → "
                                f"{_show(b.get('data_source') or b.get('reference'))}."})
        fa = [f["name"] for f in a.get("fields", [])]
        fb = [f["name"] for f in b.get("fields", [])]
        added = [f for f in fb if f not in fa]
        gone = [f for f in fa if f not in fb]
        if added:
            out.append({"kind": "fields_added", "severity": "info", "dataset": name,
                        "text": f"Dataset `{name}`: field{'s' if len(added) > 1 else ''} "
                                f"{', '.join(f'`{f}`' for f in added)} added."})
        if gone:
            out.append({"kind": "fields_removed", "severity": "warning", "dataset": name,
                        "text": f"Dataset `{name}`: field{'s' if len(gone) > 1 else ''} "
                                f"{', '.join(f'`{f}`' for f in gone)} removed; anything that showed or passed "
                                f"{'them' if len(gone) > 1 else 'it'} now gets nothing."})
        qa = {q["name"]: q.get("from_parameters", []) for q in a.get("query_parameters", [])}
        qb = {q["name"]: q.get("from_parameters", []) for q in b.get("query_parameters", [])}
        for q in sorted(qb.keys() - qa.keys()):
            out.append({"kind": "query_parameter_added", "severity": "info", "dataset": name,
                        "text": f"Dataset `{name}`: query parameter `{q}` added"
                                + (f", from {', '.join(qb[q])}." if qb[q] else ".")})
        for q in sorted(qa.keys() - qb.keys()):
            out.append({"kind": "query_parameter_removed", "severity": "info", "dataset": name,
                        "text": f"Dataset `{name}`: query parameter `{q}` removed."})
        for q in sorted(qa.keys() & qb.keys()):
            if qa[q] != qb[q]:
                out.append({"kind": "query_parameter_changed", "severity": "info", "dataset": name,
                            "text": f"Dataset `{name}`: query parameter `{q}` now comes from "
                                    f"{', '.join(qb[q]) or 'an expression or constant'} "
                                    f"(was {', '.join(qa[q]) or 'an expression or constant'})."})
    return out


def _link_key(link: dict) -> tuple:
    return (link["type"], link["item"])


def _link_changes(old: list[dict], new: list[dict]) -> list[dict]:
    out = []
    o = {_link_key(l): l for l in old}
    n = {_link_key(l): l for l in new}
    for key in sorted(n.keys() - o.keys()):
        l = n[key]
        passed = ", ".join(f"`{p['name']}`" for p in l.get("parameters", []) if not p.get("omitted")) or "nothing"
        out.append({"kind": "link_added", "severity": "info",
                    "text": f"{l['type'].capitalize()} `{l['item']}` added, to {l.get('resolved_report') or l['target']}, "
                            f"passing {passed}."})
    for key in sorted(o.keys() - n.keys()):
        l = o[key]
        out.append({"kind": "link_removed", "severity": "info",
                    "text": f"{l['type'].capitalize()} `{l['item']}` to {l.get('resolved_report') or l['target']} removed."})
    for key in sorted(o.keys() & n.keys()):
        a, b = o[key], n[key]
        label = f"{b['type'].capitalize()} `{b['item']}`"
        ta, tb = a.get("resolved_report") or a["target"], b.get("resolved_report") or b["target"]
        if _k(ta) != _k(tb):
            out.append({"kind": "link_target", "severity": "warning",
                        "text": f"{label} now opens {tb} instead of {ta}."})
        if a.get("dataset") != b.get("dataset"):
            out.append({"kind": "link_scope", "severity": "info",
                        "text": f"{label} now repeats over dataset {_show(b.get('dataset'))} "
                                f"(was {_show(a.get('dataset'))})."})
        pa = {p["name"]: p for p in a.get("parameters", []) if not p.get("omitted")}
        pb = {p["name"]: p for p in b.get("parameters", []) if not p.get("omitted")}
        for p in sorted(pb.keys() - pa.keys()):
            out.append({"kind": "link_parameter_added", "severity": "info",
                        "text": f"{label} now passes `{p}` = `{pb[p].get('value')}`."})
        for p in sorted(pa.keys() - pb.keys()):
            out.append({"kind": "link_parameter_removed", "severity": "info",
                        "text": f"{label} no longer passes `{p}`."})
        for p in sorted(pa.keys() & pb.keys()):
            if (pa[p].get("value") or "") != (pb[p].get("value") or ""):
                out.append({"kind": "link_parameter_changed", "severity": "info",
                            "text": f"{label} passes `{p}` = `{pb[p].get('value')}` (was `{pa[p].get('value')}`)."})
    return out


def _source_changes(old: list[dict], new: list[dict]) -> list[dict]:
    out = []
    o = {s["name"]: s for s in old}
    n = {s["name"]: s for s in new}
    for name in sorted(n.keys() - o.keys()):
        s = n[name]
        where = s.get("reference") or "an embedded connection"
        out.append({"kind": "source_added", "severity": "info", "text": f"Data source `{name}` added ({where})."})
    for name in sorted(o.keys() - n.keys()):
        out.append({"kind": "source_removed", "severity": "info", "text": f"Data source `{name}` removed."})
    for name in sorted(o.keys() & n.keys()):
        a, b = o[name], n[name]
        if a.get("reference") != b.get("reference"):
            out.append({"kind": "source_reference", "severity": "warning",
                        "text": f"Data source `{name}` now points to {_show(b.get('reference'))} "
                                f"(was {_show(a.get('reference'))})."})
        if audit.redact(a.get("connect_string")) != audit.redact(b.get("connect_string")):
            out.append({"kind": "source_connection", "severity": "warning",
                        "text": f"Data source `{name}`: connection string changed to "
                                f"`{audit.redact(b.get('connect_string')) or 'none'}`."})
    return out


def _layout_changes(old: dict, new: dict) -> list[dict]:
    out = []
    ia = {i["name"]: i for i in (old or {}).get("items", []) if i.get("name")}
    ib = {i["name"]: i for i in (new or {}).get("items", []) if i.get("name")}
    added, gone = sorted(ib.keys() - ia.keys()), sorted(ia.keys() - ib.keys())
    if added:
        out.append({"kind": "items_added", "severity": "info",
                    "text": f"Report items added: {', '.join(f'`{x}`' for x in added[:10])}"
                            + (f" and {len(added) - 10} more." if len(added) > 10 else ".")})
    if gone:
        out.append({"kind": "items_removed", "severity": "info",
                    "text": f"Report items removed: {', '.join(f'`{x}`' for x in gone[:10])}"
                            + (f" and {len(gone) - 10} more." if len(gone) > 10 else ".")})
    ea = sorted((e.get("where") or "", e.get("expression") or "") for e in (old or {}).get("expressions", []))
    eb = sorted((e.get("where") or "", e.get("expression") or "") for e in (new or {}).get("expressions", []))
    if ea != eb:
        changed = len(set(eb) - set(ea))
        removed = len(set(ea) - set(eb))
        bits = [f"{changed} new or edited" if changed else "", f"{removed} gone" if removed else ""]
        out.append({"kind": "expressions_changed", "severity": "info",
                    "text": "Expressions: " + ", ".join(b for b in bits if b) + "."})
    ca = (old or {}).get("custom_code") or {}
    cb = (new or {}).get("custom_code") or {}
    if (ca.get("code") or "") != (cb.get("code") or ""):
        fa = {f.get("name") for f in ca.get("functions", [])}
        fb = {f.get("name") for f in cb.get("functions", [])}
        bits = []
        if fb - fa:
            bits.append("adds " + ", ".join(f"`{x}`" for x in sorted(fb - fa)))
        if fa - fb:
            bits.append("removes " + ", ".join(f"`{x}`" for x in sorted(fa - fb)))
        out.append({"kind": "custom_code_changed", "severity": "warning",
                    "text": "Custom VB code changed" + (f" ({'; '.join(bits)})" if bits else "")
                            + ". Test every expression that calls it."})
    return out


def _ancestors(report_map: dict, name: str) -> list[str]:
    incoming: dict[str, list[str]] = {}
    for parent, rpt in (report_map.get("reports") or {}).items():
        for link in rpt.get("links", []):
            if link["type"] == "subreport" and link.get("resolved_report"):
                incoming.setdefault(_k(link["resolved_report"]), []).append(parent)
    out, todo, seen = [], [name], {_k(name)}
    while todo:
        for p in incoming.get(_k(todo.pop()), []):
            if _k(p) not in seen:
                seen.add(_k(p))
                out.append(p)
                todo.append(p)
    return sorted(out)


def _parents(report_map: dict, name: str) -> list[dict]:
    return [{"parent": parent, "type": link["type"], "item": link["item"]}
            for parent, rpt in (report_map.get("reports") or {}).items() for link in rpt.get("links", [])
            if _k(link.get("resolved_report") or link.get("target", "").rsplit("/", 1)[-1]) == _k(name)]


def _tables(lineage: dict, report: str) -> dict[str, set[str]]:
    """table name -> columns read, for one report."""
    out: dict[str, set[str]] = {}
    for t in lineage["tables"].values():
        if report in t["reports"]:
            out.setdefault(t["name"], set())
        for c in t["columns"]:
            if any(r["report"] == report for r in c["reads"]):
                out.setdefault(t["name"], set()).add(c["name"])
    return out


def _lineage_changes(la: dict, lb: dict, report: str) -> list[dict]:
    ta, tb = _tables(la, report), _tables(lb, report)
    out = []
    new_tables = sorted(tb.keys() - ta.keys(), key=str.lower)
    old_tables = sorted(ta.keys() - tb.keys(), key=str.lower)
    if new_tables:
        out.append({"kind": "tables_added", "severity": "info",
                    "text": "Now reads " + ", ".join(f"`{t}`" + (f" ({', '.join(sorted(tb[t]))})" if tb[t] else "")
                                                     for t in new_tables) + "."})
    if old_tables:
        out.append({"kind": "tables_removed", "severity": "info",
                    "text": "No longer reads " + ", ".join(f"`{t}`" for t in old_tables) + "."})
    for t in sorted(ta.keys() & tb.keys(), key=str.lower):
        plus, minus = sorted(tb[t] - ta[t]), sorted(ta[t] - tb[t])
        if plus or minus:
            bits = ([f"now reads {', '.join(f'`{c}`' for c in plus)}"] if plus else []) + \
                   ([f"no longer reads {', '.join(f'`{c}`' for c in minus)}"] if minus else [])
            out.append({"kind": "columns_changed", "severity": "info", "text": f"`{t}`: " + "; ".join(bits) + "."})
    return out


def _issue_key(i: dict) -> tuple:
    return (i["severity"], _k(i["report"]), i["message"])


def _finding_key(f: dict) -> tuple:
    return (f["rule"], _k(f["report"]), f["detail"])


def review(base_map: dict, head_map: dict, base_dir: Path | None = None, head_dir: Path | None = None,
           prefix: str = "", files: list[dict] | None = None) -> dict:
    """Everything the comment says, as data."""
    ra = {_k(n): r for n, r in (base_map.get("reports") or {}).items()}
    rb = {_k(n): r for n, r in (head_map.get("reports") or {}).items()}
    la = lineage_mod.build_lineage(base_map) if ra else {"tables": {}, "reports": {}}
    lb = lineage_mod.build_lineage(head_map) if rb else {"tables": {}, "reports": {}}

    # git renames: compare the old report with the new one instead of listing a removal and an addition
    renamed = {}
    for f in files or []:
        if f["status"] == "R" and f["path"].lower().endswith(".rdl"):
            old, new = _k(Path(f["old"]).stem), _k(Path(f["path"]).stem)
            if old != new and old in ra and new in rb and old not in rb and new not in ra:
                renamed[new] = old

    # files in the head that failed to parse show up as a missing report; say so instead of "removed"
    broken = {_k(Path(i["report"]).stem): i["message"].split(": ", 1)[-1] for i in head_map.get("issues", [])
              if i["severity"] == "error" and i["report"].lower().endswith(REPORT_EXT)}

    reports = []
    for k in sorted((ra.keys() - set(renamed.values())) | rb.keys()):
        a, b = ra.get(renamed.get(k, k)), rb.get(k)
        name = (b or a)["name"]
        file = prefix + (b or a).get("file", f"{name}.rdl")
        if k in renamed:
            changes = [{"kind": "report_renamed", "severity": "info",
                        "text": f"Renamed from {a['name']}."}]
            changes += (_param_changes(a["parameters"], b["parameters"], name, _parents(head_map, name))
                        + _source_changes(a["data_sources"], b["data_sources"])
                        + _dataset_changes(a["datasets"], b["datasets"])
                        + _link_changes(a["links"], b["links"])
                        + _layout_changes(a.get("layout"), b.get("layout")))
            entry = {"report": name, "file": file, "status": "renamed", "renamed_from": a["name"],
                     "changes": changes}
        elif a is None:
            entry = {"report": name, "file": file, "status": "added",
                     "changes": [{"kind": "report_added", "severity": "info",
                                  "text": f"New report with {len(b['parameters'])} parameter"
                                          f"{'' if len(b['parameters']) == 1 else 's'}, {len(b['datasets'])} dataset"
                                          f"{'' if len(b['datasets']) == 1 else 's'} and {len(b['links'])} link"
                                          f"{'' if len(b['links']) == 1 else 's'}."}]
                     + _lineage_changes(la, lb, name)}
        elif b is None and k in broken:
            entry = {"report": name, "file": file, "status": "unreadable",
                     "changes": [{"kind": "report_unreadable", "severity": "error",
                                  "text": f"The file no longer parses: {broken[k]}"}]}
        elif b is None:
            callers = sorted({p["parent"] for p in _parents(head_map, name)})
            entry = {"report": name, "file": file, "status": "removed",
                     "changes": [{"kind": "report_removed", "severity": "warning" if callers else "info",
                                  "text": "Report removed" + (f", but {', '.join(callers)} still link"
                                                              f"{'s' if len(callers) == 1 else ''} to it."
                                                              if callers else ".")}]}
        else:
            changes = (_param_changes(a["parameters"], b["parameters"], name, _parents(head_map, name))
                       + _source_changes(a["data_sources"], b["data_sources"])
                       + _dataset_changes(a["datasets"], b["datasets"])
                       + _link_changes(a["links"], b["links"])
                       + _layout_changes(a.get("layout"), b.get("layout"))
                       + _lineage_changes(la, lb, name))
            if a.get("rdl_version") != b.get("rdl_version"):
                changes.insert(0, {"kind": "rdl_version", "severity": "info",
                                   "text": f"RDL schema {a.get('rdl_version')} → {b.get('rdl_version')}."})
            if not changes:
                continue
            entry = {"report": name, "file": file, "status": "changed", "changes": changes}
        entry["contained_in"] = _ancestors(head_map if b else base_map, name)
        reports.append(entry)

    shared = []
    for kind, label in (("shared_datasets", "Shared dataset"), ("shared_data_sources", "Shared data source")):
        sa = {_k(n): v for n, v in (base_map.get(kind) or {}).items()}
        sb = {_k(n): v for n, v in (head_map.get(kind) or {}).items()}
        for k in sorted(sa.keys() | sb.keys()):
            a, b = sa.get(k), sb.get(k)
            name = (b or a)["name"]
            if a is None:
                shared.append({"name": name, "kind": kind, "text": f"{label} `{name}` added."})
                continue
            if b is None:
                shared.append({"name": name, "kind": kind, "text": f"{label} `{name}` removed."})
                continue
            a_s = {**a, "connect_string": audit.redact(a.get("connect_string"))} if "connect_string" in a else a
            b_s = {**b, "connect_string": audit.redact(b.get("connect_string"))} if "connect_string" in b else b
            if json.dumps(a_s, sort_keys=True) != json.dumps(b_s, sort_keys=True):
                users = _shared_users(head_map, name, kind)
                entry = {"name": name, "kind": kind, "text": f"{label} `{name}` changed"
                         + (f"; used by {', '.join(users)}." if users else ".")}
                if kind == "shared_datasets" and (a.get("command_text") or "") != (b.get("command_text") or ""):
                    entry["sql_diff"] = _sql_diff(a.get("command_text"), b.get("command_text"))
                shared.append(entry)

    ia = {_issue_key(i): i for i in base_map.get("issues", [])}
    ib = {_issue_key(i): i for i in head_map.get("issues", [])}
    new_issues = [ib[k] for k in ib if k not in ia]
    fixed_issues = [ia[k] for k in ia if k not in ib]
    fa = {_finding_key(f): f for f in (audit.audit_estate(base_map, base_dir) if ra else [])}
    fb = {_finding_key(f): f for f in (audit.audit_estate(head_map, head_dir) if rb else [])}
    new_findings = [fb[k] for k in fb if k not in fa]
    fixed_findings = [fa[k] for k in fa if k not in fb]

    touched = {_k(r["report"]) for r in reports}
    retest = sorted({p for r in reports if r["status"] not in ("removed", "unreadable") for p in r["contained_in"]
                     if _k(p) not in touched}
                    | {u for s in shared for u in _shared_users(head_map, s["name"], s["kind"])
                       if _k(u) not in touched})
    summary = {
        "reports_changed": sum(1 for r in reports if r["status"] in ("changed", "renamed")),
        "reports_added": sum(1 for r in reports if r["status"] == "added"),
        "reports_removed": sum(1 for r in reports if r["status"] == "removed"),
        "shared_changed": len(shared),
        "new_wiring": {s: sum(1 for i in new_issues if i["severity"] == s) for s in WIRING},
        "fixed_wiring": len(fixed_issues),
        "new_security": {s: sum(1 for f in new_findings if f["severity"] == s) for s in SECURITY},
        "fixed_security": len(fixed_findings),
        "retest": retest,
    }
    unchanged = []
    if files:
        semantic = {_k(Path(r["file"]).stem) for r in reports} | {_k(s["name"]) for s in shared}
        unchanged = sorted(f["path"] for f in files if f["status"] != "D" and _k(Path(f["path"]).stem) not in semantic)
    return {"tool": TOOL, "version": VERSION, "summary": summary, "reports": reports, "shared": shared,
            "new_issues": new_issues, "fixed_issues": fixed_issues, "new_findings": new_findings,
            "fixed_findings": fixed_findings, "files": files or [], "no_semantic_change": unchanged}


def _shared_users(report_map: dict, name: str, kind: str) -> list[str]:
    out = set()
    for rname, rpt in (report_map.get("reports") or {}).items():
        if kind == "shared_datasets":
            refs = [d.get("reference") for d in rpt.get("datasets", []) if d.get("kind") == "shared"]
        else:
            refs = [s.get("reference") for s in rpt.get("data_sources", []) if s.get("kind") == "shared"]
        if any(_k((r or "").rsplit("/", 1)[-1]) == _k(name) for r in refs):
            out.add(rname)
    return sorted(out)


# --------------------------------------------------------------------------- the comment

def md(text) -> str:
    """Report content made safe for a GitHub comment: no tables broken, no HTML, no @mentions."""
    s = str(text if text is not None else "")
    s = s.replace("\\", "\\\\").replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")
    s = s.replace("@", "@\u200b").replace("\r", " ").replace("\n", " ")
    return s


def _inline(text: str) -> str:
    """A change line: escape everything but the backtick spans the reviewer wrote around names."""
    parts = re.split(r"(`[^`]*`)", text)
    out = []
    for p in parts:
        if p.startswith("`") and p.endswith("`") and len(p) >= 2:
            inner = p[1:-1].replace("\n", " ")
            fence = "``" if "`" in inner else "`"
            out.append(f"{fence}{inner}{fence}")
        else:
            out.append(md(p))
    return "".join(out)


def _fenced(lines: list[str], lang: str = "diff") -> list[str]:
    body = "\n".join(lines)
    ticks = max((len(m) for m in re.findall(r"`+", body)), default=0)
    fence = "`" * max(3, ticks + 1)
    return [f"{fence}{lang}", *lines, fence]


def _plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


def render_markdown(rv: dict, title: str = "SSRS report review") -> str:
    s = rv["summary"]
    new_w = sum(s["new_wiring"][x] for x in ("error", "warning"))
    new_sec = sum(s["new_security"][x] for x in ("critical", "high", "medium"))
    counts = [f"{s[key]} {word}" for key, word in (("reports_changed", "changed"), ("reports_added", "added"),
                                                    ("reports_removed", "removed")) if s[key]]
    total = s["reports_changed"] + s["reports_added"] + s["reports_removed"]
    if not total:
        scope = "No report changed"
    elif len(counts) == 1:
        scope = f"{_plural(total, 'report')} {counts[0].split(' ', 1)[1]}"
    else:
        scope = f"{_plural(total, 'report')}: {', '.join(counts)}"
    if s["shared_changed"]:
        scope += f", and {_plural(s['shared_changed'], 'shared file')} changed"
    out = [MARKER, f"## {md(title)}", ""]
    if new_w or new_sec:
        bits = []
        if s["new_wiring"]["error"]:
            bits.append(_plural(s["new_wiring"]["error"], "wiring error"))
        if s["new_wiring"]["warning"]:
            bits.append(_plural(s["new_wiring"]["warning"], "wiring warning"))
        for lvl in ("critical", "high", "medium"):
            if s["new_security"][lvl]:
                bits.append(_plural(s["new_security"][lvl], f"{lvl} security finding"))
        joined = bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1]
        out.append(f":warning: This change adds {joined}. {scope}.")
    else:
        out.append(f":white_check_mark: No new wiring problems or security findings. {scope}.")
    fixed = []
    if s["fixed_wiring"]:
        fixed.append(_plural(s["fixed_wiring"], "wiring problem"))
    if s["fixed_security"]:
        fixed.append(_plural(s["fixed_security"], "security finding"))
    if fixed:
        out.append(f"It fixes {' and '.join(fixed)}.")
    if s["retest"]:
        out += ["", f"**Retest:** {', '.join(md(r) for r in s['retest'])}, because "
                    f"{'it contains' if len(s['retest']) == 1 else 'they contain'} a changed subreport or shared file."]

    if rv["new_issues"] or rv["new_findings"]:
        out += ["", "### New problems", ""]
        icon = {"error": ":x:", "warning": ":warning:", "info": ":information_source:"}
        for i in rv["new_issues"]:
            out.append(f"- {icon[i['severity']]} **{md(i['report'])}** ({i['severity']}): {md(i['message'])}")
        sicon = {"critical": ":x:", "high": ":x:", "medium": ":warning:", "low": ":information_source:",
                 "info": ":information_source:"}
        for f in rv["new_findings"]:
            ev = (" Evidence (redacted): " + _inline(f"`{f['evidence'].replace('`', '')}`")) if f.get("evidence") else ""
            out.append(f"- {sicon[f['severity']]} **{md(f['report'])}** (security, {f['severity']}, "
                       f"`{f['rule']}`): {md(f['detail'])}{ev}")
    if rv["fixed_issues"] or rv["fixed_findings"]:
        out += ["", "### Fixed", ""]
        out += [f"- **{md(i['report'])}** ({i['severity']}): {md(i['message'])}" for i in rv["fixed_issues"]]
        out += [f"- **{md(f['report'])}** (security, {f['severity']}, `{f['rule']}`): {md(f['detail'])}"
                for f in rv["fixed_findings"]]

    for r in rv["reports"]:
        badge = {"added": " (new)", "removed": " (removed)", "changed": "", "renamed": " (renamed)",
                 "unreadable": " (can't be read)"}[r["status"]]
        out += ["", f"### {md(r['report'])}{badge}", "", f"`{r['file'].replace('`', '')}`"
                + (f" · used inside {', '.join(md(x) for x in r['contained_in'])}" if r["contained_in"] else ""), ""]
        diffs = []
        for c in r["changes"]:
            out.append(f"- {_inline(c['text'])}")
            if c.get("sql_diff"):
                diffs.append((c.get("dataset") or "query", c["sql_diff"]))
        for ds, lines in diffs:
            out += ["", f"<details><summary>SQL diff: {md(ds)}</summary>", "", *_fenced(lines), "", "</details>"]
    if rv["shared"]:
        out += ["", "### Shared files", ""]
        for sh in rv["shared"]:
            out.append(f"- {_inline(sh['text'])}")
        for sh in rv["shared"]:
            if sh.get("sql_diff"):
                out += ["", f"<details><summary>SQL diff: {md(sh['name'])}</summary>", "", *_fenced(sh["sql_diff"]),
                        "", "</details>"]
    if rv["no_semantic_change"]:
        out += ["", "Changed with no effect on data, parameters, links or layout: "
                + ", ".join(f"`{p.replace('`', '')}`" for p in rv["no_semantic_change"]) + "."]
    out += ["", f"<sub>[ssrs-rdl-mapper](https://github.com/amarmanthena/ssrs-rdl-mapper) PR review {VERSION}. "
                "It reads the report files and runs nothing in them. Tables come from reading each query; "
                "stored procedure bodies aren't in report files, so changes inside a procedure aren't seen.</sub>"]
    text = "\n".join(out) + "\n"
    if len(text) > MAX_COMMENT:
        text = text[:MAX_COMMENT].rsplit("\n", 1)[0] + "\n\n_The review was cut to fit a comment; the full "\
               "version is in the job's review.md._\n"
    return text


def exit_code(rv: dict, wiring: str | None, security: str | None) -> int:
    s = rv["summary"]
    if wiring and any(s["new_wiring"][lvl] for lvl in WIRING[:WIRING.index(wiring) + 1]):
        return 1
    if security and any(s["new_security"][lvl] for lvl in SECURITY[:SECURITY.index(security) + 1]):
        return 1
    return 0


# --------------------------------------------------------------------------- command line

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Review a change to SSRS report files.")
    ap.add_argument("--base", type=Path, help="folder with the reports before the change")
    ap.add_argument("--head", type=Path, help="folder with the reports after the change")
    ap.add_argument("--git", nargs=2, metavar=("BASE", "HEAD"), help="compare two commits instead of two folders")
    ap.add_argument("--repo", type=Path, default=Path("."), help="git repository for --git (default .)")
    ap.add_argument("--path", default=".", help="folder inside the repository that holds the reports (default .)")
    ap.add_argument("--path-prefix", default=None, help="prefix shown before each report file in the comment")
    ap.add_argument("--title", default="SSRS report review", help="heading of the comment")
    ap.add_argument("--out", type=Path, help="write review.md and review.json to this folder")
    ap.add_argument("--format", choices=["md", "json"], default="md", help="what to print without --out")
    ap.add_argument("--fail-on-wiring", choices=WIRING, help="exit 1 if the change adds a wiring problem this bad")
    ap.add_argument("--fail-on-security", choices=SECURITY, help="exit 1 if the change adds a finding this bad")
    args = ap.parse_args(argv)
    if bool(args.git) == bool(args.base or args.head):
        ap.error("give either --git BASE HEAD or --base and --head")
    if not args.git and not (args.base and args.head):
        ap.error("--base and --head go together")
    tmp = None
    try:
        if args.git:
            base_ref, head_ref = args.git
            repo = args.repo.resolve()
            mb = merge_base(repo, base_ref, head_ref)
            tmp = Path(tempfile.mkdtemp(prefix="ssrs-review-"))
            base_dir = extract(repo, mb, args.path, tmp / "base")
            head_dir = extract(repo, head_ref, args.path, tmp / "head")
            files = changed_files(repo, mb, head_ref, args.path)
            spec = args.path.strip("/")
            prefix = args.path_prefix if args.path_prefix is not None else (f"{spec}/" if spec not in ("", ".") else "")
        else:
            for p in (args.base, args.head):
                if not p.exists():
                    ap.error(f"{p} does not exist")
            base_dir, head_dir, files = args.base, args.head, None
            prefix = args.path_prefix or ""
        rv = review(build_map(base_dir), build_map(head_dir), base_dir, head_dir, prefix, files)
    except (ReviewError, rdl_map.RdlError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    text = render_markdown(rv, args.title)
    data = json.dumps(rv, indent=2, ensure_ascii=False) + "\n"
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "review.md").write_text(text, encoding="utf-8")
        (args.out / "review.json").write_text(data, encoding="utf-8")
        s = rv["summary"]
        print(f"{s['reports_changed']} changed, {s['reports_added']} added, {s['reports_removed']} removed; "
              f"{_plural(sum(s['new_wiring'].values()), 'new wiring issue')}, "
              f"{_plural(sum(s['new_security'].values()), 'new security finding')} -> {args.out}")
    else:
        sys.stdout.write(text if args.format == "md" else data)
    return exit_code(rv, args.fail_on_wiring, args.fail_on_security)


if __name__ == "__main__":
    sys.exit(main())
