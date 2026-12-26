#!/usr/bin/env python3
"""Review a whole SSRS estate: usage and retirement, query tuning hints, migration effort, lineage to tables
and columns, and one dashboard that joins them.

Builds on the sibling skills: the report map from ssrs-report-mapper, the execution log reader and traces
from ssrs-perf-trace, and the report classifier from ssrs-to-bi.

    estate.py usage     execution-log.csv --map report-map.json --catalog catalog.csv
    estate.py tuning    --map report-map.json --log execution-log.csv --sql procs/
    estate.py estimate  --map report-map.json --log execution-log.csv --catalog catalog.csv
    estate.py lineage   --map report-map.json --sql procs/ --impact dbo.Orders.OrderDate
    estate.py dashboard --map report-map.json --log execution-log.csv --catalog catalog.csv --sql procs/ --out estate/

Standard library only. Python 3.11 or newer.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dashboard  # noqa: E402
import estate_common as ec  # noqa: E402
import lifecycle  # noqa: E402
import lineage  # noqa: E402
import migration_estimate  # noqa: E402
import query_tuning  # noqa: E402
import usage_finder  # noqa: E402


def _source_args(ap):
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--map", type=Path, help="report-map.json from ssrs-report-mapper")
    g.add_argument("--reports", type=Path, help="folder of .rdl files to map on the fly")


def _out_args(ap, formats):
    ap.add_argument("--out", type=Path, help="write the files to this folder instead of printing")
    ap.add_argument("--format", choices=formats, default=formats[0], help="what to print without --out")


def _links(ap, items):
    out = []
    for item in items:
        label, sep, url = item.partition("=")
        if not sep or not label.strip() or not url.strip():
            ap.error(f"--link expects LABEL=URL, got {item!r}")
        out.append((label.strip(), url.strip()))
    return out


def _check(ap, *paths):
    for p in paths:
        if p and not Path(p).exists():
            ap.error(f"{p} does not exist")


def _emit(args, outputs: dict, chosen: list[str]):
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        for k in chosen:
            name, make = outputs[k]
            (args.out / name).write_text(make(), encoding="utf-8")
    else:
        sys.stdout.write(outputs[chosen[0]][1]())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Review an SSRS estate: usage, tuning, migration effort, lineage.")
    sub = ap.add_subparsers(dest="command", required=True)

    u = sub.add_parser("usage", help="which reports people open, and which can be retired")
    u.add_argument("logs", nargs="+", type=Path, help="ExecutionLog3 exports (.csv, .tsv, .json or .jsonl)")
    _source_args(u)
    u.add_argument("--catalog", type=Path, help="export of ReportServer.dbo.Catalog, to include deployed reports")
    u.add_argument("--days", type=int, help="only count the last N days of log")
    u.add_argument("--low-runs", type=int, default=5, help="runs at or below this count as low use (default 5)")
    _out_args(u, ["md", "json"])

    t = sub.add_parser("tuning", help="slowest datasets, their SQL, and what to change")
    _source_args(t)
    g = t.add_mutually_exclusive_group()
    g.add_argument("--log", nargs="+", type=Path, help="ExecutionLog3 exports, traced on the fly")
    g.add_argument("--perf", type=Path, help="perf-trace.json from ssrs-perf-trace")
    t.add_argument("--sql", type=Path, help="folder of CREATE PROCEDURE scripts, to check procedure bodies")
    _out_args(t, ["md", "json"])

    e = sub.add_parser("estimate", help="migration effort per report and a sized backlog")
    _source_args(e)
    e.add_argument("--log", nargs="+", type=Path, help="ExecutionLog3 exports, for usage and per-row queries")
    e.add_argument("--catalog", type=Path, help="export of ReportServer.dbo.Catalog")
    e.add_argument("--usage", type=Path, help="usage.json from 'estate.py usage', instead of --log")
    _out_args(e, ["md", "json", "csv"])

    li = sub.add_parser("lineage", help="tables and columns each report reads, and what a change breaks")
    _source_args(li)
    li.add_argument("--sql", type=Path, help="folder of CREATE PROCEDURE scripts, to read procedure bodies")
    li.add_argument("--impact", metavar="TABLE[.COLUMN]", help="show what reads this table or column")
    _out_args(li, ["md", "json"])

    lc = sub.add_parser("lifecycle", help="Microsoft SSRS support dates, urgency for your version, migration context")
    lc.add_argument("--map", type=Path, help="report-map.json, to count RDL schema versions in the estate")
    lc.add_argument("--reports", type=Path, help="folder of .rdl files to map on the fly")
    lc.add_argument("--server-version", help="your SSRS version, e.g. 2016, 2019 or 2022")
    _out_args(lc, ["md", "json"])

    d = sub.add_parser("dashboard", help="every view joined in one page, plus all the files above")
    _source_args(d)
    d.add_argument("--log", nargs="+", type=Path, help="ExecutionLog3 exports")
    d.add_argument("--catalog", type=Path, help="export of ReportServer.dbo.Catalog")
    d.add_argument("--sql", type=Path, help="folder of CREATE PROCEDURE scripts")
    d.add_argument("--days", type=int, help="only count the last N days of log for usage")
    d.add_argument("--low-runs", type=int, default=5)
    d.add_argument("--title", default="SSRS estate", help="heading of the HTML page")
    d.add_argument("--link", action="append", default=[], metavar="LABEL=URL",
                   help="add a link to the page header, e.g. 'Report map=../' (repeatable)")
    d.add_argument("--perf-url", help="URL of the performance traces page, for links to each report and trace")
    _out_args(d, ["html", "json", "md"])

    args = ap.parse_args(argv)
    _check(ap, args.map, args.reports, *(getattr(args, "logs", None) or []), *(getattr(args, "log", None) or []),
           getattr(args, "catalog", None), getattr(args, "sql", None), getattr(args, "perf", None),
           getattr(args, "usage", None))
    try:
        report_map = ec.load_map(args.map, args.reports) if (args.map or args.reports) else None
        if args.command == "lifecycle":
            res = lifecycle.build_lifecycle(report_map, args.server_version)
            _emit(args, {"md": ("lifecycle.md", lambda: lifecycle.render_markdown(res)),
                         "json": ("lifecycle.json", lambda: ec.dump(res))},
                  ["md", "json"] if args.out else [args.format])
            return 0
        if args.command == "usage":
            rows, _ = ec.read_log(args.logs)
            perf = ec.build_perf(args.logs, report_map)
            res = usage_finder.build_usage(rows, report_map, ec.read_catalog(args.catalog), perf, args.days,
                                           args.low_runs)
            _emit(args, {"md": ("usage.md", lambda: usage_finder.render_markdown(res)),
                         "json": ("usage.json", lambda: ec.dump(res))}, ["md", "json"] if args.out else [args.format])
            if args.out:
                s = res["summary"]
                print(f"{s['reports']} reports, {s['retire_candidates']} retire candidates -> {args.out}")
        elif args.command == "tuning":
            perf = (json.loads(args.perf.read_text(encoding="utf-8")) if args.perf
                    else ec.build_perf(args.log, report_map) if args.log else None)
            res = query_tuning.build_tuning(report_map, perf, ec.read_sql_dir(args.sql))
            _emit(args, {"md": ("tuning.md", lambda: query_tuning.render_markdown(res)),
                         "json": ("tuning.json", lambda: ec.dump(res))}, ["md", "json"] if args.out else [args.format])
            if args.out:
                print(f"{res['summary']['datasets']} datasets, {res['summary']['warnings']} warnings -> {args.out}")
        elif args.command == "estimate":
            usage, tuning = None, None
            if args.usage:
                usage = json.loads(args.usage.read_text(encoding="utf-8"))
            elif args.log:
                rows, _ = ec.read_log(args.log)
                perf = ec.build_perf(args.log, report_map)
                usage = usage_finder.build_usage(rows, report_map, ec.read_catalog(args.catalog), perf)
                tuning = query_tuning.build_tuning(report_map, perf)
            res = migration_estimate.build_estimate(report_map, usage, tuning)
            _emit(args, {"md": ("estimate.md", lambda: migration_estimate.render_markdown(res)),
                         "json": ("estimate.json", lambda: ec.dump(res)),
                         "csv": ("backlog.csv", lambda: migration_estimate.render_csv(res))},
                  ["md", "json", "csv"] if args.out else [args.format])
            if args.out:
                s = res["summary"]
                print(f"{s['backlog_items']} backlog items, {s['days_low']:g}-{s['days_high']:g} days -> {args.out}")
        elif args.command == "lineage":
            res = lineage.build_lineage(report_map, ec.read_sql_dir(args.sql))
            if args.impact:
                hit = lineage.impact(res, args.impact)
                sys.stdout.write(lineage.render_impact(hit) if args.format == "md" else ec.dump(hit))
                return 0 if hit["found"] else 1
            _emit(args, {"md": ("lineage.md", lambda: lineage.render_markdown(res)),
                         "json": ("lineage.json", lambda: ec.dump(res))}, ["md", "json"] if args.out else [args.format])
            if args.out:
                print(f"{res['summary']['tables']} tables, {res['summary']['columns']} columns -> {args.out}")
        else:
            links = _links(ap, args.link)
            rows = perf = None
            if args.log:
                rows, _ = ec.read_log(args.log)
                perf = ec.build_perf(args.log, report_map)
            est = dashboard.build_estate(report_map, perf, rows, ec.read_catalog(args.catalog),
                                         ec.read_sql_dir(args.sql), args.days, args.low_runs)
            outputs = {
                "html": ("estate.html", lambda: dashboard.render_html(est, args.title, links, args.perf_url)),
                "json": ("estate.json", lambda: ec.dump(estate_summary(est))),
                "md": ("estate.md", lambda: dashboard.render_markdown(est)),
            }
            if args.out:
                _emit(args, outputs, ["html", "json", "md"])
                parts = {"tuning.json": est["tuning"], "estimate.json": est["estimate"], "lineage.json": est["lineage"]}
                if est["usage"]:
                    parts["usage.json"] = est["usage"]
                    (args.out / "usage.md").write_text(usage_finder.render_markdown(est["usage"]), encoding="utf-8")
                for name, obj in parts.items():
                    (args.out / name).write_text(ec.dump(obj), encoding="utf-8")
                (args.out / "tuning.md").write_text(query_tuning.render_markdown(est["tuning"]), encoding="utf-8")
                (args.out / "estimate.md").write_text(migration_estimate.render_markdown(est["estimate"]), encoding="utf-8")
                (args.out / "backlog.csv").write_text(migration_estimate.render_csv(est["estimate"]), encoding="utf-8")
                (args.out / "lineage.md").write_text(lineage.render_markdown(est["lineage"]), encoding="utf-8")
                s = est["summary"]
                print(f"{s['reports']} reports, {s['retire_reports'] or 0} to retire, {s['tuning_warnings']} tuning "
                      f"warnings, {s['days_low']:g}-{s['days_high']:g} migration days -> {args.out}")
            else:
                sys.stdout.write(outputs[args.format][1]())
    except ec.EstateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def estate_summary(est: dict) -> dict:
    """estate.json: the joined view without the detail that the per-tool files already hold."""
    return {k: v for k, v in est.items() if k not in ("usage", "tuning", "estimate", "lineage")}


if __name__ == "__main__":
    sys.exit(main())
