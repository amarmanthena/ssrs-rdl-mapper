-- Generated from SSRS report OrderLines, dataset dsOrderLines.
-- STORED PROCEDURE dbo.usp_GetOrderLines: dbt cannot call this as a model. Port the procedure logic into this model, or land its output with a snapshot or seed.

with source as (
    -- TODO: port stored procedure dbo.usp_GetOrderLines
    select * from {{ source('orders_db', 'usp_get_order_lines') }}
)

select * from source
