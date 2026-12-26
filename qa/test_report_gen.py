"""Offline unit and contract tests for qa/report_gen.py and dashboard report
endpoints.
"""

from __future__ import annotations

import csv
import http.client
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


QA_DIR = Path(__file__).resolve().parent
REPO_ROOT = QA_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from qa.db import open_qa_db  # noqa: E402
from qa.report_gen import (  # noqa: E402
    KNOWN_COVERAGE_GAPS,
    SUITE_COVERAGE_DESCRIPTIONS,
    build_repro_command,
    build_run_metrics,
    cluster_failures,
    compute_duration_deltas,
    compute_regression_diff,
    compute_test_stability,
    extract_subtests,
    format_short_case_label,
    generate_csv_report,
    generate_gnuplot_script,
    generate_html_report,
    generate_json_report,
    generate_junit_xml,
    generate_markdown_report,
    get_suite_coverage_info,
    normalize_error_signature,
    render_gnuplot_reports,
    render_svg_donut,
    render_svg_duration_bars,
    render_svg_trend_line,
)
from qa.web_dashboard import create_dashboard_server  # noqa: E402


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


class TestReportGenerator(unittest.TestCase):
    """Covers run metrics, regression diffs, SVG charts, HTML/JSON/CSV/gnuplot
    exports, and HTTP routes.
    """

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

    def test_build_run_metrics_counts_pass_rate_and_empty_edge_cases(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-rep-metrics-") as tmp:
            db_path = Path(tmp) / "results.db"
            # Empty DB must not raise ZeroDivisionError
            with open_qa_db(db_path) as db:
                empty = build_run_metrics(db.conn, None)
                self.assertIsNone(empty["run_id"])
                self.assertEqual(empty["pass_count"], 0)
                self.assertEqual(empty["fail_count"], 0)
                self.assertEqual(empty["skip_count"], 0)
                self.assertEqual(empty["pass_rate"], 0.0)
                self.assertEqual(empty["total_duration_ms"], 0)

                # Run with only SKIP cases (dry-run) must produce
                # pass_rate=None and be excluded from trend
                skip_only_id = db.create_run(timestamp="2026-12-24T00:00:00Z", git_commit="skip1")
                db.insert_test_case(
                    run_id=skip_only_id,
                    suite="matrix",
                    name="intel-mpi",
                    status="SKIP",
                    duration_ms=4,
                )
                db.finalize_run(skip_only_id, duration_ms=4)
                skip_metrics = build_run_metrics(db.conn, skip_only_id)
                self.assertEqual(skip_metrics["pass_count"], 0)
                self.assertEqual(skip_metrics["fail_count"], 0)
                self.assertEqual(skip_metrics["skip_count"], 1)
                self.assertIsNone(skip_metrics["pass_rate"])
                self.assertEqual(skip_metrics["trend"], [])
                self.assertEqual(skip_metrics["excluded_dry_runs"], 1)

                with self.assertRaises(LookupError):
                    build_run_metrics(db.conn, 99999)

            db_path2 = Path(tmp) / "seeded.db"
            _, run2 = self._seed_two_runs(db_path2)
            with open_qa_db(db_path2) as db:
                m = build_run_metrics(db.conn, run2)
                self.assertEqual(m["run_id"], run2)
                self.assertEqual(m["pass_count"], 2)
                self.assertEqual(m["fail_count"], 1)
                self.assertEqual(m["skip_count"], 1)
                self.assertEqual(m["total_duration_ms"], 2575)
                self.assertAlmostEqual(m["pass_rate"], 66.7, places=1)
                self.assertEqual(len(m["trend"]), 2)
                self.assertEqual(len(m["polyglot_summary"]), 3)
                self.assertEqual(len(m["dialog_summary"]), 2)

    def test_compute_regression_diff_detects_regressions_fixed_and_deltas(self) -> None:
        prev_cases = [
            {"suite": "validate", "name": "a", "profile": "", "status": "PASS", "duration_ms": 100},
            {"suite": "gui_e2e", "name": "b", "profile": "p1", "status": "FAIL", "duration_ms": 500},
            {"suite": "matrix", "name": "c", "profile": "p2", "status": "PASS", "duration_ms": 300},
            {"suite": "lua", "name": "removed_one", "profile": "", "status": "PASS", "duration_ms": 50},
        ]
        curr_cases = [
            {"suite": "validate", "name": "a", "profile": "", "status": "PASS", "duration_ms": 110},
            {"suite": "gui_e2e", "name": "b", "profile": "p1", "status": "PASS", "duration_ms": 400},
            {"suite": "matrix", "name": "c", "profile": "p2", "status": "FAIL", "duration_ms": 650},
            {"suite": "matrix", "name": "new_one", "profile": "", "status": "SKIP", "duration_ms": 5},
        ]
        diff = compute_regression_diff(prev_cases, curr_cases)
        self.assertEqual([r["name"] for r in diff["regressions"]], ["c"])
        self.assertEqual(diff["regressions"][0]["duration_delta_ms"], 350)
        self.assertEqual([f["name"] for f in diff["fixed"]], ["b"])
        self.assertEqual(diff["fixed"][0]["duration_delta_ms"], -100)
        self.assertEqual(diff["unchanged_count"], 1)
        self.assertEqual([n["name"] for n in diff["new_cases"]], ["new_one"])
        self.assertEqual([r["name"] for r in diff["removed_cases"]], ["removed_one"])

    def test_svg_renderers_are_valid_and_offline(self) -> None:
        donut = render_svg_donut(10, 2, 3)
        donut_empty = render_svg_donut(0, 0, 0)
        bars = render_svg_duration_bars(
            [
                {"suite": "validate", "name": "fast_one", "status": "PASS", "duration_ms": 50},
                {"suite": "gui_e2e", "name": "slow_<one>", "status": "FAIL", "duration_ms": 3400},
            ]
        )
        bars_empty = render_svg_duration_bars([])
        trend = render_svg_trend_line(
            [
                {"run_id": 1, "pass_rate": 50.0},
                {"run_id": 2, "pass_rate": 75.0},
                {"run_id": 3, "pass_rate": 100.0},
            ]
        )
        trend_empty = render_svg_trend_line([])

        for svg in (donut, donut_empty, bars, bars_empty, trend, trend_empty):
            self.assertIn("<svg", svg)
            self.assertIn("</svg>", svg)
            self.assertNotIn("http://", svg)
            self.assertNotIn("https://", svg)
            self.assertNotIn("cdn", svg.lower())

        # Slowest bar should appear before faster bar and escape angle brackets
        self.assertIn("slow_&lt;one&gt;", bars)
        self.assertLess(bars.index("slow_&lt;one&gt;"), bars.index("fast_one"))
        self.assertIn("<polyline", trend)

    def test_html_json_csv_exports_and_xss_escaping(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-rep-exports-") as tmp:
            db_path = Path(tmp) / "results.db"
            _, run2 = self._seed_two_runs(db_path)
            with open_qa_db(db_path) as db:
                db.insert_test_case(
                    run_id=run2,
                    suite="validate",
                    name="evil_<script>alert(2)</script>_test",
                    status="FAIL",
                    duration_ms=15,
                    stdout="ok",
                    stderr="err",
                )
                db.finalize_run(run2, duration_ms=2590)
                metrics = build_run_metrics(db.conn, run2)

            html_doc = generate_html_report(metrics)
            self.assertIn("<!DOCTYPE html>", html_doc)
            self.assertNotIn("<script>alert(1)</script>", html_doc)
            self.assertNotIn("<script>alert('xss')</script>", html_doc)
            self.assertNotIn("<script>alert(2)</script>", html_doc)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_doc)
            self.assertIn("&lt;script&gt;alert(2)&lt;/script&gt;", html_doc)
            self.assertIn("REGRESSION", html_doc)
            self.assertIn("FIXED", html_doc)
            self.assertIn("Polyglot", html_doc)
            self.assertIn("Dialog", html_doc)
            self.assertNotIn("http://", html_doc)
            self.assertNotIn("https://", html_doc)

            json_doc = generate_json_report(metrics)
            parsed_json = json.loads(json_doc)
            self.assertEqual(parsed_json["run_id"], run2)
            self.assertEqual(parsed_json["fail_count"], 2)
            self.assertGreaterEqual(len(parsed_json["test_cases"]), 5)

            csv_doc = generate_csv_report(metrics)
            rows = list(csv.DictReader(io.StringIO(csv_doc)))
            self.assertEqual(len(rows), len(metrics["test_cases"]))
            self.assertIn("ompi5-pmix", [r["name"] for r in rows])

    def test_gnuplot_script_sanitization_and_rendering(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-rep-gp-") as tmp:
            db_path = Path(tmp) / "results.db"
            out_dir = Path(tmp) / "out"
            _, run2 = self._seed_two_runs(db_path)
            with open_qa_db(db_path) as db:
                db.insert_test_case(
                    run_id=run2,
                    suite="validate",
                    name='bad`id`"quote"\nline2',
                    status="PASS",
                    duration_ms=42,
                )
                db.finalize_run(run2, duration_ms=2617)
                metrics = build_run_metrics(db.conn, run2)

            gp_script = generate_gnuplot_script(metrics, output_prefix=f"report_run_{run2}")
            self.assertIn("$STATUS << EOD", gp_script)
            self.assertIn("$DURATIONS << EOD", gp_script)
            self.assertIn("$TREND << EOD", gp_script)
            self.assertIn("set multiplot", gp_script)
            self.assertNotIn("`id`", gp_script)
            self.assertNotIn("http://", gp_script)
            self.assertNotIn("https://", gp_script)

            # Graceful degradation when gnuplot binary is unavailable
            fallback_res = render_gnuplot_reports(
                metrics, out_dir / "no_gp", gnuplot_bin="/nonexistent/gnuplot-missing"
            )
            self.assertFalse(fallback_res["rendered"])
            self.assertTrue(Path(fallback_res["script_path"]).is_file())
            self.assertEqual(len(fallback_res["data_files"]), 2)
            for df in fallback_res["data_files"]:
                self.assertTrue(Path(df).is_file())

            # Live render when gnuplot is installed on host
            gp_bin = shutil.which("gnuplot")
            if gp_bin:
                live_res = render_gnuplot_reports(metrics, out_dir / "with_gp", gnuplot_bin=gp_bin)
                self.assertTrue(live_res["rendered"], f"gnuplot failed: {live_res.get('error')}")
                png_path = Path(live_res["png_path"])
                self.assertTrue(png_path.is_file())
                self.assertTrue(png_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    def test_dry_run_exclusion_short_labels_and_gnuplot_readability(self) -> None:
        # 1. format_short_case_label strips redundant prefixes without losing
        # unique suffix
        self.assertEqual(format_short_case_label("gui_e2e:test_gui_edge_cases"), "edge_cases")
        self.assertEqual(format_short_case_label("gui_e2e:test_gui_tabs_and_views"), "tabs_and_views")
        self.assertEqual(format_short_case_label("gui_e2e:test_gui_chrome_and_menus"), "chrome_and_menus")
        self.assertEqual(format_short_case_label("matrix:ompi5-pmix"), "ompi5-pmix")
        self.assertEqual(format_short_case_label("validate:zero-em-dashes"), "zero-em-dashes")
        self.assertEqual(format_short_case_label("gui_e2e:pyatspi_smoke"), "pyatspi_smoke")

        # 2. Mixed DB with executed runs + SKIP-only dry-runs excludes dry-runs
        # from trend
        with tempfile.TemporaryDirectory(prefix="gridlock-rep-dryrun-") as tmp:
            db_path = Path(tmp) / "results.db"
            run1, run2 = self._seed_two_runs(db_path)
            with open_qa_db(db_path) as db:
                dry_id = db.create_run(timestamp="2026-12-24T12:00:00Z", git_commit="dry000")
                db.insert_test_case(
                    run_id=dry_id,
                    suite="gui_e2e",
                    name="test_gui_edge_cases",
                    status="SKIP",
                    duration_ms=12,
                )
                db.finalize_run(dry_id, duration_ms=12)

                m_run2 = build_run_metrics(db.conn, run2)
                trend_ids = [t["run_id"] for t in m_run2["trend"]]
                self.assertEqual(trend_ids, [run1, run2])
                self.assertNotIn(dry_id, trend_ids)
                self.assertEqual(m_run2["excluded_dry_runs"], 1)

                # 3. Gnuplot script uses light foreground colors, horizontal
                # bars with %.2fs labels, and suite metadata
                gp_script = generate_gnuplot_script(m_run2, output_prefix=f"report_run_{run2}")
                self.assertIn("1600,950", gp_script)
                self.assertIn("tc rgb '#cbd5e1'", gp_script)
                self.assertIn("with boxxyerror", gp_script)
                self.assertIn("%.2fs", gp_script)
                self.assertIn("Suite:", gp_script)
                self.assertIn("dry-run", gp_script.lower())
                self.assertIn("set border 3", gp_script)

                # 4. SVG trend chart notes excluded dry-runs and never plots
                # SKIP-only runs as 0%
                svg_trend = render_svg_trend_line(
                    m_run2["trend"], excluded_dry_runs=m_run2["excluded_dry_runs"]
                )
                self.assertIn("dry-run", svg_trend.lower())
                self.assertNotIn(f"#{dry_id}", svg_trend)

    def test_cli_generates_all_formats_and_dashboard_endpoints(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-rep-cli-") as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "results.db"
            out_dir = tmp_path / "reports"
            artifacts_dir = tmp_path / "artifacts"
            _, run2 = self._seed_two_runs(db_path)

            env = dict(os.environ)
            env["CI"] = "true"
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(QA_DIR / "report_gen.py"),
                    "--db",
                    str(db_path),
                    "--run-id",
                    str(run2),
                    "--out-dir",
                    str(out_dir),
                    "--format",
                    "all",
                ],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"report_gen.py failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertTrue((out_dir / f"report_run_{run2}.html").is_file())
            self.assertTrue((out_dir / f"report_run_{run2}.json").is_file())
            self.assertTrue((out_dir / f"report_run_{run2}.csv").is_file())
            self.assertTrue((out_dir / f"report_run_{run2}.gp").is_file())
            if shutil.which("gnuplot"):
                self.assertTrue((out_dir / f"report_run_{run2}_gnuplot.png").is_file())

            # Verify dashboard HTTP endpoints /api/metrics and
            # /api/report/<run_id>
            server = create_dashboard_server(
                host="127.0.0.1",
                port=0,
                db_path=db_path,
                artifacts_dir=artifacts_dir,
                workspace_root=REPO_ROOT,
            )
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                status, _, body = _http_get(port, f"/api/metrics?run_id={run2}&limit=10")
                self.assertEqual(status, 200)
                payload = json.loads(body.decode("utf-8"))
                self.assertEqual(payload["metrics"]["run_id"], run2)
                self.assertIn("<svg", payload["svgs"]["donut"])
                self.assertIn("<svg", payload["svgs"]["duration_bars"])
                self.assertIn("<svg", payload["svgs"]["trend_line"])

                status, headers, body = _http_get(port, f"/api/report/{run2}?format=html")
                self.assertEqual(status, 200)
                self.assertIn("text/html", headers.get("content-type", ""))
                self.assertIn("<!DOCTYPE html>", body.decode("utf-8"))

                status, headers, body = _http_get(port, f"/api/report/{run2}?format=json")
                self.assertEqual(status, 200)
                self.assertIn("application/json", headers.get("content-type", ""))
                self.assertEqual(json.loads(body.decode("utf-8"))["run_id"], run2)

                status, headers, body = _http_get(port, f"/api/report/{run2}?format=csv")
                self.assertEqual(status, 200)
                self.assertIn("text/csv", headers.get("content-type", ""))
                self.assertIn("ompi5-pmix", body.decode("utf-8"))

                status, headers, body = _http_get(port, f"/api/report/{run2}?format=gnuplot")
                self.assertEqual(status, 200)
                self.assertIn("text/plain", headers.get("content-type", ""))
                self.assertIn("$STATUS << EOD", body.decode("utf-8"))

                if shutil.which("gnuplot"):
                    status, headers, body = _http_get(port, f"/api/report/{run2}?format=gnuplot_png")
                    self.assertEqual(status, 200)
                    self.assertIn("image/png", headers.get("content-type", ""))
                    self.assertTrue(body.startswith(b"\x89PNG\r\n\x1a\n"))

                status, _, _ = _http_get(port, f"/api/report/{run2}?format=invalid")
                self.assertEqual(status, 400)

                status, _, _ = _http_get(port, "/api/report/99999?format=html")
                self.assertEqual(status, 404)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_error_signature_normalization_and_failure_clustering(self) -> None:
        fake_home = "/".join(["", "home", "alice", "project", "main.c"])
        err_a = (
            "Traceback (most recent call last):\n"
            f'  File "{fake_home}", line 42\n'
            "TimeoutError: 2026-12-24T01:10:00Z waiting for GridLock (pid=10042) at 0x7ffff7fe2740\n"
        )
        err_b = (
            "Traceback (most recent call last):\n"
            f'  File "{fake_home}", line 42\n'
            "TimeoutError: 2026-12-24T02:25:19Z waiting for GridLock (pid=99881) at 0x4012a0\n"
        )
        err_c = "AssertionError: Expected 2 ranks, found 1\n"

        sig_a = normalize_error_signature(err_a)
        sig_b = normalize_error_signature(err_b)
        sig_c = normalize_error_signature(err_c)
        self.assertEqual(sig_a, sig_b)
        self.assertNotEqual(sig_a, sig_c)
        self.assertNotIn("10042", sig_a)
        self.assertNotIn("0x7ffff7fe2740", sig_a)
        self.assertNotIn("2026-12-24", sig_a)

        cases = [
            {"suite": "gui_e2e", "name": "test_a", "status": "FAIL", "stderr": err_a, "stdout": ""},
            {"suite": "gui_e2e", "name": "test_b", "status": "FAIL", "stderr": err_b, "stdout": ""},
            {"suite": "matrix", "name": "test_c", "status": "FAIL", "stderr": err_c, "stdout": ""},
            {"suite": "validate", "name": "test_ok", "status": "PASS", "stderr": "", "stdout": "ok"},
        ]
        clusters = cluster_failures(cases)
        self.assertEqual(len(clusters), 2)
        self.assertEqual(clusters[0]["count"], 2)
        self.assertEqual(sorted(clusters[0]["cases"]), ["test_a", "test_b"])
        self.assertEqual(clusters[1]["count"], 1)
        self.assertEqual(clusters[1]["cases"], ["test_c"])

    def test_stability_flakiness_and_duration_deltas(self) -> None:
        history = [
            # Run 1 (executed)
            {"run_id": 1, "suite": "gui_e2e", "name": "flaky_one", "status": "PASS", "duration_ms": 1000},
            {"run_id": 1, "suite": "gui_e2e", "name": "steady_one", "status": "PASS", "duration_ms": 2000},
            # Run 2 (SKIP-only dry-run: must be ignored for flakiness &
            # baseline!)
            {"run_id": 2, "suite": "gui_e2e", "name": "flaky_one", "status": "SKIP", "duration_ms": 5},
            {"run_id": 2, "suite": "gui_e2e", "name": "steady_one", "status": "SKIP", "duration_ms": 5},
            # Run 3 (executed: flaky_one flips to FAIL)
            {"run_id": 3, "suite": "gui_e2e", "name": "flaky_one", "status": "FAIL", "duration_ms": 1200},
            {"run_id": 3, "suite": "gui_e2e", "name": "steady_one", "status": "PASS", "duration_ms": 2000},
            # Run 4 (executed: flaky_one flips back to PASS)
            {"run_id": 4, "suite": "gui_e2e", "name": "flaky_one", "status": "PASS", "duration_ms": 1100},
            {"run_id": 4, "suite": "gui_e2e", "name": "steady_one", "status": "PASS", "duration_ms": 2000},
        ]
        stability = compute_test_stability(history)
        flaky = stability["gui_e2e:flaky_one"]
        steady = stability["gui_e2e:steady_one"]
        self.assertEqual(flaky["pass_count"], 2)
        self.assertEqual(flaky["fail_count"], 1)
        self.assertEqual(flaky["flip_count"], 2)
        self.assertEqual(flaky["flake_rate"], 100.0)
        self.assertTrue(flaky["is_flaky"])
        self.assertEqual(flaky["badge"], "FLAKY")
        self.assertEqual(steady["flip_count"], 0)
        self.assertEqual(steady["flake_rate"], 0.0)
        self.assertFalse(steady["is_flaky"])

        curr_cases = [
            {"run_id": 5, "suite": "gui_e2e", "name": "flaky_one", "status": "PASS", "duration_ms": 1200},
            {"run_id": 5, "suite": "gui_e2e", "name": "steady_one", "status": "PASS", "duration_ms": 4500},
        ]
        deltas = compute_duration_deltas(curr_cases, history)
        self.assertEqual(deltas["gui_e2e:steady_one"]["baseline_avg_ms"], 2000)
        self.assertEqual(deltas["gui_e2e:steady_one"]["delta_ms"], 2500)
        self.assertTrue(deltas["gui_e2e:steady_one"]["is_slowdown"])
        self.assertFalse(deltas["gui_e2e:flaky_one"]["is_slowdown"])

    def test_repro_command_markdown_junit_triage_html_and_new_http_formats(self) -> None:
        fake_user_gl = "/".join(
            ["", "home", "alice", "Gridlock", "bazel-bin", "gridlock"]
        )
        cmd = build_repro_command("gui_e2e", "test_gui_hpc_execution", fake_user_gl)
        self.assertIn("test_gui_hpc_execution.py", cmd)
        self.assertNotIn("/".join(["", "home", ""]), cmd)

        with tempfile.TemporaryDirectory(prefix="gridlock-rep-sdet-") as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "results.db"
            artifacts_dir = tmp_path / "artifacts"
            _, run2 = self._seed_two_runs(db_path)

            with open_qa_db(db_path) as db:
                # Add a malicious XSS payload inside a failing case to verify
                # triage-first escaping
                db.insert_test_case(
                    run_id=run2,
                    suite="gui_e2e",
                    name="test_gui_<script>alert(9)</script>",
                    profile="atspi",
                    status="FAIL",
                    duration_ms=5200,
                    stdout="running",
                    stderr="AssertionError: bad <script>alert(7)</script> state",
                )
                db.finalize_run(run2, duration_ms=7775)
                metrics = build_run_metrics(db.conn, run2)

            # 1. Markdown team summary
            md_doc = generate_markdown_report(metrics)
            self.assertIn("# GridLock QA Report", md_doc)
            self.assertIn("Failure Clusters", md_doc)
            self.assertIn("Regressions", md_doc)
            self.assertIn("Polyglot", md_doc)
            self.assertIn("Dialog", md_doc)
            self.assertIn("<details>", md_doc)
            self.assertNotIn("/".join(["", "home", ""]), md_doc)

            # 2. JUnit XML validity & counts
            xml_doc = generate_junit_xml(metrics)
            root = ET.fromstring(xml_doc)
            self.assertEqual(root.tag, "testsuites")
            self.assertEqual(int(root.attrib["tests"]), len(metrics["test_cases"]))
            self.assertEqual(int(root.attrib["failures"]), metrics["fail_count"])
            self.assertEqual(int(root.attrib["skipped"]), metrics["skip_count"])
            self.assertGreater(float(root.attrib["time"]), 0.0)
            failures = root.findall(".//failure")
            skipped = root.findall(".//skipped")
            self.assertEqual(len(failures), metrics["fail_count"])
            self.assertEqual(len(skipped), metrics["skip_count"])

            # 3. HTML triage-first ordering and XSS escaping
            html_doc = generate_html_report(metrics)
            self.assertNotIn("<script>alert(9)</script>", html_doc)
            self.assertNotIn("<script>alert(7)</script>", html_doc)
            self.assertIn("Failure Signature Clusters", html_doc)
            self.assertLess(
                html_doc.index("Failure Signature Clusters"),
                html_doc.index("<h2>Test Cases"),
            )

            # 4. Dashboard HTTP endpoints for ?format=md and ?format=junit
            server = create_dashboard_server(
                host="127.0.0.1",
                port=0,
                db_path=db_path,
                artifacts_dir=artifacts_dir,
                workspace_root=REPO_ROOT,
            )
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                status, headers, body = _http_get(port, f"/api/report/{run2}?format=md")
                self.assertEqual(status, 200)
                self.assertIn("text/markdown", headers.get("content-type", ""))
                self.assertIn("# GridLock QA Report", body.decode("utf-8"))

                status, headers, body = _http_get(port, f"/api/report/{run2}?format=junit")
                self.assertEqual(status, 200)
                self.assertIn("xml", headers.get("content-type", ""))
                ET.fromstring(body.decode("utf-8"))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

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


if __name__ == "__main__":
    unittest.main()
