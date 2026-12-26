import json
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "ssrs-report-mapper" / "scripts" / "rdl_map.py"
EXAMPLES = ROOT / "examples" / "reports"
sys.path.insert(0, str(SCRIPT.parent))

import rdl_map  # noqa: E402

NS = {
    "2005": "http://schemas.microsoft.com/sqlserver/reporting/2005/01/reportdefinition",
    "2008": "http://schemas.microsoft.com/sqlserver/reporting/2008/01/reportdefinition",
    "2010": "http://schemas.microsoft.com/sqlserver/reporting/2010/01/reportdefinition",
    "2016": "http://schemas.microsoft.com/sqlserver/reporting/2016/01/reportdefinition",
}


def rdl(version="2016", params="", datasets="", sources="", items=""):
    return f"""<?xml version="1.0"?>
<Report xmlns="{NS[version]}" xmlns:rd="http://schemas.microsoft.com/SQLServer/reporting/reportdesigner">
  <DataSources>{sources}</DataSources>
  <DataSets>{datasets}</DataSets>
  <ReportParameters>{params}</ReportParameters>
  <Body><ReportItems>{items}</ReportItems></Body>
</Report>"""


def param(name, dtype="String", extra=""):
    return f'<ReportParameter Name="{name}"><DataType>{dtype}</DataType>{extra}</ReportParameter>'


def subreport(name, target, *pairs):
    ps = "".join(f'<Parameter Name="{n}"><Value>{v}</Value></Parameter>' for n, v in pairs)
    return f'<Subreport Name="{name}"><ReportName>{target}</ReportName><Parameters>{ps}</Parameters></Subreport>'


def tablix(dataset, inner):
    return f'<Tablix Name="tbl"><TablixBody><TablixCell>{inner}</TablixCell></TablixBody><DataSetName>{dataset}</DataSetName></Tablix>'


EMBEDDED_SOURCE = """<DataSource Name="Db"><ConnectionProperties><DataProvider>SQL</DataProvider>
<ConnectString>Data Source=x;User ID=u;Password=s3cret;Pwd=other</ConnectString></ConnectionProperties></DataSource>"""


def dataset(name, sql="SELECT Id FROM dbo.T", fields=("Id",), qparams=(), cmd=None):
    q = "".join(f'<QueryParameter Name="{n}"><Value>{v}</Value></QueryParameter>' for n, v in qparams)
    f = "".join(f'<Field Name="{x}"><DataField>{x}</DataField></Field>' for x in fields)
    c = f"<CommandType>{cmd}</CommandType>" if cmd else ""
    return (f'<DataSet Name="{name}"><Query><DataSourceName>Db</DataSourceName>{c}'
            f'<CommandText>{sql}</CommandText><QueryParameters>{q}</QueryParameters></Query><Fields>{f}</Fields></DataSet>')


class Folder:
    def __init__(self, files: dict):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        for name, body in files.items():
            target = self.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body, encoding="utf-8")

    def __enter__(self):
        return self.path

    def __exit__(self, *exc):
        self.tmp.cleanup()


def build(files, roots=None):
    with Folder(files) as path:
        return rdl_map.build_map([path], roots)


def messages(result, severity=None):
    return [i["message"] for i in result["issues"] if severity in (None, i["severity"])]


class SchemaVersions(unittest.TestCase):
    def test_detects_each_namespace(self):
        files = {f"R{v}.rdl": rdl(v, params=param("P")) for v in NS}
        result = build(files)
        for v in NS:
            self.assertEqual(result["reports"][f"R{v}"]["rdl_version"], v)
            self.assertEqual(result["reports"][f"R{v}"]["parameters"][0]["name"], "P")

    def test_2016_report_sections_are_searched_for_subreports(self):
        body = rdl("2016").replace(
            "<Body><ReportItems></ReportItems></Body>",
            f"<ReportSections><ReportSection><Body><ReportItems>{subreport('sr', 'Child')}</ReportItems></Body></ReportSection></ReportSections>")
        result = build({"Main.rdl": body, "Child.rdl": rdl("2008")})
        self.assertEqual(result["hierarchy"][0]["children"][0]["report"], "Child")

    def test_rejects_dtd(self):
        evil = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><Report/>'
        result = build({"Evil.rdl": evil})
        self.assertEqual(result["reports"], {})
        self.assertIn("refusing", messages(result, "error")[0])

    def test_reports_broken_xml_and_keeps_going(self):
        result = build({"Bad.rdl": "<Report><oops></Report>", "Good.rdl": rdl()})
        self.assertIn("Good", result["reports"])
        self.assertTrue(any("not well-formed" in m for m in messages(result, "error")))


class ParametersAndSources(unittest.TestCase):
    def test_parameter_details(self):
        params = (param("Region", extra="<ValidValues><DataSetReference><DataSetName>ds</DataSetName>"
                                        "<ValueField>Code</ValueField><LabelField>Name</LabelField></DataSetReference></ValidValues>")
                  + param("Since", "DateTime", "<DefaultValue><Values><Value>=Today()</Value></Values></DefaultValue>")
                  + param("Tag", extra="<Nullable>true</Nullable><MultiValue>true</MultiValue>"))
        result = build({"R.rdl": rdl(params=params, sources=EMBEDDED_SOURCE, datasets=dataset("ds", fields=("Code", "Name")))})
        p = {x["name"]: x for x in result["reports"]["R"]["parameters"]}
        self.assertTrue(p["Region"]["required"])
        self.assertEqual(p["Region"]["valid_values"], {"dataset": "ds", "value_field": "Code", "label_field": "Name"})
        self.assertFalse(p["Since"]["required"])
        self.assertEqual(p["Since"]["default"], {"values": ["=Today()"]})
        self.assertTrue(p["Tag"]["multi_value"])
        self.assertFalse(p["Tag"]["required"])

    def test_embedded_source_secrets_are_redacted(self):
        result = build({"R.rdl": rdl(sources=EMBEDDED_SOURCE)})
        cs = result["reports"]["R"]["data_sources"][0]["connect_string"]
        self.assertNotIn("s3cret", cs)
        self.assertNotIn("other", cs)
        self.assertIn("Password=***", cs)

    def test_shared_source_resolves_from_rds(self):
        rds = ('<RptDataSource Name="DW"><ConnectionProperties><Extension>SQL</Extension>'
               '<ConnectString>Data Source=dw;Password=x</ConnectString></ConnectionProperties></RptDataSource>')
        src = '<DataSource Name="DW"><DataSourceReference>/Data Sources/DW</DataSourceReference></DataSource>'
        result = build({"R.rdl": rdl(sources=src), "shared/DW.rds": rds})
        ds = result["reports"]["R"]["data_sources"][0]
        self.assertEqual((ds["kind"], ds["resolved"], ds["provider"]), ("shared", True, "SQL"))
        self.assertIn("Password=***", ds["connect_string"])


class Datasets(unittest.TestCase):
    def test_text_query_with_parameters_and_tables(self):
        sql = "SELECT a.Id FROM dbo.A a /* FROM dbo.Commented */ INNER JOIN [sales].[B] b ON b.Id = a.Id WHERE a.R = @R"
        result = build({"R.rdl": rdl(params=param("R"), sources=EMBEDDED_SOURCE,
                                     datasets=dataset("ds", sql, qparams=[("@R", "=Parameters!R.Value")]))})
        ds = result["reports"]["R"]["datasets"][0]
        self.assertEqual(ds["command_type"], "Text")
        self.assertEqual(ds["objects"], ["dbo.A", "[sales].[B]"])
        self.assertEqual(ds["query_parameters"][0]["from_parameters"], ["R"])

    def test_stored_procedure(self):
        result = build({"R.rdl": rdl(params=param("Id", "Integer"), sources=EMBEDDED_SOURCE,
                                     datasets=dataset("ds", "dbo.usp_Get", cmd="StoredProcedure",
                                                      qparams=[("@Id", "=Parameters!Id.Value")]))})
        ds = result["reports"]["R"]["datasets"][0]
        self.assertEqual((ds["command_type"], ds["objects"]), ("StoredProcedure", ["dbo.usp_Get"]))

    def test_calculated_field(self):
        ds = dataset("ds").replace("</Fields>", '<Field Name="Total"><Value>=Fields!Id.Value * 2</Value></Field></Fields>')
        result = build({"R.rdl": rdl(sources=EMBEDDED_SOURCE, datasets=ds)})
        fields = {f["name"]: f for f in result["reports"]["R"]["datasets"][0]["fields"]}
        self.assertEqual(fields["Total"]["calculated"], "=Fields!Id.Value * 2")
        self.assertIsNone(fields["Id"]["calculated"])

    def test_dynamic_query_is_flagged(self):
        result = build({"R.rdl": rdl(sources=EMBEDDED_SOURCE, datasets=dataset("ds", '="SELECT * FROM " &amp; "dbo.T"'))})
        self.assertTrue(result["reports"]["R"]["datasets"][0]["dynamic_query"])
        self.assertTrue(any("builds its query from an expression" in m for m in messages(result, "info")))

    def test_shared_dataset_query_comes_from_rsd(self):
        rsd = ('<SharedDataSet xmlns="http://schemas.microsoft.com/sqlserver/reporting/2010/01/shareddatasetdefinition">'
               '<DataSet Name="Regions"><Query><DataSourceReference>DW</DataSourceReference>'
               '<DataSetParameters><DataSetParameter Name="@Active"></DataSetParameter></DataSetParameters>'
               '<CommandText>SELECT Code FROM ref.Regions</CommandText></Query>'
               '<Fields><Field Name="Code"><DataField>Code</DataField></Field></Fields></DataSet></SharedDataSet>')
        ds = ('<DataSet Name="dsR"><SharedDataSet><SharedDataSetReference>/Shared/Regions</SharedDataSetReference>'
              '</SharedDataSet><Fields><Field Name="Code"><DataField>Code</DataField></Field></Fields></DataSet>')
        result = build({"R.rdl": rdl(datasets=ds), "Regions.rsd": rsd})
        d = result["reports"]["R"]["datasets"][0]
        self.assertTrue(d["resolved"])
        self.assertEqual(d["objects"], ["ref.Regions"])
        self.assertEqual(d["shared_parameters"][0]["name"], "@Active")

    def test_missing_shared_dataset_is_info(self):
        ds = ('<DataSet Name="dsR"><SharedDataSet><SharedDataSetReference>Nope</SharedDataSetReference>'
              '</SharedDataSet></DataSet>')
        result = build({"R.rdl": rdl(datasets=ds)})
        self.assertFalse(result["reports"]["R"]["datasets"][0]["resolved"])
        self.assertTrue(any("not in the scanned files" in m for m in messages(result, "info")))


class SubreportMapping(unittest.TestCase):
    def setUp(self):
        self.parent = rdl(
            params=param("Region"),
            sources=EMBEDDED_SOURCE,
            datasets=dataset("dsCust", fields=("CustomerID",)),
            items=tablix("dsCust", subreport("srLines", "/Folder/Lines",
                                             ("CustomerID", "=Fields!CustomerID.Value"),
                                             ("Region", "=Parameters!Region.Value"),
                                             ("Title", "Fixed text"))))
        self.child = rdl("2010", params=param("CustomerID", "Integer") + param("Region") + param("Title", extra="<Nullable>true</Nullable>"),
                         sources=EMBEDDED_SOURCE,
                         datasets=dataset("dsLines", "dbo.usp_Lines", cmd="StoredProcedure",
                                          qparams=[("@CustomerID", "=Parameters!CustomerID.Value"),
                                                   ("@Region", "=Parameters!Region.Value")]))

    def test_maps_parent_sources_to_child_parameters_and_queries(self):
        result = build({"Main.rdl": self.parent, "Lines.rdl": self.child})
        link = result["reports"]["Main"]["links"][0]
        self.assertEqual((link["type"], link["resolved_report"], link["region"], link["dataset"]),
                         ("subreport", "Lines", "tbl", "dsCust"))
        by = {p["name"]: p for p in link["parameters"]}
        self.assertEqual(by["CustomerID"]["from"], {"kind": "field", "dataset": "dsCust", "field": "CustomerID"})
        self.assertEqual(by["Region"]["from"], {"kind": "parameter", "parameter": "Region"})
        self.assertEqual(by["Title"]["from"], {"kind": "constant", "value": "Fixed text"})
        self.assertEqual(by["CustomerID"]["child_uses"], ["dsLines.@CustomerID"])
        self.assertTrue(any("passes 'Title', but Lines never uses it" in m for m in messages(result, "info")))
        self.assertEqual(messages(result, "error"), [])

    def test_unknown_field_and_parameter(self):
        bad = self.parent.replace("=Fields!CustomerID.Value", "=Fields!CustId.Value").replace(
            "=Parameters!Region.Value", "=Parameters!Area.Value")
        result = build({"Main.rdl": bad, "Lines.rdl": self.child})
        self.assertTrue(any("Fields!CustId" in m for m in messages(result, "warning")))
        self.assertTrue(any("Parameters!Area" in m for m in messages(result, "error")))

    def test_required_child_parameter_not_passed(self):
        partial = self.parent.replace('<Parameter Name="Region"><Value>=Parameters!Region.Value</Value></Parameter>', "")
        result = build({"Main.rdl": partial, "Lines.rdl": self.child})
        self.assertTrue(any("does not pass required parameter 'Region'" in m for m in messages(result, "error")))

    def test_case_mismatch_hint(self):
        wrong = self.parent.replace('Parameter Name="Region"', 'Parameter Name="region"')
        result = build({"Main.rdl": wrong, "Lines.rdl": self.child})
        self.assertTrue(any("did you mean 'Region'" in m for m in messages(result, "error")))

    def test_missing_subreport(self):
        result = build({"Main.rdl": self.parent})
        self.assertTrue(any("not in the scanned files" in m for m in messages(result, "error")))
        self.assertIn("NOT FOUND", rdl_map.render_mermaid(result))

    def test_aggregate_scope_overrides_region(self):
        scoped = self.parent.replace("=Fields!CustomerID.Value", '=First(Fields!CustomerID.Value, "dsCust")')
        result = build({"Main.rdl": scoped, "Lines.rdl": self.child})
        src = result["reports"]["Main"]["links"][0]["parameters"][0]["from"]
        self.assertEqual(src["kind"], "expression")
        self.assertEqual(src["dataset"], "dsCust")

    def test_drillthrough_is_a_link_but_not_a_child(self):
        drill = ('<Textbox Name="txt"><ActionInfo><Actions><Action><Drillthrough><ReportName>Lines</ReportName>'
                 '<Parameters><Parameter Name="CustomerID"><Value>=Fields!CustomerID.Value</Value></Parameter>'
                 '</Parameters></Drillthrough></Action></Actions></ActionInfo></Textbox>')
        main = rdl(params=param("Region"), sources=EMBEDDED_SOURCE, datasets=dataset("dsCust", fields=("CustomerID",)),
                   items=tablix("dsCust", drill))
        result = build({"Main.rdl": main, "Lines.rdl": self.child})
        link = result["reports"]["Main"]["links"][0]
        self.assertEqual((link["type"], link["item"], link["dataset"]), ("drillthrough", "txt", "dsCust"))
        self.assertEqual([n["report"] for n in result["hierarchy"]], ["Lines", "Main"])


class Recursion(unittest.TestCase):
    def test_nested_three_levels(self):
        files = {
            "A.rdl": rdl(items=subreport("toB", "B")),
            "B.rdl": rdl("2010", items=subreport("toC", "C")),
            "C.rdl": rdl("2008", items=subreport("toD", "D")),
            "D.rdl": rdl("2005"),
        }
        result = build(files)
        node, chain = result["hierarchy"][0], []
        while node:
            chain.append(node["report"])
            node = node["children"][0] if node["children"] else None
        self.assertEqual(chain, ["A", "B", "C", "D"])

    def test_cycle_is_reported_not_followed_forever(self):
        result = build({"A.rdl": rdl(items=subreport("toB", "B")), "B.rdl": rdl(items=subreport("toA", "A"))})
        self.assertTrue(any("cycle" in m for m in messages(result, "error")))

    def test_root_option(self):
        files = {"A.rdl": rdl(items=subreport("toB", "B")), "B.rdl": rdl(), "Other.rdl": rdl()}
        result = build(files, roots=["A"])
        self.assertEqual([n["report"] for n in result["hierarchy"]], ["A"])


class OutputsAndCli(unittest.TestCase):
    def test_examples_map_as_documented(self):
        result = rdl_map.build_map([EXAMPLES])
        self.assertEqual(result["summary"]["reports"], 5)
        self.assertEqual(result["hierarchy"][0]["report"], "CustomerOrders")
        self.assertEqual([c["report"] for c in result["hierarchy"][0]["children"]], ["OrderLines", "ReportFooter"])
        self.assertEqual(messages(result, "error"),
                         ["subreport 'srShipments' does not pass required parameter 'IncludeReturns' of LineShipments "
                          "(no default, not nullable)"])

    def test_checked_in_example_output_is_current(self):
        with tempfile.TemporaryDirectory() as out:
            subprocess.run([sys.executable, "-I", str(SCRIPT), str(EXAMPLES), "--out", out],
                           check=True, capture_output=True, cwd=ROOT)
            for name in ("report-map.json", "report-map.md", "report-map.mmd", "report-map.svg", "report-map.html"):
                self.assertEqual((Path(out) / name).read_text(), (ROOT / "examples" / "output" / name).read_text(),
                                 f"{name} is stale: rerun the example command in the README")

    def test_cli_json_to_stdout_and_strict(self):
        run = subprocess.run([sys.executable, "-I", str(SCRIPT), str(EXAMPLES), "--format", "json", "--strict"],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertEqual(json.loads(run.stdout)["summary"]["errors"], 1)

    def test_markdown_and_mermaid_shapes(self):
        result = rdl_map.build_map([EXAMPLES])
        md = rdl_map.render_markdown(result)
        self.assertIn("```mermaid", md)
        self.assertIn("| CustomerID | `=Fields!CustomerID.Value` | Fields!CustomerID (dsCustomers) | dsOrderLines.@CustomerID |", md)
        mm = rdl_map.render_mermaid(result, include_datasets=False)
        self.assertNotIn("d_", mm)
        self.assertIn("r_customerorders -.->", mm)
        self.assertNotIn("not-a-real-password", json.dumps(result))


class VisualMap(unittest.TestCase):
    def setUp(self):
        self.result = rdl_map.build_map([EXAMPLES])

    def test_svg_is_well_formed_with_a_card_per_report(self):
        svg = rdl_map.render_svg(self.result)
        root = ET.fromstring(svg)
        cards = [g for g in root.iter("{http://www.w3.org/2000/svg}g") if "card" in g.get("class", "").split()]
        self.assertEqual(len(cards), 5)
        self.assertNotIn("data-detail", svg)  # the static picture has no click targets
        self.assertIn("IncludeReturns \u2190 not passed", svg)

    def test_layout_runs_left_to_right_without_overlaps(self):
        lay = rdl_map.layout_map(self.result)
        cols = {name: n["col"] for name, n in lay["nodes"].items()}
        self.assertEqual(cols, {"CustomerOrders": 0, "ReportFooter": 1, "OrderLines": 1, "CustomerProfile": 1,
                                "LineShipments": 2})
        for e in lay["edges"]:
            self.assertGreater(e["tx"], e["sx"])
        by_col = {}
        for n in lay["nodes"].values():
            by_col.setdefault(n["col"], []).append((n["y"], n["y"] + n["h"]))
        for spans in by_col.values():
            spans.sort()
            for (_, end), (start, _) in zip(spans, spans[1:]):
                self.assertLessEqual(end, start)

    def test_broken_link_edge_is_marked(self):
        lay = rdl_map.layout_map(self.result)
        bad = [e["link"]["item"] for e in lay["edges"] if e["error"]]
        self.assertEqual(bad, ["srShipments"])
        shipments = next(e for e in lay["edges"] if e["link"]["item"] == "srShipments")
        self.assertEqual(shipments["not_passed"], ["IncludeReturns \u2190 not passed"])

    def test_edges_start_at_the_dataset_row_they_repeat_over(self):
        lay = rdl_map.layout_map(self.result)
        src = lay["nodes"]["CustomerOrders"]
        edge = next(e for e in lay["edges"] if e["link"]["item"] == "srOrderLines")
        row_centre = src["y"] + rdl_map.HEAD_H + rdl_map.ROW_H / 2 + 4  # dsCustomers is the first row
        self.assertEqual(edge["sy"], row_centre)
        footer = next(e for e in lay["edges"] if e["link"]["item"] == "srFooter")
        self.assertEqual(footer["sy"], src["y"] + rdl_map.HEAD_H / 2)

    def test_html_has_a_panel_for_every_report_and_link(self):
        page = rdl_map.render_html(self.result)
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertEqual(page.count('<section id="d-n'), 5)
        self.assertEqual(page.count('<section id="d-e'), 4)
        self.assertIn("dsShipments.@OrderID", page)
        self.assertIn('<b class="bad">not passed</b>', page)
        self.assertNotIn(" src=", page)  # no external assets
        self.assertNotIn("<link", page)

    def test_missing_report_and_cycle_are_drawn(self):
        result = build({"A.rdl": rdl(items=subreport("toB", "B") + subreport("toGone", "Gone")),
                        "B.rdl": rdl(items=subreport("toA", "A"))})
        lay = rdl_map.layout_map(result)
        missing = [n for n in lay["nodes"].values() if n["missing"]]
        self.assertEqual([n["name"] for n in missing], ["Gone"])
        self.assertTrue(all(e["error"] for e in lay["edges"] if e["target"].startswith("?")))
        self.assertEqual(len(lay["edges"]), 3)
        self.assertIn("card missing", rdl_map.render_svg(result))

    def test_report_content_is_escaped(self):
        sql = "SELECT 1 AS Id /* &lt;/pre&gt;&lt;script&gt;alert(1)&lt;/script&gt; */"
        main = rdl(sources=EMBEDDED_SOURCE, datasets=dataset("ds&lt;b&gt;", sql=sql),
                   items=subreport("sr", "&lt;img src=x onerror=alert(1)&gt;"))
        page = rdl_map.render_html(build({"Main.rdl": main}))
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<img src=x", page)
        self.assertNotIn("ds<b>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        ET.fromstring(rdl_map.render_svg(build({"Main.rdl": main})))

    def test_cli_html_to_stdout(self):
        run = subprocess.run([sys.executable, "-I", str(SCRIPT), str(EXAMPLES), "--format", "html",
                              "--title", "Demo & map"], capture_output=True, text=True, check=True)
        self.assertIn("<title>Demo &amp; map</title>", run.stdout)


    def test_cli_header_links(self):
        run = subprocess.run([sys.executable, "-I", str(SCRIPT), str(EXAMPLES), "--format", "html",
                              "--link", "Performance traces=perf/", "--link", 'x"<y=a"b'],
                             capture_output=True, text=True, check=True)
        self.assertIn('<a href="perf/">Performance traces</a>', run.stdout)
        self.assertIn('<a href="a&quot;b">x&quot;&lt;y</a>', run.stdout)
        bad = subprocess.run([sys.executable, "-I", str(SCRIPT), str(EXAMPLES), "--link", "no-url"],
                             capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)


if __name__ == "__main__":
    unittest.main()
