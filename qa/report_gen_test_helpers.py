"""Shared test fixtures and coverage report test mixin for qa/test_report_gen.py."""

from __future__ import annotations

import http.client
import sys
import tempfile
from pathlib import Path


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.db import open_qa_db  # noqa: E402
from qa.report_gen import (  # noqa: E402
    KNOWN_COVERAGE_GAPS,
    SUITE_COVERAGE_DESCRIPTIONS,
    build_run_metrics,
    extract_subtests,
    generate_html_report,
    get_suite_coverage_info,
)


def _http_get(port: int, raw_path: str) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request("GET", raw_path)
        resp = conn.getresponse()
        data = resp.read()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, headers, data
    finally:
        conn.close()


class ReportGenCoverageTestsMixin:
    """Shared database fixture seeder and coverage/subtest report tests."""

    def _seed_two_runs(self, db_path: Path) -> tuple[int, int]:
        polyglot_stdout = (
            "language | target | stopped | disasm | registers | status\n"
            "c | c17_demo | yes | 0x401120 | 16 | PASS\n"
            "cpp | cpp23_demo | yes | 0x401240 | 16 | PASS\n"
            "rust | rust_demo | yes | 0x402000 | 16 | PASS\n"
        )
        dialog_stdout = (
            "dialog_name | opened | controls | closed\n"
            "Preferences | yes | 14 | yes\n"
            "About GridLock | yes | 2 | yes\n"
        )
        with open_qa_db(db_path) as db:
            run1 = db.create_run(
                timestamp="2026-12-23T10:00:00Z",
                git_commit="aaaa111",
                gridlock_bin="../Gridlock/bazel-bin/gridlock",
                host_os="linux-x86_64",
            )
            db.insert_test_case(
                run_id=run1,
                suite="validate",
                name="zero-em-dashes",
                profile="fast",
                status="PASS",
                duration_ms=100,
                stdout="PASS",
                stderr="",
            )
            db.insert_test_case(
                run_id=run1,
                suite="gui_e2e",
                name="test_git_dock",
                profile="atspi",
                status="FAIL",
                duration_ms=1200,
                stdout="opening git dock",
                stderr="timeout",
            )
            db.insert_test_case(
                run_id=run1,
                suite="matrix",
                name="ompi5-pmix",
                profile="ompi5-pmix",
                status="PASS",
                duration_ms=800,
                stdout="PASS",
                stderr="",
            )
            db.finalize_run(run1, duration_ms=2100)

            run2 = db.create_run(
                timestamp="2026-12-24T10:00:00Z",
                git_commit="bbbb222",
                gridlock_bin="../Gridlock/bazel-bin/gridlock",
                host_os="linux-x86_64",
            )
            db.insert_test_case(
                run_id=run2,
                suite="validate",
                name="zero-em-dashes",
                profile="fast",
                status="PASS",
                duration_ms=120,
                stdout="PASS",
                stderr="",
            )
            db.insert_test_case(
                run_id=run2,
                suite="gui_e2e",
                name="test_git_dock",
                profile="atspi",
                status="PASS",
                duration_ms=950,
                stdout=polyglot_stdout + "\n" + dialog_stdout,
                stderr="",
            )
            fail_id = db.insert_test_case(
                run_id=run2,
                suite="matrix",
                name="ompi5-pmix",
                profile="ompi5-pmix",
                status="FAIL",
                duration_ms=1500,
                stdout="stdout <script>alert(1)</script> payload",
                stderr="stderr <script>alert('xss')</script> boom",
            )
            db.insert_test_case(
                run_id=run2,
                suite="matrix",
                name="mpich-hydra",
                profile="mpich-hydra",
                status="SKIP",
                duration_ms=5,
                stdout="not installed",
                stderr="",
            )
            db.insert_artifact(fail_id, "screenshot", "run_2/fail.png")
            db.finalize_run(run2, duration_ms=2575)
            return run1, run2

    def test_extract_subtests_parses_unittest_verbose_statuses_and_ignores_warnings(self) -> None:
        sample_stderr = (
            "test_01_main_toolbar_presence_and_submenus (e2e.test_gui_chrome_and_menus.TestLive) ... ok\n"
            "test_02_bottom_tabs (e2e.test_gui_tabs_and_views.TestLive) ... /usr/lib/python3/pyatspi/action.py:91: DeprecationWarning: deprecated\n"
            "  return Atspi.Action.get_action_name(self.obj, index)\n"
            "FAIL\n"
            "test_03_crash_case (e2e.test_gui_edge_cases.TestLive) ... ERROR\n"
            "test_04_optional_lldb (e2e.test_gui_backend_and_matrix.TestLive) ... skipped 'lldb-dap not installed'\n"
            "\n"
            "======================================================================\n"
            "FAIL: test_02_bottom_tabs (e2e.test_gui_tabs_and_views.TestLive)\n"
            "----------------------------------------------------------------------\n"
            "Traceback (most recent call last):\n"
            "AssertionError: boom\n"
            "Ran 4 tests in 8.120s\n"
            "FAILED (failures=1, errors=1, skipped=1)\n"
        )
        parsed = extract_subtests(sample_stderr)
        self.assertEqual(
            parsed,
            [
                {"name": "test_01_main_toolbar_presence_and_submenus", "status": "ok"},
                {"name": "test_02_bottom_tabs", "status": "FAIL"},
                {"name": "test_03_crash_case", "status": "ERROR"},
                {"name": "test_04_optional_lldb", "status": "SKIP"},
            ],
        )
        self.assertEqual(extract_subtests(""), [])

    def test_suite_coverage_registry_and_fallback(self) -> None:
        self.assertGreaterEqual(len(SUITE_COVERAGE_DESCRIPTIONS), 20)
        self.assertGreaterEqual(len(KNOWN_COVERAGE_GAPS), 4)

        for key in (
            "test_gui_chrome_and_menus",
            "test_gui_hpc_execution",
            "test_gui_themes",
            "test_gui_caliper_reports",
            "test_gui_config_autoreload",
            "gui_e2e:test_gui_execution_center",
        ):
            info = get_suite_coverage_info(key)
            self.assertTrue(info["category"])
            self.assertTrue(info["summary"])
            self.assertGreaterEqual(len(info["assertions"]), 2)
            self.assertNotIn("No coverage description registered", info["summary"])

        fallback = get_suite_coverage_info("custom_unknown_suite_xyz")
        self.assertEqual(fallback["summary"], "No coverage description registered")
        self.assertEqual(fallback["assertions"], [])

    def test_html_report_renders_coverage_breakdown_subtests_gaps_and_escapes_xss(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-rep-cov-") as tmp:
            db_path = Path(tmp) / "results.db"
            with open_qa_db(db_path) as db:
                rid = db.create_run(
                    timestamp="2026-12-24T19:00:00Z",
                    git_commit="cccc333",
                    gridlock_bin="../Gridlock/bazel-bin/gridlock",
                    host_os="linux-x86_64",
                )
                db.insert_test_case(
                    run_id=rid,
                    suite="gui_e2e",
                    name="test_gui_chrome_and_menus",
                    profile="pyatspi-exhaustive",
                    status="PASS",
                    duration_ms=6100,
                    stdout="ok",
                    stderr=(
                        "test_01_main_toolbar (e2e.test_gui_chrome_and_menus.T) ... ok\n"
                        "test_02_<script>alert('subxss')</script> (e2e.test_gui_chrome_and_menus.T) ... FAIL\n"
                    ),
                )
                db.insert_test_case(
                    run_id=rid,
                    suite="gui_e2e",
                    name="test_gui_caliper_reports",
                    profile="pyatspi-exhaustive",
                    status="PASS",
                    duration_ms=13000,
                    stdout="ok",
                    stderr="test_valid_flamegraph_timeline_compare (e2e.test_gui_caliper_reports.T) ... ok\n",
                )
                db.finalize_run(rid, duration_ms=19100)
                metrics = build_run_metrics(db.conn, rid)

            html_doc = generate_html_report(metrics)
            self.assertIn("Test Coverage Breakdown", html_doc)
            self.assertIn("Known Coverage Gaps", html_doc)
            self.assertIn("What It Tests", html_doc)
            self.assertIn("test_01_main_toolbar", html_doc)
            self.assertIn("test_valid_flamegraph_timeline_compare", html_doc)
            self.assertNotIn("<script>alert('subxss')</script>", html_doc)
            self.assertIn("&lt;script&gt;alert(&#x27;subxss&#x27;)&lt;/script&gt;", html_doc)
            self.assertNotIn("http://", html_doc)
            self.assertNotIn("https://", html_doc)
