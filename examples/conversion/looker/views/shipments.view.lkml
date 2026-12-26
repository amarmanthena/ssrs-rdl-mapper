view: shipments {
  derived_table: {
    sql:
      -- shipments for one order line
      SELECT s.ShipmentID, s.ShippedOn, k.CarrierName, s.IsReturn
      FROM dbo.Shipments s
      LEFT JOIN dbo.Carriers k ON k.CarrierID = s.CarrierID
      WHERE s.OrderID = @OrderID
        AND s.LineNumber = @LineNumber
        AND (@IncludeReturns = 1 OR s.IsReturn = 0)
      ;;
  }
  # Query parameters from SSRS become Liquid filters or explore filters.
  dimension: shipmentid {
    type: number
    sql: ${TABLE}.ShipmentID ;;
  }
  dimension: shippedon {
    type: string
    sql: ${TABLE}.ShippedOn ;;
  }
  dimension: carriername {
    type: string
    sql: ${TABLE}.CarrierName ;;
  }
  dimension: isreturn {
    type: string
    sql: ${TABLE}.IsReturn ;;
  }
}
