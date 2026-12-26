-- Generated from SSRS report CustomerOrders, dataset dsRegions.

with source as (
    SELECT RegionCode, RegionName FROM {{ source('sales_dw', 'regions') }} WHERE IsActive = 1 ORDER BY RegionName
)

select * from source
