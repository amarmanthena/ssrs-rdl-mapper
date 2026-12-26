# Query tuning hints

5 datasets, 4 with timings from the execution log. 3 warnings and 3 notes, slowest datasets first.

## OrderLines / dsOrderLines

- source: procedure body from dbo.usp_GetOrderLines.sql
- 1893 runs, 20.8 per execution of CustomerOrders, p50 58 ms, p95 86 ms, 1.28 s per execution

```sql
-- Invented sample: the body of the procedure behind the OrderLines subreport.
CREATE PROCEDURE dbo.usp_GetOrderLines
    @CustomerID int,
    @StartDate date
AS
BEGIN
    SET NOCOUNT ON;

    SELECT ol.OrderID,
           ol.LineNumber,
           p.ProductName,
           ol.Quantity,
           ol.UnitPrice
    FROM dbo.Orders AS o
    JOIN dbo.OrderLines AS ol ON ol.OrderID = o.OrderID
    JOIN dbo.Products AS p ON p.ProductID = ol.ProductID
    WHERE o.CustomerID = @CustomerID
      AND CONVERT(date, o.OrderDate) >= @StartDate
    ORDER BY ol.OrderID, ol.LineNumber;
END
```

| Severity | Hint | Why | Try |
|---|---|---|---|
| warning | Runs 20.8 times per execution of CustomerOrders | dsOrderLines sits in subreport srOrderLines, which repeats once per row of its parent. Its runs take 86% of CustomerOrders's data time, about 1.28 s per execution. | Fetch the rows for every parent row in one query (join it into the parent dataset, or pass the parent keys as one multi-value parameter) and group the tablix by the parent key, or use LookupSet. That turns the round trips into one. |
| warning | CONVERT() on a column in a filter | CONVERT(date, o.OrderDate) wraps o.OrderDate, so SQL Server can't seek an index on it and reads every row to apply the filter. | Leave the column bare and adjust the parameter instead, e.g. OrderDate >= @StartDate rather than CONVERT(date, OrderDate) >= @StartDate. |
| info | Slowest run 715 ms against a median of 58 ms | A few runs take many times longer than the rest. A plan compiled for unusual parameter values (parameter sniffing) is a common cause. | Compare the fast and slow plans in Query Store, then consider OPTION (RECOMPILE) or OPTIMIZE FOR on the statement. |
| info | 1 returned column not used | ProductName comes back from the query, but no expression, group or subreport parameter in the report reads them. | Drop them from the query, and any join or GROUP BY that exists only to produce them. |

## CustomerOrders / dsCustomers

- source: query in the report
- 91 runs, 1 per execution of CustomerOrders, p50 196 ms, p95 278 ms, 199 ms per execution

```sql
SELECT c.CustomerID, c.CustomerName, c.Region, COUNT(o.OrderID) AS OrderCount
FROM dbo.Customers AS c
JOIN dbo.Orders AS o ON o.CustomerID = c.CustomerID
WHERE c.Region = @Region
  AND o.OrderDate >= @StartDate
GROUP BY c.CustomerID, c.CustomerName, c.Region
```

| Severity | Hint | Why | Try |
|---|---|---|---|
| info | 2 returned columns not used | Region, OrderCount come back from the query, but no expression, group or subreport parameter in the report reads them. | Drop them from the query, and any join or GROUP BY that exists only to produce them. |

## CustomerProfile / dsProfile

- source: procedure body from reporting.usp_CustomerProfile.sql
- 16 runs, 1 per execution of CustomerProfile, p50 159 ms, p95 380 ms, 199 ms per execution

```sql
-- Invented sample: the body of the procedure behind the CustomerProfile drillthrough.
CREATE PROCEDURE reporting.usp_CustomerProfile
    @CustomerID int
AS
BEGIN
    SET NOCOUNT ON;

    SELECT c.CustomerName,
           SUM(ol.Quantity * ol.UnitPrice) AS LifetimeValue,
           MIN(o.OrderDate) AS FirstOrderDate
    FROM dbo.Customers AS c
    LEFT JOIN dbo.Orders AS o ON o.CustomerID = c.CustomerID
    LEFT JOIN dbo.OrderLines AS ol ON ol.OrderID = o.OrderID
    WHERE c.CustomerID = @CustomerID
    GROUP BY c.CustomerName;
END
```

Nothing to change.

## CustomerOrders / dsRegions

- source: shared dataset query
- 91 runs, 1 per execution of CustomerOrders, p50 3 ms, p95 70 ms, 12 ms per execution

```sql
SELECT RegionCode, RegionName FROM ref.Regions WHERE IsActive = 1 ORDER BY RegionName
```

Nothing to change.

## LineShipments / dsShipments

- source: query in the report
- no timings in the log

```sql
-- shipments for one order line
SELECT s.ShipmentID, s.ShippedOn, k.CarrierName, s.IsReturn
FROM dbo.Shipments s
LEFT JOIN dbo.Carriers k ON k.CarrierID = s.CarrierID
WHERE s.OrderID = @OrderID
  AND s.LineNumber = @LineNumber
  AND (@IncludeReturns = 1 OR s.IsReturn = 0)
```

| Severity | Hint | Why | Try |
|---|---|---|---|
| warning | Catch-all parameter filter | A filter like (@Param = 1 OR column = 0) gets one cached plan for every value, which is usually wrong for some of them. | Add OPTION (RECOMPILE) to the statement, or split the two cases into separate queries. |
