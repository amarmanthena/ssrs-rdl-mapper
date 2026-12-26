# report-map.json fields

```text
summary              counts of reports, datasets, links, shared files, errors and warnings
hierarchy[]          one tree per top-level report
  report, via        report name and the subreport item that pulled it in (null at the top)
  children[]         nested subreports, same shape
  cycle / truncated  set when a subreport loop is found or depth passes 25
reports{name}
  file, rdl_version  path relative to the scanned folder; 2005, 2008, 2010, 2016 or unknown
  parameters[]       name, data_type, prompt, nullable, allow_blank, multi_value, hidden,
                     default {values[] | dataset}, valid_values {values[] | dataset, value_field,
                     label_field}, required (no default and not nullable)
  data_sources[]     name, kind shared|embedded; shared: reference, resolved (+ provider,
                     connect_string from the .rds); embedded: provider, connect_string (redacted)
  datasets[]         name, kind embedded|shared, data_source, command_type Text|StoredProcedure|
                     TableDirect, command_text, dynamic_query, objects[], fields[] {name,
                     data_field, calculated, type}, query_parameters[] {name, value,
                     from_parameters[]}; shared also: reference, resolved, shared_parameters[]
  links[]            type subreport|drillthrough, item, target (ReportName as written),
                     resolved_report, region and dataset (enclosing data region), parameters[],
                     defaults_used[] (child parameters not passed that fall back to a default)
    parameters[]     name, value, omitted, from {kind field|parameter|constant|global|expression,
                     ...}, child_uses[] ("dataset.@QueryParam", nested links, or
                     "layout or default expressions")
  parameter_refs[]   every parameter referenced anywhere in the report's expressions
  layout             page {width, height, margins}, items[] {name, type tablix|chart|textbox|
                     image|rectangle|line|subreport|map|gauge, dataset, inside, top/left/width/
                     height, hidden; tablix also columns, column_widths, rows, row_groups[],
                     column_groups[] {name, expressions, page_break}, filters, sorts; chart also
                     series[] {name, type, values}, category_groups; textbox also values[]},
                     item_counts{}, expressions[] {expression, kind field|parameter|aggregate|
                     conditional|custom_code|global|report_item|other, where, refs[]},
                     expression_counts{}, custom_code {present, lines, functions[] {name, kind,
                     parameters}, modules[], classes[], code}
shared_datasets{}    parsed .rsd files
shared_data_sources{} parsed .rds files
issues[]             severity error|warning|info, report, message
```

## The visual map

`report-map.svg` and `report-map.html` draw the same model. Columns are subreport depth from the top-level
reports; each report is drawn once, the first time a walk reaches it, and a missing target gets a red dashed
card. Arrow labels read `child parameter ← source` (`Fields!X`, `Parameters!X`, a constant, a global or
`expr(...)`), and required child parameters that aren't passed are added in red as `X ← not passed`. Solid
arrows are subreports, dashed ones drillthroughs, and red ones links with an error. In the HTML page, each
report and arrow opens a panel with the same details as the Markdown file.

## What the checks mean

| Severity | Check |
|---|---|
| error | subreport or drillthrough target not in the scanned files |
| error | child parameter passed that the child does not define (with a case hint) |
| error | child parameter that is required and not passed |
| error | a parameter, data source or dataset referenced but not defined |
| error | subreport cycle; unreadable file |
| warning | a field used in a link that the enclosing dataset does not define, or a field used outside a data region |
| warning | two report files with the same name |
| info | a parameter passed that the child never uses; shared dataset not found; expression-built query |

## RDL elements read

| Element | Notes |
|---|---|
| `Report/ReportParameters/ReportParameter` | `DataType`, `Nullable`, `AllowBlank`, `MultiValue`, `Hidden`, `DefaultValue`, `ValidValues` |
| `DataSources/DataSource` | `DataSourceReference` (shared) or `ConnectionProperties` (embedded) |
| `DataSets/DataSet/Query` | `DataSourceName`, `CommandType`, `CommandText`, `QueryParameters` |
| `DataSets/DataSet/SharedDataSet` | 2010+ shared dataset reference and its `QueryParameters` |
| `Fields/Field` | `DataField`, or `Value` for calculated fields, `rd:TypeName` |
| `Subreport` (anywhere, including 2016 `ReportSections`) | `ReportName`, `Parameters/Parameter` with `Value` and `Omit` |
| `Action/Drillthrough` | `ReportName`, `Parameters/Parameter` |
| enclosing `Tablix`, `Chart`, `GaugePanel`, `Map`, `CustomReportItem` | `DataSetName` gives `Fields!` references their dataset |
| `Tablix`, `Chart`, `Textbox`, `Image`, `Rectangle`, `Line`, `Map`, `GaugePanel` | layout items with position, size, visibility; tablix columns, row and column groups, filters and sorts; chart series and category groups; textbox values |
| `Code`, `CodeModules`, `Classes` | custom VB code text, function and sub signatures, referenced modules and classes |
| any element text starting with `=` | expression inventory, classified by kind with the item it lives in |
