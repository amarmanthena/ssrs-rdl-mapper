view: customers {
  derived_table: {
    sql:
      SELECT c.CustomerID, c.CustomerName, c.Region, COUNT(o.OrderID) AS OrderCount
      FROM dbo.Customers AS c
      JOIN dbo.Orders AS o ON o.CustomerID = c.CustomerID
      WHERE c.Region = @Region
        AND o.OrderDate >= @StartDate
      GROUP BY c.CustomerID, c.CustomerName, c.Region
      ;;
  }
  # Query parameters from SSRS become Liquid filters or explore filters.
  dimension: customerid {
    type: number
    sql: ${TABLE}.CustomerID ;;
  }
  dimension: customername {
    type: string
    sql: ${TABLE}.CustomerName ;;
  }
  dimension: region {
    type: string
    sql: ${TABLE}.Region ;;
  }
  measure: total_ordercount {
    type: sum
    sql: ${TABLE}.OrderCount ;;
  }
}
