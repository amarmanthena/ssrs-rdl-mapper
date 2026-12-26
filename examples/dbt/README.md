# dbt project generated from SSRS

5 staging models, one per SSRS dataset. Table references are dbt sources; report parameters are dbt vars.

Before `dbt run`: point each source at the real database and schema in `models/staging/sources.yml`, set var defaults, and review the flagged models.

## Needs a human
- `stg_customer_orders__ds_customers`: Report parameters became dbt vars; set defaults in dbt_project.yml or pass --vars.
- `stg_customer_profile__ds_profile`: STORED PROCEDURE reporting.usp_CustomerProfile: dbt cannot call this as a model. Port the procedure logic into this model, or land its output with a snapshot or seed.
- `stg_line_shipments__ds_shipments`: Report parameters became dbt vars; set defaults in dbt_project.yml or pass --vars.
- `stg_order_lines__ds_order_lines`: STORED PROCEDURE dbo.usp_GetOrderLines: dbt cannot call this as a model. Port the procedure logic into this model, or land its output with a snapshot or seed.
