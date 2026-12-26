import json, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/ssrs-security/scripts"))
sys.path.insert(0, str(ROOT / "skills/ssrs-to-dbt/scripts"))
import audit, generate

MAP = json.loads((ROOT / "examples/output/report-map.json").read_text())

class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.findings = audit.audit_map(MAP)

    def test_embedded_password_found_and_redacted(self):
        hits = [f for f in self.findings if f["rule"] == "embedded-password"]
        self.assertTrue(hits)
        self.assertEqual(hits[0]["severity"], "critical")
        self.assertIn("Password=***", hits[0]["evidence"])

    def test_custom_code_info(self):
        self.assertTrue(any(f["rule"] == "custom-code" for f in self.findings))

    def test_sensitive_and_dynamic(self):
        data = {"reports": {"R": {"data_sources": [], "parameters": [], "layout": {},
            "datasets": [{"name": "d", "dynamic_query": True,
                          "command_text": "SELECT * FROM t WHERE x = '" + " + @P",
                          "fields": [{"name": "SSN"}, {"name": "Email"}]}]}}}
        rules = {f["rule"] for f in audit.audit_map(data)}
        self.assertTrue({"dynamic-query", "select-star", "sensitive-column", "pii-column"} <= rules)

    def test_fail_on_exit_code(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "map.json"; p.write_text(json.dumps(MAP))
            self.assertEqual(audit.main(["--map", str(p), "--fail-on", "critical",
                                         "--out", str(Path(td) / "a.md")]), 1)

class DbtTests(unittest.TestCase):
    def test_generate_example(self):
        with tempfile.TemporaryDirectory() as td:
            summary = generate.generate(MAP, td)
            self.assertEqual(summary["models"], 5)
            self.assertIn("region", summary["vars"])
            model = Path(td, "models/staging/stg_customer_orders__ds_customers.sql").read_text()
            self.assertIn("source('sales_dw', 'customers')", model)
            self.assertIn("var('region')", model)
            self.assertTrue(Path(td, "models/staging/sources.yml").exists())
            self.assertIn("unique", Path(td, "models/staging/schema.yml").read_text())

    def test_stored_procedure_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            summary = generate.generate(MAP, td)
            self.assertTrue(any("customer_profile" in m for m in summary["flagged"]))

if __name__ == "__main__":
    unittest.main()
