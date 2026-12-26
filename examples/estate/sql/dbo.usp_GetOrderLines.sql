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
