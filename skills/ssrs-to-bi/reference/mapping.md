# SSRS concept mapping

| SSRS | Power BI interactive | Power BI paginated | Tableau | Looker |
| --- | --- | --- | --- | --- |
| Report | Page | Paginated report (.rdl upload) | Dashboard | Explore + dashboard |
| Dataset | Model table (import or DirectQuery) | Dataset, query embedded | Data source / custom SQL | View (table or derived table) |
| Shared dataset | Shared semantic model table | Embed the query; no shared datasets | Published data source | Shared view |
| Shared data source | Gateway data source + credentials | Gateway data source + credentials | Published connection | Connection |
| Report parameter | Slicer, or what-if parameter | Parameter prompt | Parameter or filter | Filter, or parameter with Liquid |
| Hidden parameter | Report-level filter, locked | Hidden parameter | Context filter | Always filter / access grant |
| Multi-value parameter | Slicer multi-select | Multi-value prompt | Multi-select filter | Filter with multiple values |
| Valid values dataset | Slicer table with label and value columns | Available values from query | Parameter list from field | Suggest dimension |
| Subreport per row | Drillthrough page filtered by row key | Subreport, upload first, fix path | Dashboard action to detail sheet | Drill link to linked explore |
| Drillthrough | Drillthrough page | Go to report action | Dashboard action | Link field |
| Tablix / matrix | Table / matrix visual | Tablix as-is | Crosstab worksheet | Table visualisation |
| Chart | Chart visual | Chart as-is | Worksheet | Visualisation |
| Calculated field | DAX calculated column or measure | Expression as-is | Calculated field | Dimension or measure with sql |
| Aggregate in textbox | DAX measure | Expression as-is | Aggregated measure | Measure |
| Custom VB code | Rewrite in DAX or Power Query | Usually works, test it | Rewrite as calculated field | Rewrite in LookML or SQL |
| Row visibility toggle | Drillthrough or bookmark | Toggle as-is | Show/hide container | Drill link |
| Folder permissions | Workspace roles + RLS | Workspace roles | Project permissions + user filter | Access grants + user attributes |
| Subscription | Power BI subscription | Subscription | Tableau subscription | Scheduled delivery |
| Print layout, page breaks | Weak: use paginated | Exact | Weak: use paginated or PDF export | Weak: use paginated |

## Choosing paginated vs interactive

Keep paginated when the output is a document: invoices, statements, forms, labels,
anything with exact page breaks, repeating headers, or a signature block. Convert to
interactive when people filter, sort, drill and ask follow-up questions. Many estates end
up with both: interactive for analysis, paginated for the printed artefact, on one model.
