# Migration estimate model

Each report is scored twice. **Interactive** means rebuilding it as a Power BI, Tableau or Looker report.
**Paginated** means moving the RDL to a paginated host (Power BI paginated reports or another report server)
and fixing what doesn't carry over. Points are per unit found in the report map.

| Factor | Interactive | Paginated | Counted from |
|---|---|---|---|
| report shell and validation | 2 | 0.5 | every report |
| datasets | 2 | 0.5 | `datasets[]` |
| stored procedures | 2 | 0 | datasets with `command_type` StoredProcedure: becomes a view or native query |
| expression-built queries | 5 | 0.5 | `dynamic_query` |
| shared datasets | 1 | 0.25 | datasets of kind `shared` (converted once in the foundation item) |
| parameters | 0.5 | 0.25 | `parameters[]` |
| parameters with values from a query | 1 | 0 | `valid_values.dataset` |
| multi-value parameters | 1 | 0 | `multi_value` |
| tables and matrices | 3 | 0.5 | layout items of type `tablix` |
| row and column groups | 1 | 0 | tablix `row_groups` and `column_groups` |
| page breaks | 1 | 0 | groups with `page_break` |
| charts | 3 | 0.5 | layout items of type `chart` |
| chart series | 0.5 | 0 | chart `series` |
| free-standing textboxes | 0.25 | 0 | textboxes not inside a data region |
| images, maps, gauges and other items | 1 | 0.25 | other layout items |
| aggregate, conditional and other expressions | 0.5 | 0 | `expression_counts` |
| expressions reading other report items | 1 | 0 | `expression_counts.report_item` |
| expressions calling custom code | 1 | 0 | `expression_counts.custom_code` |
| custom VB code | 3 | 1 | `custom_code.present` |
| custom code functions | 1 | 0 | `custom_code.functions` |
| subreports | 3 | 1 | links of type `subreport` |
| drillthrough links | 1 | 1 | links of type `drillthrough` |
| broken links to fix first | 2 | 2 | map issues of severity `error` |
| per-row subreport query to fix | 0 | 2 | a `per_row_subreport` tuning hint (a rebuild removes it anyway) |

## Sizes

| Size | Points up to | Days | Story points |
|---|---|---|---|
| XS | 3 | 0.5 to 1 | 1 |
| S | 8 | 1 to 2 | 2 |
| M | 20 | 3 to 5 | 5 |
| L | 35 | 6 to 10 | 8 |
| XL | more | 10 to 20 | 13 |

## Target

- A report only reached as a subreport moves **with its parent**, and its points are added to the parent's item.
- **Paginated** when 40% or more of its runs are exports (PDF, Excel, Word, CSV and so on) or subscriptions,
  because people want the page layout.
- **Paginated** when it has custom code and the interactive score is more than twice the paginated one plus 10.
- **Interactive** otherwise. Every backlog item also carries the other target's size, so the choice can be argued.

## Backlog

1. One retire item for every retire candidate from the usage finder (XS: hide for a cycle, tell the owner, delete).
2. One foundation item for the shared datasets and procedures the remaining reports use (2 points each).
3. One item per report that isn't a subreport, most used first, with its subreports, notes on what to fix first,
   blockers, and dependencies on the foundation item and on the items that build its drillthrough targets.
