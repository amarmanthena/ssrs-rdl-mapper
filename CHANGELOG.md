# Changelog

All notable changes to this project are written down here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.1.0] - 2026-12-30

### Added

- `ssrs-report-catalog` skill: a plain-English catalog of the estate. Each report gets a summary of what it
  shows, broken down by what and filtered how (each `WHERE` condition tied to the parameter behind it, with
  defaults such as `=DateAdd("m", -3, Today())` put into words), how it connects to other reports, runs per week
  and last run, the tables and procedures it reads, and a status of active, rarely used or retirement candidate
  with risk flags from the map, the log, tuning hints and the security audit. Every sentence lists the facts it
  came from. Templates only, so it runs offline and gives the same words every time.
- A glossary for cryptic names (`reference/glossary.csv`: abbreviations, prefixes to drop, suffixes that mark
  copies), with `--glossary` for a team's own terms, and an invented cryptic report and team glossary under
  `examples/catalog/`.
- A searchable catalog page on the live demo at `/catalog/`, with search, status and folder filters and the facts
  behind each sentence, plus `catalog.md`, `catalog.csv` and `catalog.json`. The report map, performance and
  estate pages link to it.
- Tests for the catalog (165 in total).

## [1.0.0] - 2026-12-26

### Added

- SSRS lifecycle context: `estate.py lifecycle --server-version 2019` reports Microsoft support dates, urgency and days of security updates left, RDL schema versions in the estate, and how each skill supports the migration. README now leads with the consolidation context.

- `ssrs-mcp` skill: a Model Context Protocol server over stdio, standard library only and read-only, so Claude
  Desktop, Claude Code or any MCP client can query the estate. Twelve tools: `estate_overview`, `list_reports`,
  `get_report`, `find_reports_using`, `impact_of_change`, `trace_parameter`, `list_issues`, `security_findings`,
  `performance`, `tuning_hints`, `usage_and_retirement` and `migration_estimate`, plus the report map, estate
  summary and lineage as resources. Connection string logins and passwords are masked, and the estate is rebuilt
  when an input file changes. `--call` and `--list-tools` run it without a client. Configuration examples for
  Claude Desktop and Claude Code, and a `.mcp.json` that serves the sample estate.
- `ssrs-pr-review` skill and a GitHub Action (`action.yml`): compares the report map before and after a pull
  request and posts one comment, updated on every push, with what changed in parameters, datasets, SQL, fields,
  subreport and drillthrough parameters, layout and custom code, the tables and columns now read, the wiring
  problems and security findings the change adds or fixes, and the parent reports to retest. Handles renames
  and files that no longer parse, keeps report content from mentioning people or injecting HTML, and can fail
  the job on new problems with `fail-on-wiring` and `fail-on-security`. An invented sample pull request and its
  review under `examples/pr-review/`, and a workflow that reviews report pull requests in this repository.
- `audit_estate()` in `ssrs-security`, which lists a finding seen in both the map and the raw file once.
- Tests for the MCP server and the pull request review (139 in total).

- `ssrs-synthetic-estate` skill: seeded generator for a realistic SSRS estate, reports, shared sources, execution log and catalog, with planted security and wiring problems at realistic rates.

- `ssrs-security` skill: embedded credentials, dynamic SQL, sensitive columns, risky custom code and hidden-parameter checks with redacted evidence and a `--fail-on` CI gate, example output under `examples/security/`.
- `ssrs-to-dbt` skill: starter dbt project from report datasets, staging models with sources and vars, schema tests, stored procedures flagged, example output under `examples/dbt/`.

- Browser playground at `playground/`, published to GitHub Pages: drop .rdl files to map parameters, datasets, queries, subreport links, layout, expressions and custom code, with issue checks and a JSON download. Parsing is client-side only; no file leaves the browser.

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
- `ssrs-estate` skill with five tools in `estate.py`:
  - `usage`: a usage and retirement finder that joins the execution log, the report map and an optional
    report server catalog export, and marks each report and shared dataset active, low use, subscription only,
    used through its parent, never runs, unused drillthrough or unused, with a suggested action. User names
    are counted, never written out.
  - `tuning`: query tuning hints that put the slowest datasets' timings next to their SQL or procedure body:
    per-row subreport queries, slow and spiky runs, functions on filtered columns, leading wildcards, catch-all
    filters, `SELECT *`, `NOT IN`, `NOLOCK` and returned columns the report never uses.
  - `estimate`: a migration effort estimator that scores each report for an interactive rebuild and for a
    paginated move, picks a target from how the report is used, and writes a sized backlog with dependencies
    (`backlog.csv`).
  - `lineage`: lineage from every report and report item down to the tables and columns it reads, with
    `--impact TABLE[.COLUMN]` to see what a change breaks, including through subreports.
  - `dashboard`: one self-contained page joining the map, performance, usage, tuning, migration and lineage
    views, with a list of what to do first. Live at `/estate/` on the demo site.
- `sql_scan.py`, a small T-SQL reader for tables, aliases, column roles and output columns, including CTEs,
  unions, subqueries and procedure bodies.
- An invented catalog export and procedure bodies for the samples (`examples/estate`), and their output.
- `--link LABEL=URL` option for the performance page. The map and performance pages now link to the dashboard.
- Tests for the estate tools (86 in total).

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
