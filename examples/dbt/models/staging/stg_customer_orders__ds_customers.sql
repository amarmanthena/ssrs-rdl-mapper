-- Generated from SSRS report CustomerOrders, dataset dsCustomers.
-- Report parameters became dbt vars; set defaults in dbt_project.yml or pass --vars.

with source as (
    SELECT c.CustomerID, c.CustomerName, c.Region, COUNT(o.OrderID) AS OrderCount
    FROM {{ source('sales_dw', 'customers') }} AS c
    JOIN {{ source('sales_dw', 'orders') }} AS o ON o.CustomerID = c.CustomerID
    WHERE c.Region = {{ var('region') }}
      AND o.OrderDate >= {{ var('start_date') }}
    GROUP BY c.CustomerID, c.CustomerName, c.Region
)

select * from source
