# Tableau workbook spec

One data source per dataset, one worksheet per data region, parameters become Tableau parameters or filters, subreports become dashboard actions to a detail sheet.

## CustomerOrders

- Parameter Region (String) -> filter or parameter control
- Parameter StartDate (DateTime) -> filter or parameter control
- drillthrough txtCustomerName -> dashboard action to CustomerProfile passing CustomerID
- subreport srOrderLines -> dashboard action to OrderLines passing CustomerID, Region, StartDate
- subreport srFooter -> dashboard action to /Shared/ReportFooter passing ReportTitle, RunAt

## CustomerProfile

- Parameter CustomerID (Integer) -> filter or parameter control

## LineShipments

- Parameter OrderID (Integer) -> filter or parameter control
- Parameter LineNumber (Integer) -> filter or parameter control
- Parameter IncludeReturns (Boolean) -> filter or parameter control

## OrderLines

- Parameter CustomerID (Integer) -> hidden filter
- Parameter Region (String) -> hidden filter
- Parameter StartDate (DateTime) -> hidden filter
- subreport srShipments -> dashboard action to LineShipments passing OrderID, LineNumber

## ReportFooter

- Parameter ReportTitle (String) -> filter or parameter control
- Parameter RunAt (DateTime) -> filter or parameter control
