#!/usr/bin/env python3
"""Security audit for an SSRS estate, from a report map and optional raw files.

Findings never include a secret value: evidence is redacted before printing.
"""
import argparse, json, re, sys
from pathlib import Path

SENSITIVE = re.compile(r"(ssn|social_?security|password|passwd|pwd|salary|compensation|"
                       r"date_?of_?birth|\bdob\b|credit_?card|card_?number|cvv|bank_?account|"
                       r"routing_?number|passport|driver_?licen[cs]e|tax_?id|\bein\b)", re.I)
PII = re.compile(r"(e_?mail|phone|mobile|address|zip_?code|postal)", re.I)
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

def redact(text):
    text = re.sub(r"(?i)(password|pwd)\s*=\s*[^;\s\"']+", r"\1=***", text or "")
    return re.sub(r"(?i)(user\s*id|uid)\s*=\s*[^;\s\"']+", r"\1=***", text)

def finding(findings, sev, rule, report, detail, evidence=""):
    findings.append({"severity": sev, "rule": rule, "report": report,
                     "detail": detail, "evidence": redact(evidence)[:300]})

def audit_map(data):
    f = []
    reports = data.get("reports", {})
    if isinstance(reports, list):
        reports = {r["name"]: r for r in reports}
    for name, r in reports.items():
        for ds in r.get("data_sources", []):
            cs = ds.get("connect_string") or ""
            if re.search(r"(?i)(password|pwd)\s*=\s*[^;\s]+", cs):
                finding(f, "critical", "embedded-password", name,
                        f"Data source {ds.get('name')} has a password in its connection string. "
                        "Move it to a shared data source with stored credentials on the server, then rotate the password.", cs)
            elif re.search(r"(?i)(user\s*id|uid)\s*=", cs):
                finding(f, "high", "embedded-user", name,
                        f"Data source {ds.get('name')} names a SQL login in the report. "
                        "Prefer Windows authentication or server-stored credentials.", cs)
            if re.search(r"(?i)integrated\s*security\s*=\s*(false|no)", cs):
                finding(f, "medium", "no-integrated-security", name,
                        f"Data source {ds.get('name')} disables integrated security.", cs)
            if cs.lower().startswith("http://") or "http://" in cs.lower():
                finding(f, "high", "cleartext-endpoint", name,
                        f"Data source {ds.get('name')} uses a cleartext http endpoint.", cs)
            if ds.get("kind") == "shared" and not ds.get("resolved", True):
                finding(f, "low", "unresolved-shared-source", name,
                        f"Shared data source {ds.get('reference')} was not in the scanned files, so its credentials could not be checked.")
        for d in r.get("datasets", []):
            sql = d.get("command_text") or ""
            if d.get("dynamic_query"):
                finding(f, "high", "dynamic-query", name,
                        f"Dataset {d.get('name')} builds its query from an expression. "
                        "Parameter values concatenated into SQL are an injection risk; use query parameters instead.", sql)
            if re.search(r"(?i)\bexec(ute)?\s*\(?\s*(@|\+|'.*'\s*\+)", sql) or \
               re.search(r"(?i)'\s*\+\s*@\w+", sql) or re.search(r"(?i)@\w+\s*\+\s*'", sql):
                finding(f, "high", "sql-concatenation", name,
                        f"Dataset {d.get('name')} concatenates a parameter into SQL text.", sql)
            if re.search(r"(?i)select\s+(\w+\.)?\*", sql):
                finding(f, "medium", "select-star", name,
                        f"Dataset {d.get('name')} uses SELECT *, so new sensitive columns flow into the report without a review.", sql)
            for field in d.get("fields", []):
                fname = field.get("name") or ""
                if SENSITIVE.search(fname):
                    finding(f, "high", "sensitive-column", name,
                            f"Dataset {d.get('name')} returns sensitive field {fname}. "
                            "Confirm the report audience, masking and retention before migration.")
                elif PII.search(fname):
                    finding(f, "medium", "pii-column", name,
                            f"Dataset {d.get('name')} returns personal data field {fname}.")
        layout = r.get("layout") or {}
        code = layout.get("custom_code") or {}
        if code.get("present"):
            body = code.get("code") or ""
            for pat, label in [(r"System\.IO|File\.|Directory\.", "file access"),
                               (r"WebRequest|HttpClient|WebClient", "network calls"),
                               (r"Process\.Start|Shell\(", "process execution"),
                               (r"SqlConnection|OleDbConnection", "its own database connection")]:
                if re.search(pat, body):
                    finding(f, "high", "custom-code-capability", name,
                            f"Custom VB code uses {label}. Review it before the report is trusted or migrated.")
            if not any(x["report"] == name and x["rule"] == "custom-code-capability" for x in f):
                finding(f, "info", "custom-code", name,
                        f"Custom VB code present ({code.get('lines', '?')} lines: "
                        f"{', '.join((x.get('name','') if isinstance(x,dict) else str(x).split('(')[0]) for x in code.get('functions', []))}).")
        for e in layout.get("expressions", []):
            expr = e.get("expression", "") if isinstance(e, dict) else str(e)
            if re.search(r"(?i)javascript\s*:", expr):
                finding(f, "critical", "javascript-url", name,
                        "An expression builds a javascript: URL.", expr)
            elif re.search(r"(?i)https?://", expr):
                finding(f, "low", "external-url-expression", name,
                        "An expression builds an external URL; check where report data is sent.", expr)
        for p in r.get("parameters", []):
            if p.get("hidden") and not p.get("default"):
                finding(f, "low", "hidden-parameter-no-default", name,
                        f"Hidden parameter {p.get('name')} has no default; callers can set it through the URL or API, so do not treat it as a security filter.")
    f.sort(key=lambda x: (SEV_ORDER[x["severity"]], x["report"], x["rule"]))
    return f

def audit_raw(folder):
    """Scan raw .rdl/.rds/.rsd text for secrets the map may not carry."""
    f = []
    for path in sorted(Path(folder).rglob("*")):
        if path.suffix.lower() not in (".rdl", ".rds", ".rsd"):
            continue
        text = path.read_text(errors="ignore")
        for m in re.finditer(r"(?i)(password|pwd)\s*=\s*([^;\s\"'<]+)", text):
            if m.group(2).lower() not in ("", "true", "false"):
                finding(f, "critical", "embedded-password", path.name,
                        "A password appears in the report definition. Rotate it and move credentials to the server.",
                        m.group(0))
        if re.search(r"(?i)<IntegratedSecurity>\s*false", text):
            finding(f, "medium", "no-integrated-security", path.name,
                    "Integrated security is disabled in the definition.")
    return f

def audit_estate(data, folder=None):
    """audit_map plus audit_raw on the folder, one finding per rule and report.

    Raw findings name the file (OrderLines.rdl); they are folded onto the report name (OrderLines) so a
    password seen in both the map and the file is listed once.
    """
    findings = audit_map(data)
    if folder:
        seen = {(x["rule"], x["report"].lower()) for x in findings}
        for x in audit_raw(folder):
            name = x["report"]
            if name.lower().endswith(".rdl"):
                name = name[:-4]
            if (x["rule"], name.lower()) not in seen:
                seen.add((x["rule"], name.lower()))
                findings.append(dict(x, report=name))
        findings.sort(key=lambda x: (SEV_ORDER[x["severity"]], x["report"], x["rule"]))
    return findings

def render(findings, fmt):
    counts = {s: sum(1 for x in findings if x["severity"] == s) for s in SEV_ORDER}
    if fmt == "json":
        return json.dumps({"summary": counts, "findings": findings}, indent=2)
    lines = ["# SSRS security audit", "",
             " | ".join(f"{s}: {counts[s]}" for s in SEV_ORDER), ""]
    if not findings:
        lines.append("No findings. That covers the checks in this skill, not a full penetration test.")
    for x in findings:
        lines.append(f"- **{x['severity']}** `{x['rule']}` in **{x['report']}**: {x['detail']}")
        if x["evidence"]:
            lines.append(f"  - Evidence (redacted): `{x['evidence']}`")
    return "\n".join(lines) + "\n"

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--map", help="report-map.json from ssrs-report-mapper")
    ap.add_argument("--reports", help="folder of .rdl/.rds/.rsd files to scan raw as well")
    ap.add_argument("--format", choices=["md", "json"], default="md")
    ap.add_argument("--out", help="write output to this file instead of stdout")
    ap.add_argument("--fail-on", choices=list(SEV_ORDER), help="exit 1 if a finding at or above this severity exists")
    args = ap.parse_args(argv)
    if not args.map and not args.reports:
        ap.error("give --map, --reports, or both")
    findings = []
    if args.map:
        findings += audit_map(json.loads(Path(args.map).read_text()))
    if args.reports:
        seen = {(x["rule"], x["report"]) for x in findings}
        findings += [x for x in audit_raw(args.reports) if (x["rule"], x["report"]) not in seen]
        findings.sort(key=lambda x: (SEV_ORDER[x["severity"]], x["report"], x["rule"]))
    out = render(findings, args.format)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(out)
    else:
        print(out, end="")
    if args.fail_on and any(SEV_ORDER[x["severity"]] <= SEV_ORDER[args.fail_on] for x in findings):
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
