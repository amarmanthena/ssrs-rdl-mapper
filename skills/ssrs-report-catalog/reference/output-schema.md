# catalog.json

```json
{
  "tool": "ssrs-report-catalog",
  "version": "1.1.0",
  "summary": {
    "reports": 9,
    "described_from_definition": 5,
    "from_name_only": 4,
    "by_status": {"active": 4, "retirement candidate": 5},
    "flags": 14,
    "log_from": "2026-12-14 06:00:02", "log_to": "2026-12-18 17:21:30", "log_days": 5,
    "glossary": {"sources": ["default glossary"], "entries": 126}
  },
  "reports": [ ... one entry per report, active first ... ]
}
```

## A report entry

| Field | Meaning |
|---|---|
| `name`, `title` | the report name, and the name in plain words (`rpt_SlsByRgn` -> `Sales by region`) |
| `path`, `folder`, `file` | server path and folder from the usage finder or catalog; `.rdl` file name, or null when only the catalog lists it |
| `from_definition` | false when the report was described from its name only |
| `status` | `active`, `rarely used`, `retirement candidate` or `unknown` (no log) |
| `usage_status`, `action` | the ssrs-estate usage status (`active`, `used through parent`, `never runs`, ...) and its suggested action |
| `summary` | the first sentence: what it shows, by what, filtered how |
| `description` | every sentence joined |
| `sentences` | `{kind, text, facts, links}`; `kind` is `summary`, `navigation`, `usage`, `data` or `status`; `links` (data sentence) point tables at the estate dashboard's lineage view |
| `flags` | `{severity, text, facts}`, severity `error`, `warning` or `info`, most severe first |
| `runs`, `runs_per_week`, `users`, `last_run` | from the execution log; runs per week is runs × 7 ÷ days of log |
| `tables` | tables and procedures the report reads directly |
| `fields`, `parameters` | dataset field names and report parameter names |
| `glossary` | the glossary entries used for this report's words (`rgn -> region`) |
| `facts` | `{id, source, where, text}`; `source` is `report map`, `query`, `procedure body`, `execution log`, `catalog`, `usage`, `lineage`, `tuning`, `security audit` or `glossary` |

Security facts carry the audit's own text, which never includes a secret value. User names never appear: usage
facts hold counts only.

## catalog.csv

One row per report: `name, title, path, folder, file, status, usage_status, runs, runs_per_week, users,
last_run, summary, description, tables, fields, parameters, flags, action`. Lists are joined with `; `.
