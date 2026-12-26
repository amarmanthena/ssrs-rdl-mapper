view: regions {
  sql_table_name: ref.Regions ;;
  dimension: regioncode {
    type: string
    sql: ${TABLE}.RegionCode ;;
  }
  dimension: regionname {
    type: string
    sql: ${TABLE}.RegionName ;;
  }
}
