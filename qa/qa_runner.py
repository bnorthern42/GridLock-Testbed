#!/usr/bin/env python3
"""GridLock CLI QA Orchestrator (qa/qa_runner.py).

Runs Non-GUI (validate, matrix, lua) and GUI (gui) suites non-interactively,
persists structured runs, test_cases (with full stdout/stderr), and artifacts
into SQLite (qa_results/results.db), and flushes progress lines for live SSE."""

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
from typing import Any


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.db import (  # noqa: E402
    QaDatabase,
    open_qa_db,
)
from qa.qa_suites import (  # noqa: E402, F401
    _exec_cmd,
    _log,
    _run_validate_suite,
    _run_matrix_suite,
    _run_batch_suite,
    _run_lua_suite,
    _normalize_artifact_rel,
    _run_gui_suite,
    _run_pyatspi_suite,
)


ALLOWED_SUITES: tuple[str, ...] = (
    "all",
    "validate",
    "matrix",
    "batch",
    "lua",
    "gui",
    "pyatspi",
    "pyatspi-full",
    "pyatspi-exhaustive",
    "terminal-qterm",
)


PROFILE_PATTERN = re.compile(r"^[a-zA-Z0-9._-]+$")


MATRIX_PROFILES: tuple[str, ...] = (
    "ompi5-pmix",
    "ompi4-mpir",
    "mpich-hydra",
    "intel-mpi",
    "ompi-ucx-local",
    "ompi-ofi-local",
    "mpich-ofi-local",
    "mpich-ucx-local",
    "omp-libgomp",
    "omp-libomp",
    "omp-libiomp",
)


def _resolve_pyatspi_suite_count(repo_root: Path, mode: str) -> int:
    """Resolve GUI suite count dynamically from e2e/run_all_gui_tests.py."""
    root_str = str(repo_root.resolve())
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    try:
        from e2e.run_all_gui_tests import EXHAUSTIVE_GUI_SUITES, GUI_SUITES

        suites = EXHAUSTIVE_GUI_SUITES if mode == "exhaustive" else GUI_SUITES
        return max(1, len(suites))
    except Exception:
        return 34 if mode == "exhaustive" else 4


def resolve_workspace_root() -> Path:
    """Resolve the gridlock-testbed repository root path.

    Returns:
        Resolved workspace ``Path``, honoring ``BUILD_WORKSPACE_DIRECTORY``,
        current working directory markers, or ``FALLBACK_REPO_ROOT``.
    """
    bwd = os.environ.get("BUILD_WORKSPACE_DIRECTORY")
    if bwd:
        return Path(bwd).resolve()
    cwd = Path(os.getcwd()).resolve()
    if (cwd / "MODULE.bazel").is_file() or (
        cwd / "scripts" / "validate_repo.sh"
    ).is_file():
        return cwd
    return FALLBACK_REPO_ROOT


def detect_sibling_gridlock_bin(workspace_root: Path | None = None) -> str:
    """Auto-detect an executable sibling ``../Gridlock/bazel-bin/gridlock``.

    Args:
        workspace_root: Optional repository root directory.

    Returns:
        Resolved binary path string, or ``""`` when unavailable.
    """
    root = workspace_root or resolve_workspace_root()
    for sibling_name in ("Gridlock", "GridLock"):
        candidate = (
            root.parent / sibling_name / "bazel-bin" / "gridlock"
        ).resolve()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return ""


def resolve_cmake_gridlock_bin(
    override: str | None = None,
    *,
    env: dict[str, str] | None = None,
) -> str:
    """Resolve optional ``HAVE_QTERMWIDGET6=1`` CMake/Meson/Bazel-flag binary.

    Args:
        override: Explicit CLI ``--cmake-gridlock`` override path.
        env: Optional environment mapping (defaults to ``os.environ``).

    Returns:
        Trimmed path string from ``override`` or ``GRIDLOCK_CMAKE_BIN``, or
        ``""`` when unset.
    """
    if override is not None:
        return override.strip()
    source = env if env is not None else os.environ
    return source.get("GRIDLOCK_CMAKE_BIN", "").strip()


def build_terminal_qterm_cmd(
    repo_root: Path,
    *,
    module_name: str = "e2e.chrome.test_gui_resolutions_and_ocr",
) -> list[str]:
    """Build the argv list for the dual-build QTermWidget6 terminal E2E lane.

    Args:
        repo_root: Repository root path.
        module_name: Dotted unittest module path to execute.

    Returns:
        Subprocess argv list ready for ``subprocess.run(..., shell=False)``.
    """
    _ = repo_root
    return [sys.executable, "-u", "-m", "unittest", "-v", module_name]


def _detect_git_commit(repo_root: Path) -> str:
    env = {**os.environ, "GIT_PAGER": "cat"}
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        # Git metadata is optional in stripped or offline environments.
        pass
    return "unknown"


def build_pyatspi_full_cmd(
    repo_root: Path,
    *,
    mode: str,
    db_path: Path,
    artifacts_dir: Path,
    summary_json: Path,
    timeout_sec: int,
    gridlock_bin: str = "",
    dry_run: bool = False,
    prompt_on_fail: bool = False,
) -> list[str]:
    """Build the argv list for ``e2e/run_all_gui_tests.py`` (``shell=False``).

    Args:
        repo_root: Repository root path.
        mode: Suite tier (``full`` or ``exhaustive``).
        db_path: SQLite database path passed to the runner.
        artifacts_dir: Artifacts output directory.
        summary_json: Temporary JSON summary output path.
        timeout_sec: Per-suite timeout in seconds.
        gridlock_bin: Optional GridLock binary path.
        dry_run: Whether to run in non-launching dry-run mode.
        prompt_on_fail: Whether to forward interactive TTY failure prompting.

    Returns:
        Subprocess argv list ready for ``subprocess.run(..., shell=False)``.
    """
    script = str(repo_root / "e2e" / "run_all_gui_tests.py")
    args = [
        sys.executable,
        "-u",
        script,
        "--mode",
        mode,
        "--workspace",
        str(repo_root),
        "--db",
        str(db_path),
        "--artifacts-dir",
        str(artifacts_dir),
        "--no-db",
        "--summary-json",
        str(summary_json),
        "--timeout",
        str(timeout_sec),
    ]
    if gridlock_bin:
        args.extend(["--gridlock", gridlock_bin])
    if dry_run:
        args.append("--dry-run")
    if prompt_on_fail:
        args.append("--prompt-on-fail")
    return args


def _exec_streaming_cmd(
    args: list[str],
    *,
    cwd: Path,
    timeout_sec: int,
    interactive: bool = False,
) -> tuple[int, str, str, int]:
    """Execute a subprocess while streaming stdout lines live (or inheriting TTY
    when interactive).
    """
    t0 = time.monotonic()
    env = {
        **os.environ,
        "CI": "true",
        "GIT_PAGER": "cat",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if interactive:
        try:
            proc = subprocess.run(
                args,
                cwd=str(cwd),
                env=env,
                timeout=timeout_sec,
                shell=False,
                check=False,
            )
            dur = int((time.monotonic() - t0) * 1000)
            return proc.returncode, "", "", dur
        except subprocess.TimeoutExpired:
            dur = int((time.monotonic() - t0) * 1000)
            return 124, "", f"Timed out after {timeout_sec}s", dur

    out_chunks: list[str] = []
    proc = subprocess.Popen(
        args,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        shell=False,
    )
    deadline = time.monotonic() + timeout_sec
    assert proc.stdout is not None and proc.stderr is not None
    try:
        for line in proc.stdout:
            out_chunks.append(line)
            print(line, end="", flush=True)
            if time.monotonic() > deadline:
                proc.kill()
                break
        remaining = max(0.5, deadline - time.monotonic())
        _, err_text = proc.communicate(timeout=remaining)
        rc = proc.returncode if proc.returncode is not None else 1
    except subprocess.TimeoutExpired:
        proc.kill()
        _, err_text = proc.communicate()
        rc = 124
        err_text = f"{err_text}\nTimed out after {timeout_sec}s".strip()
    dur = int((time.monotonic() - t0) * 1000)
    return rc, "".join(out_chunks), err_text or "", dur


def _run_pyatspi_full_suite(
    db: QaDatabase,
    run_id: int,
    repo_root: Path,
    dry_run: bool,
    gridlock_bin: str,
    db_path: Path,
    artifacts_dir: Path,
    timeout_sec: int,
    mode: str = "full",
    prompt_on_fail: bool = False,
) -> None:
    suite_label = "pyatspi-exhaustive" if mode == "exhaustive" else "pyatspi-full"
    _log(f"[qa_runner] Running suite: {suite_label} (dry_run={dry_run})")
    run_rel_dir = f"run_{run_id}"
    run_art_dir = artifacts_dir / run_rel_dir
    run_art_dir.mkdir(parents=True, exist_ok=True)
    summary_json = run_art_dir / f"{suite_label.replace('-', '_')}_summary.json"

    args = build_pyatspi_full_cmd(
        repo_root,
        mode=mode,
        db_path=db_path,
        artifacts_dir=run_art_dir,
        summary_json=summary_json,
        timeout_sec=timeout_sec,
        gridlock_bin=gridlock_bin,
        dry_run=dry_run,
        prompt_on_fail=prompt_on_fail,
    )

    suite_mult = _resolve_pyatspi_suite_count(repo_root, mode)
    interactive = bool(prompt_on_fail and sys.stdin.isatty())
    rc, stdout, stderr, dur = _exec_streaming_cmd(
        args,
        cwd=repo_root,
        timeout_sec=(timeout_sec * suite_mult) + 60,
        interactive=interactive,
    )
    recorded = 0
    if summary_json.is_file():
        try:
            payload = json.loads(summary_json.read_text(encoding="utf-8"))
            for item in payload.get("suites", []):
                if not isinstance(item, dict) or not item.get("name"):
                    continue
                status = item.get("status")
                if status not in ("PASS", "FAIL", "SKIP"):
                    status = "FAIL"
                db.insert_test_case(
                    run_id=run_id,
                    suite="gui_e2e",
                    name=str(item["name"]),
                    profile=f"{suite_label}:dry-run" if dry_run else suite_label,
                    status=status,
                    duration_ms=int(item.get("duration_ms", 0)),
                    stdout=str(item.get("stdout", "")),
                    stderr=str(item.get("stderr", "")),
                )
                recorded += 1
        except Exception:
            recorded = 0

    if recorded == 0:
        db.insert_test_case(
            run_id=run_id,
            suite="gui_e2e",
            name=suite_label,
            profile=f"{suite_label}:dry-run" if dry_run else suite_label,
            status="PASS" if rc == 0 else "FAIL",
            duration_ms=dur,
            stdout=stdout,
            stderr=stderr,
        )

    _log(f"[qa_runner] Suite {suite_label} finished (exit={rc}, suites={recorded or 1}, {dur} ms)")


def _run_terminal_qterm_suite(
    db: QaDatabase,
    run_id: int,
    repo_root: Path,
    dry_run: bool,
    cmake_gridlock_bin: str,
    timeout_sec: int,
) -> None:
    """Run e2e/chrome/test_gui_resolutions_and_ocr.py against GRIDLOCK_CMAKE_BIN."""
    profile = "qtermwidget6:dry-run" if dry_run else "qtermwidget6"
    if not cmake_gridlock_bin:
        msg = (
            "Skipped HAVE_QTERMWIDGET6=1 Terminal lane: "
            "GRIDLOCK_CMAKE_BIN / --cmake-gridlock is unset."
        )
        db.insert_test_case(
            run_id=run_id,
            suite="gui_e2e",
            name="terminal-qtermwidget6",
            profile=profile,
            status="SKIP",
            duration_ms=0,
            stdout=msg,
            stderr="",
        )
        _log(f"[qa_runner] {msg}")
        return

    bin_path = Path(cmake_gridlock_bin)
    if not bin_path.is_file() or not os.access(bin_path, os.X_OK):
        msg = (
            "Skipped HAVE_QTERMWIDGET6=1 Terminal lane: "
            f"GRIDLOCK_CMAKE_BIN is missing or not executable: {cmake_gridlock_bin}"
        )
        db.insert_test_case(
            run_id=run_id,
            suite="gui_e2e",
            name="terminal-qtermwidget6",
            profile=profile,
            status="SKIP",
            duration_ms=0,
            stdout=msg,
            stderr="",
        )
        _log(f"[qa_runner] {msg}")
        return

    root_str = str(repo_root.resolve())
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    from e2e.chrome.terminal_io_helpers import detect_terminal_backend

    backend = detect_terminal_backend(bin_path)
    if backend != "qtermwidget6":
        msg = (
            "Skipped HAVE_QTERMWIDGET6=1 Terminal lane: "
            f"{cmake_gridlock_bin} does not link QTermWidget6 (backend={backend})."
        )
        db.insert_test_case(
            run_id=run_id,
            suite="gui_e2e",
            name="terminal-qtermwidget6",
            profile=profile,
            status="SKIP",
            duration_ms=0,
            stdout=msg,
            stderr="",
        )
        _log(f"[qa_runner] {msg}")
        return

    if dry_run:
        msg = (
            "[dry-run] Verified HAVE_QTERMWIDGET6=1 binary "
            f"{cmake_gridlock_bin} (backend={backend}) for "
            "e2e.chrome.test_gui_resolutions_and_ocr"
        )
        db.insert_test_case(
            run_id=run_id,
            suite="gui_e2e",
            name="terminal-qtermwidget6",
            profile=profile,
            status="PASS",
            duration_ms=1,
            stdout=msg,
            stderr="",
        )
        _log(f"[qa_runner] {msg}")
        return

    _log(f"[qa_runner] Running HAVE_QTERMWIDGET6=1 Terminal lane with {cmake_gridlock_bin}")
    cmd = build_terminal_qterm_cmd(repo_root)
    rc, stdout, stderr, dur = _exec_cmd(
        cmd,
        cwd=repo_root,
        extra_env={
            "GRIDLOCK_BIN": str(bin_path.resolve()),
            "GRIDLOCK_REQUIRE_QTERMWIDGET6": "1",
        },
        timeout_sec=max(timeout_sec, 120),
    )
    status = "PASS" if rc == 0 else "FAIL"
    db.insert_test_case(
        run_id=run_id,
        suite="gui_e2e",
        name="terminal-qtermwidget6",
        profile=profile,
        status=status,
        duration_ms=dur,
        stdout=stdout,
        stderr=stderr,
    )
    _log(f"[qa_runner] Suite terminal-qterm finished (status={status}, exit={rc}, {dur} ms)")


def run_qa_orchestrator(
    *,
    suite: str = "all",
    profile: str = "",
    db_path: str | Path | None = None,
    artifacts_dir: str | Path | None = None,
    gridlock_bin: str | None = None,
    cmake_gridlock_bin: str | None = None,
    dry_run: bool = False,
    timeout_sec: int = 120,
    repo_root: Path | None = None,
    prompt_on_fail: bool = False,
) -> dict[str, Any]:
    """Execute the requested QA suite(s) and persist results to SQLite.

    Args:
        suite: Suite selector from ``ALLOWED_SUITES``.
        profile: Optional matrix runtime profile name.
        db_path: Optional override path for the SQLite results database.
        artifacts_dir: Optional override directory for run artifacts.
        gridlock_bin: Optional path to the GridLock binary under test.
        dry_run: Whether to run suites in non-destructive dry-run mode.
        timeout_sec: Per-suite timeout budget in seconds.
        repo_root: Optional repository root directory override.
        prompt_on_fail: Whether to forward ``--prompt-on-fail`` to GUI runs.

    Returns:
        Dictionary containing the finalized ``run`` record, ``db_path``, and
        integer ``exit_code`` (``0`` on zero failures, ``1`` otherwise).

    Raises:
        ValueError: If ``suite`` or ``profile`` fails allowlist validation.
    """
    if suite not in ALLOWED_SUITES:
        raise ValueError(f"Invalid suite '{suite}'. Allowed: {', '.join(ALLOWED_SUITES)}")
    if profile and (not PROFILE_PATTERN.match(profile) or ".." in profile):
        raise ValueError(f"Invalid profile '{profile}'")

    root = repo_root or resolve_workspace_root()
    resolved_db = (root / db_path).resolve() if db_path is not None else (root / "qa_results" / "results.db")
    resolved_art = (
        (root / artifacts_dir).resolve()
        if artifacts_dir is not None
        else (root / "qa_results" / "artifacts")
    )
    resolved_art.mkdir(parents=True, exist_ok=True)

    if gridlock_bin is not None:
        resolved_gl = gridlock_bin.strip()
    elif "GRIDLOCK_BIN" in os.environ:
        resolved_gl = os.environ["GRIDLOCK_BIN"].strip()
    else:
        resolved_gl = detect_sibling_gridlock_bin(root)
    resolved_cmake_gl = resolve_cmake_gridlock_bin(cmake_gridlock_bin)

    t0 = time.monotonic()
    with open_qa_db(resolved_db) as db:
        run_id = db.create_run(
            git_commit=_detect_git_commit(root),
            gridlock_bin=resolved_gl or "(auto/unset)",
            host_os=f"{platform.system().lower()}-{platform.machine()}",
        )
        run_all = suite == "all"
        if run_all or suite == "validate":
            _run_validate_suite(db, run_id, root, timeout_sec)
        if run_all or suite == "matrix":
            _run_matrix_suite(db, run_id, root, dry_run, resolved_gl, profile, timeout_sec)
        if run_all or suite == "batch":
            _run_batch_suite(db, run_id, root, dry_run, resolved_gl, timeout_sec)
        if run_all or suite == "lua":
            _run_lua_suite(db, run_id, root, dry_run, resolved_gl, timeout_sec)
        if run_all or suite == "gui":
            _run_gui_suite(db, run_id, root, dry_run, resolved_gl, resolved_art, timeout_sec)
        if suite == "pyatspi":
            _run_pyatspi_suite(db, run_id, root, dry_run, resolved_gl, resolved_art, timeout_sec)
        if suite == "pyatspi-full":
            _run_pyatspi_full_suite(
                db,
                run_id,
                root,
                dry_run,
                resolved_gl,
                resolved_db,
                resolved_art,
                timeout_sec,
                mode="full",
                prompt_on_fail=prompt_on_fail,
            )
        if suite == "pyatspi-exhaustive":
            _run_pyatspi_full_suite(
                db,
                run_id,
                root,
                dry_run,
                resolved_gl,
                resolved_db,
                resolved_art,
                timeout_sec,
                mode="exhaustive",
                prompt_on_fail=prompt_on_fail,
            )
            _run_terminal_qterm_suite(
                db,
                run_id,
                root,
                dry_run,
                resolved_cmake_gl,
                timeout_sec,
            )
        if suite == "terminal-qterm":
            _run_terminal_qterm_suite(
                db,
                run_id,
                root,
                dry_run,
                resolved_cmake_gl,
                timeout_sec,
            )

        total_ms = int((time.monotonic() - t0) * 1000)
        finalized = db.finalize_run(run_id, duration_ms=total_ms)

    return {
        "run": finalized,
        "db_path": str(resolved_db),
        "exit_code": 1 if int(finalized.get("total_failed", 0)) > 0 else 0,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for the GridLock QA orchestrator.

    Args:
        argv: Optional CLI argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Exit code ``0`` on pass/skip, ``1`` on test failure, or ``2`` on
        invalid arguments.
    """
    parser = argparse.ArgumentParser(description="GridLock Zero-Dependency Python QA Orchestrator")
    parser.add_argument("--suite", default="all", choices=ALLOWED_SUITES)
    parser.add_argument("--profile", default="", help="Optional matrix profile name")
    parser.add_argument("--gridlock", default=None, help="Path to GridLock binary")
    parser.add_argument(
        "--cmake-gridlock",
        default=None,
        help="Optional HAVE_QTERMWIDGET6=1 GridLock binary (overrides GRIDLOCK_CMAKE_BIN)",
    )
    parser.add_argument("--db", default=None, help="SQLite DB path (default: qa_results/results.db)")
    parser.add_argument(
        "--artifacts-dir", default=None, help="Artifacts root (default: qa_results/artifacts)"
    )
    parser.add_argument("--dry-run", action="store_true", help="Run non-destructive dry-run modes")
    parser.add_argument(
        "--prompt-on-fail",
        action="store_true",
        default=False,
        help="Forward --prompt-on-fail to e2e/run_all_gui_tests.py (interactive TTY only)",
    )
    parser.add_argument("--timeout", type=int, default=120, help="Per-suite timeout in seconds")
    args = parser.parse_args(argv)

    try:
        result = run_qa_orchestrator(
            suite=args.suite,
            profile=args.profile.strip(),
            db_path=args.db,
            artifacts_dir=args.artifacts_dir,
            gridlock_bin=args.gridlock,
            cmake_gridlock_bin=args.cmake_gridlock,
            dry_run=args.dry_run,
            timeout_sec=args.timeout,
            prompt_on_fail=args.prompt_on_fail,
        )
    except ValueError as exc:
        print(f"[qa_runner] Error: {exc}", file=sys.stderr, flush=True)
        return 2

    run = result["run"]
    print("", flush=True)
    print("==============================================================", flush=True)
    print(f"GridLock QA Orchestrator Summary (suite={args.suite}, dry_run={args.dry_run})", flush=True)
    print("==============================================================", flush=True)
    print(f"Run ID: {run['id']}", flush=True)
    print(f"Commit: {run['git_commit']}", flush=True)
    print(f"Passed: {run['total_passed']}", flush=True)
    print(f"Failed: {run['total_failed']}", flush=True)
    print(f"Skipped: {run['total_skipped']}", flush=True)
    print(f"Duration: {run['duration_ms']} ms", flush=True)
    print(f"DB Path: {result['db_path']}", flush=True)
    print("==============================================================", flush=True)
    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
