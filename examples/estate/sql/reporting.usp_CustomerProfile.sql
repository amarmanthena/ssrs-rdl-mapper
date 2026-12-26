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
