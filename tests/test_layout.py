import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "ssrs-report-mapper" / "scripts"))
import rdl_map  # noqa: E402

RDL = """<?xml version="1.0" encoding="utf-8"?>
<Report xmlns="http://schemas.microsoft.com/sqlserver/reporting/2016/01/reportdefinition">
  <Code>Public Function Band(ByVal n As Integer) As String
    Return If(n &gt; 5, "high", "low")
End Function</Code>
  <DataSets><DataSet Name="dsSales"><Query><DataSourceName>DW</DataSourceName>
    <CommandText>SELECT Region, Amount FROM dbo.Sales</CommandText></Query>
    <Fields><Field Name="Region"><DataField>Region</DataField></Field>
    <Field Name="Amount"><DataField>Amount</DataField></Field></Fields></DataSet></DataSets>
  <ReportSections><ReportSection><Body><ReportItems>
    <Textbox Name="txtTotal"><Paragraphs><Paragraph><TextRuns>
      <TextRun><Value>=Sum(Fields!Amount.Value, "RegionGroup")</Value></TextRun>
      <TextRun><Value>=Code.Band(CountRows())</Value></TextRun>
    </TextRuns></Paragraph></Paragraphs><Top>0in</Top><Width>3in</Width></Textbox>
    <Tablix Name="tblSales"><TablixBody>
      <TablixColumns><TablixColumn><Width>2in</Width></TablixColumn>
      <TablixColumn><Width>1in</Width></TablixColumn></TablixColumns>
      <TablixRows><TablixRow><TablixCells><TablixCell><CellContents>
        <Textbox Name="txtRegion"><Paragraphs><Paragraph><TextRuns>
        <TextRun><Value>=Fields!Region.Value</Value></TextRun></TextRuns></Paragraph></Paragraphs></Textbox>
      </CellContents></TablixCell></TablixCells></TablixRow></TablixRows>
    </TablixBody>
    <TablixRowHierarchy><TablixMembers><TablixMember><Group Name="RegionGroup">
      <GroupExpressions><GroupExpression>=Fields!Region.Value</GroupExpression></GroupExpressions>
      <PageBreak><BreakLocation>End</BreakLocation></PageBreak>
    </Group></TablixMember></TablixMembers></TablixRowHierarchy>
    <DataSetName>dsSales</DataSetName></Tablix>
    <Chart Name="chtSales"><DataSetName>dsSales</DataSetName>
      <ChartData><ChartSeriesCollection><ChartSeries Name="Amount">
        <ChartDataPoints><ChartDataPoint><ChartDataPointValues><Y>=Sum(Fields!Amount.Value)</Y>
        </ChartDataPointValues></ChartDataPoint></ChartDataPoints>
        <Type>Column</Type></ChartSeries></ChartSeriesCollection></ChartData>
    </Chart>
  </ReportItems></Body><Width>8in</Width>
  <Page><PageWidth>8.5in</PageWidth><PageHeight>11in</PageHeight><TopMargin>0.5in</TopMargin></Page>
  </ReportSection></ReportSections>
</Report>
"""


class LayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        path = Path(tmp.name) / "Sales.rdl"
        path.write_text(RDL, encoding="utf-8")
        cls.result = rdl_map.build_map([Path(tmp.name)])
        cls.layout = cls.result["reports"]["Sales"]["layout"]

    def test_items_and_tablix_structure(self):
        items = {i["name"]: i for i in self.layout["items"]}
        self.assertEqual(items["tblSales"]["columns"], 2)
        self.assertEqual(items["tblSales"]["column_widths"], ["2in", "1in"])
        group = items["tblSales"]["row_groups"][0]
        self.assertEqual(group["name"], "RegionGroup")
        self.assertEqual(group["page_break"], "End")
        self.assertEqual(items["txtRegion"]["inside"], "tblSales")
        self.assertEqual(items["txtTotal"]["width"], "3in")

    def test_chart_series(self):
        chart = next(i for i in self.layout["items"] if i["type"] == "chart")
        self.assertEqual(chart["series"][0]["name"], "Amount")
        self.assertEqual(chart["series"][0]["type"], "Column")
        self.assertIn("=Sum(Fields!Amount.Value)", chart["series"][0]["values"])

    def test_expressions_classified(self):
        kinds = self.layout["expression_counts"]
        self.assertEqual(kinds["aggregate"], 2)
        self.assertEqual(kinds["custom_code"], 1)
        self.assertEqual(kinds["field"], 2)

    def test_custom_code_extracted(self):
        code = self.layout["custom_code"]
        self.assertTrue(code["present"])
        self.assertEqual(code["functions"][0]["name"], "Band")
        self.assertIn("ByVal n As Integer", code["functions"][0]["parameters"])
        self.assertEqual(self.result["summary"]["custom_code_reports"], 1)
        self.assertEqual(self.layout["page"]["margins"]["Top"], "0.5in")

    def test_example_report_has_code_and_group(self):
        result = rdl_map.build_map([ROOT / "examples" / "reports"])
        layout = result["reports"]["CustomerOrders"]["layout"]
        self.assertEqual([f["name"] for f in layout["custom_code"]["functions"]],
                         ["FormatTitle", "RiskBand"])
        tablix = next(i for i in layout["items"] if i["type"] == "tablix")
        self.assertEqual(tablix["row_groups"][0]["name"], "CustomerGroup")
        self.assertIn("**Custom code**", rdl_map.render_markdown(result))


if __name__ == "__main__":
    unittest.main()
