# Lineage to tables and columns

7 tables and 2 procedures, 24 columns read by 5 datasets (5 read completely). 0 column references couldn't be placed.

## Tables

| Table | Columns read | Reports | Also breaks |
|---|---|---|---|
| dbo.Carriers | CarrierID, CarrierName | LineShipments | CustomerOrders, OrderLines |
| dbo.Customers | CustomerID, CustomerName, Region | CustomerOrders, CustomerProfile | - |
| dbo.OrderLines | LineNumber, OrderID, ProductID, Quantity, UnitPrice | CustomerProfile, OrderLines | CustomerOrders |
| dbo.Orders | CustomerID, OrderDate, OrderID | CustomerOrders, CustomerProfile, OrderLines | - |
| dbo.Products | ProductID, ProductName | OrderLines | CustomerOrders |
| dbo.Shipments | CarrierID, IsReturn, LineNumber, OrderID, ShipmentID, ShippedOn | LineShipments | CustomerOrders, OrderLines |
| dbo.usp_GetOrderLines | (procedure) | OrderLines | CustomerOrders |
| ref.Regions | IsActive, RegionCode, RegionName | CustomerOrders | - |
| reporting.usp_CustomerProfile | (procedure) | CustomerProfile | - |

## Columns

| Column | Report / dataset | Used for | Feeds fields |
|---|---|---|---|
| dbo.Carriers.CarrierID | LineShipments / dsShipments | join | - |
| dbo.Carriers.CarrierName | LineShipments / dsShipments | select | CarrierName |
| dbo.Customers.CustomerID | CustomerOrders / dsCustomers | group, join, select | CustomerID |
| dbo.Customers.CustomerID | CustomerProfile / dsProfile | filter, join | - |
| dbo.Customers.CustomerName | CustomerOrders / dsCustomers | group, select | CustomerName |
| dbo.Customers.CustomerName | CustomerProfile / dsProfile | group, select | CustomerName |
| dbo.Customers.Region | CustomerOrders / dsCustomers | filter, group, select | Region |
| dbo.OrderLines.LineNumber | OrderLines / dsOrderLines | order, select | LineNumber |
| dbo.OrderLines.OrderID | CustomerProfile / dsProfile | join | - |
| dbo.OrderLines.OrderID | OrderLines / dsOrderLines | join, order, select | OrderID |
| dbo.OrderLines.ProductID | OrderLines / dsOrderLines | join | - |
| dbo.OrderLines.Quantity | CustomerProfile / dsProfile | select | LifetimeValue |
| dbo.OrderLines.Quantity | OrderLines / dsOrderLines | select | LineTotal, Quantity |
| dbo.OrderLines.UnitPrice | CustomerProfile / dsProfile | select | LifetimeValue |
| dbo.OrderLines.UnitPrice | OrderLines / dsOrderLines | select | LineTotal, UnitPrice |
| dbo.Orders.CustomerID | CustomerOrders / dsCustomers | join | - |
| dbo.Orders.CustomerID | CustomerProfile / dsProfile | join | - |
| dbo.Orders.CustomerID | OrderLines / dsOrderLines | filter | - |
| dbo.Orders.OrderDate | CustomerOrders / dsCustomers | filter | - |
| dbo.Orders.OrderDate | CustomerProfile / dsProfile | select | FirstOrderDate |
| dbo.Orders.OrderDate | OrderLines / dsOrderLines | filter | - |
| dbo.Orders.OrderID | CustomerOrders / dsCustomers | select | OrderCount |
| dbo.Orders.OrderID | CustomerProfile / dsProfile | join | - |
| dbo.Orders.OrderID | OrderLines / dsOrderLines | join | - |
| dbo.Products.ProductID | OrderLines / dsOrderLines | join | - |
| dbo.Products.ProductName | OrderLines / dsOrderLines | select | ProductName |
| dbo.Shipments.CarrierID | LineShipments / dsShipments | join | - |
| dbo.Shipments.IsReturn | LineShipments / dsShipments | filter, select | IsReturn |
| dbo.Shipments.LineNumber | LineShipments / dsShipments | filter | - |
| dbo.Shipments.OrderID | LineShipments / dsShipments | filter | - |
| dbo.Shipments.ShipmentID | LineShipments / dsShipments | select | ShipmentID |
| dbo.Shipments.ShippedOn | LineShipments / dsShipments | select | ShippedOn |
| ref.Regions.IsActive | CustomerOrders / dsRegions | filter | - |
| ref.Regions.RegionCode | CustomerOrders / dsRegions | select | RegionCode |
| ref.Regions.RegionName | CustomerOrders / dsRegions | select | RegionName |

## Report items

| Report | Item | Fields | Columns |
|---|---|---|---|
| CustomerOrders | txtCustomerName | CustomerName | dbo.Customers.CustomerName |
| CustomerOrders | CustomerGroup | CustomerID | dbo.Customers.CustomerID |
| CustomerOrders | txtCustomerName.CustomerID (passes to CustomerProfile parameter CustomerID) | CustomerID | dbo.Customers.CustomerID |
| CustomerOrders | srOrderLines.CustomerID (passes to OrderLines parameter CustomerID) | CustomerID | dbo.Customers.CustomerID |
| OrderLines | srShipments.OrderID (passes to LineShipments parameter OrderID) | OrderID | dbo.OrderLines.OrderID |
| OrderLines | srShipments.LineNumber (passes to LineShipments parameter LineNumber) | LineNumber | dbo.OrderLines.LineNumber |
