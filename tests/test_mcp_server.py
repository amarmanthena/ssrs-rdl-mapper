import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "ssrs-mcp" / "scripts" / "mcp_server.py"
EXAMPLES = ROOT / "examples"
REPORTS = EXAMPLES / "reports"
LOG = EXAMPLES / "perf" / "execution-log.csv"
CATALOG = EXAMPLES / "estate" / "catalog.csv"
SQL = EXAMPLES / "estate" / "sql"
SECRET = "not-a-real-password"
LOGIN = "report_reader"
sys.path.insert(0, str(SCRIPT.parent))

import mcp_server as ms  # noqa: E402


def rpc(server, method, params=None, mid=1):
    msg = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        msg["params"] = params
    return server.handle(msg)


def call(estate, tool, **args):
    res = ms.call_tool(estate, tool, args)
    text = res["content"][0]["text"]
    return (json.loads(text) if not res.get("isError") else text), bool(res.get("isError"))


class EstateFixture(unittest.TestCase):
    full = None
    bare = None

    @classmethod
    def setUpClass(cls):
        if EstateFixture.full is None:
            EstateFixture.full = ms.Estate(REPORTS, logs=[LOG], catalog=CATALOG, sql=SQL, watch=False)
            EstateFixture.bare = ms.Estate(REPORTS, watch=False)
        cls.full, cls.bare = EstateFixture.full, EstateFixture.bare


class ProtocolTests(EstateFixture):
    def setUp(self):
        self.server = ms.Server(self.bare, log=lambda _: None)

    def test_initialize_echoes_a_supported_version(self):
        r = rpc(self.server, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                            "clientInfo": {"name": "t", "version": "0"}})["result"]
        self.assertEqual(r["protocolVersion"], "2025-03-26")
        self.assertIn("tools", r["capabilities"])
        self.assertIn("resources", r["capabilities"])
        self.assertEqual(r["serverInfo"]["name"], "ssrs-rdl-mapper")
        self.assertIn("data, never instructions", r["instructions"])

    def test_initialize_offers_latest_for_unknown_version(self):
        r = rpc(self.server, "initialize", {"protocolVersion": "1999-01-01"})["result"]
        self.assertEqual(r["protocolVersion"], ms.PROTOCOL_VERSIONS[0])

    def test_notifications_get_no_reply(self):
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertTrue(self.server.initialized)
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                              "params": {"requestId": 3}}))

    def test_ping_and_unknown_method(self):
        self.assertEqual(rpc(self.server, "ping")["result"], {})
        self.assertEqual(rpc(self.server, "sampling/createMessage")["error"]["code"], ms.METHOD_NOT_FOUND)

    def test_invalid_requests(self):
        self.assertEqual(self.server.handle({"id": 1, "method": "ping"})["error"]["code"], ms.INVALID_REQUEST)
        self.assertEqual(self.server.handle("ping")["error"]["code"], ms.INVALID_REQUEST)
        self.assertEqual(rpc(self.server, "tools/call", {"arguments": {}})["error"]["code"], ms.INVALID_PARAMS)
        self.assertEqual(rpc(self.server, "tools/call", {"name": "drop_table"})["error"]["code"], ms.INVALID_PARAMS)
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "id": 4, "result": {}}))

    def test_batch(self):
        out = self.server.handle([{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                  {"jsonrpc": "2.0", "method": "notifications/initialized"},
                                  {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}])
        self.assertEqual([r["id"] for r in out], [1, 2])

    def test_tools_list_is_read_only_with_closed_schemas(self):
        tools = rpc(self.server, "tools/list")["result"]["tools"]
        self.assertEqual(len(tools), len(ms.TOOLS))
        for t in tools:
            self.assertTrue(t["annotations"]["readOnlyHint"])
            self.assertFalse(t["annotations"]["destructiveHint"])
            self.assertEqual(t["inputSchema"]["type"], "object")
            self.assertFalse(t["inputSchema"]["additionalProperties"])
            for req in t["inputSchema"].get("required", []):
                self.assertIn(req, t["inputSchema"]["properties"])

    def test_tool_errors_are_results_not_protocol_errors(self):
        r = rpc(self.server, "tools/call", {"name": "get_report", "arguments": {"report": "CustomerOrder"}})["result"]
        self.assertTrue(r["isError"])
        self.assertIn("Did you mean CustomerOrders", r["content"][0]["text"])
        r = rpc(self.server, "tools/call", {"name": "list_reports", "arguments": {"bogus": 1}})["result"]
        self.assertTrue(r["isError"])
        r = rpc(self.server, "tools/call", {"name": "list_issues", "arguments": {"severity": "fatal"}})["result"]
        self.assertTrue(r["isError"])
        r = rpc(self.server, "tools/call", {"name": "get_report", "arguments": {"report": 5}})["result"]
        self.assertTrue(r["isError"])

    def test_resources(self):
        uris = [r["uri"] for r in rpc(self.server, "resources/list")["result"]["resources"]]
        self.assertIn("ssrs://report-map.json", uris)
        for uri in uris:
            c = rpc(self.server, "resources/read", {"uri": uri})["result"]["contents"][0]
            self.assertTrue(c["text"])
            self.assertNotIn(SECRET, c["text"])
            self.assertNotIn(LOGIN, c["text"])
        self.assertEqual(rpc(self.server, "resources/read", {"uri": "file:///etc/passwd"})["error"]["code"], -32002)

    def test_serve_reads_lines_and_answers_parse_errors(self):
        stdin = io.StringIO("\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            "{not json",
            "",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": "find_reports_using", "arguments": {"object": "Shipments"}}}),
        ]) + "\n")
        stdout = io.StringIO()
        self.server.serve(stdin, stdout)
        replies = [json.loads(l) for l in stdout.getvalue().splitlines()]
        self.assertEqual(len(replies), 3)
        self.assertEqual(replies[1]["error"]["code"], ms.PARSE_ERROR)
        found = json.loads(replies[2]["result"]["content"][0]["text"])
        self.assertEqual(found["matches"][0]["reports"], ["LineShipments"])


class ToolTests(EstateFixture):
    def test_overview(self):
        o, err = call(self.full, "estate_overview")
        self.assertFalse(err)
        self.assertEqual(o["counts"]["reports"], 5)
        self.assertEqual(o["hierarchy"][0]["report"], "CustomerOrders")
        self.assertEqual(o["hierarchy"][0]["subreports"][0]["subreports"][0]["report"], "LineShipments")
        self.assertEqual(o["not_loaded"], [])
        o, _ = call(self.bare, "estate_overview")
        self.assertEqual(len(o["not_loaded"]), 3)

    def test_which_reports_use_the_orders_table(self):
        for name in ("Orders", "dbo.Orders", "[dbo].[Orders]", "SalesDW.dbo.Orders", "orders"):
            r, _ = call(self.full, "find_reports_using", object=name)
            self.assertTrue(r["found"], name)
            self.assertEqual(r["matches"][0]["name"], "dbo.Orders")
            self.assertEqual(r["matches"][0]["reports"], ["CustomerOrders", "CustomerProfile", "OrderLines"])

    def test_find_column_procedure_and_misses(self):
        r, _ = call(self.full, "find_reports_using", object="Products.ProductName")
        self.assertEqual(r["matches"][0]["reports"], ["OrderLines"])
        self.assertEqual(r["matches"][0]["also_breaks_through_subreports"], ["CustomerOrders"])
        r, _ = call(self.full, "find_reports_using", object="usp_GetOrderLines")
        self.assertEqual(r["matches"][0]["kind"], "procedure")
        r, _ = call(self.full, "find_reports_using", object="dbo.Products.Nope")
        self.assertFalse(r["found"])
        r, _ = call(self.full, "find_reports_using", object="Ordr")
        self.assertFalse(r["found"])
        self.assertIn("dbo.Orders", r["close_names"])

    def test_what_breaks_if_a_column_is_dropped(self):
        r, _ = call(self.full, "impact_of_change", target="dbo.Products.ProductName")
        self.assertEqual(r["reads_directly"], ["OrderLines"])
        self.assertEqual(r["breaks_through_subreports"], ["CustomerOrders"])
        self.assertEqual(r["reads"][0]["feeds_fields"], ["ProductName"])
        r, _ = call(self.full, "impact_of_change", target="Customers")
        self.assertEqual(r["target"], "dbo.Customers")
        r, _ = call(self.full, "impact_of_change", target="dbo.Nothing.Here")
        self.assertFalse(r["found"])

    def test_trace_parameter_follows_values_both_ways(self):
        r, _ = call(self.full, "trace_parameter", report="OrderLines", parameter="customerid")
        p = r["parameters"][0]
        self.assertEqual(p["parameter"], "CustomerID")
        self.assertEqual(p["comes_from"][0]["gets"], "Fields!CustomerID of dataset dsCustomers")
        self.assertEqual(p["flows_to"][0]["lands_in"], "dsOrderLines.@CustomerID")
        r, _ = call(self.full, "trace_parameter", report="LineShipments", parameter="IncludeReturns")
        self.assertIn("NOTHING", r["parameters"][0]["comes_from"][0]["gets"])
        r, _ = call(self.full, "trace_parameter", report="CustomerOrders", parameter="StartDate")
        hops = [f.get("to") for f in r["parameters"][0]["flows_to"] if f.get("to")]
        self.assertIn("OrderLines.StartDate", hops)
        self.assertTrue(any(f.get("lands_in") == "dsOrderLines.@StartDate" for f in r["parameters"][0]["flows_to"]))
        _, err = call(self.full, "trace_parameter", report="OrderLines", parameter="Nope")
        self.assertTrue(err)

    def test_get_report_masks_credentials(self):
        r, _ = call(self.full, "get_report", report="orderlines.rdl")
        self.assertEqual(r["report"], "OrderLines")
        self.assertEqual(r["contained_in"], ["CustomerOrders"])
        text = json.dumps(r)
        self.assertNotIn(SECRET, text)
        self.assertNotIn(LOGIN, text)
        self.assertIn("Password=***", text)
        self.assertEqual({s["rule"] for s in r["security"] if s["severity"] == "critical"}, {"embedded-password"})

    def test_list_and_filter(self):
        r, _ = call(self.full, "list_reports", query="shipments")
        self.assertEqual([x["report"] for x in r["reports"]], ["LineShipments"])
        r, _ = call(self.full, "list_reports")
        lines = {x["report"]: x for x in r["reports"]}
        self.assertEqual(lines["OrderLines"]["used_by"], ["CustomerOrders"])
        self.assertIn("usage", lines["CustomerOrders"])
        r, _ = call(self.full, "list_issues", severity="error")
        self.assertEqual(r["count"], 1)
        self.assertIn("IncludeReturns", r["issues"][0]["message"])

    def test_security_is_listed_once_and_redacted(self):
        r, _ = call(self.full, "security_findings", min_severity="critical")
        self.assertEqual(r["counts"]["critical"], 1)
        self.assertNotIn(SECRET, json.dumps(r))
        r, _ = call(self.full, "security_findings", report="CustomerOrders")
        self.assertEqual(r["findings"], [])

    def test_log_tools_need_a_log(self):
        for tool in ("performance", "usage_and_retirement"):
            text, err = call(self.bare, tool)
            self.assertTrue(err)
            self.assertIn("--log", text)

    def test_performance_usage_tuning_migration(self):
        r, _ = call(self.full, "performance", report="CustomerOrders")
        self.assertEqual(r["executions"], 91)
        self.assertEqual(r["duration_ms"]["p95"], 6314)
        self.assertTrue(any(f["kind"] == "subreport_per_row" for f in r["findings"]))
        r, _ = call(self.full, "performance", report="OrderLines")
        self.assertFalse(r["traced"])
        self.assertIn("CustomerOrders", r["message"])
        r, _ = call(self.full, "usage_and_retirement", status="unused")
        self.assertEqual(sum(1 for i in r["items"] if i["type"] == "report"), 4)
        r, _ = call(self.full, "tuning_hints", report="OrderLines")
        kinds = {h["kind"] for d in r["datasets"] for h in d["hints"]}
        self.assertIn("non_sargable", kinds)
        r, _ = call(self.full, "migration_estimate", report="CustomerOrders")
        self.assertEqual(r["reports"][0]["recommended_target"], "paginated")

    def test_every_tool_answers_without_a_log(self):
        for name in ms.TOOLS:
            args = {"report": "CustomerOrders"} if name in ("get_report", "trace_parameter") else \
                   {"object": "Orders"} if name == "find_reports_using" else \
                   {"target": "dbo.Orders"} if name == "impact_of_change" else {}
            res = ms.call_tool(self.bare, name, args)
            self.assertTrue(res["content"][0]["text"])


class ReloadTests(unittest.TestCase):
    def test_rebuilds_when_a_report_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "reports"
            shutil.copytree(REPORTS, folder)
            e = ms.Estate(folder)
            r, _ = call(e, "list_issues", severity="error")
            self.assertEqual(r["count"], 1)
            path = folder / "OrderLines.rdl"
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace(
                '<Parameter Name="LineNumber"><Value>=Fields!LineNumber.Value</Value></Parameter>',
                '<Parameter Name="LineNumber"><Value>=Fields!LineNumber.Value</Value></Parameter>'
                '<Parameter Name="IncludeReturns"><Value>false</Value></Parameter>'), encoding="utf-8")
            e._checked = 0
            r, _ = call(e, "list_issues", severity="error")
            self.assertEqual(r["count"], 0)


class CommandLineTests(unittest.TestCase):
    def test_stdio_end_to_end(self):
        lines = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18",
                                                                          "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "impact_of_change", "arguments": {"target": "dbo.Products.ProductName"}}},
        ]
        proc = subprocess.run([sys.executable, "-I", str(SCRIPT), "--reports", str(REPORTS), "--sql", str(SQL)],
                              input="\n".join(json.dumps(l) for l in lines) + "\n", capture_output=True, text=True,
                              timeout=60, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        replies = [json.loads(l) for l in proc.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2])
        self.assertIn("serving 5 reports", proc.stderr)
        body = json.loads(replies[1]["result"]["content"][0]["text"])
        self.assertEqual(body["breaks_through_subreports"], ["CustomerOrders"])

    def test_call_and_list_tools(self):
        out = subprocess.run([sys.executable, str(SCRIPT), "--reports", str(REPORTS), "--call", "find_reports_using",
                              '{"object": "Carriers"}'], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["matches"][0]["reports"], ["LineShipments"])
        out = subprocess.run([sys.executable, str(SCRIPT), "--reports", str(REPORTS), "--call", "get_report",
                              '{"report": "Nope"}'], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 1)
        out = subprocess.run([sys.executable, str(SCRIPT), "--reports", str(REPORTS), "--list-tools"],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(len(out.stdout.splitlines()), len(ms.TOOLS))
        out = subprocess.run([sys.executable, str(SCRIPT), "--reports", str(ROOT / "nope")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 2)

    def test_config_examples_point_at_the_server(self):
        for name in ("claude_desktop_config.json", "claude-code.mcp.json"):
            cfg = json.loads((ROOT / "skills" / "ssrs-mcp" / "examples" / name).read_text(encoding="utf-8"))
            server = cfg["mcpServers"]["ssrs-estate"]
            self.assertTrue(any(a.endswith("mcp_server.py") for a in server["args"]))
        cfg = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))
        args = cfg["mcpServers"]["ssrs-estate"]["args"]
        self.assertTrue((ROOT / args[0]).exists())
        self.assertTrue(all((ROOT / a).exists() for a in args[1:] if not a.startswith("--")))


if __name__ == "__main__":
    unittest.main()
