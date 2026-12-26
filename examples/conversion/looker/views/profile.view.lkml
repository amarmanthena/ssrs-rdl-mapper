view: profile {
  derived_table: {
    sql:
      EXEC reporting.usp_CustomerProfile
      ;;
  }
  # Query parameters from SSRS become Liquid filters or explore filters.
  dimension: customername {
    type: string
    sql: ${TABLE}.CustomerName ;;
  }
  dimension: lifetimevalue {
    type: string
    sql: ${TABLE}.LifetimeValue ;;
  }
  dimension_group: firstorderdate {
    type: time
    timeframes: [date, week, month, quarter, year]
    sql: ${TABLE}.FirstOrderDate ;;
  }
}
