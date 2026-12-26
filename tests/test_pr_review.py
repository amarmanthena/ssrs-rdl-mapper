import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "ssrs-pr-review" / "scripts"
CLI = SCRIPTS / "pr_review.py"
REPORTS = ROOT / "examples" / "reports"
SAMPLE = ROOT / "examples" / "pr-review"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SAMPLE))

import make_sample_pr  # noqa: E402
import post_comment  # noqa: E402
import pr_review as pr  # noqa: E402

GIT = shutil.which("git")


def edit(folder: Path, name: str, old: str, new: str):
    path = folder / name
    text = path.read_text(encoding="utf-8")
    assert old in text, (name, old)
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def run_review(base: Path, head: Path, prefix="") -> dict:
    return pr.review(pr.build_map(base), pr.build_map(head), base, head, prefix)


class SamplePullRequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.head = make_sample_pr.make(Path(cls.tmp.name) / "head")
        cls.rv = run_review(REPORTS, cls.head, "examples/reports/")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_example_output_matches(self):
        md = pr.render_markdown(self.rv)
        data = json.dumps(self.rv, indent=2, ensure_ascii=False) + "\n"
        self.assertEqual(md, (SAMPLE / "output" / "review.md").read_text(encoding="utf-8"))
        self.assertEqual(data, (SAMPLE / "output" / "review.json").read_text(encoding="utf-8"))
        self.assertNotIn(self.tmp.name, data)

    def test_new_and_fixed_problems(self):
        s = self.rv["summary"]
        self.assertEqual(s["reports_changed"], 3)
        self.assertEqual(s["new_wiring"]["error"], 1)
        self.assertIn("AsOfDate", self.rv["new_issues"][0]["message"])
        self.assertEqual(s["fixed_wiring"], 1)
        self.assertIn("IncludeReturns", self.rv["fixed_issues"][0]["message"])
        self.assertEqual([(f["rule"], f["severity"]) for f in self.rv["new_findings"]], [("pii-column", "medium")])

    def test_semantic_changes(self):
        by = {r["report"]: r for r in self.rv["reports"]}
        kinds = {c["kind"] for c in by["CustomerOrders"]["changes"]}
        self.assertTrue({"query_changed", "fields_added", "tables_added"} <= kinds)
        tables = next(c for c in by["CustomerOrders"]["changes"] if c["kind"] == "tables_added")
        self.assertIn("dbo.CustomerContacts", tables["text"])
        q = next(c for c in by["CustomerOrders"]["changes"] if c["kind"] == "query_changed")
        self.assertIn("+LEFT JOIN dbo.CustomerContacts AS cc ON cc.CustomerID = c.CustomerID", q["sql_diff"])
        p = by["CustomerProfile"]["changes"][0]
        self.assertEqual((p["kind"], p["severity"]), ("parameter_added", "warning"))
        self.assertIn("CustomerOrders", p["text"])
        self.assertEqual(by["OrderLines"]["contained_in"], ["CustomerOrders"])
        self.assertEqual(by["OrderLines"]["changes"][0]["kind"], "link_parameter_added")

    def test_fail_levels(self):
        self.assertEqual(pr.exit_code(self.rv, "error", None), 1)
        self.assertEqual(pr.exit_code(self.rv, "warning", None), 1)
        self.assertEqual(pr.exit_code(self.rv, None, "critical"), 0)
        self.assertEqual(pr.exit_code(self.rv, None, "high"), 0)
        self.assertEqual(pr.exit_code(self.rv, None, "medium"), 1)
        self.assertEqual(pr.exit_code(self.rv, None, None), 0)

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as out:
            proc = subprocess.run([sys.executable, "-I", str(CLI), "--base", str(REPORTS), "--head", str(self.head),
                                   "--out", out, "--fail-on-security", "medium"], capture_output=True, text=True,
                                  timeout=60)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertTrue((Path(out) / "review.md").read_text(encoding="utf-8").startswith(pr.MARKER))
        proc = subprocess.run([sys.executable, str(CLI), "--base", str(REPORTS)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)


class ChangeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.head = Path(self._tmp.name) / "head"
        shutil.copytree(REPORTS, self.head)

    def tearDown(self):
        self._tmp.cleanup()

    def test_no_change_is_clean(self):
        rv = run_review(REPORTS, self.head)
        self.assertEqual(rv["reports"], [])
        self.assertIn(":white_check_mark:", pr.render_markdown(rv))
        self.assertEqual(pr.exit_code(rv, "info", "info"), 0)

    def test_removed_field_parameter_and_password(self):
        edit(self.head, "OrderLines.rdl",
             '        <Field Name="ProductName"><DataField>ProductName</DataField><rd:TypeName>System.String</rd:TypeName></Field>\n', "")
        edit(self.head, "LineShipments.rdl", '<ReportParameter Name="LineNumber">', '<ReportParameter Name="LineNo">')
        edit(self.head, "CustomerProfile.rdl", "<DataSourceReference>/Data Sources/SalesDW</DataSourceReference>",
             "<ConnectionProperties><DataProvider>SQL</DataProvider><ConnectString>Data Source=db;"
             "User ID=sa;Password=hunter2</ConnectString></ConnectionProperties>")
        rv = run_review(REPORTS, self.head)
        by = {r["report"]: r for r in rv["reports"]}
        removed = next(c for c in by["OrderLines"]["changes"] if c["kind"] == "fields_removed")
        self.assertEqual(removed["severity"], "warning")
        kinds = {c["kind"] for c in by["LineShipments"]["changes"]}
        self.assertTrue({"parameter_added", "parameter_removed"} <= kinds)
        self.assertTrue(any("LineNumber" in i["message"] and i["report"] == "OrderLines" for i in rv["new_issues"]))
        self.assertIn("CustomerOrders", rv["summary"]["retest"])
        self.assertEqual(rv["summary"]["new_security"]["critical"], 1)
        text = pr.render_markdown(rv) + json.dumps(rv)
        self.assertNotIn("hunter2", text)
        self.assertEqual(pr.exit_code(rv, None, "critical"), 1)

    def test_comment_is_safe_against_report_content(self):
        edit(self.head, "LineShipments.rdl", "-- shipments for one order line",
             "-- ping @everyone and @octo-org/team &lt;img src=x onerror=alert(1)&gt; ``` | x |")
        edit(self.head, "CustomerOrders.rdl", '<Field Name="Region"><DataField>Region</DataField>',
             '<Field Name="Region"><DataField>Region</DataField></Field><Field Name="@admin|&lt;b&gt;"><DataField>x</DataField>')
        md = pr.render_markdown(run_review(REPORTS, self.head))
        outside = re.sub(r"(`{3,})diff\n.*?\n\1(?=\n)", "", md, flags=re.S)
        self.assertNotIn("@everyone", outside)
        self.assertNotIn("<img", outside)  # inside a code fence it is shown, not rendered
        self.assertIn("````diff", md)  # the fence is longer than the backticks inside
        self.assertNotRegex(outside, r"(?<![`\u200b])@admin")

    def test_unreadable_file_is_not_called_removed(self):
        edit(self.head, "LineShipments.rdl", "-- shipments for one order line", "<broken")
        rv = run_review(REPORTS, self.head)
        entry = next(r for r in rv["reports"] if r["report"] == "LineShipments")
        self.assertEqual(entry["status"], "unreadable")
        self.assertIn("no longer parses", entry["changes"][0]["text"])

    def test_shared_dataset_change_lists_its_users(self):
        edit(self.head, "shared/RegionList.rsd", "</CommandText>", " WHERE IsActive = 1</CommandText>")
        rv = run_review(REPORTS, self.head)
        self.assertEqual(rv["shared"][0]["name"], "RegionList")
        self.assertIn("CustomerOrders", rv["shared"][0]["text"])
        # the shared query is resolved into the report, so CustomerOrders shows as changed itself
        self.assertIn("CustomerOrders", [r["report"] for r in rv["reports"]])
        self.assertTrue(rv["shared"][0]["sql_diff"])

    def test_added_and_removed_reports(self):
        (self.head / "ReportFooter.rdl").unlink()
        shutil.copy(REPORTS / "CustomerProfile.rdl", self.head / "CustomerProfile2.rdl")
        rv = run_review(REPORTS, self.head)
        status = {r["report"]: r["status"] for r in rv["reports"]}
        self.assertEqual(status["CustomerProfile2"], "added")
        self.assertEqual(status["ReportFooter"], "removed")
        self.assertTrue(any("ReportFooter" in i["message"] for i in rv["new_issues"]))

    def test_empty_sides(self):
        empty = Path(self._tmp.name) / "empty"
        empty.mkdir()
        rv = run_review(empty, self.head)
        self.assertEqual(rv["summary"]["reports_added"], 5)
        rv = run_review(self.head, empty)
        self.assertEqual(rv["summary"]["reports_removed"], 5)

    def test_long_comment_is_cut(self):
        rv = run_review(REPORTS, self.head)
        rv["reports"] = [{"report": f"R{i}", "file": f"R{i}.rdl", "status": "changed", "contained_in": [],
                          "changes": [{"kind": "x", "severity": "info", "text": "x" * 500}]} for i in range(200)]
        md = pr.render_markdown(rv)
        self.assertLessEqual(len(md), pr.MAX_COMMENT + 200)
        self.assertIn("cut to fit", md)


@unittest.skipUnless(GIT, "git is not installed")
class GitTests(unittest.TestCase):
    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        (self.repo / "reports").mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "test")
        for f in REPORTS.rglob("*"):
            if f.is_file():
                dest = self.repo / "reports" / f.relative_to(REPORTS)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(f, dest)
        (self.repo / "README.md").write_text("x\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")
        self.git("checkout", "-qb", "feature")
        head = make_sample_pr.make(Path(self._tmp.name) / "head")
        shutil.rmtree(self.repo / "reports")
        shutil.copytree(head, self.repo / "reports")
        self.git("mv", "reports/ReportFooter.rdl", "reports/PageFooter.rdl")
        edit(self.repo / "reports", "CustomerOrders.rdl", "/Shared/ReportFooter", "/Shared/PageFooter")
        edit(self.repo / "reports", "LineShipments.rdl", "  <DataSources>", "   <DataSources>")
        self.git("add", "-A")
        self.git("commit", "-qm", "head")
        self.git("checkout", "-q", "main")
        (self.repo / "README.md").write_text("main moved on\n")
        self.git("commit", "-qam", "main moves on")

    def tearDown(self):
        self._tmp.cleanup()

    def test_review_two_commits(self):
        with tempfile.TemporaryDirectory() as out:
            proc = subprocess.run([sys.executable, str(CLI), "--git", "main", "feature", "--repo", str(self.repo),
                                   "--path", "reports", "--out", out], capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            rv = json.loads((Path(out) / "review.json").read_text(encoding="utf-8"))
        status = {r["report"]: r["status"] for r in rv["reports"]}
        self.assertEqual(status["PageFooter"], "renamed")
        self.assertNotIn("ReportFooter", status)
        self.assertEqual(rv["summary"]["new_wiring"]["error"], 1)
        self.assertEqual(rv["no_semantic_change"], ["reports/LineShipments.rdl"])
        self.assertTrue(all(r["file"].startswith("reports/") for r in rv["reports"]))
        self.assertIn("R", {f["status"] for f in rv["files"]})

    def test_bad_ref(self):
        proc = subprocess.run([sys.executable, str(CLI), "--git", "main", "nope", "--repo", str(self.repo)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error:", proc.stderr)


class PostCommentTests(unittest.TestCase):
    def fake(self, existing):
        calls = []

        def request(method, url, token, body=None):
            calls.append((method, url, body))
            if method == "GET":
                page = int(url.rsplit("page=", 1)[1])
                return 200, existing[(page - 1) * 100: page * 100]
            return 200, {"html_url": "https://github.com/o/r/pull/7#issuecomment-1"}
        return request, calls

    def test_updates_the_existing_comment_across_pages(self):
        existing = [{"id": i, "body": "hello"} for i in range(100)] + [{"id": 555, "body": pr.MARKER + "\nold"}]
        request, calls = self.fake(existing)
        action, url = post_comment.upsert("https://api.github.com", "o/r", 7, "new", "t", request)
        self.assertEqual(action, "updated")
        self.assertEqual(calls[-1][0], "PATCH")
        self.assertTrue(calls[-1][1].endswith("/issues/comments/555"))
        self.assertEqual(len([c for c in calls if c[0] == "GET"]), 2)

    def test_creates_when_missing(self):
        request, calls = self.fake([{"id": 1, "body": "quoting " + pr.MARKER}])
        action, _ = post_comment.upsert("https://api.github.com", "o/r", 7, "new", "t", request)
        self.assertEqual(action, "created")
        self.assertEqual(calls[-1][0], "POST")

    def test_refused_post_is_a_warning(self):
        def refuse(method, url, token, body=None):
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
        with tempfile.TemporaryDirectory() as tmp:
            body = Path(tmp) / "review.md"
            body.write_text("review\n", encoding="utf-8")
            env = dict(post_comment.os.environ, GITHUB_TOKEN="t")
            old = post_comment.os.environ
            post_comment.os.environ = env
            try:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    code = post_comment.main(["--repo", "o/r", "--pr", "7", "--body", str(body)], request=refuse)
            finally:
                post_comment.os.environ = old
        self.assertEqual(code, 0)
        self.assertIn("::warning::", buf.getvalue())
        self.assertIn("forks", buf.getvalue())


class ActionTests(unittest.TestCase):
    def test_inputs_never_reach_shell_scripts_directly(self):
        lines = (ROOT / "action.yml").read_text(encoding="utf-8").splitlines()
        in_run, indent = False, 0
        for line in lines:
            stripped = line.lstrip()
            if in_run and stripped and len(line) - len(stripped) <= indent:
                in_run = False
            if stripped.startswith("run:"):
                in_run, indent = True, len(line) - len(stripped)
                self.assertNotIn("${{", stripped)
                continue
            if in_run:
                self.assertNotIn("${{", line, line)

    def test_action_runs_the_reviewer(self):
        text = (ROOT / "action.yml").read_text(encoding="utf-8")
        self.assertIn("using: composite", text)
        self.assertIn("skills/ssrs-pr-review/scripts", text)
        wf = (ROOT / ".github" / "workflows" / "rdl-review.yml").read_text(encoding="utf-8")
        self.assertIn("uses: ./", wf)
        self.assertIn("pull-requests: write", wf)
        self.assertNotIn("pull_request_target", wf)


if __name__ == "__main__":
    unittest.main()
