#!/usr/bin/env python3
"""Offline Python unittest discovery and runner for qa/qa_runner.py and Bazel.

Discovers and runs every offline Python test module across ``e2e/**/*_offline.py``,
``e2e/common/test_pyatspi_harness.py``, ``e2e/common/test_pyatspi_smoke.py``,
``qa/test_report_gen.py``, and ``qa/test_qa_orchestrator.py`` without requiring
X11, Wayland, AT-SPI2, or a GridLock binary.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

EXTRA_E2E_OFFLINE_MODULES: tuple[str, ...] = (
    "e2e.common.test_pyatspi_harness",
    "e2e.common.test_pyatspi_smoke",
)

QA_OFFLINE_MODULES: tuple[str, ...] = (
    "qa.test_report_gen",
    "qa.test_qa_orchestrator",
)


def _module_to_rel_path(module_name: str) -> Path:
    """Convert a dotted Python module name to a relative ``.py`` path."""
    return Path(*module_name.split(".")).with_suffix(".py")


def discover_offline_test_modules(
    repo_root: Path, *, include_qa: bool = True
) -> list[str]:
    """Discover all offline Python unittest module names in deterministic order.

    Args:
        repo_root: Repository root containing ``e2e/`` and ``qa/``.
        include_qa: Include ``qa/test_report_gen.py`` and
            ``qa/test_qa_orchestrator.py`` when True.

    Returns:
        Sorted, deduplicated list of dotted module names.
    """
    root = repo_root.resolve()
    e2e_dir = root / "e2e"
    found: list[str] = []
    if e2e_dir.is_dir():
        for py_path in sorted(e2e_dir.rglob("*_offline.py")):
            if "__pycache__" in py_path.parts or not py_path.is_file():
                continue
            rel = py_path.relative_to(root)
            found.append(".".join(rel.with_suffix("").parts))

    extras = list(EXTRA_E2E_OFFLINE_MODULES)
    if include_qa:
        extras.extend(QA_OFFLINE_MODULES)
    for mod in extras:
        if (root / _module_to_rel_path(mod)).is_file() and mod not in found:
            found.append(mod)

    return sorted(set(found))


class _StructuredTestResult(unittest.TestResult):
    """TestResult tracking per-module pass/fail/skip counts and durations."""

    def __init__(self) -> None:
        super().__init__()
        self.per_module: dict[str, dict[str, Any]] = {}
        self._start_times: dict[str, float] = {}

    def _entry(self, test: unittest.TestCase) -> dict[str, Any]:
        mod = getattr(test.__class__, "__module__", "unknown")
        return self.per_module.setdefault(
            mod,
            {
                "module": mod,
                "passed": 0,
                "failed": 0,
                "skipped": 0,
                "duration_ms": 0,
                "stdout": [],
                "stderr": [],
            },
        )

    def startTest(self, test: unittest.TestCase) -> None:
        super().startTest(test)
        self._start_times[test.id()] = time.monotonic()

    def _elapsed_ms(self, test: unittest.TestCase) -> int:
        t0 = self._start_times.pop(test.id(), None)
        return int((time.monotonic() - t0) * 1000) if t0 is not None else 0

    def addSuccess(self, test: unittest.TestCase) -> None:
        super().addSuccess(test)
        entry = self._entry(test)
        entry["passed"] += 1
        entry["duration_ms"] += self._elapsed_ms(test)

    def addError(self, test: unittest.TestCase, err: Any) -> None:
        super().addError(test, err)
        entry = self._entry(test)
        entry["failed"] += 1
        entry["duration_ms"] += self._elapsed_ms(test)
        entry["stderr"].append(self._exc_info_to_string(err, test))

    def addFailure(self, test: unittest.TestCase, err: Any) -> None:
        super().addFailure(test, err)
        entry = self._entry(test)
        entry["failed"] += 1
        entry["duration_ms"] += self._elapsed_ms(test)
        entry["stderr"].append(self._exc_info_to_string(err, test))

    def addSkip(self, test: unittest.TestCase, reason: str) -> None:
        super().addSkip(test, reason)
        entry = self._entry(test)
        entry["skipped"] += 1
        entry["duration_ms"] += self._elapsed_ms(test)
        entry["stdout"].append(f"SKIP {test.id()}: {reason}")


def run_offline_unittest_suite(
    repo_root: Path,
    *,
    include_qa: bool = True,
    verbose: bool = False,
) -> dict[str, Any]:
    """Load and execute all offline Python unittest modules in-process.

    Args:
        repo_root: Repository root directory.
        include_qa: Whether to include ``qa/test_*`` suites alongside ``e2e/``.
        verbose: Whether to emit per-module summary lines to stdout.

    Returns:
        Structured summary dictionary containing ``modules``, totals, and
        ``duration_ms``.
    """
    root = repo_root.resolve()
    root_str = str(root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    modules = discover_offline_test_modules(root, include_qa=include_qa)
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    load_errors: list[dict[str, Any]] = []

    for mod_name in modules:
        try:
            suite.addTests(loader.loadTestsFromName(mod_name))
        except Exception as exc:
            load_errors.append(
                {
                    "module": mod_name,
                    "status": "FAIL",
                    "passed": 0,
                    "failed": 1,
                    "skipped": 0,
                    "duration_ms": 0,
                    "stdout": "",
                    "stderr": f"Failed to import/load {mod_name}: {exc}",
                }
            )

    t0 = time.monotonic()
    result = _StructuredTestResult()
    suite.run(result)
    total_ms = int((time.monotonic() - t0) * 1000)

    module_rows: list[dict[str, Any]] = list(load_errors)
    load_error_mods = {row["module"] for row in load_errors}

    for mod_name in modules:
        if mod_name in load_error_mods:
            continue
        info = result.per_module.get(mod_name)
        if info is None:
            module_rows.append(
                {
                    "module": mod_name,
                    "status": "SKIP",
                    "passed": 0,
                    "failed": 0,
                    "skipped": 0,
                    "duration_ms": 0,
                    "stdout": "No test cases discovered in module",
                    "stderr": "",
                }
            )
            continue
        if info["failed"] > 0:
            status = "FAIL"
        elif info["passed"] == 0 and info["skipped"] > 0:
            status = "SKIP"
        else:
            status = "PASS"
        summary_line = (
            f"{mod_name}: passed={info['passed']} failed={info['failed']} "
            f"skipped={info['skipped']} ({info['duration_ms']} ms)"
        )
        stdout_lines = [summary_line, *info["stdout"]]
        module_rows.append(
            {
                "module": mod_name,
                "status": status,
                "passed": info["passed"],
                "failed": info["failed"],
                "skipped": info["skipped"],
                "duration_ms": info["duration_ms"],
                "stdout": "\n".join(stdout_lines),
                "stderr": "\n".join(info["stderr"]),
            }
        )
        if verbose:
            print(f"[offline] {status:4s} {summary_line}", flush=True)

    total_passed = sum(r["passed"] for r in module_rows)
    total_failed = sum(r["failed"] for r in module_rows)
    total_skipped = sum(r["skipped"] for r in module_rows)

    return {
        "module_count": len(modules),
        "tests_run": total_passed + total_failed + total_skipped,
        "total_passed": total_passed,
        "total_failed": total_failed,
        "total_skipped": total_skipped,
        "duration_ms": total_ms,
        "modules": module_rows,
    }


def _run_offline_suite(
    db: Any,
    run_id: int,
    repo_root: Path,
    dry_run: bool,
    timeout_sec: int,
) -> None:
    """Execute all offline Python tests and record per-module rows into SQLite.

    Args:
        db: Open ``QaDatabase`` instance.
        run_id: Active QA run identifier.
        repo_root: Repository root path.
        dry_run: When True, validate discovery without recursively executing
            nested orchestrator tests.
        timeout_sec: Subprocess timeout budget in seconds.
    """
    from qa.qa_suites import _log

    _log(f"[qa_runner] Running suite: offline (dry_run={dry_run})")
    modules = discover_offline_test_modules(repo_root, include_qa=True)
    if dry_run:
        missing = [
            m for m in modules if not (repo_root / _module_to_rel_path(m)).is_file()
        ]
        status = "PASS" if (modules and not missing) else "FAIL"
        db.insert_test_case(
            run_id=run_id,
            suite="validate",
            name="offline-python-discovery",
            profile="offline:dry-run",
            status=status,
            duration_ms=1,
            stdout=f"[dry-run] Discovered {len(modules)} offline Python test modules",
            stderr="" if not missing else f"Missing modules: {missing}",
        )
        _log(
            f"[qa_runner] Suite offline dry-run finished "
            f"(status={status}, modules={len(modules)})"
        )
        return

    with tempfile.TemporaryDirectory(prefix="gridlock-qa-offline-") as tmp:
        json_out = Path(tmp) / "offline_summary.json"
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("DISPLAY", "WAYLAND_DISPLAY", "GRIDLOCK_BIN")
        }
        env["CI"] = "true"
        env["GIT_PAGER"] = "cat"
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        cmd = [
            sys.executable,
            "-u",
            str(repo_root / "qa" / "qa_offline_suite.py"),
            "--repo-root",
            str(repo_root),
            "--json-out",
            str(json_out),
        ]
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(repo_root),
                env=env,
                capture_output=True,
                text=True,
                timeout=max(timeout_sec, 60),
                shell=False,
                check=False,
            )
            rc, stdout, stderr = proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as exc:
            rc = 124
            stdout = exc.stdout if isinstance(exc.stdout, str) else ""
            stderr = f"Timed out after {max(timeout_sec, 60)}s"
        dur_ms = int((time.monotonic() - t0) * 1000)

        recorded = 0
        if json_out.is_file():
            try:
                payload = json.loads(json_out.read_text(encoding="utf-8"))
                for row in payload.get("modules", []):
                    st = row.get("status")
                    if st not in ("PASS", "FAIL", "SKIP"):
                        st = "FAIL"
                    db.insert_test_case(
                        run_id=run_id,
                        suite="validate",
                        name=str(row.get("module", "offline-module")),
                        profile="offline",
                        status=st,
                        duration_ms=int(row.get("duration_ms", 0)),
                        stdout=str(row.get("stdout", "")),
                        stderr=str(row.get("stderr", "")),
                    )
                    recorded += 1
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                recorded = 0

        if recorded == 0:
            db.insert_test_case(
                run_id=run_id,
                suite="validate",
                name="offline-python-suite",
                profile="offline",
                status="PASS" if rc == 0 else "FAIL",
                duration_ms=dur_ms,
                stdout=stdout,
                stderr=stderr,
            )

        _log(
            f"[qa_runner] Suite offline finished "
            f"(exit={rc}, modules={recorded or 1}, {dur_ms} ms)"
        )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for running offline Python unittest suites."""
    parser = argparse.ArgumentParser(
        description="GridLock Offline Python Unit Test Suite Runner"
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory (default: auto-detected)",
    )
    parser.add_argument(
        "--e2e-only",
        action="store_true",
        default=False,
        help="Run only e2e offline suites (exclude qa/test_*.py)",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="Optional path to write structured per-module JSON summary",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", default=False
    )
    args = parser.parse_args(argv)

    root = (
        Path(args.repo_root).resolve()
        if args.repo_root
        else FALLBACK_REPO_ROOT.resolve()
    )
    buf = io.StringIO()
    summary = run_offline_unittest_suite(
        root, include_qa=not args.e2e_only, verbose=args.verbose
    )
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    for row in summary["modules"]:
        if row["status"] == "FAIL":
            buf.write(f"FAIL: {row['module']}\n{row['stderr']}\n")
    if buf.getvalue():
        print(buf.getvalue(), file=sys.stderr, flush=True)

    print(
        f"[offline_suite] modules={summary['module_count']} "
        f"tests={summary['tests_run']} passed={summary['total_passed']} "
        f"failed={summary['total_failed']} skipped={summary['total_skipped']} "
        f"duration={summary['duration_ms']}ms",
        flush=True,
    )
    return 0 if summary["total_failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
