import csv
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "ssrs-report-catalog" / "scripts"
CLI = SCRIPTS / "catalog.py"
EXAMPLES = ROOT / "examples"
MAP = EXAMPLES / "output" / "report-map.json"
LOG = EXAMPLES / "perf" / "execution-log.csv"
CATALOG = EXAMPLES / "estate" / "catalog.csv"
SQL = EXAMPLES / "estate" / "sql"
CRYPTIC = EXAMPLES / "catalog" / "cryptic"
TEAM = EXAMPLES / "catalog" / "glossary.csv"
GOLDEN = EXAMPLES / "catalog" / "output"
sys.path.insert(0, str(SCRIPTS))

import catalog  # noqa: E402
import describe  # noqa: E402
import estate_common as ec  # noqa: E402
import glossary as gl  # noqa: E402
import render  # noqa: E402


def sample(estate_url="../estate/"):
    return catalog.build_catalog(json.loads(MAP.read_text(encoding="utf-8")), [LOG], CATALOG, SQL,
                                 estate_url=estate_url)


def entry(cat, name):
    return next(e for e in cat["reports"] if e["name"] == name)


def text(e, kind):
    return next(s["text"] for s in e["sentences"] if s["kind"] == kind)


class GlossaryTest(unittest.TestCase):
    def setUp(self):
        self.g = gl.Glossary.load()

    def test_split_words(self):
        self.assertEqual(gl.split_words("rpt_SlsByRgn"), ["rpt", "Sls", "By", "Rgn"])
        self.assertEqual(gl.split_words("SKUList"), ["SKU", "List"])
        self.assertEqual(gl.split_words("CustomerOrders - Copy"), ["Customer", "Orders", "Copy"])
        self.assertEqual(gl.split_words("RegionSummary_2019"), ["Region", "Summary", "2019"])

    def test_abbreviations_prefixes_and_suffixes(self):
        cases = {"rpt_SlsByRgn": "sales by region", "cust_id": "customer ID", "tot_sls_amt": "total sales amount",
                 "dbo.usp_GetOrderLines": "order lines", "dsShipments": "shipments", "IsActive": "active",
                 "OrderAging_old": "order aging (old copy)", "RegionSummary_2019": "region summary (2019)",
                 "CustomerOrders - Copy": "customer orders (copy)", "SKUList": "SKU list", "ShippedOn": "ship date"}
        for name, plain in cases.items():
            self.assertEqual(self.g.plain(name), plain, name)
        self.assertEqual(self.g.title("CustomerOrders"), "Customer orders")
        self.assertEqual(self.g.base("CustomerID"), "customer")
        self.assertEqual(self.g.base("rgn_nm"), "region")

    def test_records_what_it_used(self):
        used = []
        self.g.plain("rpt_SlsByRgn", used)
        self.assertEqual([(u["term"], u["kind"]) for u in used], [("rpt", "prefix"), ("Sls", "word"), ("Rgn", "word")])
        self.assertTrue(all(u["source"] == "default glossary" for u in used))

    def test_team_glossary_wins_and_names_win_over_words(self):
        g = gl.Glossary.load([TEAM])
        self.assertEqual(g.plain("bkd_sls_amt"), "booked sales amount")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ours.csv"
            p.write_text("term,plain,kind\ncust,client,word\nrpt_SlsByRgn,regional sales,name\n", encoding="utf-8")
            g = gl.Glossary.load([p])
            self.assertEqual(g.plain("cust_id"), "client ID")
            self.assertEqual(g.plain("rpt_SlsByRgn"), "regional sales")
            self.assertEqual(g.plain("rpt_sls_by_rgn"), "regional sales")
            self.assertEqual(g.plain("rpt_SlsByRgnWk"), "sales by region week")
            self.assertEqual(gl.Glossary.load([p], default=False).plain("tot_amt"), "tot amt")

    def test_bad_glossaries_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.csv"
            bad.write_text("word,meaning\na,b\n", encoding="utf-8")
            with self.assertRaises(gl.GlossaryError):
                gl.Glossary.load([bad])
            bad.write_text("term,plain,kind\na,b,verb\n", encoding="utf-8")
            with self.assertRaises(gl.GlossaryError):
                gl.Glossary.load([bad])


class PartsTest(unittest.TestCase):
    def test_default_words(self):
        dw = describe.default_words
        self.assertEqual(dw({"default": {"values": ['=DateAdd("m", -3, Today())']}}), "three months ago")
        self.assertEqual(dw({"default": {"values": ["=DateAdd(DateInterval.Day, -1, Today())"]}}), "one day ago")
        self.assertEqual(dw({"default": {"values": ["=Today()"]}}), "today")
        self.assertEqual(dw({"default": {"values": ["West"]}}), "West")
        self.assertEqual(dw({"default": {"values": ["=Code.Start()"]}}), "a calculated value")
        self.assertIsNone(dw({"default": None}))

    def test_predicates(self):
        kinds = [(p["kind"], p.get("op")) for p in describe.predicates(
            "c.Region = @Region AND o.OrderDate >= @StartDate AND (@Ch IS NULL OR s.ch = @Ch) "
            "AND (@IncludeReturns = 1 OR s.IsReturn = 0) AND s.d BETWEEN @a AND @b AND r.IsActive = 1 "
            "AND x.k IN (@Keys) AND x.n LIKE @Name AND x.z IS NOT NULL AND (x.p = 1 OR x.q = 2 OR x.r = 3)")]
        self.assertEqual(kinds, [("compare", "="), ("compare", ">="), ("optional", None), ("toggle", None),
                                 ("between", None), ("fixed", "="), ("in", None), ("compare", "like"),
                                 ("null", None), ("complex", None)])
        flipped = describe.predicates("@StartDate <= o.OrderDate")[0]
        self.assertEqual((flipped["op"], flipped["column"][1]), (">=", "OrderDate"))


class SampleEstateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = sample()

    def test_summary_counts(self):
        s = self.cat["summary"]
        self.assertEqual((s["reports"], s["described_from_definition"], s["from_name_only"]), (9, 5, 4))
        self.assertEqual(s["by_status"], {"active": 4, "retirement candidate": 5})
        self.assertEqual(s["log_days"], 5)

    def test_what_by_what_filtered_how(self):
        co = entry(self.cat, "CustomerOrders")
        self.assertEqual(co["summary"], "Shows order count by customer for the region you pick, with order dates on "
                                        "or after the date you pick (three months ago by default). Its region list "
                                        "shows only active regions, from ref.Regions.")
        self.assertEqual(entry(self.cat, "CustomerProfile")["summary"],
                         "Shows lifetime value and first order date for one customer you pick.")
        self.assertEqual(entry(self.cat, "OrderLines")["summary"],
                         "Lists order lines with line number, product name, quantity, unit price and line total for "
                         "the customer passed in by Customer orders, with order dates on or after the date passed in.")
        self.assertEqual(entry(self.cat, "LineShipments")["summary"],
                         "Lists shipments with ship date, carrier name and return flag for the order and line passed "
                         "in by Order lines, and leaves out returns unless Include returns is set.")
        self.assertEqual(entry(self.cat, "ReportFooter")["summary"],
                         "A report footer with no data of its own: it shows the title and run time that Customer "
                         "orders passes in.")

    def test_navigation(self):
        self.assertEqual(text(entry(self.cat, "CustomerOrders"), "navigation"),
                         "Clicking a customer name opens Customer profile. It runs Order lines once for each customer "
                         "and includes Report footer.")
        self.assertEqual(text(entry(self.cat, "CustomerProfile"), "navigation"),
                         "Customer orders opens it when you click a customer name.")

    def test_usage(self):
        co = entry(self.cat, "CustomerOrders")
        self.assertEqual(text(co, "usage"), "Ran 91 times in the 5 days of log, about 127 a week: 71 opened by 12 "
                                            "people and 20 by subscription. Last run Dec 18, 2026.")
        self.assertEqual((co["runs"], co["runs_per_week"], co["users"]), (91, 127, 12))
        self.assertIn("never ran", text(entry(self.cat, "LineShipments"), "usage"))
        self.assertEqual(text(entry(self.cat, "OrderLines"), "usage"),
                         "No runs of its own: it runs inside Customer orders, and Customer orders ran 91 times in the 5 "
                         "days of log.")
        self.assertEqual(text(entry(self.cat, "QuarterlyRebates"), "usage"),
                         "No runs in the 5 days of log. Last changed Mar 29, 2024.")

    def test_data_sources_link_to_the_lineage_page(self):
        co = entry(self.cat, "CustomerOrders")
        data = next(s for s in co["sentences"] if s["kind"] == "data")
        self.assertEqual(data["text"], "Reads dbo.Customers, dbo.Orders and ref.Regions. Its subreports also read "
                                       "dbo.Carriers, dbo.OrderLines, dbo.Products and dbo.Shipments.")
        self.assertEqual(co["tables"], ["dbo.Customers", "dbo.Orders", "ref.Regions"])
        # anchors match the estate dashboard's lineage table ids
        sys.path.insert(0, str(ROOT / "skills" / "ssrs-estate" / "scripts"))
        import dashboard  # noqa: PLC0415
        rm = json.loads(MAP.read_text(encoding="utf-8"))
        rows, _ = ec.read_log([LOG])
        est = dashboard.build_estate(rm, ec.build_perf([LOG], rm), rows, ec.read_catalog(CATALOG), ec.read_sql_dir(SQL))
        html = dashboard.render_html(est)
        for link in data["links"]:
            self.assertTrue(link["url"].startswith("../estate/#lt-"))
            anchor = link["url"].split("#", 1)[1]
            self.assertIn(f'id="{anchor}"', html)
            self.assertIn(link["label"], html[html.index(f'id="{anchor}"'):][:400])
        self.assertIn("through the procedure reporting.usp_CustomerProfile",
                      text(entry(self.cat, "CustomerProfile"), "data"))

    def test_status_and_flags(self):
        st = {e["name"]: e["status"] for e in self.cat["reports"]}
        self.assertEqual(st["CustomerOrders"], "active")
        self.assertEqual(st["OrderLines"], "active")
        self.assertEqual(st["LineShipments"], "retirement candidate")
        self.assertEqual(st["CustomerOrders - Copy"], "retirement candidate")
        flags = [f["text"] for f in entry(self.cat, "OrderLines")["flags"]]
        self.assertTrue(any(f.startswith("Subreport 'srShipments' does not pass") for f in flags))
        self.assertTrue(any(f.startswith("Security (critical)") for f in flags))
        self.assertTrue(any("Runs 20.8 times per execution" in f for f in flags))
        self.assertEqual(entry(self.cat, "OrderLines")["flags"][0]["severity"], "error")
        self.assertIn("5 of 91 runs failed in the log.", [f["text"] for f in entry(self.cat, "CustomerOrders")["flags"]])
        self.assertIsNone(re.search(r"Password=(?!\*)", json.dumps(self.cat)))

    def test_deployed_only_reports_come_from_their_names(self):
        copy = entry(self.cat, "CustomerOrders - Copy")
        self.assertFalse(copy["from_definition"])
        self.assertEqual(copy["title"], "Customer orders (copy)")
        self.assertIn("It looks like a copy of Customer orders.", copy["summary"])
        self.assertEqual(entry(self.cat, "RegionSummary_2019")["title"], "Region summary (2019)")
        self.assertEqual(entry(self.cat, "OrderAging_old")["folder"], "Sales/Archive")

    def test_every_sentence_points_at_real_facts(self):
        for e in self.cat["reports"]:
            ids = {f["id"] for f in e["facts"]}
            for s in e["sentences"] + e["flags"]:
                self.assertTrue(set(s["facts"]) <= ids, (e["name"], s))
            for s in e["sentences"]:
                if s["kind"] in ("summary", "usage", "status") and self.cat["summary"]["log_days"]:
                    self.assertTrue(s["facts"], (e["name"], s["kind"]))
            if e["from_definition"]:
                self.assertTrue(any(f["source"] in ("query", "procedure body", "report map") for f in e["facts"]))

    def test_glossary_use_is_recorded(self):
        ol = entry(self.cat, "OrderLines")
        self.assertIn("ds -> (dropped)", ol["glossary"])
        self.assertTrue(any(f["source"] == "glossary" for f in ol["facts"]))

    def test_same_inputs_same_words(self):
        self.assertEqual(json.dumps(sample(), default=str), json.dumps(self.cat, default=str))

    def test_golden_files_are_current(self):
        self.assertEqual((GOLDEN / "catalog.md").read_text(encoding="utf-8"),
                         render.render_markdown(self.cat, "SSRS report catalog: sample reports"))
        self.assertEqual((GOLDEN / "catalog.csv").read_text(encoding="utf-8"), render.render_csv(self.cat))
        cryptic = catalog.build_catalog(ec.load_map(None, CRYPTIC), glossaries=[TEAM])
        self.assertEqual((GOLDEN / "cryptic-catalog.md").read_text(encoding="utf-8"),
                         render.render_markdown(cryptic, "Report catalog: cryptic names"))


class CrypticTest(unittest.TestCase):
    def test_team_glossary_turns_cryptic_names_into_plain_words(self):
        rm = ec.load_map(None, CRYPTIC)
        bare = catalog.build_catalog(rm, default_glossary=False)["reports"][0]
        self.assertEqual(bare["title"], "Rpt sls by rgn")
        e = catalog.build_catalog(rm, glossaries=[TEAM])["reports"][0]
        self.assertEqual(e["title"], "Sales by region")
        self.assertEqual(e["summary"], "Shows total booked sales amount and customer count by region and sales channel "
                                       "for one sales channel you pick (or all sales channels), with order dates "
                                       "between the start date and end date you pick, leaving out test sales.")
        self.assertEqual(e["status"], "unknown")
        self.assertEqual(text(e, "usage"), "Usage unknown: no execution log was given.")
        self.assertIn("examples/catalog/glossary.csv".rsplit("/", 1)[-1] + ", word)",
                      " ".join(f["text"] for f in e["facts"] if f["source"] == "glossary"))


class RenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = sample()

    def test_csv(self):
        rows = list(csv.DictReader(io.StringIO(render.render_csv(self.cat))))
        self.assertEqual(len(rows), 9)
        self.assertEqual(list(rows[0]), render.CSV_COLUMNS)
        co = next(r for r in rows if r["name"] == "CustomerOrders")
        self.assertEqual((co["status"], co["runs_per_week"]), ("active", "127"))
        self.assertTrue(co["description"].startswith(co["summary"]))

    def test_html_is_searchable_and_escaped(self):
        html = render.render_html(self.cat, "Catalog", [("Estate dashboard", "../estate/")])
        self.assertIn('id="q" type="search"', html)
        # perf-trace's shared style positions .bar absolutely for its waterfall, so the controls can't use it
        self.assertNotIn('class="bar"', html)
        self.assertEqual(html.count('class="card entry"'), 9)
        self.assertIn('data-status="retirement candidate"', html)
        self.assertIn('href="../estate/"', html)
        self.assertIn('<a href="../estate/#lt-', html)
        evil = json.loads(json.dumps(self.cat))
        evil["reports"][0]["title"] = "<script>alert(1)</script>"
        evil["reports"][0]["sentences"][0]["text"] = "<img src=x onerror=alert(1)>"
        out = render.render_html(evil)
        self.assertNotIn("<script>alert(1)", out)
        self.assertNotIn("<img src=x", out)
        self.assertEqual(len(re.findall(r"<script>", out)), 1)

    def test_markdown_lists_facts(self):
        out = render.render_markdown(self.cat)
        self.assertIn("### Customer orders", out)
        self.assertIn("| Id | Source | Where | Fact |", out)
        self.assertLess(out.index("## Active"), out.index("## Retirement candidate"))


class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True)

    def test_out_writes_four_files(self):
        with tempfile.TemporaryDirectory() as d:
            r = self.run_cli("--map", MAP, "--log", LOG, "--catalog", CATALOG, "--sql", SQL, "--out", d,
                             "--estate-url", "../estate/", "--link", "Report map=../")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("9 reports (4 active, 5 retirement candidate)", r.stdout)
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()),
                             ["catalog.csv", "catalog.html", "catalog.json", "catalog.md"])
            data = json.loads((Path(d) / "catalog.json").read_text(encoding="utf-8"))
            self.assertEqual(data["tool"], "ssrs-report-catalog")

    def test_reports_folder_and_formats(self):
        r = self.run_cli("--reports", CRYPTIC, "--glossary", TEAM, "--format", "csv")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Sales by region", r.stdout)

    def test_errors(self):
        r = self.run_cli("--map", MAP, "--catalog", CATALOG)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--catalog needs --log", r.stderr)
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "g.csv"
            bad.write_text("x,y\n1,2\n", encoding="utf-8")
            r = self.run_cli("--map", MAP, "--glossary", bad)
            self.assertEqual(r.returncode, 2)
            self.assertIn("needs 'term' and 'plain'", r.stderr)


if __name__ == "__main__":
    unittest.main()
