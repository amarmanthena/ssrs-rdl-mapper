import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "ssrs-perf-trace" / "scripts" / "perf_trace.py"
SAMPLE = ROOT / "examples" / "perf" / "execution-log.csv"
GOLDEN = ROOT / "examples" / "perf" / "output"
MAP = ROOT / "examples" / "output" / "report-map.json"
sys.path.insert(0, str(SCRIPT.parent))

import perf_trace  # noqa: E402

COLUMNS = ["InstanceName", "ItemPath", "UserName", "ExecutionId", "RequestType", "Format", "Parameters",
           "ItemAction", "TimeStart", "TimeEnd", "TimeDataRetrieval", "TimeProcessing", "TimeRendering",
           "Source", "Status", "ByteCount", "RowCount", "AdditionalInfo"]

# The two AdditionalInfo examples from the ExecutionLog3 documentation, standard and verbose logging.
DOC_STANDARD = """<AdditionalInfo><ProcessingEngine>2</ProcessingEngine>
<ScalabilityTime><Pagination>0</Pagination><Processing>0</Processing></ScalabilityTime>
<EstimatedMemoryUsageKB><Pagination>0</Pagination><Processing>6</Processing></EstimatedMemoryUsageKB>
<DataExtension><SQL>1</SQL></DataExtension>
<Connections><Connection><ConnectionOpenTime>147</ConnectionOpenTime><DataSets>
<DataSet><Name>DataSet1</Name><RowsRead>16</RowsRead><TotalTimeDataRetrieval>642</TotalTimeDataRetrieval>
<ExecuteReaderTime>63</ExecuteReaderTime></DataSet>
<DataSet><Name>DataSet2</Name><RowsRead>3</RowsRead><TotalTimeDataRetrieval>157</TotalTimeDataRetrieval>
<ExecuteReaderTime>60</ExecuteReaderTime></DataSet></DataSets></Connection></Connections></AdditionalInfo>"""
DOC_VERBOSE = """<AdditionalInfo><Connections><Connection><ConnectionOpenTime>127</ConnectionOpenTime>
<DataSource><Name>DataSource1</Name><DataExtension>SQL</DataExtension></DataSource><DataSets><DataSet>
<Name>DataSet1</Name><RowsRead>16</RowsRead><TotalTimeDataRetrieval>655</TotalTimeDataRetrieval>
<QueryPrepareAndExecutionTime>94</QueryPrepareAndExecutionTime><ExecuteReaderTime>33</ExecuteReaderTime>
<DataReaderMappingTime>30</DataReaderMappingTime><DisposeDataReaderTime>1</DisposeDataReaderTime>
</DataSet></DataSets></Connection></Connections></AdditionalInfo>"""


def info(*connections, scal_proc=0):
    conns = "".join(
        f"<Connection><ConnectionOpenTime>{open_ms}</ConnectionOpenTime><DataSets>"
        + "".join(f"<DataSet><Name>{n}</Name><RowsRead>{r}</RowsRead>"
                  f"<TotalTimeDataRetrieval>{ms}</TotalTimeDataRetrieval></DataSet>" for n, r, ms in datasets)
        + "</DataSets></Connection>" for open_ms, datasets in connections)
    return (f"<AdditionalInfo><ScalabilityTime><Pagination>0</Pagination><Processing>{scal_proc}</Processing>"
            f"</ScalabilityTime><Connections>{conns}</Connections></AdditionalInfo>")


def row(path="/Sales/CustomerOrders", start="2026-12-14 09:00:00.000", end="2026-12-14 09:00:02.000",
        data=1000, proc=500, rend=200, exec_id="e-1", source="Live", status="rsSuccess", fmt="RPL",
        action="Render", additional="", params="Region=WEST"):
    return {"InstanceName": "RS01", "ItemPath": path, "UserName": "EXAMPLE\\someone", "ExecutionId": exec_id,
            "RequestType": "Interactive", "Format": fmt, "Parameters": params, "ItemAction": action,
            "TimeStart": start, "TimeEnd": end, "TimeDataRetrieval": data, "TimeProcessing": proc,
            "TimeRendering": rend, "Source": source, "Status": status, "ByteCount": 1000, "RowCount": 10,
            "AdditionalInfo": additional}


class PerfTraceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report_map = json.loads(MAP.read_text(encoding="utf-8"))
        cls.sample = perf_trace.build_result([SAMPLE], cls.report_map)

    def write_csv(self, rows, name="log.csv"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / name
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=COLUMNS)
            w.writeheader()
            w.writerows(rows)
        return path

    def trace(self, rows, report_map="default"):
        return perf_trace.build_result([self.write_csv(rows)],
                                       self.report_map if report_map == "default" else report_map)

    # ------------------------------------------------------------------ reading

    def test_reads_the_documented_additional_info_examples(self):
        std = perf_trace.parse_additional_info(DOC_STANDARD)
        self.assertEqual(std["connections"][0]["open_ms"], 147)
        self.assertEqual([(d["name"], d["rows"], d["ms"]) for d in std["connections"][0]["datasets"]],
                         [("DataSet1", 16, 642), ("DataSet2", 3, 157)])
        self.assertEqual(std["memory_kb"], {"pagination": 0, "processing": 6})
        verbose = perf_trace.parse_additional_info(DOC_VERBOSE)
        conn = verbose["connections"][0]
        self.assertEqual(conn["data_source"], "DataSource1")
        self.assertEqual(conn["datasets"][0]["prepare_execute_ms"], 94)
        self.assertEqual(conn["datasets"][0]["reader_mapping_ms"], 30)
        self.assertEqual(perf_trace.parse_additional_info("NULL")["connections"], [])

    def test_refuses_additional_info_with_a_dtd(self):
        with self.assertRaises(perf_trace.TraceError):
            perf_trace.parse_additional_info('<!DOCTYPE x [<!ENTITY a "b">]><AdditionalInfo/>')
        bad = row(additional='<!DOCTYPE x [<!ENTITY a "b">]><AdditionalInfo/>')
        result = self.trace([bad])
        self.assertEqual(result["summary"]["executions"], 1)
        self.assertTrue(any("DTD" in i["message"] for i in result["issues"]))

    def test_reads_csv_json_and_json_lines_with_loose_column_names(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        loose = {"Item Path": "/Sales/CustomerProfile", "time_start": "2026-12-14T09:00:00.25",
                 "TIMEEND": "2026-12-14T09:00:00.75", "TimeDataRetrieval": "200", "TimeProcessing": "100",
                 "TimeRendering": "100", "Status": "rsSuccess", "ExecutionId": "x"}
        (Path(tmp.name) / "a.json").write_text(json.dumps({"rows": [loose]}), encoding="utf-8")
        (Path(tmp.name) / "b.jsonl").write_text(json.dumps(loose) + "\n", encoding="utf-8")
        for name in ("a.json", "b.jsonl"):
            result = perf_trace.build_result([Path(tmp.name) / name], self.report_map)
            ex = result["executions"][0]
            self.assertEqual((ex["report"], ex["total_ms"], ex["wait_ms"]), ("CustomerProfile", 500, 100))
        (Path(tmp.name) / "c.json").write_text(json.dumps([{"Report": "x"}]), encoding="utf-8")
        with self.assertRaises(perf_trace.TraceError):
            perf_trace.build_result([Path(tmp.name) / "c.json"], self.report_map)

    def test_percentiles_use_nearest_rank(self):
        vals = list(range(1, 101))
        self.assertEqual((perf_trace.pct(vals, 50), perf_trace.pct(vals, 95), perf_trace.pct(vals, 99)),
                         (50, 95, 99))
        self.assertEqual(perf_trace.pct([7], 95), 7)
        self.assertIsNone(perf_trace.pct([], 50))

    # ------------------------------------------------------------------ traces

    def test_attributes_subreport_dataset_runs_through_the_report_map(self):
        additional = info((10, [("dsCustomers", 3, 300)]),
                          (2, [("dsOrderLines", 5, 100), ("dsOrderLines", 7, 120), ("dsOrderLines", 4, 80)]))
        result = self.trace([row(data=612, end="2026-12-14 09:00:01.312", additional=additional)])
        spans = {s["label"]: s for s in result["executions"][0]["spans"]}
        self.assertEqual(spans["dsCustomers"]["start_ms"], 10)
        sub = spans["srOrderLines \u2192 OrderLines"]
        self.assertEqual((sub["instances"], sub["ms"], sub["start_ms"]), (3, 300, 310))
        runs = spans["dsOrderLines \u00d73"]
        self.assertEqual((runs["runs"], runs["run_ms"], runs["max_ms"]), (3, [100, 120, 80], 120))
        self.assertEqual(spans["srShipments \u2192 LineShipments"]["note"], "no runs logged in this execution")
        self.assertIn("inside Processing", spans["srFooter \u2192 ReportFooter"]["note"])
        ds = {d["dataset"]: d for d in result["reports"]["CustomerOrders"]["datasets"]}
        self.assertEqual((ds["dsOrderLines"]["report"], ds["dsOrderLines"]["path"]), ("OrderLines", "srOrderLines"))
        self.assertEqual(ds["dsOrderLines"]["procedure"], "dbo.usp_GetOrderLines")

    def test_splits_wait_data_processing_and_rendering(self):
        result = self.trace([row(data=1000, proc=500, rend=200, end="2026-12-14 09:00:02.300")])
        ex = result["executions"][0]
        self.assertEqual((ex["total_ms"], ex["wait_ms"]), (2300, 600))
        phases = [s for s in ex["spans"] if s["depth"] == 1]
        self.assertEqual([(s["kind"], s["start_ms"], s["ms"]) for s in phases],
                         [("wait", 0, 600), ("data", 600, 1000), ("processing", 1600, 500), ("rendering", 2100, 200)])
        # A row whose timings add up to more than its elapsed time keeps the larger total and no wait.
        short = self.trace([row(data=1000, proc=500, rend=200, end="2026-12-14 09:00:01.000")])["executions"][0]
        self.assertEqual((short["total_ms"], short["wait_ms"]), (1700, 0))

    def test_marks_memory_pressure_inside_processing(self):
        result = self.trace([row(additional=info((1, [("dsCustomers", 1, 50)]), scal_proc=120))])
        scal = [s for s in result["executions"][0]["spans"] if s["kind"] == "scalability"]
        self.assertEqual((scal[0]["ms"], scal[0]["start_ms"]), (120, 1680))

    def test_folds_session_rows_and_shared_dataset_rows_into_the_execution(self):
        rows = [row(exec_id="A", additional=info((1, [("dsCustomers", 1, 50)]))),
                row(exec_id="A", source="Session", data=0, proc=10, rend=90,
                    start="2026-12-14 09:00:30.000", end="2026-12-14 09:00:30.100"),
                row(path="/Shared Datasets/RegionList", exec_id="A", action="Execute", fmt="", source="Cache",
                    data=0, proc=1, rend=0, start="2026-12-14 09:00:00.020", end="2026-12-14 09:00:00.023")]
        result = self.trace(rows)
        self.assertEqual(result["summary"]["executions"], 1)
        ex = result["executions"][0]
        self.assertEqual(len(ex["follow_ups"]), 1)
        shared = [s for s in ex["spans"] if s["kind"] == "shared"]
        self.assertEqual(shared[0]["label"], "dsRegions \u2190 RegionList")
        self.assertEqual(result["shared_datasets"]["RegionList"]["by_source"], {"Cache": 1})

    def test_flags_datasets_and_reports_the_map_does_not_know(self):
        rows = [row(additional=info((1, [("dsSurprise", 1, 40)]))), row(path="/Other/Unknown", exec_id="u")]
        result = self.trace(rows)
        ex = next(e for e in result["executions"] if e["report"] == "CustomerOrders")
        labels = [s["label"] for s in ex["spans"]]
        self.assertIn("dsSurprise (not in the report map)", labels)
        self.assertTrue(any("not in the report map" in i["message"] and i["report"] == "Unknown"
                            for i in result["issues"]))

    def test_without_a_map_every_dataset_belongs_to_the_main_report(self):
        result = self.trace([row(additional=info((1, [("dsCustomers", 1, 50), ("dsOrderLines", 2, 20)])))],
                            report_map=None)
        kinds = {s["label"]: s["kind"] for s in result["executions"][0]["spans"]}
        self.assertEqual((kinds["dsCustomers"], kinds["dsOrderLines"]), ("dataset", "dataset"))
        self.assertTrue(any("no report map" in i["message"] for i in result["issues"]))

    def test_report_filter_keeps_shared_dataset_rows_of_that_report(self):
        result = perf_trace.build_result([SAMPLE], self.report_map, only=["CustomerProfile"])
        self.assertEqual(list(result["reports"]), ["CustomerProfile"])
        self.assertEqual(result["summary"]["shared_dataset_rows"], 0)

    # ------------------------------------------------------------------ the sample

    def test_sample_findings(self):
        kinds = {i["kind"] for i in self.sample["insights"]}
        self.assertTrue({"subreport_per_row", "subreport_never_ran", "rendering_format", "wait_before_execution",
                         "memory_pressure", "dataset_outlier", "errors"} <= kinds)
        never = next(i for i in self.sample["insights"] if i["kind"] == "subreport_never_ran")
        self.assertIn("IncludeReturns", never["message"])
        st = self.sample["reports"]["CustomerOrders"]
        subs = {s["path"]: s["status"] for s in st["subreports"]}
        self.assertEqual(subs, {"srFooter": "no datasets", "srOrderLines": "ran",
                                "srOrderLines/srShipments": "never ran"})
        self.assertEqual(st["drillthroughs"][0]["report"], "CustomerProfile")
        self.assertEqual({r["format"] for r in st["rendering"]}, {"RPL", "PDF", "EXCELOPENXML"})
        self.assertNotIn("user", json.dumps(self.sample["executions"][0]))

    def test_sample_log_is_reproducible(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "log.csv"
        subprocess.run([sys.executable, str(ROOT / "examples" / "perf" / "make_sample_log.py"), str(out)],
                       check=True, capture_output=True)
        self.assertEqual(out.read_bytes(), SAMPLE.read_bytes())

    def test_example_output_matches_the_script(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with redirect_stdout(io.StringIO()):
            code = perf_trace.main([str(SAMPLE), "--map", str(MAP), "--out", tmp.name,
                                    "--format", "all", "--map-url", "../"])
        self.assertEqual(code, 0)
        for name in ("perf-trace.json", "perf-trace.md", "perf-trace.svg"):
            self.assertEqual((Path(tmp.name) / name).read_text(encoding="utf-8"),
                             (GOLDEN / name).read_text(encoding="utf-8"), name)
        page = (Path(tmp.name) / "perf-trace.html").read_text(encoding="utf-8")
        self.assertIn('href="#t-e001"', page)
        self.assertIn('<a href="../">Report map</a>', page)

    def test_maps_reports_on_the_fly_with_the_mapper_skill(self):
        result = perf_trace.build_result([SAMPLE], perf_trace.load_map(None, ROOT / "examples" / "reports"))
        self.assertEqual(result["reports"]["CustomerOrders"]["datasets"][0]["dataset"], "dsOrderLines")

    # ------------------------------------------------------------------ rendering

    def test_escapes_log_content_in_html_svg_and_markdown(self):
        nasty = "<script>alert(1)</script>"
        rows = [row(path=f"/Sales/{nasty}", params="Region=<img src=x onerror=alert(1)>",
                    additional=info((1, [(nasty.replace("<", "&lt;").replace(">", "&gt;"), 1, 50)])))]
        result = self.trace(rows)
        page = perf_trace.render_html(result)
        svg = perf_trace.render_svg(result)
        for text in (page, svg):
            self.assertNotIn("<script>alert", text)
            self.assertNotIn("<img src=x", text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertEqual(page.count("<script>"), 1)
        self.assertIn("\\|", perf_trace.render_markdown(
            self.trace([row(path="/Sales/a|b", exec_id="p")])))

    def test_cli_prints_one_format_and_rejects_missing_files(self):
        out = subprocess.run([sys.executable, str(SCRIPT), str(SAMPLE), "--map", str(MAP), "--format", "md",
                              "--report", "CustomerProfile"], check=True, capture_output=True, text=True).stdout
        self.assertTrue(out.startswith("# SSRS performance traces"))
        self.assertIn("## CustomerProfile", out)
        bad = subprocess.run([sys.executable, str(SCRIPT), "missing.csv"], capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)


if __name__ == "__main__":
    unittest.main()
