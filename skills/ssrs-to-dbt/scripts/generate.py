#!/usr/bin/env python3
"""Generate a starter dbt project from an SSRS report map.

One staging model per dataset. Table references become dbt sources where the
map knows them, @Parameters become dbt vars, and anything that needs a human
(stored procedures, dynamic SQL) is flagged in the model header and README.
"""
import argparse, json, re, sys
from pathlib import Path

def snake(name):
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name or "model")
    return re.sub(r"[^a-zA-Z0-9]+", "_", s).strip("_").lower()

def source_name(data_source):
    return snake((data_source or "ssrs").split("/")[-1])

def convert_sql(dataset):
    sql = (dataset.get("command_text") or "").strip().rstrip(";")
    notes = []
    if dataset.get("dynamic_query"):
        notes.append("DYNAMIC QUERY in SSRS: the SQL below is an expression, rewrite it by hand.")
    if (dataset.get("command_type") or "Text").lower() == "storedprocedure":
        notes.append(f"STORED PROCEDURE {sql}: dbt cannot call this as a model. "
                     "Port the procedure logic into this model, or land its output with a snapshot or seed.")
        return f"-- TODO: port stored procedure {sql}\nselect * from {{{{ source('{source_name(dataset.get('data_source'))}', '{snake(sql.split('.')[-1])}') }}}}", notes
    for obj in sorted(dataset.get("objects", []), key=len, reverse=True):
        table = obj.split(".")[-1]
        sql = re.sub(r"(?i)(?<![\w.])" + re.escape(obj) + r"(?![\w])",
                     "{{ source('%s', '%s') }}" % (source_name(dataset.get("data_source")), snake(table)), sql)
    def var(m):
        return "{{ var('%s') }}" % snake(m.group(1))
    sql = re.sub(r"@(\w+)", var, sql)
    if "var(" in sql:
        notes.append("Report parameters became dbt vars; set defaults in dbt_project.yml or pass --vars.")
    return sql, notes

def generate(data, out, project="ssrs_dbt"):
    out = Path(out)
    reports = data.get("reports", {})
    if isinstance(reports, list):
        reports = {r["name"]: r for r in reports}
    models, sources, flagged, vars_seen = [], {}, [], set()
    for rname, r in sorted(reports.items()):
        for d in r.get("datasets", []):
            if d.get("kind") == "shared" and d.get("reference"):
                pass  # still model it once per report; dedupe below by model name
            model = f"stg_{snake(rname)}__{snake(d.get('name'))}"
            if any(m["name"] == model for m in models):
                continue
            sql, notes = convert_sql(d)
            vars_seen.update(re.findall(r"var\('(\w+)'\)", sql))
            fields = [f.get("name") for f in d.get("fields", []) if f.get("name")]
            header = [f"-- Generated from SSRS report {rname}, dataset {d.get('name')}."]
            header += [f"-- {n}" for n in notes]
            if notes:
                flagged.append((model, notes))
            body = "\n".join(header) + "\n\nwith source as (\n" + \
                   "\n".join("    " + line for line in sql.splitlines()) + \
                   "\n)\n\nselect * from source\n"
            path = out / "models" / "staging" / f"{model}.sql"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
            tests = []
            for f in fields:
                col_tests = []
                if re.search(r"(?i)(^id$|_id$|id$)", f):
                    col_tests = ["unique", "not_null"]
                tests.append({"name": f, "tests": col_tests})
            models.append({"name": model, "report": rname, "dataset": d.get("name"),
                           "columns": tests, "notes": notes})
            src = source_name(d.get("data_source"))
            for obj in d.get("objects", []):
                sources.setdefault(src, {})[snake(obj.split(".")[-1])] = obj
    # sources.yml
    lines = ["version: 2", "", "sources:"]
    for src in sorted(sources):
        lines += [f"  - name: {src}", "    tables:"]
        for table, obj in sorted(sources[src].items()):
            lines += [f"      - name: {table}", f"        identifier: {obj.split('.')[-1]}",
                      f"        description: \"SSRS object {obj}\""]
    (out / "models" / "staging" / "sources.yml").write_text("\n".join(lines) + "\n")
    # schema.yml with tests
    lines = ["version: 2", "", "models:"]
    for m in models:
        lines += [f"  - name: {m['name']}",
                  f"    description: \"SSRS {m['report']} dataset {m['dataset']}\""]
        if m["columns"]:
            lines.append("    columns:")
            for c in m["columns"]:
                lines.append(f"      - name: {c['name']}")
                if c["tests"]:
                    lines.append("        tests: [" + ", ".join(c["tests"]) + "]")
    (out / "models" / "staging" / "schema.yml").write_text("\n".join(lines) + "\n")
    # dbt_project.yml
    var_lines = "\n".join(f"  {v}: null  # SSRS report parameter" for v in sorted(vars_seen)) or "  {}"
    (out / "dbt_project.yml").write_text(
        f"name: {project}\nversion: 1.0.0\nconfig-version: 2\nprofile: {project}\n\n"
        "model-paths: [\"models\"]\n\nvars:\n" + var_lines + "\n\n"
        "models:\n  " + project + ":\n    staging:\n      +materialized: view\n")
    readme = ["# dbt project generated from SSRS", "",
              f"{len(models)} staging models, one per SSRS dataset. "
              "Table references are dbt sources; report parameters are dbt vars.", "",
              "Before `dbt run`: point each source at the real database and schema in "
              "`models/staging/sources.yml`, set var defaults, and review the flagged models.", ""]
    if flagged:
        readme.append("## Needs a human")
        for model, notes in flagged:
            for n in notes:
                readme.append(f"- `{model}`: {n}")
    (out / "README.md").write_text("\n".join(readme) + "\n")
    return {"models": len(models), "sources": {k: len(v) for k, v in sources.items()},
            "vars": sorted(vars_seen), "flagged": [m for m, _ in flagged]}

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--map", required=True, help="report-map.json from ssrs-report-mapper")
    ap.add_argument("--out", default="dbt", help="output folder for the dbt project")
    ap.add_argument("--project", default="ssrs_dbt")
    args = ap.parse_args(argv)
    summary = generate(json.loads(Path(args.map).read_text()), args.out, args.project)
    print(json.dumps(summary, indent=2))
    return 0

if __name__ == "__main__":
    sys.exit(main())
