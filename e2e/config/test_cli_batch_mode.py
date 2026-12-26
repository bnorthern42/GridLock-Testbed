"""Headless CLI --batch (SARIF/JUnit/JSON) and --batch-script Lua verification
suite.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


def _read_payload_text(path_or_text: str | Path) -> str:
    if isinstance(path_or_text, Path):
        return path_or_text.read_text(encoding="utf-8")
    return str(path_or_text)


def validate_sarif_report(path_or_text: str | Path) -> dict[str, Any]:
    """Validate SARIF 2.1.0 report JSON schema (version, runs, tool driver,
    invocations, results).
    """
    try:
        raw = _read_payload_text(path_or_text)
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"invalid JSON: {exc}"}

    if not isinstance(data, dict):
        return {"ok": False, "error": "SARIF root must be a JSON object"}
    version = data.get("version")
    if version != "2.1.0":
        return {"ok": False, "error": f"expected SARIF version '2.1.0', got {version!r}"}
    runs = data.get("runs")
    if not isinstance(runs, list) or len(runs) == 0:
        return {"ok": False, "error": "SARIF 'runs' must be a non-empty array"}

    driver_names: list[str] = []
    result_count = 0
    for idx, run in enumerate(runs):
        if not isinstance(run, dict):
            return {"ok": False, "error": f"SARIF runs[{idx}] must be an object"}
        tool = run.get("tool")
        driver = tool.get("driver") if isinstance(tool, dict) else None
        if not isinstance(driver, dict) or not str(driver.get("name", "")).strip():
            return {"ok": False, "error": f"SARIF runs[{idx}].tool.driver.name missing"}
        driver_names.append(str(driver["name"]).strip())
        results = run.get("results")
        if not isinstance(results, list):
            return {"ok": False, "error": f"SARIF runs[{idx}].results must be a list"}
        result_count += len(results)

    return {
        "ok": True,
        "version": version,
        "run_count": len(runs),
        "drivers": driver_names,
        "result_count": result_count,
        "data": data,
    }


def validate_junit_report(path_or_text: str | Path) -> dict[str, Any]:
    """Validate JUnit XML report schema (testsuites/testsuite/testcase parseable
    via ElementTree).
    """
    try:
        raw = _read_payload_text(path_or_text)
        root = ET.fromstring(raw)
    except (OSError, ET.ParseError) as exc:
        return {"ok": False, "error": f"invalid XML: {exc}"}

    if root.tag not in ("testsuites", "testsuite"):
        return {"ok": False, "error": f"expected root <testsuites> or <testsuite>, got <{root.tag}>"}

    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    if not suites:
        return {"ok": False, "error": "JUnit XML contains zero <testsuite> elements"}

    case_names: list[str] = []
    failures = 0
    errors = 0
    for suite in suites:
        for tc in suite.findall("testcase"):
            name = (tc.attrib.get("name") or "").strip()
            if not name:
                return {"ok": False, "error": "JUnit <testcase> missing non-empty name attribute"}
            case_names.append(name)
            failures += len(tc.findall("failure"))
            errors += len(tc.findall("error"))

    if not case_names:
        return {"ok": False, "error": "JUnit XML contains zero <testcase> elements"}

    return {
        "ok": True,
        "root_tag": root.tag,
        "suite_count": len(suites),
        "testcase_count": len(case_names),
        "testcase_names": case_names,
        "failures": failures,
        "errors": errors,
    }


def validate_gridlock_json_report(path_or_text: str | Path) -> dict[str, Any]:
    """Validate GridLock batch JSON 1.0 schema with non-empty check/eventpoint
    results.
    """
    try:
        raw = _read_payload_text(path_or_text)
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"invalid JSON: {exc}"}

    if not isinstance(data, dict):
        return {"ok": False, "error": "JSON report root must be an object"}
    schema_ver = data.get("schema_version")
    if schema_ver != "1.0":
        return {"ok": False, "error": f"expected schema_version '1.0', got {schema_ver!r}"}
    if not str(data.get("tool", "")).strip():
        return {"ok": False, "error": "missing non-empty 'tool' field"}
    if not str(data.get("target", "")).strip():
        return {"ok": False, "error": "missing non-empty 'target' field"}
    if not str(data.get("status", "")).strip():
        return {"ok": False, "error": "missing non-empty 'status' field"}

    checks = data.get("checks")
    check_statuses = data.get("check_statuses")
    pipeline_events = data.get("pipeline_events")
    summary = data.get("summary")
    findings = data.get("findings")
    if not isinstance(checks, list) or not isinstance(check_statuses, dict):
        return {"ok": False, "error": "expected 'checks' list and 'check_statuses' object"}
    if not isinstance(pipeline_events, list) or not isinstance(findings, list) or not isinstance(summary, dict):
        return {"ok": False, "error": "expected 'pipeline_events' list, 'findings' list, and 'summary' object"}
    if len(checks) == 0 and len(check_statuses) == 0 and len(pipeline_events) == 0:
        return {"ok": False, "error": "expected non-empty check or eventpoint results"}

    return {
        "ok": True,
        "schema_version": schema_ver,
        "status": str(data["status"]),
        "check_count": max(len(checks), len(check_statuses)),
        "pipeline_event_count": len(pipeline_events),
        "finding_count": len(findings),
        "data": data,
    }


def inspect_batch_smoke_lua_contract(lua_source: str) -> dict[str, Any]:
    """Verify batch_smoke.lua uses BatchLuaRunner batch/ctx APIs and fails when
    batch table is absent.
    """
    required_patterns = (
        r'type\s*\(\s*batch\s*\)\s*~=\s*"table"',
        r"\bbatch\.launch\s*\(",
        r"\bbatch\.on_break\s*\(",
        r"\bbatch\.run\s*\(",
        r"\bctx:eval\s*\(",
        r"\bctx:backtrace\s*\(",
        r"\bctx:registers\s*\(",
        r"\berror\s*\(",
    )
    forbidden_patterns = (
        r"\bfile_exists\s*\(",
        r"\bio\.open\s*\(",
        r"\bos\.getenv\s*\(",
        r"\bos\.exit\s*\(",
    )
    missing = [pat for pat in required_patterns if not re.search(pat, lua_source)]
    forbidden_hits = [pat for pat in forbidden_patterns if re.search(pat, lua_source)]
    return {
        "ok": (not missing) and (not forbidden_hits),
        "missing": missing,
        "forbidden_hits": forbidden_hits,
    }


def write_canonical_batch_pipeline_toml(
    out_path: Path,
    symbol: str = "main",
) -> Path:
    """Write a canonical schema_version = 1 [[event_points]] TOML preset for
    --batch verification.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    esc_sym = symbol.replace("\\", "\\\\").replace('"', '\\"')
    content = (
        "schema_version = 1\n"
        'preset_name = "e2e_cli_batch_smoke"\n\n'
        "[[event_points]]\n"
        "id = 1\n"
        'display_code = "EP1"\n'
        'type = "symbolic_breakpoint"\n'
        f'symbol = "{esc_sym}"\n'
        f'target = "{esc_sym}"\n'
        "enabled = true\n"
    )
    out_path.write_text(content, encoding="utf-8")
    return out_path


class TestCliBatchSchemaValidatorsOffline(unittest.TestCase):
    """Offline unit tests verifying SARIF/JUnit/JSON validators and
    batch_smoke.lua contract.
    """

    def test_validate_sarif_accepts_valid_and_rejects_malformed(self) -> None:
        valid_sarif = json.dumps(
            {
                "version": "2.1.0",
                "runs": [
                    {
                        "tool": {"driver": {"name": "GridLock", "version": "0.18.1", "rules": []}},
                        "invocations": [{"executionSuccessful": True, "exitCode": 0}],
                        "results": [],
                        "properties": {"status": "passed", "checks": ["deadlock", "mpi"]},
                    }
                ],
            }
        )
        res = validate_sarif_report(valid_sarif)
        self.assertTrue(res["ok"])
        self.assertEqual(res["version"], "2.1.0")
        self.assertEqual(res["run_count"], 1)

        for bad in (
            "not-json{",
            json.dumps({"version": "1.0.0", "runs": []}),
            json.dumps({"version": "2.1.0", "runs": []}),
            json.dumps({"version": "2.1.0", "runs": [{"results": []}]}),
        ):
            bad_res = validate_sarif_report(bad)
            self.assertFalse(bad_res["ok"], f"Expected SARIF validator to reject: {bad!r}")

    def test_validate_junit_accepts_valid_and_rejects_malformed(self) -> None:
        valid_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<testsuites name="GridLock Batch Verification" tests="2" failures="0" errors="0">\n'
            '  <testsuite name="GridLock.c17_demo" tests="2" failures="0" errors="0">\n'
            '    <testcase name="execution" classname="GridLock.c17_demo"/>\n'
            '    <testcase name="deadlock" classname="GridLock.c17_demo"/>\n'
            "  </testsuite>\n"
            "</testsuites>\n"
        )
        res = validate_junit_report(valid_xml)
        self.assertTrue(res["ok"])
        self.assertEqual(res["testcase_count"], 2)

        for bad in (
            "<not-xml",
            "<root><child/></root>",
            '<testsuites name="empty"></testsuites>',
        ):
            bad_res = validate_junit_report(bad)
            self.assertFalse(bad_res["ok"], f"Expected JUnit validator to reject: {bad!r}")

    def test_validate_gridlock_json_accepts_valid_and_rejects_malformed(self) -> None:
        valid_json = json.dumps(
            {
                "schema_version": "1.0",
                "tool": "GridLock",
                "target": "build/bin/c17_demo",
                "checks": ["deadlock", "mpi"],
                "check_statuses": {"deadlock": "passed", "mpi": "passed", "pipeline": "passed"},
                "status": "passed",
                "summary": {"total_findings": 0, "pipeline_events": 1, "pipeline_hits": 1},
                "findings": [],
                "pipeline_events": [{"display_code": "EP1", "hit_count": 1}],
            }
        )
        res = validate_gridlock_json_report(valid_json)
        self.assertTrue(res["ok"])
        self.assertEqual(res["schema_version"], "1.0")
        self.assertGreater(res["check_count"], 0)

        for bad in (
            "{bad",
            json.dumps({"schema_version": "2.0", "checks": ["mpi"]}),
            json.dumps(
                {
                    "schema_version": "1.0",
                    "tool": "GridLock",
                    "target": "c17_demo",
                    "status": "passed",
                    "checks": [],
                    "check_statuses": {},
                    "pipeline_events": [],
                    "findings": [],
                    "summary": {},
                }
            ),
        ):
            bad_res = validate_gridlock_json_report(bad)
            self.assertFalse(bad_res["ok"], f"Expected JSON 1.0 validator to reject: {bad!r}")

    def test_repo_batch_smoke_lua_uses_batch_ctx_apis_without_file_exists_fallback(self) -> None:
        lua_path = REPO_ROOT / ".gridlock" / "batch_smoke.lua"
        lua_text = lua_path.read_text(encoding="utf-8")
        res = inspect_batch_smoke_lua_contract(lua_text)
        self.assertTrue(res["ok"], f"batch_smoke.lua failed contract: {res}")

        # If standalone lua interpreter is installed, verify running without
        # `batch` fails explicitly.
        lua_bin = shutil.which("lua") or shutil.which("luajit")
        if lua_bin:
            proc = subprocess.run(
                [lua_bin, str(lua_path)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                shell=False,
                timeout=10,
                check=False,
            )
            combined = f"{proc.stdout}\n{proc.stderr}"
            self.assertNotEqual(
                proc.returncode,
                0,
                f"Standalone {lua_bin} without batch table must fail non-zero, got rc=0: {combined!r}",
            )
            self.assertNotIn("BATCH_SMOKE_RESULT: PASS", combined)
            self.assertIn("BATCH_SMOKE_RESULT: FAIL", combined)


class TestCliBatchModeLive(unittest.TestCase):
    """Live headless CLI tests for gridlock --batch (SARIF/JUnit/JSON) and
    --batch-script.
    """

    gridlock_bin: str = ""
    c17_demo: Path = REPO_ROOT / "build" / "bin" / "c17_demo"

    @classmethod
    def setUpClass(cls) -> None:
        if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
            raise unittest.SkipTest("Live CLI --batch tests skipped under GRIDLOCK_E2E_OFFLINE=1")
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        if not resolved or not Path(resolved).is_file() or not os.access(resolved, os.X_OK):
            raise unittest.SkipTest(f"GRIDLOCK_BIN not found or not executable ({resolved or 'unset'})")
        cls.gridlock_bin = str(resolved)
        if not cls.c17_demo.is_file():
            raise unittest.SkipTest(f"Compiled fixture missing: {cls.c17_demo}")

    def _run_headless_cli(
        self,
        args: list[str],
        *,
        timeout: float = 40.0,
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["CI"] = "true"
        env["QT_QPA_PLATFORM"] = "offscreen"
        return subprocess.run(
            [self.gridlock_bin, *args],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            shell=False,
            timeout=timeout,
            check=False,
        )

    def test_01_batch_sarif_junit_json_canonical_pipeline(self) -> None:
        """Run --batch on build/bin/c17_demo across sarif, junit, and json formats
        and validate schemas.
        """
        before_pids = _snapshot_child_pids()
        with tempfile.TemporaryDirectory(prefix="gl_cli_batch_") as td:
            root = Path(td).resolve()
            cfg_dir = root / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            pipeline_toml = write_canonical_batch_pipeline_toml(root / "pipeline.toml", symbol="main")

            format_specs = (
                ("sarif", root / "report.sarif", validate_sarif_report),
                ("junit", root / "report.xml", validate_junit_report),
                ("json", root / "report.json", validate_gridlock_json_report),
            )
            for fmt, out_path, validator in format_specs:
                proc = self._run_headless_cli(
                    [
                        "--config-dir",
                        str(cfg_dir),
                        "--batch",
                        "--target",
                        str(self.c17_demo),
                        "--pipeline",
                        str(pipeline_toml),
                        "--checks",
                        "all",
                        "--format",
                        fmt,
                        "--output",
                        str(out_path),
                        "--timeout",
                        "30",
                    ]
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"--batch --format {fmt} failed (rc={proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
                )
                self.assertTrue(out_path.is_file(), f"Expected --batch output file at {out_path}")
                res = validator(out_path)
                self.assertTrue(res["ok"], f"--batch {fmt} report failed schema validation: {res}")

                if fmt == "sarif":
                    self.assertIn("GridLock", res["drivers"])
                    invocations = res["data"]["runs"][0].get("invocations", [])
                    self.assertTrue(invocations and invocations[0].get("executionSuccessful") is True)
                elif fmt == "junit":
                    self.assertEqual(res["failures"], 0, f"Unexpected JUnit failures: {res}")
                    self.assertEqual(res["errors"], 0, f"Unexpected JUnit errors: {res}")
                    self.assertIn("execution", res["testcase_names"])
                    self.assertIn("pipeline", res["testcase_names"])
                elif fmt == "json":
                    data = res["data"]
                    self.assertEqual(data.get("status"), "passed")
                    self.assertTrue(data.get("launch_succeeded"))
                    self.assertTrue(data.get("target_exited_cleanly"))
                    self.assertGreaterEqual(int(data["summary"].get("pipeline_hits", 0)), 1)
                    self.assertGreaterEqual(res["pipeline_event_count"], 1)

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after --batch canonical pipeline runs: {leaked}")

    def test_02_batch_repo_eventpoints_fixture_formats(self) -> None:
        """Invoke --batch with repo .gridlock/eventpoints.toml across sarif,
        junit, and json and validate schemas.
        """
        eventpoints_path = REPO_ROOT / ".gridlock" / "eventpoints.toml"
        self.assertTrue(eventpoints_path.is_file(), f"Missing fixture: {eventpoints_path}")

        before_pids = _snapshot_child_pids()
        with tempfile.TemporaryDirectory(prefix="gl_cli_batch_repo_") as td:
            root = Path(td).resolve()
            cfg_dir = root / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            format_specs = (
                ("sarif", root / "repo.sarif", validate_sarif_report),
                ("junit", root / "repo.xml", validate_junit_report),
                ("json", root / "repo.json", validate_gridlock_json_report),
            )
            for fmt, out_path, validator in format_specs:
                proc = self._run_headless_cli(
                    [
                        "--config-dir",
                        str(cfg_dir),
                        "--batch",
                        "--target",
                        "build/bin/c17_demo",
                        "--pipeline",
                        ".gridlock/eventpoints.toml",
                        "--checks",
                        "all",
                        "--format",
                        fmt,
                        "--output",
                        str(out_path),
                        "--timeout",
                        "30",
                    ]
                )
                self.assertIn(
                    proc.returncode,
                    (0, 1),
                    f"Unexpected crash exit code {proc.returncode} for --batch --format {fmt}: {proc.stderr}",
                )
                self.assertTrue(out_path.is_file(), f"Expected --batch output file at {out_path}")
                res = validator(out_path)
                self.assertTrue(res["ok"], f"--batch {fmt} report failed schema validation: {res}")

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after --batch repo fixture runs: {leaked}")

    def test_03_batch_script_lua_or_skip_when_disabled(self) -> None:
        """Run --batch-script .gridlock/batch_smoke.lua on Lua-enabled builds, or
        SKIP cleanly when GRIDLOCK_HAS_LUA=0.
        """
        lua_script = REPO_ROOT / ".gridlock" / "batch_smoke.lua"
        self.assertTrue(lua_script.is_file(), f"Missing batch Lua smoke script: {lua_script}")

        before_pids = _snapshot_child_pids()
        with tempfile.TemporaryDirectory(prefix="gl_cli_lua_") as td:
            cfg_dir = Path(td).resolve() / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            proc = self._run_headless_cli(
                [
                    "--config-dir",
                    str(cfg_dir),
                    "--batch-script",
                    str(lua_script),
                ]
            )
            combined = f"{proc.stdout}\n{proc.stderr}"
            if "GRIDLOCK_HAS_LUA=0" in combined:
                self.skipTest(
                    f"GRIDLOCK_HAS_LUA=0 in {self.gridlock_bin}; --batch-script skipped explicitly"
                )
            self.assertEqual(
                proc.returncode,
                0,
                f"--batch-script failed (rc={proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertRegex(combined, r"BATCH_SMOKE_RESULT:\s*PASS")
            self.assertNotIn("ASSERT FAIL:", combined)

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after --batch-script run: {leaked}")


if __name__ == "__main__":
    unittest.main()
