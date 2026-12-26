<!-- ssrs-rdl-mapper:pr-review -->
## SSRS report review

:warning: This change adds 1 wiring error and 1 medium security finding. 3 reports changed.
It fixes 1 wiring problem.

### New problems

- :x: **CustomerOrders** (error): drillthrough 'txtCustomerName' does not pass required parameter 'AsOfDate' of CustomerProfile (no default, not nullable)
- :warning: **CustomerOrders** (security, medium, `pii-column`): Dataset dsCustomers returns personal data field Email.

### Fixed

- **OrderLines** (error): subreport 'srShipments' does not pass required parameter 'IncludeReturns' of LineShipments (no default, not nullable)

### CustomerOrders

`examples/reports/CustomerOrders.rdl`

- Dataset `dsCustomers`: query changed.
- Dataset `dsCustomers`: field `Email` added.
- Now reads `dbo.CustomerContacts` (CustomerID, Email).

<details><summary>SQL diff: dsCustomers</summary>

```diff
@@ -1,6 +1,7 @@
-SELECT c.CustomerID, c.CustomerName, c.Region, COUNT(o.OrderID) AS OrderCount
+SELECT c.CustomerID, c.CustomerName, c.Region, cc.Email, COUNT(o.OrderID) AS OrderCount
 FROM dbo.Customers AS c
 JOIN dbo.Orders AS o ON o.CustomerID = c.CustomerID
+LEFT JOIN dbo.CustomerContacts AS cc ON cc.CustomerID = c.CustomerID
 WHERE c.Region = @Region
   AND o.OrderDate >= @StartDate
-GROUP BY c.CustomerID, c.CustomerName, c.Region
+GROUP BY c.CustomerID, c.CustomerName, c.Region, cc.Email
```

</details>

### CustomerProfile

`examples/reports/CustomerProfile.rdl`

- Parameter `AsOfDate` added (DateTime), required with no default, so every report that links here must now pass it (CustomerOrders).

### OrderLines

`examples/reports/OrderLines.rdl` · used inside CustomerOrders

- Subreport `srShipments` now passes `IncludeReturns` = `false`.

<sub>[ssrs-rdl-mapper](https://github.com/amarmanthena/ssrs-rdl-mapper) PR review 1.0.0. It reads the report files and runs nothing in them. Tables come from reading each query; stored procedure bodies aren't in report files, so changes inside a procedure aren't seen.</sub>
