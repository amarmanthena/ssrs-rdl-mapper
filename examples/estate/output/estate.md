# SSRS estate

9 reports (5 in the folder). 4 can be retired. 5 to migrate in 5.5 to 10 days. 3 tuning warnings. 7 tables and 24 columns read.

## What to do first

1. **Retire 5 items nobody uses before migrating anything** /Sales/CustomerOrders - Copy, /Sales/Archive/OrderAging_old, /Finance/QuarterlyRebates, /Sales/RegionSummary_2019, /Shared Datasets/ActiveProducts. Hide them for one cycle, tell the owners, then delete them.
2. **Fix or drop LineShipments: it never runs** Subreport of OrderLines, but it never retrieved data in 91 executions of CustomerOrders; subreport 'srShipments' does not pass required parameter 'IncludeReturns' of LineShipments (no default, not nullable).
3. **OrderLines / dsOrderLines: Runs 20.8 times per execution of CustomerOrders** Fetch the rows for every parent row in one query (join it into the parent dataset, or pass the parent keys as one multi-value parameter) and group the tablix by the parent key, or use LookupSet. That turns the round trips into one.
4. **OrderLines / dsOrderLines: CONVERT() on a column in a filter** Leave the column bare and adjust the parameter instead, e.g. OrderDate >= @StartDate rather than CONVERT(date, OrderDate) >= @StartDate.
5. **LineShipments / dsShipments: Catch-all parameter filter** Add OPTION (RECOMPILE) to the statement, or split the two cases into separate queries.
6. **Plan 5.5 to 10 days for 5 reports in 4 backlog items** Start with MIG-03: Move CustomerOrders to a paginated report (M, custom code and layout make a rebuild far bigger than a move, and 40% of runs are exports or subscriptions).
7. **dbo.Orders feeds 3 reports, 3 of them directly** Check the lineage view before changing any of its 3 columns.

## Reports

| Report | Usage | Runs | People | p95 | Tuning warnings | Migration | Tables | Map errors |
|---|---|---|---|---|---|---|---|---|
| /Sales/CustomerOrders - Copy | unused | 0 | 0 | - | 0 | retire | 0 | 0 |
| /Sales/Archive/OrderAging_old | unused | 0 | 0 | - | 0 | retire | 0 | 0 |
| /Finance/QuarterlyRebates | unused | 0 | 0 | - | 0 | retire | 0 | 0 |
| /Sales/RegionSummary_2019 | unused | 0 | 0 | - | 0 | retire | 0 | 0 |
| /Sales/LineShipments | never runs | 0 | 0 | - | 1 | with CustomerOrders | 2 | 0 |
| /Sales/OrderLines | used through parent | 0 | 0 | - | 2 | with CustomerOrders | 3 | 1 |
| /Shared/ReportFooter | used through parent | 0 | 0 | - | 0 | with CustomerOrders | 0 | 0 |
| /Sales/CustomerOrders | active | 91 | 12 | 6.31 s | 0 | paginated (M, MIG-03) | 3 | 0 |
| /Sales/CustomerProfile | active | 16 | 8 | 621 ms | 0 | interactive (S, MIG-04) | 3 | 0 |

Detail: `usage.md`, `tuning.md`, `estimate.md` (and `backlog.csv`) and `lineage.md`.
