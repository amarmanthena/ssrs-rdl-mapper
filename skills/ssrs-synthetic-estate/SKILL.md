---
name: ssrs-synthetic-estate
description: Generates a realistic synthetic SSRS estate for demos, screenshots, training and tests. Seeded and deterministic, it writes report .rdl files across Sales, Finance, Operations and People folders with subreport links, shared data sources, an ExecutionLog3-style CSV with hot, subscription-only and dead reports, and a catalog CSV. Problems are planted at realistic rates, embedded passwords, dynamic SQL, SELECT *, sensitive columns, custom code and broken subreport wiring, so the mapper, estate, security, conversion and dbt skills all have something true to find. Use when someone needs sample SSRS data at scale, a demo estate, or test fixtures without touching a real report server.
---

# Synthetic SSRS estate

```bash
python skills/ssrs-synthetic-estate/scripts/generate_estate.py --out synthetic-estate/ --reports 100 --seed 42
python skills/ssrs-report-mapper/scripts/rdl_map.py synthetic-estate/reports --out synthetic-estate/map --format json
python skills/ssrs-estate/scripts/estate.py dashboard --map synthetic-estate/map/report-map.json \
  --log synthetic-estate/execution-log.csv --catalog synthetic-estate/catalog.csv --out synthetic-estate/dashboard
python skills/ssrs-security/scripts/audit.py --map synthetic-estate/map/report-map.json
```

Same seed, same estate, so screenshots and tests stay stable. Change `--seed` for a different
estate, `--reports` for size (up to 256 unique names), `--days` for the execution-log window.

## What is planted

About 18 percent of reports never run in the log window, about 15 percent run only as
subscriptions, and the rest follow a hot-head usage curve. Roughly 6 percent carry an embedded
password (invented value), 8 percent dynamic SQL, 12 percent SELECT *, 10 percent a sensitive
column, 15 percent custom VB code, and a few subreport links miss a required parameter.
`estate-summary.json` records the exact counts, so a demo can say what the tools should find
before running them.

All names, tables, users and passwords are invented. Nothing here connects to a real server.
