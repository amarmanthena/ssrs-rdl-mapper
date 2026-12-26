import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "ssrs-estate" / "scripts"
CLI = SCRIPTS / "estate.py"
EXAMPLES = ROOT / "examples"
MAP = EXAMPLES / "output" / "report-map.json"
LOG = EXAMPLES / "perf" / "execution-log.csv"
CATALOG = EXAMPLES / "estate" / "catalog.csv"
SQL = EXAMPLES / "estate" / "sql"
GOLDEN = EXAMPLES / "estate" / "output"
sys.path.insert(0, str(SCRIPTS))

import dashboard  # noqa: E402
import estate_common as ec  # noqa: E402
import lineage  # noqa: E402
import migration_estimate  # noqa: E402
import query_tuning  # noqa: E402
import sql_scan  # noqa: E402
import usage_finder  # noqa: E402

COLUMNS = ["InstanceName", "ItemPath", "UserName", "ExecutionId", "RequestType", "Format", "Parameters",
           "ItemAction", "TimeStart", "TimeEnd", "TimeDataRetrieval", "TimeProcessing", "TimeRendering",
           "Source", "Status", "ByteCount", "RowCount", "AdditionalInfo"]


def log_row(path, exec_id, start="2026-12-14 09:00:00.000", user="EXAMPLE\\a", request="Interactive", fmt="RPL",
            action="Render", source="Live"):
    return {"InstanceName": "RS01", "ItemPath": path, "UserName": user, "ExecutionId": exec_id,
            "RequestType": request, "Format": fmt, "Parameters": "", "ItemAction": action, "TimeStart": start,
            "TimeEnd": start, "TimeDataRetrieval": 10, "TimeProcessing": 10, "TimeRendering": 10, "Source": source,
            "Status": "rsSuccess", "ByteCount": 10, "RowCount": 1, "AdditionalInfo": ""}


def write_log(folder: Path, rows) -> Path:
    p = folder / "log.csv"
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    return p


def report(name, datasets=(), links=(), items=(), code=False, params=(), expr_counts=None):
    return {"name": name, "file": f"{name}.rdl", "parameters": list(params), "data_sources": [],
            "datasets": list(datasets), "links": list(links),
            "layout": {"items": list(items), "item_counts": {}, "expressions": [],
                       "expression_counts": expr_counts or {},
                       "custom_code": {"present": code, "lines": 3 if code else 0,
                                       "functions": [{"name": "F", "kind": "function", "parameters": ""}] if code else []}}}


def dataset(name, sql="SELECT a.x FROM dbo.A a", kind="embedded", ctype="Text", fields=("x",)):
    return {"name": name, "kind": kind, "data_source": "DW", "command_type": ctype, "command_text": sql,
            "dynamic_query": False, "query_parameters": [], "objects": [],
            "fields": [{"name": f, "data_field": f, "calculated": None, "type": None} for f in fields]}


def link(target, item, kind="subreport", dataset=None, params=()):
    return {"type": kind, "item": item, "target": target, "region": None, "dataset": dataset,
            "parameters": list(params), "resolved_report": target}


class SqlScanTests(unittest.TestCase):
    def test_tables_aliases_roles_and_outputs(self):
        r = sql_scan.scan("SELECT c.Id, c.Name AS CustomerName, COUNT(o.Id) AS Orders FROM [dbo].[Customers] c "
                          "LEFT JOIN dbo.Orders AS o ON o.CustomerId = c.Id WHERE c.Region = @Region "
                          "GROUP BY c.Id, c.Name ORDER BY CustomerName")
        self.assertEqual(r["tables"], ["dbo.Customers", "dbo.Orders"])
        roles = {(c["table"], c["column"]): c["roles"] for c in r["columns"]}
        self.assertEqual(roles[("dbo.Customers", "Region")], ["filter"])
        self.assertEqual(roles[("dbo.Orders", "CustomerId")], ["join"])
        self.assertEqual(roles[("dbo.Customers", "Name")], ["group", "select"])
        outs = {o["name"]: o for o in r["outputs"]}
        self.assertEqual(outs["CustomerName"]["sources"], ["dbo.Customers.Name"])
        self.assertTrue(outs["Orders"]["aggregate"])
        self.assertEqual(r["unresolved"], [])

    def test_procedure_body_cte_union_subqueries_and_comments(self):
        sql = """-- header comment with dbo.Ignored
        CREATE PROCEDURE [rpt].[usp_Lines] @From date AS
        BEGIN
          SET NOCOUNT ON;
          DECLARE @n int;
          SELECT @n = COUNT(*) FROM dbo.Counter;
          WITH recent AS (SELECT o.Id FROM dbo.Orders o WITH (NOLOCK) WHERE o.Placed > @From)
          SELECT r.Id, CASE WHEN l.Qty > 1 THEN 'many /* not a comment */' ELSE 'one' END AS Size,
                 (SELECT MAX(p.Price) FROM dbo.Prices p WHERE p.Id = l.ProductId) AS TopPrice
          FROM recent r JOIN dbo.Lines l ON l.OrderId = r.Id
          WHERE l.ProductId IN (SELECT x.Id FROM dbo.Products x)
          UNION ALL
          SELECT a.Id, a.Size, a.Price FROM dbo.Archive a;
        END"""
        self.assertEqual(sql_scan.procedure_name(sql), "rpt.usp_Lines")
        r = sql_scan.scan(sql)
        self.assertEqual(set(r["tables"]), {"dbo.Counter", "dbo.Orders", "dbo.Lines", "dbo.Prices", "dbo.Products",
                                            "dbo.Archive"})
        self.assertNotIn("dbo.Ignored", r["tables"])
        names = [o["name"] for o in r["outputs"]]
        self.assertEqual(names, ["Id", "Size", "TopPrice"])
        top = r["outputs"][2]
        self.assertIn("dbo.Prices.Price", top["sources"])
        self.assertIn("dbo.Archive.Price", top["sources"])
        roles = {(c["table"], c["column"]): c["roles"] for c in r["columns"]}
        self.assertEqual(roles[("dbo.Products", "Id")], ["filter"])
        self.assertEqual(roles[("dbo.Orders", "Placed")], ["filter"])

    def test_unqualified_columns_with_two_tables_are_listed_not_guessed(self):
        r = sql_scan.scan("SELECT Name FROM dbo.A a JOIN dbo.B b ON a.Id = b.Id")
        self.assertEqual(r["unresolved"][0]["column"], "Name")
        self.assertNotIn("Name", [c["column"] for c in r["columns"]])

    def test_select_star_names_its_table(self):
        r = sql_scan.scan("SELECT * FROM dbo.Things")
        self.assertTrue(r["star"])
        self.assertEqual(r["outputs"][0]["table"], "dbo.Things")


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.map = {"reports": {
            "Main": report("Main", [dataset("ds")], [link("Child", "srChild"), link("Detail", "txt", "drillthrough")]),
            "Child": report("Child", [dataset("dsC")]),
            "Detail": report("Detail", [dataset("dsD")]),
            "Lonely": report("Lonely", [dataset("dsL")]),
            "Delivered": report("Delivered", [dataset("dsX")]),
            "Rare": report("Rare", [dataset("dsR")]),
            "Orphan": report("Orphan", [dataset("dsO")], [link("OrphanChild", "sr")]),
            "OrphanChild": report("OrphanChild", [dataset("dsOC")]),
        }, "issues": []}

    def usage(self, rows, catalog=None, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            parsed, _ = ec.read_log([write_log(Path(tmp), rows)])
        return {i["name"]: i for i in usage_finder.build_usage(parsed, self.map, catalog, None, **kw)["items"]}

    def test_statuses(self):
        rows = [log_row("/R/Main", f"m{i}", user=f"EXAMPLE\\u{i % 4}") for i in range(12)]
        rows += [log_row("/R/Main", "m0", source="Session")]  # a page turn is not a second run
        rows += [log_row("/R/Delivered", f"d{i}", request="Subscription", fmt="PDF", user="EXAMPLE\\svc")
                 for i in range(8)]
        rows += [log_row("/R/Rare", "r1", user="EXAMPLE\\solo"), log_row("/R/Rare", "r2", user="EXAMPLE\\solo")]
        items = self.usage(rows)
        self.assertEqual(items["Main"]["status"], "active")
        self.assertEqual(items["Main"]["runs"], 12)
        self.assertEqual(items["Main"]["users"], 4)
        self.assertEqual(items["Child"]["status"], "used through parent")
        self.assertEqual(items["Detail"]["status"], "unused drillthrough")
        self.assertEqual(items["Lonely"]["status"], "unused")
        self.assertEqual(items["Delivered"]["status"], "subscription only")
        self.assertEqual(items["Delivered"]["users"], 0)
        self.assertEqual(items["Rare"]["status"], "low use")
        self.assertEqual(items["Orphan"]["status"], "unused")
        self.assertEqual(items["OrphanChild"]["status"], "retire with parent")

    def test_user_names_never_appear(self):
        rows = [log_row("/R/Main", f"m{i}", user="EXAMPLE\\secret.person") for i in range(8)]
        with tempfile.TemporaryDirectory() as tmp:
            parsed, _ = ec.read_log([write_log(Path(tmp), rows)])
        res = usage_finder.build_usage(parsed, self.map)
        self.assertNotIn("secret.person", json.dumps(res, default=str))
        self.assertNotIn("secret.person", usage_finder.render_markdown(res))

    def test_catalog_adds_deployed_reports_and_days_limits_the_window(self):
        catalog = [{"path": "/R/Old Copy", "name": "Old Copy", "type": "report", "hidden": False,
                    "created": None, "modified": None}]
        rows = [log_row("/R/Main", "old", start="2026-10-01 09:00:00.000")]
        rows += [log_row("/R/Main", f"m{i}", start="2026-12-14 09:00:00.000", user=f"EXAMPLE\\u{i}") for i in range(6)]
        items = self.usage(rows, catalog, days=30)
        self.assertEqual(items["Old Copy"]["status"], "unused")
        self.assertIn("deployed, but no .rdl in the scanned folder", items["Old Copy"]["reasons"])
        self.assertEqual(items["Main"]["runs"], 6)

    def test_reads_a_catalog_export(self):
        items = ec.read_catalog(CATALOG)
        kinds = {i["name"]: i["type"] for i in items}
        self.assertEqual(kinds["RegionList"], "shared dataset")
        self.assertEqual(kinds["SalesDW"], "data source")
        self.assertTrue(next(i for i in items if i["name"] == "OrderLines")["hidden"])
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "x.csv"
            bad.write_text("Foo,Bar\n1,2\n", encoding="utf-8")
            with self.assertRaises(ec.EstateError):
                ec.read_catalog(bad)

    def test_sample_usage(self):
        m = ec.load_map(MAP)
        rows, _ = ec.read_log([LOG])
        res = usage_finder.build_usage(rows, m, ec.read_catalog(CATALOG), ec.build_perf([LOG], m))
        items = {i["name"]: i for i in res["items"]}
        self.assertEqual(res["summary"]["retire_reports"], 4)
        self.assertEqual(items["LineShipments"]["status"], "never runs")
        self.assertEqual(items["OrderLines"]["status"], "used through parent")
        self.assertEqual(items["ActiveProducts"]["status"], "unused")
        self.assertEqual(items["CustomerOrders"]["subscription_runs"], 20)
        self.assertIn("the name looks like a copy or an old version", items["CustomerOrders - Copy"]["reasons"])


class TuningTests(unittest.TestCase):
    def kinds(self, sql):
        return [h["kind"] for h in query_tuning.lint_sql(sql)]

    def test_sql_checks(self):
        self.assertIn("non_sargable", self.kinds("SELECT a.x FROM dbo.A a WHERE YEAR(a.When) = @Y"))
        self.assertNotIn("non_sargable", self.kinds("SELECT a.x FROM dbo.A a WHERE a.When >= DATEADD(day, -7, @To)"))
        self.assertIn("catch_all", self.kinds("SELECT a.x FROM dbo.A a WHERE (@Id IS NULL OR a.Id = @Id)"))
        self.assertIn("leading_wildcard", self.kinds("SELECT a.x FROM dbo.A a WHERE a.Name LIKE '%son'"))
        self.assertNotIn("leading_wildcard", self.kinds("SELECT a.x FROM dbo.A a WHERE a.Name LIKE 'son%'"))
        self.assertIn("select_star", self.kinds("SELECT * FROM dbo.A"))
        self.assertIn("not_in_subquery", self.kinds("SELECT a.x FROM dbo.A a WHERE a.Id NOT IN (SELECT b.Id FROM dbo.B b)"))
        self.assertIn("nolock", self.kinds("SELECT a.x FROM dbo.A a WITH (NOLOCK)"))
        self.assertEqual(self.kinds("SELECT a.x FROM dbo.A a WHERE a.Id = @Id -- YEAR(a.When) in a comment"), [])

    def test_sample_hints(self):
        m = ec.load_map(MAP)
        res = query_tuning.build_tuning(m, ec.build_perf([LOG], m), ec.read_sql_dir(SQL))
        first = res["datasets"][0]
        self.assertEqual((first["report"], first["dataset"]), ("OrderLines", "dsOrderLines"))
        kinds = [h["kind"] for h in first["hints"]]
        self.assertEqual(kinds[:2], ["per_row_subreport", "non_sargable"])
        self.assertIn("procedure body from dbo.usp_GetOrderLines.sql", first["source"])
        ships = next(d for d in res["datasets"] if d["dataset"] == "dsShipments")
        self.assertEqual([h["kind"] for h in ships["hints"]], ["catch_all"])
        customers = next(d for d in res["datasets"] if d["dataset"] == "dsCustomers")
        unused = next(h for h in customers["hints"] if h["kind"] == "unused_columns")
        self.assertIn("Region, OrderCount", unused["detail"])

    def test_procedure_without_body_says_so(self):
        m = ec.load_map(MAP)
        res = query_tuning.build_tuning(m)
        prof = next(d for d in res["datasets"] if d["dataset"] == "dsProfile")
        self.assertEqual([h["kind"] for h in prof["hints"]], ["procedure_body_missing"])


class EstimateTests(unittest.TestCase):
    def test_layout_custom_code_and_links_raise_the_score(self):
        plain = report("Plain", [dataset("ds")])
        rich = report("Rich", [dataset("ds"), dataset("ds2", ctype="StoredProcedure", sql="dbo.p")],
                      [link("Plain", "sr")],
                      [{"name": "t", "type": "tablix", "row_groups": [{"name": "g", "page_break": "End"}]},
                       {"name": "c", "type": "chart", "series": [{"name": "s"}, {"name": "s2"}]}],
                      code=True, expr_counts={"aggregate": 3})
        res = migration_estimate.build_estimate({"reports": {"Plain": plain, "Rich": rich}, "issues": []})
        by = {r["report"]: r for r in res["reports"]}
        self.assertGreater(by["Rich"]["interactive"]["points"], by["Plain"]["interactive"]["points"] + 15)
        self.assertEqual(by["Plain"]["migrate_with"], "Rich")
        self.assertEqual(by["Rich"]["recommended_target"], "paginated")
        self.assertEqual(by["Rich"]["blockers"], [])
        drivers = {d["factor"] for d in by["Rich"]["interactive"]["drivers"]}
        self.assertTrue({"custom_code", "chart", "page_break", "stored_procedure", "subreport"} <= drivers)
        self.assertEqual(sum(1 for b in res["backlog"] if b["kind"] == "report"), 1)

    def test_sizes(self):
        self.assertEqual(migration_estimate.size_of(2)["size"], "XS")
        self.assertEqual(migration_estimate.size_of(20)["size"], "M")
        self.assertEqual(migration_estimate.size_of(80)["size"], "XL")

    def test_exports_pick_paginated_and_retired_reports_are_not_estimated(self):
        m = {"reports": {"A": report("A", [dataset("ds")]), "B": report("B", [dataset("ds")])}, "issues": []}
        usage = {"items": [
            {"name": "A", "type": "report", "status": "active", "runs": 10, "subscription_runs": 0,
             "formats": {"PDF": 6, "RPL": 4}, "path": "/A"},
            {"name": "B", "type": "report", "status": "unused", "runs": 0, "subscription_runs": 0,
             "formats": {}, "path": "/B"}]}
        res = migration_estimate.build_estimate(m, usage)
        by = {r["report"]: r for r in res["reports"]}
        self.assertEqual(by["A"]["recommended_target"], "paginated")
        self.assertTrue(by["B"]["retire"])
        self.assertEqual(res["backlog"][0]["kind"], "retire")
        self.assertFalse(any("B" in b["reports"] for b in res["backlog"] if b["kind"] == "report"))

    def test_sample_backlog(self):
        m = ec.load_map(MAP)
        rows, _ = ec.read_log([LOG])
        perf = ec.build_perf([LOG], m)
        usage = usage_finder.build_usage(rows, m, ec.read_catalog(CATALOG), perf)
        res = migration_estimate.build_estimate(m, usage, query_tuning.build_tuning(m, perf))
        ids = [(b["id"], b["kind"]) for b in res["backlog"]]
        self.assertEqual(ids, [("MIG-01", "retire"), ("MIG-02", "foundation"), ("MIG-03", "report"),
                               ("MIG-04", "report")])
        orders = res["backlog"][2]
        self.assertEqual(orders["reports"], ["CustomerOrders", "LineShipments", "OrderLines", "ReportFooter"])
        self.assertEqual(orders["target"], "paginated")
        self.assertEqual(orders["alternative"]["size"], "XL")
        self.assertIn("MIG-04", orders["depends_on"])
        rows_csv = list(csv.reader(io.StringIO(migration_estimate.render_csv(res))))
        self.assertEqual(rows_csv[0][0], "ID")
        self.assertEqual(len(rows_csv), 5)


class LineageTests(unittest.TestCase):
    def test_sample_lineage_and_impact(self):
        m = ec.load_map(MAP)
        res = lineage.build_lineage(m, ec.read_sql_dir(SQL))
        orders = res["tables"]["dbo.orders"]
        self.assertEqual(orders["reports"], ["CustomerOrders", "CustomerProfile", "OrderLines"])
        ships = res["tables"]["dbo.shipments"]
        self.assertEqual(ships["affected_through_subreports"], ["CustomerOrders", "OrderLines"])
        name = next(d for d in res["datasets"] if d["dataset"] == "dsCustomers")["fields"]
        self.assertEqual(name["OrderCount"], ["dbo.Orders.OrderID"])
        lines = next(d for d in res["datasets"] if d["dataset"] == "dsOrderLines")
        self.assertEqual(lines["fields"]["LineTotal"], ["dbo.OrderLines.Quantity", "dbo.OrderLines.UnitPrice"])
        hit = lineage.impact(res, "dbo.Products.ProductName")
        self.assertEqual(hit["reports"], ["OrderLines"])
        self.assertEqual(hit["through_subreports"], ["CustomerOrders"])
        txt = lineage.impact(res, "dbo.Customers.CustomerName")
        self.assertIn("txtCustomerName", [i["item"] for i in txt["items"]])
        self.assertFalse(lineage.impact(res, "dbo.Nothing")["found"])

    def test_without_procedure_bodies_the_gap_is_listed(self):
        res = lineage.build_lineage(ec.load_map(MAP))
        self.assertEqual(res["summary"]["datasets_unread"], 2)
        self.assertEqual(res["tables"]["dbo.usp_getorderlines"]["kind"], "procedure")
        self.assertIn("body not given", lineage.render_markdown(res))


class DashboardTests(unittest.TestCase):
    def run_cli(self, *args, check=True):
        return subprocess.run([sys.executable, "-I", str(CLI), *map(str, args)], capture_output=True, text=True,
                              check=check)

    def test_example_output_matches_the_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_cli("dashboard", "--map", MAP, "--log", LOG, "--catalog", CATALOG, "--sql", SQL, "--out", tmp)
            made = sorted(p.name for p in Path(tmp).iterdir() if p.name != "estate.html")
            self.assertEqual(made, sorted(p.name for p in GOLDEN.iterdir()))
            for name in made:
                self.assertEqual((Path(tmp) / name).read_text(encoding="utf-8"),
                                 (GOLDEN / name).read_text(encoding="utf-8"), name)

    def test_page_joins_every_view_and_links_out(self):
        m = ec.load_map(MAP)
        rows, _ = ec.read_log([LOG])
        est = dashboard.build_estate(m, ec.build_perf([LOG], m), rows, ec.read_catalog(CATALOG), ec.read_sql_dir(SQL))
        page = dashboard.render_html(est, links=[("Report map", "../")], perf_url="../perf/")
        for view in ("overview", "usage", "performance", "tuning", "migration", "lineage"):
            self.assertIn(f'id="{view}"', page)
        self.assertIn('<a href="../">Report map</a>', page)
        self.assertIn('href="../perf/#r0"', page)
        self.assertIn('href="../perf/#t-', page)
        self.assertNotIn("<script src", page)
        self.assertNotIn("analyst", page)
        titles = [a["title"] for a in est["actions"]]
        self.assertTrue(titles[0].startswith("Retire 5 items"))
        self.assertIn("dbo.Orders feeds 3 reports, 3 of them directly", titles)

    def test_escapes_report_content(self):
        evil = '<img src=x onerror=alert(1)>'
        m = {"reports": {evil: report(evil, [dataset("ds" + evil, sql=f"SELECT a.x FROM dbo.A a WHERE a.y = '{evil}'")])},
             "issues": [{"severity": "error", "report": evil, "message": evil}]}
        est = dashboard.build_estate(m, None, None)
        page = dashboard.render_html(est, title=evil, links=[(evil, "x")])
        self.assertNotIn(evil, page)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", page)

    def test_cli_subcommands(self):
        out = self.run_cli("usage", LOG, "--map", MAP, "--catalog", CATALOG).stdout
        self.assertIn("**unused**", out)
        out = self.run_cli("tuning", "--reports", EXAMPLES / "reports", "--log", LOG, "--format", "json").stdout
        self.assertEqual(json.loads(out)["datasets"][0]["dataset"], "dsOrderLines")
        out = self.run_cli("estimate", "--map", MAP, "--format", "csv").stdout
        self.assertTrue(out.startswith("ID,Summary"))
        out = self.run_cli("lineage", "--map", MAP, "--sql", SQL, "--impact", "dbo.Orders.OrderDate").stdout
        self.assertIn("CustomerProfile / dsProfile", out)
        miss = self.run_cli("lineage", "--map", MAP, "--impact", "dbo.Nope", check=False)
        self.assertEqual(miss.returncode, 1)
        bad = self.run_cli("dashboard", "--map", MAP, "--link", "no-url", check=False)
        self.assertNotEqual(bad.returncode, 0)
        gone = self.run_cli("usage", "nope.csv", "--map", MAP, check=False)
        self.assertNotEqual(gone.returncode, 0)

    def test_perf_page_header_links(self):
        perf = ROOT / "skills" / "ssrs-perf-trace" / "scripts" / "perf_trace.py"
        run = subprocess.run([sys.executable, "-I", str(perf), str(LOG), "--map", str(MAP), "--format", "html",
                              "--map-url", "../", "--link", "Estate dashboard=../estate/"],
                             capture_output=True, text=True, check=True)
        self.assertIn('<a href="../estate/">Estate dashboard</a>', run.stdout)


if __name__ == "__main__":
    unittest.main()
