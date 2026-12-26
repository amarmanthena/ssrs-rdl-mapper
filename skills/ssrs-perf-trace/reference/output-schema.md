# perf-trace.json

Every duration is in milliseconds. Percentiles use the nearest-rank method. A `dist` object is
`{n, avg, p50, p90, p95, p99, max}`.

## Input columns

The script reads the ExecutionLog3 columns by name, ignoring case, spaces and underscores, from `.csv`,
`.tsv`, `.json` (a list, or `{"rows": [...]}`) or `.jsonl` files.

| Column | Used for |
|---|---|
| `ItemPath` | the report or shared dataset; the last part is matched to the report map |
| `ExecutionId` | joins follow-up session requests and shared dataset rows to their execution |
| `TimeStart`, `TimeEnd` | elapsed time; anything not counted in the three phases is "before execution" |
| `TimeDataRetrieval`, `TimeProcessing`, `TimeRendering` | the three phases |
| `Format` | rendering format (`RPL` is the web portal viewer) |
| `Source` | `Live`, `Cache`, `Snapshot`, `Session` and so on; `Session` rows become follow-ups |
| `Status` | `rsSuccess` or the first error code |
| `AdditionalInfo` | connections, per-dataset `TotalTimeDataRetrieval` and `RowsRead`, `ScalabilityTime` |
| `Parameters` | shown on each execution, split into name and value |
| `UserName` | counted in `summary.users`, never written out |

## Top level

| Field | Meaning |
|---|---|
| `summary` | log rows read, executions, reports, follow-up requests, shared dataset rows, failures, distinct users, first and last start time, whether a report map was used |
| `reports` | per-report statistics, busiest report first (below) |
| `shared_datasets` | per shared dataset: `runs`, `by_source` (how often it came from cache) and `ms` |
| `insights` | findings, each `{report, severity, kind, message}` |
| `issues` | problems reading the log: skipped rows, bad `AdditionalInfo`, reports missing from the map |
| `executions` | one entry per execution, with its trace (below) |

## reports.NAME

| Field | Meaning |
|---|---|
| `executions`, `errors`, `error_rate`, `statuses` | counts by outcome |
| `by_source`, `by_request_type` | Live, Cache, Session...; Interactive or Subscription |
| `duration`, `duration_ok` | `dist` of total time, for all executions and for successful ones |
| `phases.wait\|data\|processing\|rendering` | `dist` per phase plus `share`, the phase's part of all time spent |
| `datasets[]` | per dataset: `report` and `path` (the subreport chain it ran in, empty for the main report), `runs`, `runs_per_execution`, `ms` per run, `total_ms`, `share_of_data`, `rows_avg`, `procedure` or `objects` from the map, `shared` when it comes from a shared dataset |
| `subreports[]` | per subreport in the map's tree: `path`, `item`, `report`, `status` (`ran`, `never ran`, `no datasets`, `not in map`), `executions_ran`, `instances` (runs per execution), `ms_per_execution`, `share_of_data`, `map_issues` |
| `drillthroughs[]` | drillthrough links from the map, with the target's `executions` and `p95_ms` (each drillthrough is its own request in the log) |
| `rendering[]` | per format: `n`, `ms`, `bytes_avg` (successful executions only) |
| `timeline[]` | per day: `n`, `p50`, `p95` |
| `follow_ups` | count and `dist` of session follow-up requests (paging, export from the viewer) |
| `slowest` | ids of the ten slowest executions |

## executions[]

Each execution has its log facts (`id`, `execution_id`, `report`, `start`, `format`, `source`, `status`,
`parameters`, `total_ms`, `wait_ms`, `data_ms`, `processing_ms`, `rendering_ms`, `bytes`, `rows`,
`scalability_ms`, `memory_kb`), its `follow_ups` and its `spans`.

A span is `{id, parent, depth, kind, label, start_ms, ms}` plus detail for its kind:

| Kind | What it is |
|---|---|
| `request` | the whole execution |
| `wait` | elapsed time outside the three phases: queueing, sign-in, loading the definition, a cold server |
| `data` | the data retrieval phase |
| `connect` | opening a connection (`ConnectionOpenTime`) |
| `dataset` | one main-report query: `rows`, `procedure` or `objects`, `execute_reader_ms` when logged |
| `shared` | a shared dataset's own log row, labelled with the report dataset that uses it |
| `subreport` | a subreport item and its target report: `instances`, `note`, `missing` when it never ran |
| `runs` | every run of one subreport dataset in this execution: `runs`, `run_ms`, `p50_ms`, `max_ms` |
| `processing`, `rendering` | the other two phases; rendering's label names the format |
| `scalability` | time spent reacting to memory pressure, at the end of its phase |

`start_ms` is reconstructed, since the log only has durations: main-report datasets start together, one lane
per connection; subreport runs follow one after another; processing and rendering follow data retrieval.

## Findings

| Kind | When it fires |
|---|---|
| `subreport_per_row` | a subreport runs 10 or more times per execution on average and takes 30% or more of data time |
| `subreport_never_ran` | a subreport with datasets never logged a query; quotes the map's issue for it when there is one |
| `rendering_format` | a format's p95 is at least 1 s and three times the fastest format's |
| `wait_before_execution` | executions that waited 1 s or more before SSRS started, and how many were the first of the day |
| `memory_pressure` | executions with `ScalabilityTime` above 0 |
| `dataset_outlier` | a dataset's slowest run is at least 500 ms and 10 times its median |
| `errors` | executions that didn't end in `rsSuccess` |
