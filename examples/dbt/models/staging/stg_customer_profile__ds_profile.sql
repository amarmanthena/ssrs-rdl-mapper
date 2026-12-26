-- Generated from SSRS report CustomerProfile, dataset dsProfile.
-- STORED PROCEDURE reporting.usp_CustomerProfile: dbt cannot call this as a model. Port the procedure logic into this model, or land its output with a snapshot or seed.

with source as (
    -- TODO: port stored procedure reporting.usp_CustomerProfile
    select * from {{ source('sales_dw', 'usp_customer_profile') }}
)

select * from source
