"""Behavioral TDD test suite for the zero-dependency Python QA orchestrator and
Web Dashboard.
"""

from __future__ import annotations

import http.client
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import quote


QA_DIR = Path(__file__).resolve().parent
REPO_ROOT = QA_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from qa.db import open_qa_db  # noqa: E402
from qa.qa_runner import (  # noqa: E402
    ALLOWED_SUITES,
    build_pyatspi_full_cmd,
    build_terminal_qterm_cmd,
    discover_offline_test_modules,
    resolve_cmake_gridlock_bin,
    run_qa_orchestrator,
)
from qa.web_dashboard import create_dashboard_server  # noqa: E402


def _http_request(
    port: int, method: str, raw_path: str, json_body: dict | None = None
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        headers: dict[str, str] = {}
        body: bytes | None = None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(body))
        conn.request(method, raw_path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, data
    finally:
        conn.close()


class TestQaOrchestrator(unittest.TestCase):
    """Covers SQLite persistence, CLI dry-run execution, HTTP APIs, SSE streaming,
    and security guards.
    """

    def test_sqlite_schema_persistence_aggregates_and_foreign_keys(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-qa-db-") as tmp:
            db_path = Path(tmp) / "results.db"
            with open_qa_db(db_path) as db:
                run_id = db.create_run(
                    timestamp="2026-12-24T00:00:00Z",
                    git_commit="18ee390",
                    gridlock_bin="../Gridlock/bazel-bin/gridlock",
                    host_os="linux-x86_64",
                )
                self.assertGreater(run_id, 0)

                pass_id = db.insert_test_case(
                    run_id=run_id,
                    suite="validate",
                    name="zero-em-dashes",
                    profile="fast",
                    status="PASS",
                    duration_ms=15,
                    stdout="0 em-dashes",
                    stderr="",
                )
                fail_id = db.insert_test_case(
                    run_id=run_id,
                    suite="gui_e2e",
                    name="test_server_rack",
                    profile="atspi",
                    status="FAIL",
                    duration_ms=320,
                    stdout="launching gridlock",
                    stderr="NoSuchElementError: serverRackDock",
                )
                db.insert_test_case(
                    run_id=run_id,
                    suite="matrix",
                    name="mpich-hydra",
                    profile="mpich-hydra",
                    status="SKIP",
                    duration_ms=2,
                    stdout="MPICH not installed",
                    stderr="",
                )

                db.insert_artifact(fail_id, "screenshot", "run_1/test_server_rack.png")
                db.insert_artifact(fail_id, "video", "run_1/session.webm")
                db.insert_artifact(pass_id, "log", "run_1/validate.log")

                # Foreign-key enforcement must reject orphan test_cases and
                # artifacts
                with self.assertRaises(sqlite3.IntegrityError):
                    db.insert_test_case(
                        run_id=999999,
                        suite="validate",
                        name="orphan",
                        status="PASS",
                    )
                with self.assertRaises(sqlite3.IntegrityError):
                    db.insert_artifact(999999, "screenshot", "orphan.png")

                finalized = db.finalize_run(run_id, duration_ms=337)
                self.assertEqual(finalized["total_passed"], 1)
                self.assertEqual(finalized["total_failed"], 1)
                self.assertEqual(finalized["total_skipped"], 1)
                self.assertEqual(finalized["duration_ms"], 337)

                detail = db.get_run_details(run_id)
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(len(detail["test_cases"]), 3)
                failed_case = next(tc for tc in detail["test_cases"] if tc["id"] == fail_id)
                self.assertEqual(
                    sorted(a["kind"] for a in failed_case["artifacts"]),
                    ["screenshot", "video"],
                )

                metrics = db.get_metrics()
                self.assertEqual(metrics["total_runs"], 1)
                self.assertEqual(metrics["pass_rate"], 50.0)

                db.delete_run(run_id)
                self.assertIsNone(db.get_run_details(run_id))

    def test_cli_runner_dry_run_persists_run_and_logs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-qa-cli-") as tmp:
            db_path = Path(tmp) / "results.db"
            artifacts_dir = Path(tmp) / "artifacts"
            runner = QA_DIR / "qa_runner.py"

            env = dict(os.environ)
            env["CI"] = "true"
            env["GIT_PAGER"] = "cat"
            env["GRIDLOCK_BIN"] = ""
            env["PYTHONDONTWRITEBYTECODE"] = "1"

            proc = subprocess.run(
                [
                    sys.executable,
                    str(runner),
                    "--suite",
                    "all",
                    "--dry-run",
                    "--db",
                    str(db_path),
                    "--artifacts-dir",
                    str(artifacts_dir),
                    "--timeout",
                    "60",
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
                f"qa_runner.py --dry-run failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertRegex(proc.stdout, r"Run ID:\s*[0-9]+")

            with open_qa_db(db_path) as db:
                runs = db.list_runs()
                self.assertEqual(len(runs), 1)
                detail = db.get_run_details(runs[0]["id"])
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail["total_failed"], 0)
                suites = {tc["suite"] for tc in detail["test_cases"]}
                profiles = {tc["profile"] for tc in detail["test_cases"]}
                self.assertTrue({"validate", "matrix", "lua", "gui_e2e"}.issubset(suites))
                self.assertIn("offline:dry-run", profiles)
                for tc in detail["test_cases"]:
                    self.assertIsInstance(tc["stdout"], str)
                    self.assertIsInstance(tc["stderr"], str)

    def test_dashboard_http_api_artifacts_security_and_sse_streaming(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-qa-web-") as tmp:
            tmp_root = Path(tmp)
            db_path = tmp_root / "results.db"
            artifacts_dir = tmp_root / "artifacts"
            run_art_dir = artifacts_dir / "run_1"
            run_art_dir.mkdir(parents=True, exist_ok=True)

            png_bytes = b"\x89PNG\r\n\x1a\n"
            (run_art_dir / "failure.png").write_bytes(png_bytes)
            (tmp_root / "outside_secret.txt").write_text("secret", encoding="utf-8")

            with open_qa_db(db_path) as db:
                seeded_id = db.create_run(
                    timestamp="2026-12-24T00:05:00Z",
                    git_commit="18ee390",
                    gridlock_bin="../Gridlock/bazel-bin/gridlock",
                    host_os="linux-x86_64",
                )
                db.insert_test_case(
                    run_id=seeded_id,
                    suite="validate",
                    name="root-agent-files-sync",
                    profile="fast",
                    status="PASS",
                    duration_ms=10,
                    stdout="PASS",
                    stderr="",
                )
                fail_tc = db.insert_test_case(
                    run_id=seeded_id,
                    suite="gui_e2e",
                    name="test_git_dock",
                    profile="atspi",
                    status="FAIL",
                    duration_ms=250,
                    stdout="opening git dock",
                    stderr="Element gitWorkbenchDock not found",
                )
                db.insert_artifact(fail_tc, "screenshot", "run_1/failure.png")
                db.finalize_run(seeded_id, duration_ms=260)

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
                # 1. GET / HTML UI contract
                status, headers, body = _http_request(port, "GET", "/")
                html = body.decode("utf-8")
                self.assertEqual(status, 200)
                self.assertIn("text/html", headers.get("content-type", ""))
                self.assertIn("EventSource", html)
                self.assertIn("gridlockBinInput", html)
                self.assertIn("profileSelect", html)
                self.assertIn("Stop Run", html)
                self.assertIn("STDOUT", html)
                self.assertIn("STDERR", html)
                self.assertNotRegex(html, r"https?://cdn\.")

                # 2. GET /api/config
                status, _, body = _http_request(port, "GET", "/api/config")
                self.assertEqual(status, 200)
                cfg = json.loads(body.decode("utf-8"))
                self.assertIn("workspace_root", cfg)
                self.assertIn("detected_gridlock_bin", cfg)

                # 3. GET /api/runs and GET /api/runs/<id>
                status, _, body = _http_request(port, "GET", "/api/runs")
                self.assertEqual(status, 200)
                runs_data = json.loads(body.decode("utf-8"))
                self.assertEqual(len(runs_data["runs"]), 1)
                self.assertEqual(runs_data["runs"][0]["total_passed"], 1)
                self.assertEqual(runs_data["runs"][0]["total_failed"], 1)

                status, _, body = _http_request(port, "GET", f"/api/runs/{seeded_id}")
                self.assertEqual(status, 200)
                detail = json.loads(body.decode("utf-8"))
                self.assertEqual(len(detail["test_cases"]), 2)
                failed = next(tc for tc in detail["test_cases"] if tc["status"] == "FAIL")
                self.assertEqual(failed["artifacts"][0]["file_path"], "run_1/failure.png")

                # 4. GET /artifacts/<relpath> serving + traversal rejection
                # (403)
                status, _, body = _http_request(port, "GET", "/artifacts/run_1/failure.png")
                self.assertEqual(status, 200)
                self.assertEqual(body, png_bytes)

                for bad_art in ("/artifacts/../outside_secret.txt", "/artifacts/..%2Foutside_secret.txt"):
                    status, _, _ = _http_request(port, "GET", bad_art)
                    self.assertEqual(status, 403, f"Expected 403 for traversal {bad_art}, got {status}")

                # 5. Strict suite & profile allowlist on POST /api/run and GET
                # /api/run/stream
                status, _, _ = _http_request(port, "POST", "/api/run", {"suite": "bad;id", "dry_run": True})
                self.assertEqual(status, 400)

                status, _, _ = _http_request(
                    port, "POST", "/api/run", {"suite": "matrix", "profile": "../evil;id", "dry_run": True}
                )
                self.assertEqual(status, 400)

                status, _, _ = _http_request(port, "GET", "/api/run/stream?suite=invalid")
                self.assertEqual(status, 400)

                status, _, _ = _http_request(
                    port, "GET", f"/api/run/stream?suite=matrix&profile={quote('../evil;id')}"
                )
                self.assertEqual(status, 400)

                # 6. Live SSE stream on validate dry-run
                status, headers, body = _http_request(
                    port, "GET", "/api/run/stream?suite=validate&dry_run=1"
                )
                self.assertEqual(status, 200)
                self.assertIn("text/event-stream", headers.get("content-type", ""))

                events = []
                for block in body.decode("utf-8").split("\n\n"):
                    block = block.strip()
                    if not block:
                        continue
                    ev_name = "message"
                    data_lines = []
                    for line in block.splitlines():
                        if line.startswith("event:"):
                            ev_name = line[6:].strip()
                        elif line.startswith("data:"):
                            data_lines.append(line[5:].strip())
                    if data_lines:
                        events.append((ev_name, json.loads("\n".join(data_lines))))

                start_events = [d for n, d in events if n == "start"]
                log_events = [d for n, d in events if n == "log"]
                done_events = [d for n, d in events if n == "done"]

                self.assertGreaterEqual(len(start_events), 1)
                self.assertGreaterEqual(len(log_events), 1)
                self.assertEqual(len(done_events), 1)
                self.assertTrue(done_events[0]["ok"])
                self.assertEqual(done_events[0]["exit_code"], 0)
                self.assertIsInstance(done_events[0]["run_id"], int)
                self.assertGreater(done_events[0]["run_id"], 0)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_qa_runner_forwards_prompt_on_fail_flag(self) -> None:
        cmd_default = build_pyatspi_full_cmd(
            REPO_ROOT,
            mode="exhaustive",
            db_path=REPO_ROOT / "qa_results" / "results.db",
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts" / "run_1",
            summary_json=REPO_ROOT / "qa_results" / "artifacts" / "run_1" / "summary.json",
            timeout_sec=120,
            gridlock_bin="../Gridlock/bazel-bin/gridlock",
            dry_run=False,
            prompt_on_fail=False,
        )
        self.assertNotIn("--prompt-on-fail", cmd_default)
        self.assertIn("--mode", cmd_default)
        self.assertIn("exhaustive", cmd_default)

        cmd_prompt = build_pyatspi_full_cmd(
            REPO_ROOT,
            mode="exhaustive",
            db_path=REPO_ROOT / "qa_results" / "results.db",
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts" / "run_1",
            summary_json=REPO_ROOT / "qa_results" / "artifacts" / "run_1" / "summary.json",
            timeout_sec=120,
            gridlock_bin="../Gridlock/bazel-bin/gridlock",
            dry_run=False,
            prompt_on_fail=True,
        )
        self.assertIn("--prompt-on-fail", cmd_prompt)

    def test_terminal_qterm_lane_skips_when_cmake_bin_unset_or_missing(self) -> None:
        cmd = build_terminal_qterm_cmd(REPO_ROOT)
        self.assertEqual(cmd[-1], "e2e.chrome.test_gui_resolutions_and_ocr")
        self.assertEqual(resolve_cmake_gridlock_bin(None, env={}), "")
        self.assertEqual(
            resolve_cmake_gridlock_bin(None, env={"GRIDLOCK_CMAKE_BIN": "/opt/gl"}),
            "/opt/gl",
        )
        self.assertEqual(
            resolve_cmake_gridlock_bin("/custom/gl", env={"GRIDLOCK_CMAKE_BIN": "/opt/gl"}),
            "/custom/gl",
        )

        with tempfile.TemporaryDirectory(prefix="gridlock-qa-qterm-") as tmp:
            db_path = Path(tmp) / "results.db"
            art_dir = Path(tmp) / "artifacts"

            res_unset = run_qa_orchestrator(
                suite="terminal-qterm",
                db_path=db_path,
                artifacts_dir=art_dir,
                cmake_gridlock_bin="",
                dry_run=True,
                repo_root=REPO_ROOT,
            )
            self.assertEqual(res_unset["exit_code"], 0)
            self.assertEqual(res_unset["run"]["total_skipped"], 1)

            res_missing = run_qa_orchestrator(
                suite="terminal-qterm",
                db_path=db_path,
                artifacts_dir=art_dir,
                cmake_gridlock_bin=str(Path(tmp) / "nonexistent_gridlock"),
                dry_run=True,
                repo_root=REPO_ROOT,
            )
            self.assertEqual(res_missing["exit_code"], 0)
            self.assertEqual(res_missing["run"]["total_skipped"], 1)

            with open_qa_db(db_path) as db:
                detail = db.get_run_details(res_missing["run"]["id"])
                self.assertIsNotNone(detail)
                assert detail is not None
                case = detail["test_cases"][0]
                self.assertEqual(case["name"], "terminal-qtermwidget6")
                self.assertEqual(case["status"], "SKIP")
                self.assertIn("GRIDLOCK_CMAKE_BIN", case["stdout"])

    def test_offline_suite_discovery_and_no_db_mode(self) -> None:
        self.assertIn("offline", ALLOWED_SUITES)
        modules = discover_offline_test_modules(REPO_ROOT, include_qa=True)
        e2e_offline = [m for m in modules if m.endswith("_offline")]
        self.assertGreaterEqual(
            len(e2e_offline), 50, f"Expected >= 50 *_offline modules, found {len(e2e_offline)}"
        )
        for req in (
            "e2e.common.test_pyatspi_harness",
            "e2e.common.test_pyatspi_smoke",
            "qa.test_report_gen",
            "qa.test_qa_orchestrator",
        ):
            self.assertIn(req, modules)

        e2e_only = discover_offline_test_modules(REPO_ROOT, include_qa=False)
        self.assertNotIn("qa.test_qa_orchestrator", e2e_only)
        self.assertIn("e2e.common.test_pyatspi_harness", e2e_only)

        with tempfile.TemporaryDirectory(prefix="gridlock-qa-offline-") as tmp:
            db_path = Path(tmp) / "results.db"
            art_dir = Path(tmp) / "artifacts"
            res_db = run_qa_orchestrator(
                suite="offline",
                db_path=db_path,
                artifacts_dir=art_dir,
                dry_run=True,
                repo_root=REPO_ROOT,
            )
            self.assertEqual(res_db["exit_code"], 0)
            self.assertEqual(res_db["run"]["total_failed"], 0)
            self.assertGreaterEqual(res_db["run"]["total_passed"], 1)

            with open_qa_db(db_path) as db:
                detail = db.get_run_details(res_db["run"]["id"])
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail["test_cases"][0]["suite"], "validate")
                self.assertEqual(detail["test_cases"][0]["profile"], "offline:dry-run")

            absent_db = Path(tmp) / "should_not_exist.db"
            res_nodb = run_qa_orchestrator(
                suite="offline",
                db_path=absent_db,
                dry_run=True,
                no_db=True,
                repo_root=REPO_ROOT,
            )
            self.assertEqual(res_nodb["exit_code"], 0)
            self.assertEqual(res_nodb["db_path"], "(disabled via --no-db)")
            self.assertFalse(absent_db.exists())


if __name__ == "__main__":
    unittest.main()
