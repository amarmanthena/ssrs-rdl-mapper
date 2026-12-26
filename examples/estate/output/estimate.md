# Migration estimate

5 reports to migrate and 4 to retire, in 4 backlog items: 5.5 to 10 days, 10 story points.

## Backlog

| ID | Item | Size | Days | Depends on | Notes |
|---|---|---|---|---|---|
| MIG-01 | Retire 4 reports and 1 shared dataset nobody uses | XS | 0.5-1 | - | Hide each item for one reporting cycle and tell its owner, then delete it.; Nothing here is migrated. |
| MIG-02 | Build the shared data layer | S | 1-2 | - | Shared datasets, converted once: RegionList.; Procedures to expose as views or parameterised queries: dbo.usp_GetOrderLines, reporting.usp_CustomerProfile. |
| MIG-03 | Move CustomerOrders to a paginated report | M | 3-5 | MIG-02, MIG-04 | LineShipments: subreport of OrderLines, built as part of CustomerOrders; OrderLines: subreport of CustomerOrders, built as part of it; ReportFooter: subreport of CustomerOrders, built as part of it; LineShipments: never runs today, so decide whether to rebuild it at all; OrderLines: fix first: subreport 'srShipments' does not pass required parameter 'IncludeReturns' of LineShipments (no default, not nullable); drillthrough to CustomerProfile, built in MIG-04 |
| MIG-04 | Move CustomerProfile to an interactive report | S | 1-2 | MIG-02 |  |

## Reports

| Report | Usage | Recommended | Interactive | Paginated | Biggest drivers | Blockers |
|---|---|---|---|---|---|---|
| CustomerOrders | active | paginated (custom code and layout make a rebuild far bigger than a move, and 40% of runs are exports or subscriptions) | L (26.75) | S (6.75) | subreports 2, datasets 1, custom VB code 1 | - |
| CustomerProfile | active | interactive (used on screen, so a rebuild as an interactive report pays off) | S (6.5) | XS (1.25) | report shell and validation 2, datasets 2, stored procedures to turn into views or native queries 2 | - |
| LineShipments | never runs | with parent (subreport of OrderLines, built as part of CustomerOrders) | M (8.5) | XS (2.25) | tables and matrices 3, report shell and validation 2, datasets 2 | - |
| OrderLines | used through parent | with parent (subreport of CustomerOrders, built as part of it) | M (15.5) | S (7.25) | tables and matrices 3, subreports 3, report shell and validation 2 | - |
| ReportFooter | used through parent | with parent (subreport of CustomerOrders, built as part of it) | S (3.25) | XS (1) | report shell and validation 2, parameters 1, free-standing textboxes 0.25 | - |
