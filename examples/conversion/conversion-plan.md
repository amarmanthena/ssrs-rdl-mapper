# SSRS conversion plan

5 reports, 5 datasets, 3 subreport links, 1 drillthrough links.

## CustomerOrders: interactive

- 2 subreport(s) repeat per row: in interactive BI these become drillthrough pages filtered by the row key.
- 1 drillthrough link(s) map directly to drillthrough pages.
- dsRegions is a shared dataset: convert once, reuse everywhere.
- Print-perfect layout, custom VB code and free-form textboxes do not convert; if this report is a form or invoice, keep it paginated instead.
- BLOCKER: Custom VB code (8 lines: FormatTitle, RiskBand) must be rewritten in DAX, a calculated field or SQL; paginated reports can keep it.

## CustomerProfile: interactive

- Print-perfect layout, custom VB code and free-form textboxes do not convert; if this report is a form or invoice, keep it paginated instead.
- BLOCKER: dsProfile: stored procedure 'reporting.usp_CustomerProfile' needs a view, a table-valued function or a native query with parameters.

## LineShipments: embed

- Only reached as a subreport: becomes a drillthrough page, tooltip page or a section of the parent page, not a standalone report.
- Print-perfect layout, custom VB code and free-form textboxes do not convert; if this report is a form or invoice, keep it paginated instead.

## OrderLines: embed

- Only reached as a subreport: becomes a drillthrough page, tooltip page or a section of the parent page, not a standalone report.
- 1 subreport(s) repeat per row: in interactive BI these become drillthrough pages filtered by the row key.
- Parameter CustomerID is hidden: keep as a report-level filter, not a slicer.
- Parameter Region is hidden: keep as a report-level filter, not a slicer.
- Parameter StartDate is hidden: keep as a report-level filter, not a slicer.
- Print-perfect layout, custom VB code and free-form textboxes do not convert; if this report is a form or invoice, keep it paginated instead.
- BLOCKER: dsOrderLines: stored procedure 'dbo.usp_GetOrderLines' needs a view, a table-valued function or a native query with parameters.

## ReportFooter: embed

- No datasets: header, footer or label-only report.

## Mapper issues to fix first

- error: OrderLines: subreport 'srShipments' does not pass required parameter 'IncludeReturns' of LineShipments (no default, not nullable)
- info: CustomerOrders: subreport 'srOrderLines' passes 'Region', but OrderLines never uses it

## Validation, every target

- [ ] Same parameters in, same row count and totals out, for at least three cases including an empty result.
- [ ] Every subreport parameter still filters the child the same way.
- [ ] Multi-value, hidden and defaulted parameters behave the same.
- [ ] Row-level security and data source credentials reviewed; SSRS permissions do not carry over by themselves.
- [ ] Owners sign off before the SSRS report is retired.
