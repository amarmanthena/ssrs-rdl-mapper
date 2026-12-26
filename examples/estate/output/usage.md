# Report usage

9 reports and 2 shared datasets, log from 2026-12-14 06:00:02 to 2026-12-18 17:21:30 (5 days). 4 reports can be retired before the migration starts.

| Item | Type | Status | Runs | People | Last run | Why | Suggested action |
|---|---|---|---|---|---|---|---|
| /Sales/CustomerOrders - Copy | report | **unused** | 0 | 0 | - | no runs in the 5 days of log; the name looks like a copy or an old version; last changed 2023-08-21; deployed, but no .rdl in the scanned folder | Retire: hide it for a cycle, then delete it, and skip it in the migration. |
| /Sales/Archive/OrderAging_old | report | **unused** | 0 | 0 | - | no runs in the 5 days of log; the name looks like a copy or an old version; last changed 2018-11-30; deployed, but no .rdl in the scanned folder | Retire: hide it for a cycle, then delete it, and skip it in the migration. |
| /Finance/QuarterlyRebates | report | **unused** | 0 | 0 | - | no runs in the 5 days of log; last changed 2024-03-29; deployed, but no .rdl in the scanned folder | Retire: hide it for a cycle, then delete it, and skip it in the migration. |
| /Sales/RegionSummary_2019 | report | **unused** | 0 | 0 | - | no runs in the 5 days of log; the name looks like a copy or an old version; last changed 2019-02-14; deployed, but no .rdl in the scanned folder | Retire: hide it for a cycle, then delete it, and skip it in the migration. |
| /Shared Datasets/ActiveProducts | shared dataset | **unused** | 0 | 0 | - | no report in the folder uses it and it has no runs in the log | Retire. |
| /Sales/LineShipments | report | **never runs** | 0 | 0 | - | subreport of OrderLines, but it never retrieved data in 91 executions of CustomerOrders; subreport 'srShipments' does not pass required parameter 'IncludeReturns' of LineShipments (no default, not nullable) | Fix the subreport link or remove it, then decide whether the report is needed. |
| /Sales/OrderLines | report | **used through parent** | 0 | 0 | - | subreport of CustomerOrders, ran in 91 executions | Migrate with its parent. |
| /Shared/ReportFooter | report | **used through parent** | 0 | 0 | - | subreport of CustomerOrders | Migrate with its parent. |
| /Sales/CustomerOrders | report | **active** | 91 | 12 | 2026-12-18 17:21:30 | 91 runs: 71 opened by 12 people, 20 by subscription | Migrate. |
| /Sales/CustomerProfile | report | **active** | 16 | 8 | 2026-12-18 14:44:50 | 16 runs: 16 opened by 8 people; opened by drillthrough from CustomerOrders | Migrate. |
| /Shared Datasets/RegionList | shared dataset | **active** | 91 | 12 | 2026-12-18 17:21:30 | 91 runs, 85% from cache, used by CustomerOrders | Convert once and reuse. |
