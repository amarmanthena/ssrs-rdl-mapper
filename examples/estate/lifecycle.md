# SSRS lifecycle and migration context

As of 2026-12-26. No new SSRS versions after 2022. Power BI Report Server is Microsoft's on-premises successor.

Power BI Report Server runs the same RDL paginated reports plus interactive Power BI reports on-premises, under the Modern Lifecycle Policy (three releases a year, 12 months of updates per release). Power BI service paginated reports and dbt plus a BI layer are the cloud and lakehouse targets.

## Your server: SSRS 2019 is security-only

Security updates end 2030-01-08 (1109 days left). No new features or non-security fixes. Schedule migration before the extended date.

## RDL schema versions in this estate

- 2008: 2 reports
- 2010: 1 reports
- 2016: 2 reports

| SSRS version | Mainstream ends | Security updates end | Status |
|---|---|---|---|
| 2008 R2 | 2014-07-08 | 2019-07-09 | out-of-support |
| 2012 | 2017-07-11 | 2022-07-12 | out-of-support |
| 2014 | 2019-07-09 | 2024-07-09 | out-of-support |
| 2016 | 2021-07-13 | 2026-07-14 | out-of-support |
| 2017 | 2022-10-11 | 2027-10-12 | urgent |
| 2019 | 2025-02-28 | 2030-01-08 | security-only |
| 2022 | 2028-01-11 | 2033-01-11 | supported |

## How this repo supports the move

- ssrs-report-mapper: inventory every report, dataset, subreport and parameter before deciding anything.
- ssrs-estate usage: retire reports nobody opens, so they never need migrating.
- ssrs-estate estimate: size the migration per report into a backlog with days and targets.
- ssrs-security: find embedded credentials and sensitive columns before they move to a new platform.
- ssrs-to-bi: starter Power BI semantic model, paginated checklist, Tableau and Looker artefacts.
- ssrs-to-dbt: report datasets as dbt staging models for a lakehouse target.
- ssrs-perf-trace: prove which reports are slow and why, before and after the move.
- ssrs-mcp: let an agent answer impact questions over the whole estate during the migration.
- ssrs-pr-review: review RDL changes in pull requests while the estate is in transition.

Source: Microsoft Reporting Services consolidation FAQ: https://learn.microsoft.com/en-us/sql/reporting-services/reporting-services-consolidation-faq
