#!/usr/bin/env python3
"""Describe every report in an SSRS estate in plain English: what it shows, by what and filtered how, who uses
it, where its data comes from, and whether to keep it.

Builds on the sibling skills: the report map (ssrs-report-mapper), usage, lineage and tuning (ssrs-estate),
the execution log reader (ssrs-perf-trace) and the security audit (ssrs-security). Descriptions come from
templates and a glossary, so they work offline and the same inputs always give the same words.

    catalog.py --map report-map.json --log execution-log.csv --catalog catalog.csv --sql procs/ --out catalog/
    catalog.py --reports reports/ --glossary our-terms.csv --format md

Standard library only. Python 3.11 or newer.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import describe  # noqa: E402  (puts the ssrs-estate and ssrs-security folders on the path)
import estate_common as ec  # noqa: E402
import glossary as gl  # noqa: E402
import query_tuning  # noqa: E402
import render  # noqa: E402
import usage_finder  # noqa: E402


def _security(report_map: dict) -> list[dict]:
    try:
        import audit  # noqa: PLC0415  (ssrs-security)
    except ImportError:
        return []
    return audit.audit_estate(report_map)


def build_catalog(report_map: dict, logs: list[Path] | None = None, catalog: Path | None = None,
                  sql: Path | None = None, glossaries: list[Path] | None = None, days: int | None = None,
                  low_runs: int = 5, estate_url: str | None = None, default_glossary: bool = True) -> dict:
    procs = ec.read_sql_dir(sql)
    usage = perf = None
    if logs:
        rows, _ = ec.read_log(logs)
        perf = ec.build_perf(logs, report_map)
        usage = usage_finder.build_usage(rows, report_map, ec.read_catalog(catalog), perf, days, low_runs)
    tuning = query_tuning.build_tuning(report_map, perf, procs)
    g = gl.Glossary.load(glossaries, default=default_glossary)
    return describe.Catalog(report_map, g, usage, None, tuning, _security(report_map), procs,
                            estate_url=estate_url).build()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Describe every SSRS report in plain English, with the facts behind "
                                             "each sentence.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--map", type=Path, help="report-map.json from ssrs-report-mapper")
    src.add_argument("--reports", type=Path, help="folder of .rdl files to map on the fly")
    ap.add_argument("--log", nargs="+", type=Path, help="ExecutionLog3 exports, for usage and status")
    ap.add_argument("--catalog", type=Path, help="export of ReportServer.dbo.Catalog, to add deployed-only reports")
    ap.add_argument("--sql", type=Path, help="folder of CREATE PROCEDURE scripts, to describe procedure datasets")
    ap.add_argument("--glossary", action="append", default=[], type=Path, metavar="CSV",
                    help="your own term,plain,kind glossary, read after the default one (repeatable)")
    ap.add_argument("--no-default-glossary", action="store_true", help="use only the --glossary files")
    ap.add_argument("--days", type=int, help="only count the last N days of log")
    ap.add_argument("--low-runs", type=int, default=5, help="runs at or below this count as low use (default 5)")
    ap.add_argument("--estate-url", help="URL of the ssrs-estate dashboard, to link each table to its lineage")
    ap.add_argument("--title", default="Report catalog", help="heading of the HTML and Markdown")
    ap.add_argument("--link", action="append", default=[], metavar="LABEL=URL",
                    help="add a link to the page header, e.g. 'Estate dashboard=../estate/' (repeatable)")
    ap.add_argument("--out", type=Path, help="write catalog.html, catalog.md, catalog.csv and catalog.json here")
    ap.add_argument("--format", choices=["md", "json", "csv", "html"], default="md",
                    help="what to print without --out")
    args = ap.parse_args(argv)
    for p in [args.map, args.reports, args.catalog, args.sql, *(args.log or []), *args.glossary]:
        if p and not Path(p).exists():
            ap.error(f"{p} does not exist")
    if args.catalog and not args.log:
        ap.error("--catalog needs --log: deployed-only reports are found through the usage finder")
    links = []
    for item in args.link:
        label, sep, url = item.partition("=")
        if not sep or not label.strip() or not url.strip():
            ap.error(f"--link expects LABEL=URL, got {item!r}")
        links.append((label.strip(), url.strip()))
    try:
        report_map = ec.load_map(args.map, args.reports)
        cat = build_catalog(report_map, args.log, args.catalog, args.sql, args.glossary, args.days, args.low_runs,
                            args.estate_url, not args.no_default_glossary)
    except (ec.EstateError, gl.GlossaryError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    outputs = {
        "md": ("catalog.md", lambda: render.render_markdown(cat, args.title)),
        "json": ("catalog.json", lambda: json.dumps(cat, indent=1, default=str) + "\n"),
        "csv": ("catalog.csv", lambda: render.render_csv(cat)),
        "html": ("catalog.html", lambda: render.render_html(cat, args.title, links)),
    }
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        for name, make in outputs.values():
            (args.out / name).write_text(make(), encoding="utf-8")
        s = cat["summary"]
        counts = ", ".join(f"{n} {k}" for k, n in s["by_status"].items())
        print(f"{s['reports']} reports ({counts}), {s['flags']} flags -> {args.out}")
    else:
        sys.stdout.write(outputs[args.format][1]())
    return 0


if __name__ == "__main__":
    sys.exit(main())
