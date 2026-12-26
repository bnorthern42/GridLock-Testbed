#!/usr/bin/env python3
"""Lightweight native pyatspi GUI smoke runner for GridLock.

Launches an unmodified Qt6 GridLock binary with
``QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1``, inspects its live AT-SPI2
accessibility tree via system ``python3-pyatspi``, dumps the widget
hierarchy to ``pyatspi_tree.json``, and records run metrics into
``qa_results/results.db``.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from qa.db import open_qa_db  # noqa: E402


def resolve_workspace_root() -> Path:
    """Resolve the repository workspace root path.

    Returns:
        Resolved workspace ``Path``, honoring ``BUILD_WORKSPACE_DIRECTORY``
        under Bazel runs or falling back to ``REPO_ROOT``.
    """
    bwd = os.environ.get("BUILD_WORKSPACE_DIRECTORY")
    if bwd:
        return Path(bwd).resolve()
    return REPO_ROOT


def resolve_gridlock_bin(
    explicit: str | None = None,
    workspace_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Resolve the GridLock executable path.

    Precedence: explicit CLI argument > ``GRIDLOCK_BIN`` environment variable
    > sibling ``../Gridlock/bazel-bin/gridlock``.

    Args:
        explicit: Optional explicit binary path override.
        workspace_root: Optional repository root for sibling discovery.
        env: Optional environment mapping (defaults to ``os.environ``).

    Returns:
        Resolved executable path string, or ``""`` if not found.
    """
    if explicit and explicit.strip():
        return str(Path(explicit.strip()).resolve())

    env_map = os.environ if env is None else env
    env_val = (env_map.get("GRIDLOCK_BIN") or "").strip()
    if env_val:
        return str(Path(env_val).resolve())

    root = (workspace_root or resolve_workspace_root()).resolve()
    for sibling in ("Gridlock", "GridLock"):
        candidate = (root.parent / sibling / "bazel-bin" / "gridlock").resolve()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return ""


def _safe_node_name(node: Any) -> str:
    try:
        return str(getattr(node, "name", "") or "")
    except Exception:
        return ""


def _safe_node_role(node: Any) -> str:
    try:
        fn = getattr(node, "getRoleName", None)
        return str(fn() if callable(fn) else "")
    except Exception:
        return ""


def _safe_children(node: Any) -> list[Any]:
    children: list[Any] = []
    try:
        count = int(getattr(node, "childCount", 0))
    except Exception:
        count = 0
    for idx in range(count):
        try:
            child = node[idx]
            if child is not None:
                children.append(child)
        except Exception:
            continue
    return children


def dump_tree(
    node: Any,
    max_depth: int = 6,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Traverse an AT-SPI2 node up to ``max_depth`` and collect tree metrics.

    Args:
        node: Root AT-SPI2 accessible node to serialize.
        max_depth: Maximum recursion depth below ``node``.

    Returns:
        Tuple ``(tree, stats)`` with the serialized node hierarchy and counts
        for ``total_nodes`` and ``unnamed_nodes``.
    """
    stats = {"total_nodes": 0, "unnamed_nodes": 0}

    def _walk(curr: Any, depth: int) -> dict[str, Any]:
        name = _safe_node_name(curr)
        role = _safe_node_role(curr)
        stats["total_nodes"] += 1
        if not name.strip():
            stats["unnamed_nodes"] += 1

        entry: dict[str, Any] = {
            "name": name,
            "role": role,
            "children": [],
        }
        if depth < max_depth:
            for child in _safe_children(curr):
                entry["children"].append(_walk(child, depth + 1))
        return entry

    tree = _walk(node, 0)
    return tree, stats


def verify_main_window(app_node: Any) -> tuple[bool, str]:
    """Verify at least one non-empty top-level frame or window node exists.

    Args:
        app_node: AT-SPI2 application node for GridLock.

    Returns:
        Tuple ``(ok, message)`` describing main-window verification status.
    """
    children = _safe_children(app_node)
    if not children:
        return False, "AT-SPI application exposes zero top-level children"

    for child in children:
        role = _safe_node_role(child).lower()
        if role in ("frame", "window"):
            grandkids = _safe_children(child)
            if grandkids:
                return (
                    True,
                    f"Found non-empty main {role} '{_safe_node_name(child)}' "
                    f"({len(grandkids)} children)",
                )
            return (
                False,
                f"Main {role} '{_safe_node_name(child)}' has zero accessible children",
            )

    return False, "No top-level frame or window node found under AT-SPI application"


def _detect_git_commit(repo_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(repo_root),
            env={**os.environ, "GIT_PAGER": "cat"},
            capture_output=True,
            text=True,
            timeout=10,
            shell=False,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        # Git metadata is optional in stripped or offline environments.
        pass
    return "unknown"


def _safe_app_pid(app: Any) -> int | None:
    try:
        fn = getattr(app, "get_process_id", None)
        if callable(fn):
            return int(fn())
    except Exception:
        return None
    return None


def _poll_gridlock_app(
    pyatspi_mod: Any,
    timeout_sec: float,
    target_pid: int | None = None,
) -> Any | None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            desktop = pyatspi_mod.Registry.getDesktop(0)
            for app in _safe_children(desktop):
                if target_pid is not None:
                    app_pid = _safe_app_pid(app)
                    if app_pid == target_pid and verify_main_window(app)[0]:
                        return app
                else:
                    app_name = _safe_node_name(app).lower()
                    if "gridlock" in app_name and verify_main_window(app)[0]:
                        return app
        except Exception:
            # Ignore transient AT-SPI bus warnings (e.g.
            # GetApplicationBusAddress)
            pass
        time.sleep(0.25)
    return None


def _terminate_process(proc: subprocess.Popen[str] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except (OSError, subprocess.SubprocessError):
            # Best-effort forced kill after graceful terminate timeout.
            pass
    except (OSError, subprocess.SubprocessError):
        # Process may already have exited during shutdown.
        pass


def main(argv: list[str] | None = None) -> int:
    """Run the pyatspi smoke CLI and persist optional SQLite/JSON artifacts.

    Args:
        argv: Optional CLI argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Exit code ``0`` on pass/skip or ``1`` on failure.
    """
    parser = argparse.ArgumentParser(description="Lightweight pyatspi GUI smoke runner for GridLock")
    parser.add_argument("--gridlock", default=None, help="Path to GridLock binary")
    parser.add_argument("--workspace", default=None, help="Workspace path passed to GridLock")
    parser.add_argument(
        "--config-dir",
        default=None,
        help="Isolated GridLock config directory (defaults to an auto-cleaned temporary directory)",
    )
    parser.add_argument("--timeout", type=float, default=15.0, help="AT-SPI discovery timeout (seconds)")
    parser.add_argument("--max-depth", type=int, default=6, help="Max widget tree dump depth")
    parser.add_argument("--db", default=None, help="SQLite DB path (default: qa_results/results.db)")
    parser.add_argument(
        "--artifacts-dir", default=None, help="Artifacts root (default: qa_results/artifacts)"
    )
    parser.add_argument("--no-db", action="store_true", help="Skip SQLite persistence")
    parser.add_argument("--dry-run", action="store_true", help="Check prerequisites without launching GUI")
    args = parser.parse_args(argv)

    workspace = Path(args.workspace).resolve() if args.workspace else resolve_workspace_root()
    db_path = Path(args.db).resolve() if args.db else (workspace / "qa_results" / "results.db")
    artifacts_dir = (
        Path(args.artifacts_dir).resolve()
        if args.artifacts_dir
        else (workspace / "qa_results" / "artifacts")
    )
    gridlock_bin = resolve_gridlock_bin(args.gridlock, workspace_root=workspace)

    pyatspi_available = False
    pyatspi_mod: Any = None
    try:
        import pyatspi  # type: ignore[import-not-found]

        pyatspi_mod = pyatspi
        pyatspi_available = True
    except ImportError:
        pyatspi_available = False

    t0 = time.monotonic()
    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    status = "PASS"
    tree_payload: dict[str, Any] | None = None
    app_name = "(none)"
    matched_pid: int | None = None
    total_nodes = 0
    unnamed_nodes = 0

    if args.dry_run:
        status = "SKIP"
        stdout_lines.append(f"[pyatspi_smoke] dry-run: pyatspi_available={pyatspi_available}")
        stdout_lines.append(f"[pyatspi_smoke] dry-run: gridlock_bin={gridlock_bin or '(not found)'}")
        stdout_lines.append("[pyatspi_smoke] dry-run: skipped live GUI launch")
    elif not pyatspi_available:
        status = "SKIP"
        stdout_lines.append("[pyatspi_smoke] SKIP: python3-pyatspi is not installed")
    elif (
        not gridlock_bin
        or not Path(gridlock_bin).is_file()
        or not os.access(gridlock_bin, os.X_OK)
    ):
        status = "FAIL"
        stderr_lines.append(
            "[pyatspi_smoke] FAIL: GridLock binary missing or not "
            f"executable: {gridlock_bin or '(unset)'}"
        )
    else:
        proc: subprocess.Popen[str] | None = None
        tmp_cfg_dir: tempfile.TemporaryDirectory[str] | None = None
        launch_env = {
            **os.environ,
            "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1",
        }
        try:
            if args.config_dir:
                effective_cfg = Path(args.config_dir).resolve()
                effective_cfg.mkdir(parents=True, exist_ok=True)
            else:
                tmp_cfg_dir = tempfile.TemporaryDirectory(prefix="gridlock-smoke-cfg-")
                effective_cfg = Path(tmp_cfg_dir.name)
            stdout_lines.append(
                f"[pyatspi_smoke] Launching {gridlock_bin} against {workspace} (--config-dir {effective_cfg})"
            )
            proc = subprocess.Popen(
                [gridlock_bin, str(workspace), "--config-dir", str(effective_cfg)],
                cwd=str(workspace),
                env=launch_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                shell=False,
            )
            app_node = _poll_gridlock_app(pyatspi_mod, args.timeout, target_pid=proc.pid)
            if app_node is None:
                status = "FAIL"
                stderr_lines.append(
                    f"[pyatspi_smoke] FAIL: Timed out after {args.timeout}s waiting for GridLock (pid={proc.pid}) in AT-SPI2"
                )
            else:
                app_name = _safe_node_name(app_node)
                matched_pid = _safe_app_pid(app_node) or proc.pid
                ok_win, win_msg = verify_main_window(app_node)
                tree_dict, stats = dump_tree(app_node, max_depth=max(1, args.max_depth))
                total_nodes = stats["total_nodes"]
                unnamed_nodes = stats["unnamed_nodes"]
                tree_payload = {
                    "app_name": app_name,
                    "pid": matched_pid,
                    "main_window_ok": ok_win,
                    "main_window_message": win_msg,
                    "stats": stats,
                    "tree": tree_dict,
                }
                stdout_lines.append(f"[pyatspi_smoke] {win_msg}")
                if not ok_win:
                    status = "FAIL"
                    stderr_lines.append(f"[pyatspi_smoke] FAIL: {win_msg}")
        except Exception as exc:
            status = "FAIL"
            stderr_lines.append(f"[pyatspi_smoke] FAIL: {exc}")
        finally:
            _terminate_process(proc)
            if proc is not None:
                try:
                    out_tail, err_tail = proc.communicate(timeout=1.0)
                    if out_tail:
                        stdout_lines.append(out_tail.strip())
                    if err_tail:
                        stderr_lines.append(err_tail.strip())
                except (OSError, subprocess.SubprocessError):
                    # Best-effort stdout/stderr drain after process exit.
                    pass
            if tmp_cfg_dir is not None:
                tmp_cfg_dir.cleanup()

    duration_ms = int((time.monotonic() - t0) * 1000)
    stdout_text = "\n".join(line for line in stdout_lines if line)
    stderr_text = "\n".join(line for line in stderr_lines if line)

    run_id: int | None = None
    artifact_rel: str | None = None

    if not args.no_db:
        with open_qa_db(db_path) as db:
            run_id = db.create_run(
                git_commit=_detect_git_commit(workspace),
                gridlock_bin=gridlock_bin or "(auto/unset)",
                host_os=f"{platform.system().lower()}-{platform.machine()}",
            )
            tc_id = db.insert_test_case(
                run_id=run_id,
                suite="gui_e2e",
                name="pyatspi-smoke",
                profile="pyatspi",
                status=status,
                duration_ms=duration_ms,
                stdout=stdout_text,
                stderr=stderr_text,
            )
            if tree_payload is not None:
                run_art_dir = artifacts_dir / str(run_id)
                run_art_dir.mkdir(parents=True, exist_ok=True)
                tree_file = run_art_dir / "pyatspi_tree.json"
                tree_file.write_text(json.dumps(tree_payload, indent=2) + "\n", encoding="utf-8")
                artifact_rel = f"{run_id}/pyatspi_tree.json"
                db.insert_artifact(tc_id, "log", artifact_rel)
            db.finalize_run(run_id, duration_ms=duration_ms)
    elif tree_payload is not None:
        out_dir = artifacts_dir / "latest"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "pyatspi_tree.json").write_text(
            json.dumps(tree_payload, indent=2) + "\n", encoding="utf-8"
        )
        artifact_rel = "latest/pyatspi_tree.json"

    if stdout_text:
        print(stdout_text, flush=True)
    if stderr_text:
        print(stderr_text, file=sys.stderr, flush=True)

    print("", flush=True)
    print(f"Run ID: {run_id if run_id is not None else 'none'}", flush=True)
    print(f"app.name: {app_name}", flush=True)
    print(f"pid: {matched_pid if matched_pid is not None else 'none'}", flush=True)
    print(f"total_nodes: {total_nodes}", flush=True)
    print(f"unnamed_nodes: {unnamed_nodes}", flush=True)
    print(f"status: {status}", flush=True)
    if artifact_rel:
        print(f"artifact: {artifact_rel}", flush=True)

    return 1 if status == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
