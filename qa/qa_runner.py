#!/usr/bin/env python3
"""GridLock CLI QA Orchestrator (qa/qa_runner.py).

Runs Non-GUI (validate, matrix, lua) and GUI (gui) suites non-interactively,
persists structured runs, test_cases (with full stdout/stderr), and artifacts
into SQLite (qa_results/results.db), and flushes progress lines for live SSE.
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
from typing import Any


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.db import QaDatabase, open_qa_db  # noqa: E402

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


def _exec_cmd(
    cmd: list[str],
    *,
    cwd: Path,
    extra_env: dict[str, str] | None = None,
    timeout_sec: int = 120,
) -> tuple[int, str, str, int]:
    env = {
        **os.environ,
        "CI": "true",
        "GIT_PAGER": "cat",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if extra_env:
        env.update(extra_env)

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            shell=False,
            check=False,
        )
        dur = int((time.monotonic() - t0) * 1000)
        return proc.returncode, proc.stdout or "", proc.stderr or "", dur
    except subprocess.TimeoutExpired as exc:
        dur = int((time.monotonic() - t0) * 1000)
        out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return 124, out, f"{err}\nTimed out after {timeout_sec}s".strip(), dur
    except OSError as exc:
        dur = int((time.monotonic() - t0) * 1000)
        return 127, "", str(exc), dur


def _log(msg: str) -> None:
    print(msg, flush=True)


def _run_validate_suite(
    db: QaDatabase,
    run_id: int,
    repo_root: Path,
    timeout_sec: int,
) -> None:
    _log("[qa_runner] Running suite: validate (--fast)")
    script = str(repo_root / "scripts" / "validate_repo.sh")
    rc, stdout, stderr, dur = _exec_cmd([script, "--fast"], cwd=repo_root, timeout_sec=timeout_sec)

    row_re = re.compile(r"^([a-z0-9-]+)\s+\|\s+(PASS|FAIL|SKIP)\s+\|\s+(.+)$")
    parsed = 0
    per_ms = max(1, dur // 9)
    for line in stdout.splitlines():
        m = row_re.match(line.strip())
        if not m:
            continue
        parsed += 1
        db.insert_test_case(
            run_id=run_id,
            suite="validate",
            name=m.group(1),
            profile="fast",
            status=m.group(2),
            duration_ms=per_ms,
            stdout=f"{m.group(3).strip()}\n\n--- validate_repo.sh stdout ---\n{stdout.strip()}",
            stderr=stderr,
        )

    if parsed == 0:
        db.insert_test_case(
            run_id=run_id,
            suite="validate",
            name="validate_repo",
            profile="fast",
            status="PASS" if rc == 0 else "FAIL",
            duration_ms=dur,
            stdout=stdout,
            stderr=stderr,
        )
    _log(f"[qa_runner] Suite validate finished (exit={rc}, checks={parsed or 1}, {dur} ms)")


def _run_matrix_suite(
    db: QaDatabase,
    run_id: int,
    repo_root: Path,
    dry_run: bool,
    gridlock_bin: str,
    profile: str,
    timeout_sec: int,
) -> None:
    _log(f"[qa_runner] Running suite: matrix (profile={profile or 'all'}, dry_run={dry_run})")
    script = str(repo_root / "scripts" / "run_matrix.sh")
    args = [script, "--timeout", str(timeout_sec)]
    if profile:
        args.extend(["--profile", profile])
    if dry_run:
        args.append("--dry-run")
    elif gridlock_bin:
        args.extend(["--gridlock", gridlock_bin])

    rc, stdout, stderr, dur = _exec_cmd(
        args,
        cwd=repo_root,
        extra_env={"GRIDLOCK_BIN": gridlock_bin},
        timeout_sec=timeout_sec * 2,
    )

    row_re = re.compile(r"^([a-z0-9-]+)\s+\|\s+([A-Za-z ]+?)\s+\|\s+(PASS|FAIL|SKIP|READY)\s+\|\s+(.+)$")
    parsed = 0
    per_ms = max(1, dur // 11)
    for line in stdout.splitlines():
        m = row_re.match(line.strip())
        if not m:
            continue
        parsed += 1
        prof_name = m.group(1)
        category = m.group(2).strip()
        raw_status = m.group(3)
        note = m.group(4).strip()
        status = "PASS" if raw_status == "READY" else raw_status
        header = (
            f"[dry-run READY] ({category}) {note}"
            if raw_status == "READY"
            else f"({category}) {note}"
        )

        profile_log = ""
        run_log_path = repo_root / "build" / "matrix" / prof_name / "run.log"
        if not dry_run and run_log_path.is_file():
            try:
                profile_log = f"\n\n--- build/matrix/{prof_name}/run.log ---\n{run_log_path.read_text(encoding='utf-8', errors='replace').strip()}"
            except OSError:
                profile_log = ""

        db.insert_test_case(
            run_id=run_id,
            suite="matrix",
            name=prof_name,
            profile=f"{prof_name}:dry-run" if dry_run else prof_name,
            status=status,
            duration_ms=per_ms,
            stdout=f"{header}{profile_log}\n\n--- run_matrix.sh stdout ---\n{stdout.strip()}",
            stderr=stderr,
        )

    if parsed == 0:
        db.insert_test_case(
            run_id=run_id,
            suite="matrix",
            name=profile or "run_matrix",
            profile="dry-run" if dry_run else "live",
            status="PASS" if rc == 0 else "FAIL",
            duration_ms=dur,
            stdout=stdout,
            stderr=stderr,
        )
    _log(f"[qa_runner] Suite matrix finished (exit={rc}, profiles={parsed or 1}, {dur} ms)")


def _run_batch_suite(
    db: QaDatabase,
    run_id: int,
    repo_root: Path,
    dry_run: bool,
    gridlock_bin: str,
    timeout_sec: int,
) -> None:
    _log(f"[qa_runner] Running suite: batch (dry_run={dry_run})")
    batch_test = repo_root / "e2e" / "config" / "test_cli_batch_mode.py"

    if not gridlock_bin and not dry_run:
        db.insert_test_case(
            run_id=run_id,
            suite="lua",
            name="test_cli_batch_mode",
            profile="batch:headless",
            status="SKIP",
            duration_ms=0,
            stdout="Skipped: --gridlock / GRIDLOCK_BIN not set",
            stderr="",
        )
        _log("[qa_runner] Suite batch skipped (GRIDLOCK_BIN not set)")
        return

    extra_env: dict[str, str] = {}
    if dry_run:
        extra_env["GRIDLOCK_E2E_OFFLINE"] = "1"
    else:
        extra_env["GRIDLOCK_BIN"] = gridlock_bin

    rc, stdout, stderr, dur = _exec_cmd(
        [sys.executable, "-m", "unittest", "-v", str(batch_test)],
        cwd=repo_root,
        extra_env=extra_env,
        timeout_sec=max(timeout_sec, 90),
    )
    status = "PASS" if rc == 0 else "FAIL"

    db.insert_test_case(
        run_id=run_id,
        suite="lua",
        name="test_cli_batch_mode",
        profile="batch:dry-run" if dry_run else "batch:headless",
        status=status,
        duration_ms=dur,
        stdout=stdout,
        stderr=stderr,
    )
    _log(f"[qa_runner] Suite batch finished (status={status}, exit={rc}, {dur} ms)")


def _run_lua_suite(
    db: QaDatabase,
    run_id: int,
    repo_root: Path,
    dry_run: bool,
    gridlock_bin: str,
    timeout_sec: int,
) -> None:
    _log(f"[qa_runner] Running suite: lua (dry_run={dry_run})")
    lua_script = repo_root / ".gridlock" / "batch_smoke.lua"

    if not gridlock_bin:
        db.insert_test_case(
            run_id=run_id,
            suite="lua",
            name="batch_smoke.lua",
            profile="dry-run" if dry_run else "headless",
            status="SKIP",
            duration_ms=0,
            stdout="Skipped: --gridlock / GRIDLOCK_BIN not set",
            stderr="",
        )
        _log("[qa_runner] Suite lua skipped (GRIDLOCK_BIN not set)")
        return

    if dry_run:
        t0 = time.monotonic()
        can_exec = Path(gridlock_bin).is_file() and os.access(gridlock_bin, os.X_OK)
        ok = can_exec and lua_script.is_file()
        dur = int((time.monotonic() - t0) * 1000)
        db.insert_test_case(
            run_id=run_id,
            suite="lua",
            name="batch_smoke.lua",
            profile="dry-run",
            status="PASS" if ok else "FAIL",
            duration_ms=dur,
            stdout=f"[dry-run] Verified executable {gridlock_bin} and {lua_script}" if ok else "",
            stderr="" if ok else f"GridLock binary not executable or missing script: {gridlock_bin}",
        )
        _log(f"[qa_runner] Suite lua dry-run finished (ok={ok})")
        return

    rc, stdout, stderr, dur = _exec_cmd(
        [gridlock_bin, "--batch-script", str(lua_script)],
        cwd=repo_root,
        timeout_sec=timeout_sec,
    )
    combined = f"{stdout}\n{stderr}"
    if rc == 0 and re.search(r"BATCH_SMOKE_RESULT:\s*PASS", combined):
        status = "PASS"
    elif "GRIDLOCK_HAS_LUA=0" in combined:
        status = "SKIP"
    else:
        status = "FAIL"

    db.insert_test_case(
        run_id=run_id,
        suite="lua",
        name="batch_smoke.lua",
        profile="headless",
        status=status,
        duration_ms=dur,
        stdout=stdout,
        stderr=stderr,
    )
    _log(f"[qa_runner] Suite lua finished (status={status}, exit={rc}, {dur} ms)")


def _normalize_artifact_rel(
    artifacts_dir: Path,
    raw_path: str,
    run_rel_dir: str,
) -> str | None:
    p = Path(raw_path)
    candidate = p.resolve() if p.is_absolute() else (artifacts_dir / run_rel_dir / p).resolve()
    art_root = artifacts_dir.resolve()
    try:
        rel = candidate.relative_to(art_root).as_posix()
        return rel
    except ValueError:
        return None


def _run_gui_suite(
    db: QaDatabase,
    run_id: int,
    repo_root: Path,
    dry_run: bool,
    gridlock_bin: str,
    artifacts_dir: Path,
    timeout_sec: int,
) -> None:
    _log(f"[qa_runner] Running suite: gui (dry_run={dry_run})")
    script = str(repo_root / "scripts" / "run_gui_e2e.sh")
    run_rel_dir = f"run_{run_id}"
    run_art_dir = artifacts_dir / run_rel_dir
    run_art_dir.mkdir(parents=True, exist_ok=True)

    args = [script, "--timeout", str(timeout_sec)]
    if dry_run:
        args.append("--dry-run")
    if gridlock_bin:
        args.extend(["--gridlock", gridlock_bin])

    rc, stdout, stderr, dur = _exec_cmd(
        args,
        cwd=repo_root,
        extra_env={"GRIDLOCK_ARTIFACT_DIR": str(run_art_dir)},
        timeout_sec=timeout_sec + 15,
    )

    log_rel = f"{run_rel_dir}/gui_e2e.log"
    (artifacts_dir / log_rel).write_text(
        f"--- STDOUT ---\n{stdout}\n--- STDERR ---\n{stderr}\n",
        encoding="utf-8",
    )

    case_by_name: dict[str, int] = {}
    if rc == 0 and (dry_run or "SKIP live Selenium AT-SPI GUI tests" in stdout):
        cid = db.insert_test_case(
            run_id=run_id,
            suite="gui_e2e",
            name="offline-contract-tests",
            profile="dry-run" if dry_run else "offline",
            status="PASS",
            duration_ms=dur,
            stdout=stdout,
            stderr=stderr,
        )
        db.insert_artifact(cid, "log", log_rel)
        case_by_name["offline-contract-tests"] = cid

        db.insert_test_case(
            run_id=run_id,
            suite="gui_e2e",
            name="live-atspi-smoke",
            profile="dry-run" if dry_run else "atspi",
            status="SKIP",
            duration_ms=0,
            stdout=(
                "Dry-run mode: live Wayland/AT-SPI session skipped"
                if dry_run
                else "Skipped: missing live AT-SPI prerequisites"
            ),
            stderr="",
        )
    else:
        status = "PASS" if rc == 0 else "FAIL"
        sid = db.insert_test_case(
            run_id=run_id,
            suite="gui_e2e",
            name="selenium-atspi-smoke",
            profile="atspi",
            status=status,
            duration_ms=dur,
            stdout=stdout,
            stderr=stderr,
        )
        db.insert_artifact(sid, "log", log_rel)
        case_by_name["selenium-atspi-smoke"] = sid

    manifest_path = run_art_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            entries = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(entries, list):
                for entry in entries:
                    if not isinstance(entry, dict) or not isinstance(entry.get("file_path"), str):
                        continue
                    kind = entry.get("kind")
                    if kind not in ("screenshot", "video", "log"):
                        kind = "screenshot"
                    test_name = str(entry.get("test_name") or "selenium-atspi-smoke")
                    tc_id = case_by_name.get(test_name)
                    if tc_id is None:
                        tc_id = db.insert_test_case(
                            run_id=run_id,
                            suite="gui_e2e",
                            name=test_name,
                            profile="atspi",
                            status="FAIL",
                            duration_ms=0,
                            stdout="",
                            stderr=str(entry.get("error") or "Captured failure artifact"),
                        )
                        case_by_name[test_name] = tc_id
                    rel_path = _normalize_artifact_rel(
                        artifacts_dir, entry["file_path"], run_rel_dir
                    )
                    if rel_path:
                        db.insert_artifact(tc_id, kind, rel_path)
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            # Best-effort manifest ingestion; primary test result already saved.
            pass

    _log(f"[qa_runner] Suite gui finished (exit={rc}, {dur} ms)")


def _run_pyatspi_suite(
    db: QaDatabase,
    run_id: int,
    repo_root: Path,
    dry_run: bool,
    gridlock_bin: str,
    artifacts_dir: Path,
    timeout_sec: int,
) -> None:
    _log(f"[qa_runner] Running suite: pyatspi (dry_run={dry_run})")
    script = str(repo_root / "e2e" / "pyatspi_smoke.py")
    run_rel_dir = f"run_{run_id}"
    run_art_dir = artifacts_dir / run_rel_dir
    run_art_dir.mkdir(parents=True, exist_ok=True)

    args = [
        sys.executable,
        script,
        "--workspace",
        str(repo_root),
        "--artifacts-dir",
        str(run_art_dir),
        "--timeout",
        str(min(timeout_sec, 30)),
        "--no-db",
    ]
    if gridlock_bin:
        args.extend(["--gridlock", gridlock_bin])
    if dry_run:
        args.append("--dry-run")

    rc, stdout, stderr, dur = _exec_cmd(args, cwd=repo_root, timeout_sec=timeout_sec + 10)
    status_match = re.search(r"^status:\s*(PASS|FAIL|SKIP)\s*$", stdout, re.MULTILINE)
    if status_match:
        status = status_match.group(1)
    else:
        status = "PASS" if rc == 0 else "FAIL"

    tc_id = db.insert_test_case(
        run_id=run_id,
        suite="gui_e2e",
        name="pyatspi-smoke",
        profile="pyatspi",
        status=status,
        duration_ms=dur,
        stdout=stdout,
        stderr=stderr,
    )

    tree_json = run_art_dir / "latest" / "pyatspi_tree.json"
    if tree_json.is_file():
        db.insert_artifact(tc_id, "log", f"{run_rel_dir}/latest/pyatspi_tree.json")

    _log(f"[qa_runner] Suite pyatspi finished (status={status}, exit={rc}, {dur} ms)")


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


def run_qa_orchestrator(
    *,
    suite: str = "all",
    profile: str = "",
    db_path: str | Path | None = None,
    artifacts_dir: str | Path | None = None,
    gridlock_bin: str | None = None,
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
