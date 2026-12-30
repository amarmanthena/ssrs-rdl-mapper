# ssrs-rdl-mapper

[![ci](https://github.com/amarmanthena/ssrs-rdl-mapper/actions/workflows/ci.yml/badge.svg)](https://github.com/amarmanthena/ssrs-rdl-mapper/actions/workflows/ci.yml)
[![live demo](https://img.shields.io/badge/report%20map-live%20demo-2e7d32)](https://amarmanthena.github.io/ssrs-rdl-mapper/)
[![performance demo](https://img.shields.io/badge/performance-live%20demo-2e7d32)](https://amarmanthena.github.io/ssrs-rdl-mapper/perf/)
[![estate dashboard](https://img.shields.io/badge/estate%20dashboard-live%20demo-2e7d32)](https://amarmanthena.github.io/ssrs-rdl-mapper/estate/)
[![report catalog](https://img.shields.io/badge/report%20catalog-live%20demo-2e7d32)](https://amarmanthena.github.io/ssrs-rdl-mapper/catalog/)
[![playground](https://img.shields.io/badge/playground-drop%20your%20RDL-38bdf8)](https://amarmanthena.github.io/ssrs-rdl-mapper/playground/)
[![release](https://img.shields.io/github/v/release/amarmanthena/ssrs-rdl-mapper)](https://github.com/amarmanthena/ssrs-rdl-mapper/releases)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Try it now:** [drop your own .rdl files into the playground](https://amarmanthena.github.io/ssrs-rdl-mapper/playground/). Parsing runs entirely in your browser; no file is uploaded.

Microsoft will release no new SSRS versions after 2022, supported to 11 January 2033, with Power BI
Report Server as the on-premises successor ([consolidation FAQ](https://learn.microsoft.com/en-us/sql/reporting-services/reporting-services-consolidation-faq)).
SSRS 2016 left support in July 2026 and 2017 follows in October 2027, so most estates now have a
dated migration. This repo is the toolkit for that move: inventory, retire, secure, estimate, convert.

A Claude Agent Skill that reads SSRS report files and maps each main report to its subreports, datasets and
queries, including exactly which parent field or parameter feeds each subreport parameter and where that value
ends up in the child's SQL. Nine more skills build on that map:

| Skill | What it does | See it |
|---|---|---|
| [`ssrs-report-mapper`](skills/ssrs-report-mapper/SKILL.md) | maps reports, subreports, datasets, queries and parameter flow, and flags broken wiring | [live map](https://amarmanthena.github.io/ssrs-rdl-mapper/) |
| [`ssrs-to-bi`](skills/ssrs-to-bi/SKILL.md) | turns the map into a conversion plan and starter files for Power BI (semantic model and paginated), Tableau and Looker | [`examples/conversion`](examples/conversion) |
| [`ssrs-perf-trace`](skills/ssrs-perf-trace/SKILL.md) | shows where each report's time goes, per dataset, subreport and rendering format, from the ExecutionLog3 view | [performance demo](https://amarmanthena.github.io/ssrs-rdl-mapper/perf/) |
| [`ssrs-estate`](skills/ssrs-estate/SKILL.md) | finds reports nobody opens, gives tuning hints for the slowest datasets, sizes the migration into a backlog, traces reports to tables and columns, and joins it all in one dashboard | [estate dashboard](https://amarmanthena.github.io/ssrs-rdl-mapper/estate/) |
| [`ssrs-report-catalog`](skills/ssrs-report-catalog/SKILL.md) | describes every report in plain English: what it shows, by what and filtered how, who runs it, where its data comes from and whether to keep it, with the facts behind each sentence | [report catalog](https://amarmanthena.github.io/ssrs-rdl-mapper/catalog/) |
| [`ssrs-security`](skills/ssrs-security/SKILL.md) | audits the estate for embedded passwords, dynamic SQL, sensitive columns and risky custom code, with redacted evidence and a CI gate | [`examples/security`](examples/security) |
| [`ssrs-to-dbt`](skills/ssrs-to-dbt/SKILL.md) | turns report datasets into a starter dbt project: staging models, sources, vars and tests | [`examples/dbt`](examples/dbt) |
| [`ssrs-synthetic-estate`](skills/ssrs-synthetic-estate/SKILL.md) | generates a seeded, realistic SSRS estate with usage logs and planted problems for demos and tests | [`examples/synthetic`](examples/synthetic) |
| [`ssrs-mcp`](skills/ssrs-mcp/SKILL.md) | an MCP server, so Claude or any agent can ask which reports use a table, what breaks if a column goes, and where a parameter flows | [`.mcp.json`](.mcp.json) |
| [`ssrs-pr-review`](skills/ssrs-pr-review/SKILL.md) | a GitHub Action that comments on pull requests touching .rdl files with what changed, the lineage impact and new security findings | [`examples/pr-review`](examples/pr-review/output/review.md) |

```mermaid
flowchart LR
    A[".rdl reports<br/>.rsd shared datasets<br/>.rds shared sources"] --> B["rdl_map.py<br/>parse, resolve, check"]
    B --> C["report-map.json<br/>full model"]
    B --> D["report-map.md<br/>tables per report"]
    B --> E["report-map.mmd<br/>dependency diagram"]
    B --> G["report-map.html<br/>interactive map"]
    C & D & E --> F["Claude answers:<br/>what runs, what flows where,<br/>what will break"]
```

## See it

[![Report map of the sample reports: CustomerOrders feeds OrderLines, ReportFooter and a drillthrough to CustomerProfile, and OrderLines feeds LineShipments with one required parameter missing](examples/output/report-map.svg)](https://amarmanthena.github.io/ssrs-rdl-mapper/)

**[Open the live demo](https://amarmanthena.github.io/ssrs-rdl-mapper/)** to click through it. Each card is a
report with its datasets, and each arrow is a subreport or drillthrough, labelled with what the parent passes:
`CustomerID ← Fields!CustomerID` means the child's `CustomerID` parameter gets the `CustomerID` field of the row
it repeats over. Arrows leave from the dataset row they repeat over. Click a report for its parameters, data
sources, SQL and tables, or an arrow for the full parameter mapping and where each value lands in the child's
queries. Broken links and missing required parameters show in red.

The page is a single HTML file with no outside scripts or fonts, so you can generate the same map for your own
reports and open it offline. GitHub Pages rebuilds the demo from `examples/reports` on every push.

## Why this exists

Legacy SSRS estates hide a lot of logic. A main report pulls in subreports, those pull in more subreports,
and parameters are wired from table rows to stored procedures several levels down. Before you migrate those
reports to Power BI or a warehouse, change a procedure, or retire a table, you need to know what depends on
what. Report Builder shows one report at a time. This skill maps the whole folder in one pass and lets Claude
answer questions about it.

## What it maps

| Piece | What you get |
|---|---|
| Schema versions | RDL 2005, 2008, 2010 and 2016 namespaces, including 2016 `ReportSections` |
| Report parameters | type, default, valid values from a dataset, nullable, multi-value, required |
| Data sources | shared references (resolved from `.rds` when present) and embedded connections, with passwords redacted |
| Datasets | command type, SQL text or stored procedure, fields (including calculated), query parameters and the report parameter behind each |
| Shared datasets | the query, source and parameters resolved from the matching `.rsd` |
| Subreports | the item, its `ReportName`, the data region and dataset it repeats over, and each parameter mapped to a parent field, parent parameter, constant, global or expression |
| Drillthroughs | the same mapping, shown as a separate kind of link |
| Recursion | nested subreports followed to any depth, cycles detected, missing reports flagged |
| End-to-end flow | for each passed parameter, the child query parameters it lands in (`dsOrderLines.@CustomerID`) |
| Tables touched | a best-effort list of tables and procedures per dataset |

It also checks the wiring: a subreport that skips a required parameter, passes one the child doesn't define
(with a hint when only the letter case differs), reads a field its dataset doesn't have, or points at a
report that isn't in the folder.

## Example

The `examples/reports` folder holds five small invented reports across three RDL versions, plus a shared
dataset and a shared data source.

```bash
python skills/ssrs-report-mapper/scripts/rdl_map.py examples/reports --out examples/output
```

```
- CustomerOrders
  - OrderLines (via srOrderLines)
    - LineShipments (via srShipments)
  - ReportFooter (via srFooter)
- CustomerProfile
```

| Child parameter | Value | Comes from | Child uses it in |
|---|---|---|---|
| CustomerID | `=Fields!CustomerID.Value` | Fields!CustomerID (dsCustomers) | dsOrderLines.@CustomerID |
| Region | `=Parameters!Region.Value` | Parameters!Region | |
| StartDate | `=Parameters!StartDate.Value` | Parameters!StartDate | dsOrderLines.@StartDate |

The samples include one deliberate mistake, which the mapper catches:

> error: subreport 'srShipments' does not pass required parameter 'IncludeReturns' of LineShipments

The full output is in [`examples/output/report-map.md`](examples/output/report-map.md), with the JSON, the
Mermaid diagram, the SVG picture and the interactive HTML map beside it.

## Use it as a skill

Copy the skill folder into your skills directory:

```bash
cp -r skills/ssrs-report-mapper ~/.claude/skills/
cp -r skills/ssrs-to-bi ~/.claude/skills/
cp -r skills/ssrs-perf-trace ~/.claude/skills/
cp -r skills/ssrs-estate ~/.claude/skills/
```

Then ask Claude things like "map the reports in ./reports", "what does the OrderLines subreport get from its
parent?", or "which reports call dbo.usp_GetOrderLines?". The skill tells Claude to run the script and answer
from its output. See [`SKILL.md`](skills/ssrs-report-mapper/SKILL.md) and the
[output reference](skills/ssrs-report-mapper/reference/output-schema.md).

It also works on its own as a command-line tool:

| Option | Use it to |
|---|---|
| `--root NAME` | start the hierarchy at one report (repeatable) |
| `--format json\|md\|mermaid\|svg\|html` | print one format to stdout |
| `--title TEXT` | set the heading of the HTML map |
| `--link LABEL=URL` | add a link to the HTML map's header (repeatable) |
| `--diagram reports` | leave datasets out of the diagram |
| `--strict` | exit 1 on any error, for a CI gate on a reports repo |

## Convert to Power BI, Tableau or Looker

The `ssrs-to-bi` skill turns a report map from `ssrs-report-mapper` into a conversion plan and starter artefacts for Power BI, Tableau and Looker:

```bash
python skills/ssrs-to-bi/scripts/convert.py --map examples/output/report-map.json --target all --out conversion/
```

The converter classifies each report and dataset (for example fact, dimension, profile or lookup) and writes a conversion plan plus target-specific starters:

- **Power BI**: a semantic model in TMDL (`model.tmdl`), a report specification, and a paginated-report compatibility checklist for pixel-perfect layouts that should stay paginated.
- **Tableau**: one `.tds` data source per dataset, plus a workbook specification describing sheets, filters and parameters.
- **Looker**: a LookML model (`model.lkml`) with one view file per dataset under `views/`.

See `examples/conversion/` for the generated example output. The map now inventories layout items, tablix groups, chart series, expressions and custom VB code, and the converter flags custom code as a blocker and names the visuals to rebuild. Pixel-perfect layout recreation remains manual.

## Trace report performance

The `ssrs-perf-trace` skill shows where each report spends its time, the way Datadog or New Relic shows a
request trace. It reads rows exported from the report server's `ExecutionLog3` view and uses the report map to
tie each dataset run to the report or subreport it belongs to.

```bash
python skills/ssrs-perf-trace/scripts/perf_trace.py examples/perf/execution-log.csv \
  --map examples/output/report-map.json --out perf/
```

[![Trace waterfall of the slowest CustomerOrders execution: the OrderLines subreport runs 88 times and takes most of the 8 seconds, LineShipments never runs](examples/perf/output/perf-trace.svg)](https://amarmanthena.github.io/ssrs-rdl-mapper/perf/)

**[Open the performance demo](https://amarmanthena.github.io/ssrs-rdl-mapper/perf/)** to click through 107
invented executions. For each report you get p50, p95 and p99, the split between time before execution, data
retrieval, processing and rendering, a duration chart, and tables for datasets, subreports and rendering
formats. Click any execution for its waterfall. The sample log is built to show the usual problems, and the
tracer finds them:

- `srOrderLines` runs the OrderLines subreport once per customer row, 21 times per execution on average, and
  those runs take 86% of data retrieval time.
- `srShipments` never runs, and the report map explains why: it doesn't pass the required `IncludeReturns`
  parameter.
- PDF rendering is p95 1.57 s against 227 ms for the web viewer.
- The first request each morning waits about 3 s before SSRS starts on it.

ExecutionLog3 records how long each part took, not when it started, so the waterfall is rebuilt in the order
SSRS runs a report. See [`SKILL.md`](skills/ssrs-perf-trace/SKILL.md) for the export query and the
[output reference](skills/ssrs-perf-trace/reference/output-schema.md) for every field. The log in
`examples/perf` is invented and comes from
[`make_sample_log.py`](examples/perf/make_sample_log.py).

## Review the whole estate

The `ssrs-estate` skill answers the questions that come before a migration or a clean-up: what can we cut,
what is slow and why, how big is the move, and what breaks if a table changes. It has five tools in one
script and reuses the report map, the execution log reader and the conversion classifier from the other
skills.

```bash
python skills/ssrs-estate/scripts/estate.py dashboard --map examples/output/report-map.json \
  --log examples/perf/execution-log.csv --catalog examples/estate/catalog.csv --sql examples/estate/sql \
  --out estate/
```

**[Open the estate dashboard](https://amarmanthena.github.io/ssrs-rdl-mapper/estate/)** for the sample. It
adds an invented export of the report server catalog, with a few reports that are deployed but never run, and
the bodies of the two stored procedures. What each tool finds there:

| Tool | Command | What it finds in the sample |
|---|---|---|
| Usage and retirement finder | `estate.py usage` | 4 deployed reports and 1 shared dataset with no runs in the log, three of them named like copies or old versions, and LineShipments, which is wired in but never runs |
| Query tuning hints | `estate.py tuning` | `dsOrderLines` runs 21 times per CustomerOrders execution and its procedure wraps `OrderDate` in `CONVERT()`, so no index seek; `dsShipments` has a catch-all `(@IncludeReturns = 1 OR ...)` filter; `dsCustomers` returns two columns nobody shows |
| Migration effort estimator | `estate.py estimate` | 4 backlog items, 5.5 to 10 days: retire first, build the shared data layer, move CustomerOrders and its subreports as a paginated report (M, against XL to rebuild it interactively), rebuild CustomerProfile |
| Lineage to tables and columns | `estate.py lineage` | 7 tables and 24 columns; `--impact dbo.Products.ProductName` shows that OrderLines reads it and CustomerOrders breaks through its subreport |
| Estate dashboard | `estate.py dashboard` | one page with the list of what to do first, one row per report, and a view per tool linked to the map and the traces |

The migration estimate scores each report twice, rebuilt as an interactive report and moved as a paginated
one, from its layout, expressions, custom code, datasets, parameters and links. The weights are listed in
[`estimate-model.md`](skills/ssrs-estate/reference/estimate-model.md) so a team can change them. The backlog
also comes as `backlog.csv` for a tracker. See [`SKILL.md`](skills/ssrs-estate/SKILL.md) for the catalog
query and every option, and the [output reference](skills/ssrs-estate/reference/output-schema.md) for every
field. The full sample output is in [`examples/estate/output`](examples/estate/output).

## Describe every report in plain English

The `ssrs-report-catalog` skill writes the catalog a business user can read: one entry per report with what it
shows, broken down by what and filtered how, how often it runs, which tables it reads, and whether it is active,
rarely used or a retirement candidate. It reuses the report map, the usage finder, lineage, tuning hints and the
security audit, so there is nothing new to parse.

```bash
python skills/ssrs-report-catalog/scripts/catalog.py --map examples/output/report-map.json \
  --log examples/perf/execution-log.csv --catalog examples/estate/catalog.csv --sql examples/estate/sql \
  --estate-url ../estate/ --out catalog/
```

**[Open the report catalog](https://amarmanthena.github.io/ssrs-rdl-mapper/catalog/)** for the sample. Search
by report, column, table or flag, and filter by status or folder. For CustomerOrders it writes:

> Shows order count by customer for the region you pick, with order dates on or after the date you pick (three
> months ago by default). Its region list shows only active regions, from ref.Regions. Clicking a customer name
> opens Customer profile. It runs Order lines once for each customer and includes Report footer. Ran 91 times in
> the 5 days of log, about 127 a week: 71 opened by 12 people and 20 by subscription.

The words come from templates, never from a model, so the catalog runs offline and the same inputs give the same
text. Every sentence lists the facts it was built from (the dataset's `GROUP BY`, the `WHERE` condition and the
parameter behind it, the log counts), and the page opens them with a click. Each table links to its lineage view
on the estate dashboard.

A glossary turns cryptic names into plain words. The default one knows common abbreviations and prefixes, and a
team adds its own CSV with `--glossary`. The invented report in [`examples/catalog/cryptic`](examples/catalog/cryptic)
shows the difference:

| Glossary | `rpt_SlsByRgn` reads as |
|---|---|
| none | Rpt sls by rgn: shows tot bkd sls amt and cust cnt by rgn nm and chnl cd for the chnl cd you pick ... |
| default | Sales by region: shows total bkd sales amount and customer count by region and chnl for one chnl you pick ... |
| default + [team terms](examples/catalog/glossary.csv) | Sales by region: shows total booked sales amount and customer count by region and sales channel for one sales channel you pick (or all sales channels), with order dates between the start date and end date you pick, leaving out test sales. |

Exports come as `catalog.md`, `catalog.csv` and `catalog.json`; the sample's are in
[`examples/catalog/output`](examples/catalog/output). See [`SKILL.md`](skills/ssrs-report-catalog/SKILL.md) for
every option and the glossary format, and the [output reference](skills/ssrs-report-catalog/reference/output-schema.md)
for every field.

## Ask it from Claude: the MCP server

The `ssrs-mcp` skill is a Model Context Protocol server over the whole estate, so Claude Desktop, Claude Code
or any MCP client can answer questions about your reports directly. It speaks MCP over stdio, needs no
install beyond Python, and only reads.

```bash
claude mcp add ssrs-estate -- python3 /path/to/ssrs-rdl-mapper/skills/ssrs-mcp/scripts/mcp_server.py \
  --reports reports --sql database/procedures
```

Open this repository in Claude Code and it offers the server from [`.mcp.json`](.mcp.json), already pointed at
the sample estate. For Claude Desktop, copy [`claude_desktop_config.json`](skills/ssrs-mcp/examples/claude_desktop_config.json).
Then ask:

| Question | Tool | Answer on the sample |
|---|---|---|
| Which reports use the Orders table? | `find_reports_using` | CustomerOrders, CustomerProfile and OrderLines, through CustomerID, OrderDate and OrderID |
| What breaks if I drop `dbo.Products.ProductName`? | `impact_of_change` | OrderLines reads it, and CustomerOrders breaks through its subreport |
| Where does OrderLines get CustomerID? | `trace_parameter` | `Fields!CustomerID` of CustomerOrders' dsCustomers, then `dsOrderLines.@CustomerID` |
| Why does LineShipments never run? | `trace_parameter`, `list_issues` | OrderLines passes nothing for the required IncludeReturns |
| What's slow in CustomerOrders? | `performance`, `tuning_hints` | the OrderLines subreport runs 21 times per execution, and its procedure wraps OrderDate in `CONVERT()` |

Twelve tools in all, plus the report map, estate summary and lineage as resources. Connection strings are
masked in every answer, and the estate is rebuilt when a report file changes. See
[`SKILL.md`](skills/ssrs-mcp/SKILL.md) for every tool and option.

## Review report pull requests

The `ssrs-pr-review` skill turns an .rdl change into a review a person can read. It maps the reports before and
after, compares the two maps, and writes one pull request comment that it updates on every push. The
repository root is a GitHub Action:

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
- uses: amarmanthena/ssrs-rdl-mapper@main
  with:
    path: reports
    fail-on-wiring: error
    fail-on-security: critical
```

The job needs `pull-requests: write` to comment. [`examples/pr-review`](examples/pr-review) holds an invented
pull request against the sample reports: it fixes the IncludeReturns link, adds a customer email column and a
new required parameter. The [review](examples/pr-review/output/review.md) opens with:

> :warning: This change adds 1 wiring error and 1 medium security finding. 3 reports changed.
> It fixes 1 wiring problem.

and then names the drillthrough that no longer passes every required parameter, the personal data field, the
new `dbo.CustomerContacts` table, and the SQL diff. Only problems the change adds count toward
`fail-on-*`. It also runs locally on two folders or two commits:

```bash
python skills/ssrs-pr-review/scripts/pr_review.py --git origin/main HEAD --path reports
```

## Test it

Python 3.11 or newer, standard library only.

```bash
python -m unittest discover -s tests -v
```

139 tests cover every schema version, parameters, embedded and shared sources, text and procedure datasets,
calculated fields, shared datasets, subreport and drillthrough mapping, aggregate scopes, recursion, cycles,
broken files, the layout and escaping of the visual map, and a check that the example output in the repo
matches what the script produces. For the performance traces they also cover the documented `AdditionalInfo`
shapes, subreport attribution, the phase split, session and shared dataset rows, escaping, and a sample log
that regenerates byte for byte. For the estate tools they cover the SQL reader (aliases, CTEs, unions,
subqueries, procedure bodies), every usage status, each SQL check, the estimate model and backlog, column
lineage and impact, escaping in the dashboard, and the example output. The MCP server is tested at the
protocol level (initialize, tools, resources, errors, batches, stdio end to end) and per tool, including
that no password or login leaks and that a changed file is picked up. The pull request review is tested on
the sample pull request byte for byte, on renames and unreadable files in a real git repository, on
report content that tries to mention people or inject HTML into the comment, and on the comment poster.

## Design choices

- **Standard library only.** Report folders often live on locked-down machines. No install step means it
  runs anywhere Python does.
- **Namespace-agnostic parsing.** Elements are matched by local name, so one code path reads every RDL
  version, and the version is recorded from the root namespace.
- **Safe by default.** Files that declare a DTD or entities are refused, connection string passwords are
  masked, and report content is treated as data in the skill instructions.
- **A picture you can trust.** The SVG and HTML are drawn from the same model as the JSON, laid out
  left to right by subreport depth, with every report content string escaped. No JavaScript library or
  graph engine is needed, and the page works offline.
- **Script for facts, model for answers.** The script produces a complete, deterministic map. Claude uses it
  to answer the actual question instead of reading XML.

## Limits

- Table lists for text queries come from pattern matching, not a SQL parser, so CTE names can appear and
  dynamic SQL can hide tables. Expression-built queries are flagged.
- Stored procedure bodies are not in RDL files, so the map stops at the procedure name. The estate tools read
  them when you pass the `CREATE PROCEDURE` scripts with `--sql`.
- The estate tools read SQL with a small reader, not a full parser. Dynamic SQL, temp tables and unprefixed
  columns in multi-table queries are listed as gaps rather than guessed.
- Migration estimates come from a documented points table. They size and order the work; they are not a quote.
- ExecutionLog3 has durations, not start times inside a request, so performance waterfalls are rebuilt, and
  a subreport without datasets can't be timed apart from processing.
- Subreports are matched by file name. Reports with the same name in different folders are flagged.
- The sample reports are trimmed to the parts the mapper reads and are not meant to open in Report Builder.

## Layout

```
skills/ssrs-report-mapper/
  SKILL.md                    instructions Claude follows
  scripts/rdl_map.py          the parser and renderers (JSON, Markdown, Mermaid, SVG, HTML)
  reference/output-schema.md  every output field and check
skills/ssrs-to-bi/
  SKILL.md                    instructions Claude follows
  scripts/convert.py          conversion plan and Power BI, Tableau and Looker starters
  reference/mapping.md        how SSRS concepts map to each target
  reference/expressions.md    translating SSRS expressions
skills/ssrs-perf-trace/
  SKILL.md                    instructions Claude follows
  scripts/perf_trace.py       ExecutionLog3 reader, trace builder and renderers (JSON, Markdown, SVG, HTML)
  reference/output-schema.md  every output field and finding
skills/ssrs-estate/
  SKILL.md                    instructions Claude follows
  scripts/estate.py           the five tools: usage, tuning, estimate, lineage, dashboard
  scripts/sql_scan.py         a small reader for tables, aliases and column references in T-SQL
  reference/estimate-model.md the migration scoring model
  reference/output-schema.md  every output field
skills/ssrs-mcp/
  SKILL.md                    instructions Claude follows
  scripts/mcp_server.py       MCP server (stdio JSON-RPC) over the map, lineage, security and estate views
  examples/                   Claude Desktop and Claude Code configuration
skills/ssrs-pr-review/
  SKILL.md                    instructions Claude follows
  scripts/pr_review.py        before and after maps compared into a pull request review
  scripts/post_comment.py     creates or updates the review comment
action.yml                    the GitHub Action that runs the review
.mcp.json                     the MCP server on the sample estate, for Claude Code
examples/reports/             invented sample reports, shared dataset and data source
examples/output/              the map those samples produce
examples/perf/                an invented ExecutionLog3 export for the samples, and its traces
examples/estate/              an invented catalog export and procedure bodies, and the estate output
examples/pr-review/           an invented pull request against the samples, and its review
tests/                        unittest suite
.github/workflows/            CI on Python 3.11 and 3.13, the Pages build of the live demo, and the RDL review
```
