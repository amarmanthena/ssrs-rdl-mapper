#!/usr/bin/env python3
"""SSRS lifecycle context: Microsoft support dates and what they mean for an estate.

Microsoft consolidated on-premises reporting under Power BI Report Server from
SQL Server 2025 and will release no new SSRS versions. SSRS 2022 is the last
release, supported to 11 January 2033. Source: Microsoft Reporting Services
consolidation FAQ, learn.microsoft.com.
"""
from datetime import date

VERSIONS = [
    # version, mainstream end, extended (security) end, note
    ("2008 R2", date(2014, 7, 8), date(2019, 7, 9), "out of support"),
    ("2012", date(2017, 7, 11), date(2022, 7, 12), "out of support"),
    ("2014", date(2019, 7, 9), date(2024, 7, 9), "out of support"),
    ("2016", date(2021, 7, 13), date(2026, 7, 14), "out of support; paid ESU may apply"),
    ("2017", date(2022, 10, 11), date(2027, 10, 12), "security updates only"),
    ("2019", date(2025, 2, 28), date(2030, 1, 8), "security updates only"),
    ("2022", date(2028, 1, 11), date(2033, 1, 11), "last SSRS release; fully supported"),
]
SUCCESSOR = ("Power BI Report Server runs the same RDL paginated reports plus interactive "
             "Power BI reports on-premises, under the Modern Lifecycle Policy (three releases "
             "a year, 12 months of updates per release). Power BI service paginated reports "
             "and dbt plus a BI layer are the cloud and lakehouse targets.")

def status(version, today=None):
    today = today or date.today()
    for name, mainstream, extended, note in VERSIONS:
        if str(version).strip() == name:
            if today > extended:
                level, action = "out-of-support", "Move now: no security updates. Upgrade to SSRS 2022 as a bridge, or migrate."
            elif (extended - today).days <= 365:
                level, action = "urgent", "Under a year of security updates left. Plan the migration this budget cycle."
            elif today > mainstream:
                level, action = "security-only", "No new features or non-security fixes. Schedule migration before the extended date."
            else:
                level, action = "supported", "Supported. Use the time to retire dead reports and size the migration."
            return {"version": name, "mainstream_end": mainstream.isoformat(),
                    "extended_end": extended.isoformat(),
                    "days_of_security_updates_left": (extended - today).days,
                    "level": level, "note": note, "action": action}
    return {"version": str(version), "level": "unknown",
            "action": "Unknown SSRS version. Check the report server version and compare with the table."}

def build_lifecycle(report_map=None, server_version=None, today=None):
    today = today or date.today()
    rdl_versions = {}
    if report_map:
        reports = report_map.get("reports", {})
        if isinstance(reports, list):
            reports = {r["name"]: r for r in reports}
        for r in reports.values():
            v = r.get("rdl_version") or "unknown"
            rdl_versions[v] = rdl_versions.get(v, 0) + 1
    return {
        "as_of": today.isoformat(),
        "headline": "No new SSRS versions after 2022. Power BI Report Server is Microsoft's on-premises successor.",
        "successor": SUCCESSOR,
        "server": status(server_version, today) if server_version else None,
        "rdl_schema_versions_in_estate": rdl_versions,
        "versions": [status(name, today) for name, *_ in VERSIONS],
        "how_this_repo_helps": [
            "ssrs-report-mapper: inventory every report, dataset, subreport and parameter before deciding anything.",
            "ssrs-estate usage: retire reports nobody opens, so they never need migrating.",
            "ssrs-estate estimate: size the migration per report into a backlog with days and targets.",
            "ssrs-security: find embedded credentials and sensitive columns before they move to a new platform.",
            "ssrs-to-bi: starter Power BI semantic model, paginated checklist, Tableau and Looker artefacts.",
            "ssrs-to-dbt: report datasets as dbt staging models for a lakehouse target.",
            "ssrs-perf-trace: prove which reports are slow and why, before and after the move.",
            "ssrs-mcp: let an agent answer impact questions over the whole estate during the migration.",
            "ssrs-pr-review: review RDL changes in pull requests while the estate is in transition.",
        ],
        "source": "Microsoft Reporting Services consolidation FAQ: "
                  "https://learn.microsoft.com/en-us/sql/reporting-services/reporting-services-consolidation-faq",
    }

def render_markdown(res):
    lines = ["# SSRS lifecycle and migration context", "",
             f"As of {res['as_of']}. {res['headline']}", "", res["successor"], ""]
    if res["server"]:
        s = res["server"]
        lines += [f"## Your server: SSRS {s['version']} is {s['level']}", "",
                  f"Security updates end {s['extended_end']} "
                  f"({s['days_of_security_updates_left']} days left). {s['action']}", ""]
    if res["rdl_schema_versions_in_estate"]:
        lines += ["## RDL schema versions in this estate", ""]
        for v, n in sorted(res["rdl_schema_versions_in_estate"].items()):
            lines.append(f"- {v}: {n} reports")
        lines.append("")
    lines += ["| SSRS version | Mainstream ends | Security updates end | Status |",
              "|---|---|---|---|"]
    for v in res["versions"]:
        lines.append(f"| {v['version']} | {v['mainstream_end']} | {v['extended_end']} | {v['level']} |")
    lines += ["", "## How this repo supports the move", ""]
    lines += [f"- {h}" for h in res["how_this_repo_helps"]]
    lines += ["", f"Source: {res['source']}"]
    return "\n".join(lines) + "\n"
