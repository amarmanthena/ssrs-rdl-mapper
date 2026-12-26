# ssrs-rdl-mapper

[![ci](https://github.com/amarmanthena/ssrs-rdl-mapper/actions/workflows/ci.yml/badge.svg)](https://github.com/amarmanthena/ssrs-rdl-mapper/actions/workflows/ci.yml)
[![live demo](https://img.shields.io/badge/report%20map-live%20demo-2e7d32)](https://amarmanthena.github.io/ssrs-rdl-mapper/)
[![release](https://img.shields.io/github/v/release/amarmanthena/ssrs-rdl-mapper)](https://github.com/amarmanthena/ssrs-rdl-mapper/releases)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A Claude Agent Skill that reads SSRS report files and maps each main report to its subreports, datasets and
queries, including exactly which parent field or parameter feeds each subreport parameter and where that value
ends up in the child's SQL.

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

See `examples/conversion/` for the generated example output. Layout recreation and any custom code embedded in the original reports remain manual steps: the generated files capture the data model, fields, joins and parameters, but visuals must be rebuilt in the target tool.

## Test it

Python 3.11 or newer, standard library only.

```bash
python -m unittest discover -s tests -v
```

35 tests cover every schema version, parameters, embedded and shared sources, text and procedure datasets,
calculated fields, shared datasets, subreport and drillthrough mapping, aggregate scopes, recursion, cycles,
broken files, the layout and escaping of the visual map, and a check that the example output in the repo
matches what the script produces.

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
- Stored procedure bodies are not in RDL files, so the map stops at the procedure name.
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
examples/reports/             invented sample reports, shared dataset and data source
examples/output/              the map those samples produce
tests/                        unittest suite
.github/workflows/            CI on Python 3.11 and 3.13, and the Pages build of the live demo
```
