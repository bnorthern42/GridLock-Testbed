#!/usr/bin/env python3
"""Sequential native pyatspi GUI test runner for GridLock.

Runs live pyatspi GUI test suites sequentially, persists per-suite results
(with full stdout/stderr) into ``qa_results/results.db`` via ``qa/db.py``,
and exits non-zero if any suite fails.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_smoke import (  # noqa: E402
    _detect_git_commit,
    resolve_gridlock_bin,
    resolve_workspace_root,
)
from qa.db import open_qa_db  # noqa: E402


GUI_SUITES: tuple[tuple[str, str], ...] = (
    ("test_gui_chrome_and_menus", "e2e/chrome/test_gui_chrome_and_menus.py"),
    ("test_gui_docks", "e2e/chrome/test_gui_docks.py"),
    ("test_gui_tabs_and_views", "e2e/chrome/test_gui_tabs_and_views.py"),
    ("test_gui_edge_cases", "e2e/debugger/test_gui_edge_cases.py"),
)

EXHAUSTIVE_GUI_SUITES: tuple[tuple[str, str], ...] = (
    *GUI_SUITES,
    ("test_gui_hpc_execution", "e2e/debugger/test_gui_hpc_execution.py"),
    ("test_gui_search_and_palette", "e2e/editor/test_gui_search_and_palette.py"),
    ("test_gui_lsp_and_editor", "e2e/editor/test_gui_lsp_and_editor.py"),
    ("test_gui_plugins_and_snippets", "e2e/plugins/test_gui_plugins_and_snippets.py"),
    ("test_gui_git_vcs", "e2e/vcs/test_gui_git_vcs.py"),
    ("test_gui_all_dialogs", "e2e/chrome/test_gui_all_dialogs.py"),
    ("test_gui_polyglot_matrix", "e2e/debugger/test_gui_polyglot_matrix.py"),
    ("test_gui_backend_and_matrix", "e2e/debugger/test_gui_backend_and_matrix.py"),
    ("test_gui_hpc_tools_and_patching", "e2e/debugger/test_gui_hpc_tools_and_patching.py"),
    ("test_gui_sessions_and_resilience", "e2e/config/test_gui_sessions_and_resilience.py"),
    ("test_gui_resolutions_and_ocr", "e2e/chrome/test_gui_resolutions_and_ocr.py"),
    ("test_gui_themes", "e2e/chrome/test_gui_themes.py"),
    ("test_gui_execution_center", "e2e/debugger/test_gui_execution_center.py"),
    ("test_gui_catchpoints_and_timepoints", "e2e/debugger/test_gui_catchpoints_and_timepoints.py"),
    ("test_gui_caliper_reports", "e2e/profiler/test_gui_caliper_reports.py"),
    ("test_gui_config_autoreload", "e2e/config/test_gui_config_autoreload.py"),
    ("test_gui_modal_and_multicursor", "e2e/editor/test_gui_modal_and_multicursor.py"),
    ("test_gui_treesitter_polyglot", "e2e/editor/test_gui_treesitter_polyglot.py"),
    ("test_gui_explorer_and_editor_safety", "e2e/editor/test_gui_explorer_and_editor_safety.py"),
    ("test_gui_search_everywhere", "e2e/editor/test_gui_search_everywhere.py"),
    ("test_gui_lsp_full", "e2e/editor/test_gui_lsp_full.py"),
    ("test_gui_workspace_trust", "e2e/plugins/test_gui_workspace_trust.py"),
    ("test_gui_polyglot_parallel", "e2e/debugger/test_gui_polyglot_parallel.py"),
    ("test_gui_plugin_abi_and_lockfile", "e2e/plugins/test_gui_plugin_abi_and_lockfile.py"),
    ("test_gui_git_workflows", "e2e/vcs/test_gui_git_workflows.py"),
    ("test_gui_attach_core_and_remote", "e2e/debugger/test_gui_attach_core_and_remote.py"),
    ("test_gui_debugger_edge_cases", "e2e/debugger/test_gui_debugger_edge_cases.py"),
    ("test_gui_docs_tutorial_and_theme_import", "e2e/profiler/test_gui_docs_tutorial_and_theme_import.py"),
    ("test_gui_a11y_wayland_and_cli", "e2e/chrome/test_gui_a11y_wayland_and_cli.py"),
    ("test_gui_xdg_and_cache_pruning", "e2e/config/test_gui_xdg_and_cache_pruning.py"),
    ("test_gui_mcp_server", "e2e/plugins/test_gui_mcp_server.py"),
    ("test_gui_c99_plugin_abi_v21", "e2e/plugins/test_gui_c99_plugin_abi_v21.py"),
    ("test_gui_lua_gl_api", "e2e/plugins/test_gui_lua_gl_api.py"),
    ("test_gui_make_autotools", "e2e/build/test_gui_make_autotools.py"),
    ("test_gui_build_systems_and_wizard", "e2e/build/test_gui_build_systems_and_wizard.py"),
    ("test_gui_mpi_diagnostics", "e2e/debugger/test_gui_mpi_diagnostics.py"),
    ("test_gui_threading_and_locks", "e2e/debugger/test_gui_threading_and_locks.py"),
    ("test_gui_refactoring", "e2e/editor/test_gui_refactoring.py"),
    ("test_gui_plugin_abi_v22", "e2e/plugins/test_gui_plugin_abi_v22.py"),
    ("test_gui_plugin_ide_abi_v22", "e2e/plugins/test_gui_plugin_ide_abi_v22.py"),
    ("test_gui_polyglot_refactoring", "e2e/editor/test_gui_polyglot_refactoring.py"),
    ("test_gui_polyglot_build_providers", "e2e/build/test_gui_polyglot_build_providers.py"),
    ("test_gui_run_debug_hub", "e2e/build/test_gui_run_debug_hub.py"),
    ("test_gui_git_advanced", "e2e/vcs/test_gui_git_advanced.py"),
    (
        "test_gui_optional_build_features",
        "e2e/build/test_gui_optional_build_features.py",
    ),
    ("test_gui_gpu_backends", "e2e/debugger/test_gui_gpu_backends.py"),
    (
        "test_gui_slurm_experimental",
        "e2e/debugger/test_gui_slurm_experimental.py",
    ),
    (
        "test_gui_shell_and_make_refactoring",
        "e2e/editor/test_gui_shell_and_make_refactoring.py",
    ),
    (
        "test_gui_tldr_viewer",
        "e2e/profiler/test_gui_tldr_viewer.py",
    ),
    (
        "test_gui_build_colors_and_wizard",
        "e2e/build/test_gui_build_colors_and_wizard.py",
    ),
)


def _classify_unittest_result(returncode: int, combined_output: str) -> str:
    if returncode != 0:
        return "FAIL"
    # unittest prints "OK (skipped=N)" when every test in the module was skipped
    if re.search(r"^OK\s+\(skipped=\d+\)\s*$", combined_output, re.MULTILINE):
        return "SKIP"
    return "PASS"


def format_progress_start(index: int, total: int, suite_name: str) -> str:
    """Format the live unbuffered start line emitted before each suite runs.

    Args:
        index: 1-based suite index in the current run.
        total: Total number of suites scheduled.
        suite_name: Logical suite name.

    Returns:
        Formatted progress header string.
    """
    return f"[{index}/{total}] Running {suite_name} ..."


def format_progress_result(
    index: int,
    total: int,
    status: str,
    suite_name: str,
    duration_ms: int,
) -> str:
    """Format the live unbuffered completion line emitted after each suite.

    Args:
        index: 1-based suite index in the current run.
        total: Total number of suites scheduled.
        status: Suite outcome label (``PASS``, ``FAIL``, or ``SKIP``).
        suite_name: Logical suite name.
        duration_ms: Elapsed duration in milliseconds.

    Returns:
        Formatted progress result line.
    """
    secs = max(0, int(duration_ms)) / 1000.0
    return f"[{index}/{total}] {status} {suite_name} ({secs:.2f}s)"


def should_continue_after_failure(
    suite_name: str,
    *,
    prompt_on_fail: bool,
    is_tty: bool | None = None,
    input_fn: Callable[[str], str] | None = None,
) -> bool:
    """Prompt interactively after a suite failure when enabled on a TTY.

    Args:
        suite_name: Name of the suite that failed.
        prompt_on_fail: Whether interactive failure prompting is enabled.
        is_tty: Optional override for stdin TTY detection.
        input_fn: Optional input reader function for testing.

    Returns:
        ``True`` to continue running remaining suites, ``False`` to stop.
    """
    if not prompt_on_fail:
        return True
    tty = sys.stdin.isatty() if is_tty is None else bool(is_tty)
    if not tty:
        return True
    prompt = f"Suite '{suite_name}' failed. Continue remaining suites? [c]ontinue / [e]xit: "
    reader = input_fn or input
    try:
        reply = reader(prompt)
    except (EOFError, KeyboardInterrupt):
        return False
    cleaned = str(reply or "").strip().lower()
    if cleaned in ("", "c", "continue", "y", "yes"):
        return True
    return False


def main(argv: list[str] | None = None) -> int:
    """Run selected pyatspi GUI suites sequentially and report results.

    Args:
        argv: Optional CLI argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Exit code ``0`` when zero suites fail, otherwise ``1``.
    """
    parser = argparse.ArgumentParser(description="Run all native pyatspi GUI test suites for GridLock")
    parser.add_argument("--gridlock", default=None, help="Path to GridLock binary")
    parser.add_argument("--workspace", default=None, help="Workspace path (default: repo root)")
    parser.add_argument("--db", default=None, help="SQLite DB path (default: qa_results/results.db)")
    parser.add_argument(
        "--artifacts-dir", default=None, help="Artifacts root (default: qa_results/artifacts)"
    )
    parser.add_argument("--no-db", action="store_true", help="Skip SQLite persistence")
    parser.add_argument("--dry-run", action="store_true", help="Verify suites without launching live GUI")
    parser.add_argument(
        "--prompt-on-fail",
        action="store_true",
        default=False,
        help="Prompt [c]ontinue/[e]xit on a TTY after a suite fails (default: non-interactive)",
    )
    parser.add_argument(
        "--mode",
        default="full",
        choices=("full", "exhaustive"),
        help=f"Suite tier: 'full' ({len(GUI_SUITES)} core suites) or 'exhaustive' (all {len(EXHAUSTIVE_GUI_SUITES)} suites)",
    )
    parser.add_argument("--timeout", type=int, default=180, help="Per-suite timeout in seconds")
    parser.add_argument("--summary-json", default=None, help="Optional JSON summary output path")
    args = parser.parse_args(argv)

    selected_suites = EXHAUSTIVE_GUI_SUITES if args.mode == "exhaustive" else GUI_SUITES
    profile_base = "pyatspi-exhaustive" if args.mode == "exhaustive" else "pyatspi-full"

    workspace = Path(args.workspace).resolve() if args.workspace else resolve_workspace_root()
    db_path = Path(args.db).resolve() if args.db else (workspace / "qa_results" / "results.db")
    artifacts_dir = (
        Path(args.artifacts_dir).resolve()
        if args.artifacts_dir
        else (workspace / "qa_results" / "artifacts")
    )
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    gridlock_bin = resolve_gridlock_bin(args.gridlock, workspace_root=workspace)

    pyatspi_available = False
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401

        pyatspi_available = True
    except ImportError:
        pyatspi_available = False

    t0_all = time.monotonic()
    suite_results: list[dict[str, Any]] = []
    total_suites = len(selected_suites)

    for idx, (suite_name, rel_path) in enumerate(selected_suites, start=1):
        script_path = workspace / rel_path
        t0 = time.monotonic()
        print(format_progress_start(idx, total_suites, suite_name), flush=True)

        if args.dry_run:
            exists = script_path.is_file()
            dur = int((time.monotonic() - t0) * 1000)
            status = "SKIP" if exists else "FAIL"
            stdout = (
                f"[run_all_gui_tests] dry-run: {rel_path} ready "
                f"(pyatspi={pyatspi_available}, gridlock_bin={gridlock_bin or '(unset)'})"
                if exists
                else ""
            )
            stderr = "" if exists else f"[run_all_gui_tests] Missing suite file: {script_path}"
            print(format_progress_result(idx, total_suites, status, suite_name, dur), flush=True)
            suite_results.append(
                {
                    "name": suite_name,
                    "path": rel_path,
                    "status": status,
                    "duration_ms": dur,
                    "stdout": stdout,
                    "stderr": stderr,
                }
            )
            if status == "FAIL" and not should_continue_after_failure(
                suite_name, prompt_on_fail=args.prompt_on_fail
            ):
                print("[run_all_gui_tests] Stopping remaining suites at user request.", flush=True)
                break
            continue

        if not script_path.is_file():
            dur = int((time.monotonic() - t0) * 1000)
            err = f"[run_all_gui_tests] Missing suite file: {script_path}"
            print(format_progress_result(idx, total_suites, "FAIL", suite_name, dur), flush=True)
            print(err, file=sys.stderr, flush=True)
            suite_results.append(
                {
                    "name": suite_name,
                    "path": rel_path,
                    "status": "FAIL",
                    "duration_ms": dur,
                    "stdout": "",
                    "stderr": err,
                }
            )
            if not should_continue_after_failure(suite_name, prompt_on_fail=args.prompt_on_fail):
                print("[run_all_gui_tests] Stopping remaining suites at user request.", flush=True)
                break
            continue

        env = {
            **os.environ,
            "CI": "true",
            "GIT_PAGER": "cat",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if gridlock_bin:
            env["GRIDLOCK_BIN"] = gridlock_bin

        try:
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "-v", str(script_path)],
                cwd=str(workspace),
                env=env,
                capture_output=True,
                text=True,
                timeout=args.timeout,
                shell=False,
                check=False,
            )
            dur = int((time.monotonic() - t0) * 1000)
            stdout = proc.stdout or ""
            stderr = proc.stderr or ""
            status = _classify_unittest_result(proc.returncode, f"{stdout}\n{stderr}")
        except subprocess.TimeoutExpired as exc:
            dur = int((time.monotonic() - t0) * 1000)
            stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            stderr = f"{stderr}\nTimed out after {args.timeout}s".strip()
            status = "FAIL"

        print(format_progress_result(idx, total_suites, status, suite_name, dur), flush=True)
        if status == "FAIL" and stderr:
            print(stderr, file=sys.stderr, flush=True)

        suite_results.append(
            {
                "name": suite_name,
                "path": rel_path,
                "status": status,
                "duration_ms": dur,
                "stdout": stdout,
                "stderr": stderr,
            }
        )
        if status == "FAIL" and not should_continue_after_failure(
            suite_name, prompt_on_fail=args.prompt_on_fail
        ):
            print("[run_all_gui_tests] Stopping remaining suites at user request.", flush=True)
            break

    total_ms = int((time.monotonic() - t0_all) * 1000)
    passed = sum(1 for r in suite_results if r["status"] == "PASS")
    failed = sum(1 for r in suite_results if r["status"] == "FAIL")
    skipped = sum(1 for r in suite_results if r["status"] == "SKIP")

    run_id: int | None = None
    if not args.no_db:
        with open_qa_db(db_path) as db:
            run_id = db.create_run(
                git_commit=_detect_git_commit(workspace),
                gridlock_bin=gridlock_bin or "(auto/unset)",
                host_os=f"{platform.system().lower()}-{platform.machine()}",
            )
            for item in suite_results:
                db.insert_test_case(
                    run_id=run_id,
                    suite="gui_e2e",
                    name=item["name"],
                    profile=f"{profile_base}:dry-run" if args.dry_run else profile_base,
                    status=item["status"],
                    duration_ms=item["duration_ms"],
                    stdout=item["stdout"],
                    stderr=item["stderr"],
                )
            db.finalize_run(run_id, duration_ms=total_ms)

    if args.summary_json:
        summary_path = Path(args.summary_json).resolve()
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "dry_run": args.dry_run,
                    "duration_ms": total_ms,
                    "passed": passed,
                    "failed": failed,
                    "skipped": skipped,
                    "suites": suite_results,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    print("", flush=True)
    print("==============================================================", flush=True)
    print(f"GridLock pyatspi Full GUI Suite Summary (dry_run={args.dry_run})", flush=True)
    print("==============================================================", flush=True)
    for item in suite_results:
        print(f"  {item['name']:<28} | {item['status']:<4} | {item['duration_ms']} ms", flush=True)
    print("--------------------------------------------------------------", flush=True)
    print(f"Run ID: {run_id if run_id is not None else 'none'}", flush=True)
    print(f"Passed: {passed} | Failed: {failed} | Skipped: {skipped} | Duration: {total_ms} ms", flush=True)
    print("==============================================================", flush=True)

    return 1 if failed > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
