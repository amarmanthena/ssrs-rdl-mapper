-- Generated from SSRS report LineShipments, dataset dsShipments.
-- Report parameters became dbt vars; set defaults in dbt_project.yml or pass --vars.

with source as (
    -- shipments for one order line
    SELECT s.ShipmentID, s.ShippedOn, k.CarrierName, s.IsReturn
    FROM {{ source('sales_dw', 'shipments') }} s
    LEFT JOIN {{ source('sales_dw', 'carriers') }} k ON k.CarrierID = s.CarrierID
    WHERE s.OrderID = {{ var('order_id') }}
      AND s.LineNumber = {{ var('line_number') }}
      AND ({{ var('include_returns') }} = 1 OR s.IsReturn = 0)
)

select * from source
