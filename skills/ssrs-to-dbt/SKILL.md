---
name: ssrs-to-dbt
description: Generates a starter dbt project from SSRS report datasets. One staging model per dataset with table references turned into dbt sources, report parameters turned into dbt vars, sources.yml and schema.yml with unique and not-null tests on ID columns, and stored procedures or dynamic SQL flagged for a human instead of silently converted. Use when someone is moving SSRS reporting logic into dbt, Snowflake, Fabric or a lakehouse, wants report SQL under version control and tests, or asks what their reports would look like as dbt models.
---

# SSRS to dbt

Reads the report map from ssrs-report-mapper and writes a dbt project. The script does the
conversion; explain the flagged models rather than re-deriving them.

```bash
python skills/ssrs-report-mapper/scripts/rdl_map.py reports/ --out map/ --format json
python skills/ssrs-to-dbt/scripts/generate.py --map map/report-map.json --out dbt/
```

## Output

- `models/staging/stg_<report>__<dataset>.sql`: one model per dataset. Known tables become
  `{{ source(...) }}`, `@Parameters` become `{{ var(...) }}`, original SQL otherwise untouched.
- `models/staging/sources.yml`: one source per SSRS data source, tables with their original
  identifiers. Point database and schema at the real warehouse before running.
- `models/staging/schema.yml`: model and column docs, `unique` and `not_null` tests on ID columns.
- `dbt_project.yml`: staging models as views, every report parameter declared as a var.
- `README.md`: counts and the models that need a human.

## Limits, say them plainly

Stored procedures cannot be dbt models; those models are stubs naming the procedure to port.
Dynamic SQL is copied with a warning, not rewritten. Report parameters as vars fit scheduled
models, not interactive filtering; that belongs in the BI layer. Joins, grouping and filters are
the report author's logic and still need review against the warehouse grain before `dbt run`.
