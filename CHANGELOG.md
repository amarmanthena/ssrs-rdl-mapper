# Changelog

All notable changes to this project are written down here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `ssrs-to-bi` skill: converts a report map into a conversion plan and starter artefacts for Power BI (TMDL model, report spec and paginated compatibility checklist), Tableau (`.tds` data sources and workbook spec) and Looker (LookML model and views), with example output under `examples/conversion/`.
- Tests for the conversion skill (40 in total).
- Layout and custom code extraction in the mapper: report items (tablix columns, row and column
  groups with page breaks, filters and sorts, chart series, textbox values, position and size),
  an expression inventory classified by kind, and custom VB code with function signatures. The
  converter uses it to flag custom code blockers and name tablix and chart visuals. The sample
  CustomerOrders report now carries custom code, a title textbox and a row group.
- Tests for layout extraction (63 in total).
- `ssrs-perf-trace` skill: reads ExecutionLog3 exports and, with the report map, shows where each report's time
  goes, in the style of an APM trace. A waterfall per execution splits time before execution, data retrieval
  per dataset, shared dataset and subreport, processing and rendering. Per report it gives p50, p95 and p99,
  phase shares, dataset and subreport costs, rendering by format, and findings such as subreports that run once
  per row or never run.
- An invented ExecutionLog3 export for the sample reports (`examples/perf`), its traces, and a performance page
  on the live demo at `/perf/`.
- Tests for the performance skill (57 in total).
- `--link LABEL=URL` option for the HTML report map, so the live map links to the performance page.
- A table of the three skills at the top of the README.

## [1.1.0] - 2026-12-26

### Added
- Visual report map: `report-map.svg`, a picture of every report with its datasets and each subreport and
  drillthrough labelled with the parameters it passes, and `report-map.html`, an interactive page where you
  click a report or an arrow to see parameters, SQL, tables and the full parameter mapping. Broken links and
  missing required parameters are drawn in red. Standard library only, no outside scripts.
- `--format svg|html` and `--title` options.
- GitHub Pages workflow that builds the live demo from the sample reports on every push.
- Tests for the layout, broken-link marking, escaping and the new outputs (35 in total).

### Changed
- `--out` now also writes `report-map.svg` and `report-map.html`.

## [1.0.0] - 2026-12-26

### Added
- Claude Agent Skill `ssrs-report-mapper` that maps SSRS reports to their subreports, datasets, queries and
  parameter flow, and flags parameters that aren't passed to subreports.
- Output as JSON, Markdown and a Mermaid diagram, for RDL schemas from 2008 to 2016, shared datasets and data sources.
- Example reports with golden output, and 27 tests on Python 3.11 and 3.13.

[1.1.0]: https://github.com/amarmanthena/ssrs-rdl-mapper/releases/tag/v1.1.0
[1.0.0]: https://github.com/amarmanthena/ssrs-rdl-mapper/releases/tag/v1.0.0
