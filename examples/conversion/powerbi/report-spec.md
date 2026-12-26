# Power BI report spec

One page per top-level report. Subreports become drillthrough pages, parameters become slicers, drillthrough links become drillthrough pages.

## CustomerOrders

- Parameter Region (String) -> slicer from dsRegions.RegionName
- Parameter StartDate (DateTime) -> slicer, default {'values': ['=DateAdd("m", -3, Today())']}
- drillthrough txtCustomerName -> page CustomerProfile (drillthrough filters: CustomerID from field)
- subreport srOrderLines -> page OrderLines (drillthrough filters: CustomerID from field, Region from parameter, StartDate from parameter)
- subreport srFooter -> page /Shared/ReportFooter (drillthrough filters: ReportTitle from constant, RunAt from global)
- Tablix tblCustomers on dsCustomers: table or matrix, 2 columns, groups CustomerGroup
- Visuals from dsCustomers: table or matrix over CustomerID, CustomerName, Region, OrderCount
- Visuals from dsRegions: table or matrix over RegionCode, RegionName

## CustomerProfile

- Parameter CustomerID (Integer) -> slicer
- Visuals from dsProfile: table or matrix over CustomerName, LifetimeValue, FirstOrderDate

## LineShipments

- Parameter OrderID (Integer) -> slicer
- Parameter LineNumber (Integer) -> slicer
- Parameter IncludeReturns (Boolean) -> slicer
- Tablix tblShipments on dsShipments: table or matrix, 0 columns
- Visuals from dsShipments: table or matrix over ShipmentID, ShippedOn, CarrierName, IsReturn

## OrderLines

- Parameter CustomerID (Integer) -> hidden filter
- Parameter Region (String) -> hidden filter
- Parameter StartDate (DateTime) -> hidden filter
- subreport srShipments -> page LineShipments (drillthrough filters: OrderID from field, LineNumber from field)
- Tablix tblLines on dsOrderLines: table or matrix, 1 columns
- Visuals from dsOrderLines: table or matrix over OrderID, LineNumber, ProductName, Quantity, UnitPrice, LineTotal

## ReportFooter

- Parameter ReportTitle (String) -> slicer
- Parameter RunAt (DateTime) -> slicer
