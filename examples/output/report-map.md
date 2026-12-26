# SSRS report map

5 reports, 5 datasets, 3 subreport links, 1 drillthrough links. 1 errors, 0 warnings.

## Hierarchy

- **CustomerOrders**
  - **OrderLines** (via `srOrderLines`)
    - **LineShipments** (via `srShipments`)
  - **ReportFooter** (via `srFooter`)
- **CustomerProfile**

## Diagram

Solid arrows are subreports, dotted arrows are drillthroughs.

```mermaid
flowchart LR
    r_customerorders["CustomerOrders<br/>RDL 2016"]
    r_customerprofile["CustomerProfile<br/>RDL 2016"]
    r_lineshipments["LineShipments<br/>RDL 2008"]
    r_orderlines["OrderLines<br/>RDL 2010"]
    r_reportfooter["ReportFooter<br/>RDL 2008"]
    r_customerorders --- d_customerorders_dscustomers[("dsCustomers<br/>text")]
    r_customerorders --- d_customerorders_dsregions[("dsRegions<br/>shared: /Shared Datasets/RegionList")]
    r_customerorders -.->|"CustomerID = Fields!CustomerID (dsCustomers)"| r_customerprofile
    r_customerorders -->|"CustomerID = Fields!CustomerID (dsCustomers)<br/>Region = Parameters!Region<br/>StartDate = Parameters!StartDate"| r_orderlines
    r_customerorders -->|"ReportTitle = #quot;Customer Orders#quot;<br/>RunAt = Globals!ExecutionTime"| r_reportfooter
    r_customerprofile --- d_customerprofile_dsprofile[("dsProfile<br/>reporting.usp_CustomerProfile")]
    r_lineshipments --- d_lineshipments_dsshipments[("dsShipments<br/>text")]
    r_orderlines --- d_orderlines_dsorderlines[("dsOrderLines<br/>dbo.usp_GetOrderLines")]
    r_orderlines -->|"OrderID = Fields!OrderID (dsOrderLines)<br/>LineNumber = Fields!LineNumber (dsOrderLines)"| r_lineshipments
    classDef missing fill:#fdd,stroke:#c00
```

## Issues

| Severity | Report | Issue |
|---|---|---|
| error | OrderLines | subreport 'srShipments' does not pass required parameter 'IncludeReturns' of LineShipments (no default, not nullable) |
| info | CustomerOrders | subreport 'srOrderLines' passes 'Region', but OrderLines never uses it |

## Reports

### CustomerOrders

`CustomerOrders.rdl`, RDL 2016

**Parameters**

| Name | Type | Required | Default | Valid values |
|---|---|---|---|---|
| Region | String | yes |  | dataset dsRegions (RegionCode) |
| StartDate | DateTime | no | =DateAdd("m", -3, Today()) |  |

**Data sources**

| Name | Kind | Detail |
|---|---|---|
| SalesDW | shared | /Data Sources/SalesDW (found: SQL: Data Source=sql-dw.example.local;Initial Catalog=SalesDW) |

**Dataset `dsCustomers`**: embedded, Text on SalesDW

Touches: `dbo.Customers`, `dbo.Orders`

| Query parameter | Value | From report parameter |
|---|---|---|
| @Region | `=Parameters!Region.Value` | Region |
| @StartDate | `=Parameters!StartDate.Value` | StartDate |

Fields: `CustomerID`, `CustomerName`, `Region`, `OrderCount`

```sql
SELECT c.CustomerID, c.CustomerName, c.Region, COUNT(o.OrderID) AS OrderCount
FROM dbo.Customers AS c
JOIN dbo.Orders AS o ON o.CustomerID = c.CustomerID
WHERE c.Region = @Region
  AND o.OrderDate >= @StartDate
GROUP BY c.CustomerID, c.CustomerName, c.Region
```

**Dataset `dsRegions`**: shared dataset /Shared Datasets/RegionList, Text on SalesDW

Touches: `ref.Regions`

Fields: `RegionCode`, `RegionName`

```sql
SELECT RegionCode, RegionName FROM ref.Regions WHERE IsActive = 1 ORDER BY RegionName
```

**Layout**: 2 subreport, 1 tablix, 2 textbox

| Item | Type | Dataset | Detail |
|---|---|---|---|
| txtTitle | textbox |  | =Code.FormatTitle(Parameters!Region.Label) |
| tblCustomers | tablix | dsCustomers | 2 columns, 1 rows, groups: CustomerGroup |
| txtCustomerName | textbox | dsCustomers | =Fields!CustomerName.Value |
| srOrderLines | subreport | dsCustomers |  |
| srFooter | subreport |  |  |

**Custom code**: 8 lines, functions: FormatTitle, RiskBand

**Expressions**: 1 custom_code, 3 field, 1 global, 1 other, 4 parameter

**Drillthrough `txtCustomerName`** → CustomerProfile inside `tblCustomers` over dataset `dsCustomers`

| Child parameter | Value | Comes from | Child uses it in |
|---|---|---|---|
| CustomerID | `=Fields!CustomerID.Value` | Fields!CustomerID (dsCustomers) | dsProfile.@CustomerID |

**Subreport `srOrderLines`** → OrderLines inside `tblCustomers` over dataset `dsCustomers`

| Child parameter | Value | Comes from | Child uses it in |
|---|---|---|---|
| CustomerID | `=Fields!CustomerID.Value` | Fields!CustomerID (dsCustomers) | dsOrderLines.@CustomerID |
| Region | `=Parameters!Region.Value` | Parameters!Region |  |
| StartDate | `=Parameters!StartDate.Value` | Parameters!StartDate | dsOrderLines.@StartDate |

**Subreport `srFooter`** → ReportFooter

| Child parameter | Value | Comes from | Child uses it in |
|---|---|---|---|
| ReportTitle | `Customer Orders` | "Customer Orders" | layout or default expressions |
| RunAt | `=Globals!ExecutionTime` | Globals!ExecutionTime | layout or default expressions |

### CustomerProfile

`CustomerProfile.rdl`, RDL 2016

**Parameters**

| Name | Type | Required | Default | Valid values |
|---|---|---|---|---|
| CustomerID | Integer | yes |  |  |

**Data sources**

| Name | Kind | Detail |
|---|---|---|
| SalesDW | shared | /Data Sources/SalesDW (found: SQL: Data Source=sql-dw.example.local;Initial Catalog=SalesDW) |

**Dataset `dsProfile`**: embedded, StoredProcedure on SalesDW

Touches: `reporting.usp_CustomerProfile`

| Query parameter | Value | From report parameter |
|---|---|---|
| @CustomerID | `=Parameters!CustomerID.Value` | CustomerID |

Fields: `CustomerName`, `LifetimeValue`, `FirstOrderDate`

Stored procedure: `reporting.usp_CustomerProfile`

**Expressions**: 1 parameter

### LineShipments

`LineShipments.rdl`, RDL 2008

**Parameters**

| Name | Type | Required | Default | Valid values |
|---|---|---|---|---|
| OrderID | Integer | yes |  |  |
| LineNumber | Integer | yes |  |  |
| IncludeReturns | Boolean | yes |  |  |

**Data sources**

| Name | Kind | Detail |
|---|---|---|
| SalesDW | shared | SalesDW (found: SQL: Data Source=sql-dw.example.local;Initial Catalog=SalesDW) |

**Dataset `dsShipments`**: embedded, Text on SalesDW

Touches: `dbo.Shipments`, `dbo.Carriers`

| Query parameter | Value | From report parameter |
|---|---|---|
| @OrderID | `=Parameters!OrderID.Value` | OrderID |
| @LineNumber | `=Parameters!LineNumber.Value` | LineNumber |
| @IncludeReturns | `=Parameters!IncludeReturns.Value` | IncludeReturns |

Fields: `ShipmentID`, `ShippedOn`, `CarrierName`, `IsReturn`

```sql
-- shipments for one order line
SELECT s.ShipmentID, s.ShippedOn, k.CarrierName, s.IsReturn
FROM dbo.Shipments s
LEFT JOIN dbo.Carriers k ON k.CarrierID = s.CarrierID
WHERE s.OrderID = @OrderID
  AND s.LineNumber = @LineNumber
  AND (@IncludeReturns = 1 OR s.IsReturn = 0)
```

**Layout**: 1 tablix

| Item | Type | Dataset | Detail |
|---|---|---|---|
| tblShipments | tablix | dsShipments | 0 columns, 0 rows |

**Expressions**: 3 parameter

### OrderLines

`OrderLines.rdl`, RDL 2010

**Parameters**

| Name | Type | Required | Default | Valid values |
|---|---|---|---|---|
| CustomerID | Integer | yes |  |  |
| Region | String | no |  |  |
| StartDate | DateTime | yes |  |  |

**Data sources**

| Name | Kind | Detail |
|---|---|---|
| OrdersDb | embedded | SQL: Data Source=sql-orders.example.local;Initial Catalog=Orders;User ID=report_reader;Password=*** |

**Dataset `dsOrderLines`**: embedded, StoredProcedure on OrdersDb

Touches: `dbo.usp_GetOrderLines`

| Query parameter | Value | From report parameter |
|---|---|---|
| @CustomerID | `=Parameters!CustomerID.Value` | CustomerID |
| @StartDate | `=Parameters!StartDate.Value` | StartDate |

Fields: `OrderID`, `LineNumber`, `ProductName`, `Quantity`, `UnitPrice`, `LineTotal` (calculated)

Stored procedure: `dbo.usp_GetOrderLines`

**Layout**: 1 subreport, 1 tablix

| Item | Type | Dataset | Detail |
|---|---|---|---|
| tblLines | tablix | dsOrderLines | 1 columns, 1 rows |
| srShipments | subreport | dsOrderLines |  |

**Expressions**: 3 field, 2 parameter

**Subreport `srShipments`** → LineShipments inside `tblLines` over dataset `dsOrderLines`

| Child parameter | Value | Comes from | Child uses it in |
|---|---|---|---|
| OrderID | `=Fields!OrderID.Value` | Fields!OrderID (dsOrderLines) | dsShipments.@OrderID |
| LineNumber | `=Fields!LineNumber.Value` | Fields!LineNumber (dsOrderLines) | dsShipments.@LineNumber |

### ReportFooter

`ReportFooter.rdl`, RDL 2008

**Parameters**

| Name | Type | Required | Default | Valid values |
|---|---|---|---|---|
| ReportTitle | String | yes |  |  |
| RunAt | DateTime | no |  |  |

**Layout**: 1 textbox

| Item | Type | Dataset | Detail |
|---|---|---|---|
| txtFooter | textbox |  | =Parameters!ReportTitle.Value & " \| " & Parameters!RunAt.Value |

**Expressions**: 1 parameter
