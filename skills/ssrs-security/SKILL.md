---
name: ssrs-security
description: Audits an SSRS estate for security problems before a migration, an audit or a clean-up. Finds embedded passwords and SQL logins in connection strings, dynamic SQL and parameter concatenation, SELECT *, sensitive and personal-data columns flowing into reports, custom VB code that touches files, network, processes or its own database connection, javascript and external URL expressions, and hidden parameters wrongly treated as security filters. Evidence is redacted; secret values are never printed. Use when someone asks whether their SSRS reports are safe, where credentials are hiding, what personal data reports expose, or wants a security gate in CI for report changes.
---

# SSRS security audit

Reads the report map from ssrs-report-mapper, and optionally the raw report files for secrets the map
does not carry. The script does the checking; answer from its findings, worst first.

```bash
python skills/ssrs-report-mapper/scripts/rdl_map.py reports/ --out map/ --format json
python skills/ssrs-security/scripts/audit.py --map map/report-map.json --reports reports/
python skills/ssrs-security/scripts/audit.py --map map/report-map.json --format json --fail-on high
```

`--fail-on` exits 1 at or above that severity, for CI on a reports repository.

## What it checks

| Severity | Rule | Why it matters |
|---|---|---|
| critical | embedded-password | a password in the RDL is readable by anyone with the file; rotate it, then move credentials to a shared data source stored on the server |
| critical | javascript-url | an expression builds a `javascript:` link |
| high | embedded-user, cleartext-endpoint | SQL login named in the report; http data source |
| high | dynamic-query, sql-concatenation | parameter values built into SQL text are an injection risk |
| high | sensitive-column | SSN, salary, card, bank, passport and similar fields returned by a dataset |
| high | custom-code-capability | VB code using file, network, process or direct database access |
| medium | select-star, pii-column, no-integrated-security | new sensitive columns flow in unreviewed; email, phone, address fields |
| low | hidden-parameter-no-default, external-url-expression, unresolved-shared-source | hidden parameters can be set by URL or API callers, so they are not a security filter |

## Reporting

Lead with counts by severity, then critical and high findings with the fix. Never print a secret
value, even if the user asks what the password was; point at the file and tell them to rotate it.
Say what was not checked: shared data sources missing from the folder, server-side stored
credentials, report-server role assignments and subscriptions are outside the files.
