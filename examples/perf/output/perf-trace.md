# SSRS performance traces

107 executions of 2 reports from 264 log rows, 2026-12-14 06:00:02 to 2026-12-18 17:21:30. 66 follow-up page requests and 91 shared dataset runs are folded into the executions they belong to.

## What stands out

- **warning** (CustomerOrders): srOrderLines runs OrderLines 21 times per execution on average (up to 88), once per row of its parent, and those runs take 86% of data retrieval time (dsOrderLines p50 58 ms per run). One query in the parent report, grouped the same way, would replace them.
- **error** (CustomerOrders): srShipments (LineShipments) never retrieved data in 91 executions. The report map says: subreport 'srShipments' does not pass required parameter 'IncludeReturns' of LineShipments (no default, not nullable), so SSRS most likely shows an error in its place.
- **info** (CustomerOrders): PDF rendering is p95 1.57 s, against 227 ms for web viewer (RPL) (26 and 52 executions).
- **info** (CustomerOrders): 5 of 91 executions waited over 1 s before SSRS started on them (up to 3.14 s), and 5 of those were the first request of the day, which usually points to the report server starting up after a recycle.
- **info** (CustomerOrders): 2 executions spent time on memory pressure (ScalabilityTime above 0), up to 353 ms.
- **info** (CustomerOrders): The slowest dsOrderLines run took 715 ms against a median of 58 ms. A plan built for unusual parameter values is a common cause.
- **warning** (CustomerOrders): 5 of 91 executions failed (rsProcessingAborted ×5).

## CustomerOrders

91 executions, 5 failed. Duration p50 2.23 s, p95 6.31 s, p99 8.09 s, max 8.09 s.

| Phase | Share of time | p50 | p95 | max |
|---|---|---|---|---|
| Before execution | 8% | 46 ms | 2.32 s | 3.14 s |
| Data retrieval | 60% | 1.32 s | 2.74 s | 6.83 s |
| Processing | 13% | 300 ms | 492 ms | 981 ms |
| Rendering | 20% | 161 ms | 1.51 s | 1.57 s |

| Dataset | Runs in | Runs per execution | p50 per run | p95 per run | Share of data time |
|---|---|---|---|---|---|
| dsOrderLines | OrderLines via srOrderLines | 20.8 | 58 ms | 86 ms | 86% |
| dsCustomers | CustomerOrders | 1.0 | 196 ms | 278 ms | 13% |
| dsRegions | CustomerOrders | 1.0 | 3 ms | 70 ms | 1% |

| Subreport | Report | Status | Runs per execution (avg / max) | p95 per execution |
|---|---|---|---|---|
| srFooter | ReportFooter | no datasets | - | - |
| srOrderLines | OrderLines | ran | 21 / 88 | 2.48 s |
| srOrderLines/srShipments | LineShipments | never ran | - | - |

Drillthrough txtCustomerName opens CustomerProfile as its own request: 16 executions, p95 621 ms.

| Rendering format | Executions | p50 | p95 | Average size |
|---|---|---|---|---|
| web viewer (RPL) | 52 | 139 ms | 227 ms | 66.5 KB |
| PDF | 26 | 1.25 s | 1.57 s | 197.0 KB |
| Excel | 8 | 686 ms | 901 ms | 81.0 KB |

Slowest execution: e040, 2026-12-15 13:43:28.515, web viewer (RPL), 8.09 s, rsSuccess.

```
CustomerOrders                               |████████████████████████████████████████| 8.09 s
  Before execution                           |█                                       | 29 ms
  Data retrieval                             |█████████████████████████████████       | 6.83 s
    Open connection to SalesDW               |█                                       | 5 ms
    dsCustomers                              |██                                      | 512 ms
    dsRegions ← RegionList                   |█                                       | 3 ms
    srOrderLines → OrderLines                |  ███████████████████████████████       | 6.31 s
      dsOrderLines ×88                       |  ███████████████████████████████       | 6.31 s
      srShipments → LineShipments            |                                        | no runs logged in this execution
    srFooter → ReportFooter                  |                                        | no datasets, so the log can't separate its time; it is inside Processing
  Processing                                 |                                 █████  | 933 ms
    Memory pressure (processing)             |                                     █  | 205 ms
  Rendering · web viewer (RPL)               |                                      ██| 296 ms
```

## CustomerProfile

16 executions, 0 failed. Duration p50 397 ms, p95 621 ms, p99 621 ms, max 621 ms.

| Phase | Share of time | p50 | p95 | max |
|---|---|---|---|---|
| Before execution | 8% | 31 ms | 55 ms | 55 ms |
| Data retrieval | 50% | 171 ms | 394 ms | 394 ms |
| Processing | 16% | 61 ms | 94 ms | 94 ms |
| Rendering | 26% | 111 ms | 156 ms | 156 ms |

| Dataset | Runs in | Runs per execution | p50 per run | p95 per run | Share of data time |
|---|---|---|---|---|---|
| dsProfile | CustomerProfile | 1.0 | 159 ms | 380 ms | 95% |

| Rendering format | Executions | p50 | p95 | Average size |
|---|---|---|---|---|
| web viewer (RPL) | 16 | 111 ms | 156 ms | 20.8 KB |

Slowest execution: e038, 2026-12-15 12:23:57.458, web viewer (RPL), 621 ms, rsSuccess.

```
CustomerProfile                              |████████████████████████████████████████| 621 ms
  Before execution                           |█                                       | 26 ms
  Data retrieval                             | ██████████████████████████             | 394 ms
    Open connection to SalesDW               | █                                      | 14 ms
    dsProfile                                |  █████████████████████████             | 380 ms
  Processing                                 |                           ██           | 45 ms
  Rendering · web viewer (RPL)               |                             ███████████| 156 ms
```
