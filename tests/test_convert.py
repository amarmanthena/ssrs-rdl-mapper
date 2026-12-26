import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "ssrs-to-bi" / "scripts"))
import convert  # noqa: E402


class ConvertTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report_map = json.loads(
            (ROOT / "examples" / "output" / "report-map.json").read_text(encoding="utf-8"))

    def run_convert(self, target="all"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name)
        convert.main(["--map", str(ROOT / "examples" / "output" / "report-map.json"),
                      "--target", target, "--out", str(out)])
        return out

    def test_plan_classifies_reports(self):
        out = self.run_convert()
        plan = json.loads((out / "conversion-plan.json").read_text(encoding="utf-8"))
        self.assertEqual(plan["CustomerOrders"]["verdict"], "interactive")
        self.assertEqual(plan["OrderLines"]["verdict"], "embed")
        self.assertEqual(plan["ReportFooter"]["verdict"], "embed")
        self.assertTrue(any("stored procedure" in b for b in plan["OrderLines"]["blockers"]))

    def test_powerbi_model_and_spec(self):
        out = self.run_convert("powerbi")
        tmdl = (out / "powerbi" / "model.tmdl").read_text(encoding="utf-8")
        self.assertIn("table Customers", tmdl)
        self.assertIn("measure 'Total OrderCount'", tmdl)
        spec = (out / "powerbi" / "report-spec.md").read_text(encoding="utf-8")
        self.assertIn("Parameter Region", spec)
        self.assertIn("drillthrough", spec)
        self.assertFalse((out / "tableau").exists())

    def test_paginated_checklist(self):
        out = self.run_convert("paginated")
        text = (out / "paginated" / "compatibility-checklist.md").read_text(encoding="utf-8")
        self.assertIn("shared dataset", text.lower())
        self.assertIn("Subreport", text)

    def test_tableau_and_looker(self):
        out = self.run_convert()
        tds = (out / "tableau" / "dsCustomers.tds").read_text(encoding="utf-8")
        self.assertIn("<datasource", tds)
        self.assertIn("CustomerName", tds)
        view = (out / "looker" / "views" / "customers.view.lkml").read_text(encoding="utf-8")
        self.assertIn("view: customers", view)
        self.assertIn("measure: total_ordercount", view)
        model = (out / "looker" / "model.lkml").read_text(encoding="utf-8")
        self.assertIn("explore: customerorders", model)

    def test_dax_expression_draft(self):
        dax, ok = convert.dax_expression("=Sum(Fields!Amount.Value)", "Orders")
        self.assertEqual(dax, "SUM(Orders[Amount])")
        self.assertTrue(ok)
        _, ok = convert.dax_expression("=Code.Format(Fields!Amount.Value)", "Orders")
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
