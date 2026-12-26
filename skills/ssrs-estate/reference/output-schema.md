# Output reference

All files are written by `estate.py dashboard --out DIR`; each tool also writes its own pair with `--out`.

## usage.json

```
summary              from, to, days (log window), reports, shared_datasets, by_status{}, retire_candidates,
                     retire_reports, catalog (was a catalog export given), low_runs
items[]              name, type report|shared dataset, path, in_folder, in_catalog, hidden, created, modified,
                     runs (distinct executions; page turns not counted), interactive_runs, subscription_runs,
                     users (distinct people in interactive runs; names are never written), errors, formats{},
                     first_run, last_run, days_since_last_run, reached_from[] {report, type, item} (reports),
                     used_by[] (shared datasets), cache_hits (shared datasets), status, reasons[], action
```

Statuses, in the order they are listed: `unused`, `unused drillthrough`, `retire with parent` (the retire
candidates), `never runs`, `subscription only`, `low use`, `used through parent`, `active`.

## tuning.json

```
summary              datasets, with_timings, warnings, infos, procedure_bodies, perf
datasets[]           report, dataset, kind, command_type, procedure, shared, source (where the SQL came from),
                     sql, objects[], retire_candidate,
                     timing {root, path (subreport path, empty for the main report), runs, runs_per_execution,
                     p50_ms, p95_ms, max_ms, total_ms, ms_per_execution, share_of_data, rows_avg} or null,
                     hints[] {kind, severity warning|info, title, detail, fix}
```

Hint kinds: `per_row_subreport`, `slow_query`, `plan_variance`, `many_rows` (from timings); `select_star`,
`non_sargable`, `leading_wildcard`, `catch_all`, `not_in_subquery`, `scalar_subquery`, `distinct_join`,
`many_joins`, `nolock` (from the SQL); `unused_columns` (fields no expression, group or link reads);
`procedure_body_missing`. Datasets are sorted by `total_ms`, slowest first.

## estimate.json and backlog.csv

```
summary              reports, to_migrate, retire, backlog_items, days_low, days_high, story_points,
                     report_items_by_size{}, blockers, usage
reports[]            report, file, usage_status, retire, migrate_with (top report it moves with), verdict (ssrs-to-bi),
                     recommended_target interactive|paginated|with parent, why_target, export_share,
                     interactive / paginated {points, size, days_low, days_high, story_points, drivers[] {factor,
                     label, count, points}}, factors{}, blockers[], conversion_notes[], map_issues[]
backlog[]            id, title, kind retire|foundation|report, reports[], target, why_target, size, story_points,
                     days_low, days_high, points, alternative {target, size, points, days_low, days_high},
                     depends_on[], notes[]
```

`backlog.csv` has one row per backlog item: ID, Summary, Kind, Reports, Target, Size, Story points, Days (low),
Days (high), Depends on, Notes. The scoring model is in `estimate-model.md`.

## lineage.json

```
summary              tables, procedures, columns, datasets, datasets_complete, datasets_unread, unresolved
tables{}             key schema.table in lower case: name, kind table|procedure, reports[] (read directly),
                     affected_through_subreports[] (reports that contain one of those as a subreport), datasets[],
                     columns[] {name, reads[] {report, dataset, roles[] select|join|filter|group|order, fields[]}}
datasets[]           report, dataset, source, procedure, tables[], columns[], fields{field: [table.column]},
                     unresolved[], complete
reports{}            tables[], items[] {item, expression, dataset, fields[], columns[], passes_to},
                     contained_in[], through_subreports[]
unresolved[]         report, dataset, column, role, reason
```

`estate.py lineage --impact dbo.Orders.OrderDate --format json` prints `{target, found, kind, reads[], reports[],
through_subreports[], items[]}`.

## estate.json

```
summary              reports, in_folder, deployed, retire_candidates, retire_reports, executions, log_from, log_to,
                     tuning_warnings, migrate, days_low, days_high, story_points, tables, columns, map_errors
actions[]            view, severity, title, detail (the "What to do first" list)
reports[]            report, path, in_folder, status, action, runs, users, last_run, p50_ms, p95_ms, errors,
                     tuning_warnings, top_hint, target, size, backlog_item, migrate_with, tables, map_errors
map_summary, perf_summary, perf_insights[], perf_reports{}, perf_anchor{}, perf_slowest{}
```
