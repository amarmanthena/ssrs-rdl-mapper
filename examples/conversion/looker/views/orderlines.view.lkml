view: orderlines {
  derived_table: {
    sql:
      EXEC dbo.usp_GetOrderLines
      ;;
  }
  # Query parameters from SSRS become Liquid filters or explore filters.
  dimension: orderid {
    type: number
    sql: ${TABLE}.OrderID ;;
  }
  measure: total_linenumber {
    type: sum
    sql: ${TABLE}.LineNumber ;;
  }
  dimension: productname {
    type: string
    sql: ${TABLE}.ProductName ;;
  }
  measure: total_quantity {
    type: sum
    sql: ${TABLE}.Quantity ;;
  }
  measure: total_unitprice {
    type: sum
    sql: ${TABLE}.UnitPrice ;;
  }
  measure: total_linetotal {
    type: sum
    sql: ${TABLE}.LineTotal ;;
  }
}
