"""Live pyatspi GUI tests for session persistence, layout recovery, and negative resilience paths."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)

CHILD_ORPHAN_COMMS: frozenset[str] = frozenset(
    {"mpirun", "orted", "prted", "gdb", "lldb-dap", "lldb-vscode"}
)


def _safe_role_name(node: Any) -> str:
    try:
        return str(node.getRoleName() or "").strip().lower()
    except Exception:
        return ""


def prepare_corrupt_config_dir(tmp_dir: str | Path) -> Path:
    """Create an isolated config directory containing a syntactically malformed settings.toml."""
    cfg_dir = Path(tmp_dir).resolve()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "settings.toml").write_text("[broken = {{{\nnot valid toml = = =\n", encoding="utf-8")
    return cfg_dir


def verify_session_file_created(path: str | Path) -> bool:
    """Return True iff path exists as a regular file with non-zero byte size."""
    p = Path(path)
    return p.is_file() and p.stat().st_size > 0


def detect_child_orphans(
    before_pids: dict[int, str],
    after_pids: dict[int, str],
) -> list[tuple[int, str]]:
    """Return sorted list of (pid, comm) entries present in after_pids but absent from before_pids."""
    return sorted((pid, comm) for pid, comm in after_pids.items() if pid not in before_pids)


def _snapshot_child_pids() -> dict[int, str]:
    found: dict[int, str] = {}
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return found
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat_text = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lparen = stat_text.find("(")
        rparen = stat_text.rfind(")")
        if lparen < 0 or rparen <= lparen:
            continue
        comm = stat_text[lparen + 1 : rparen]
        rest = stat_text[rparen + 2 :].split()
        if rest and rest[0] == "Z":
            continue
        if comm in CHILD_ORPHAN_COMMS:
            found[int(entry.name)] = comm
    return found


def _is_showing(node: Any) -> bool:
    states = get_state_names(node)
    return "showing" in states or "visible" in states


def _find_visible_dialogs(app: Any, main_frame: Any) -> list[Any]:
    dialogs: list[Any] = []
    main_name = _safe_node_name(main_frame)
    try:
        count = app.childCount
    except Exception:
        return dialogs
    for idx in range(count):
        try:
            child = app.getChildAtIndex(idx)
        except Exception:
            continue
        if child is None:
            continue
        role = _safe_role_name(child)
        if role in ("dialog", "alert", "file chooser") and _is_showing(child):
            dialogs.append(child)
        elif role in ("frame", "window") and _safe_node_name(child) != main_name and _is_showing(child):
            dialogs.append(child)
    return dialogs


def _trigger_menu_subprocess(target_pid: int, *menu_path: str) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.pyatspi_harness import find_first, invoke_action",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "cur = find_first(app[0], role='menu bar', max_depth=3)",
            "path = sys.argv[2:]",
            "for i, label in enumerate(path):",
            "    depth = 2 if i == 0 else 5",
            "    nxt = find_first(cur, role='menu item', name=label, max_depth=depth)",
            "    if nxt is None:",
            "        nxt = find_first(cur, role='menu', name=label, max_depth=depth)",
            "    if nxt is None:",
            "        sys.exit(3)",
            "    cur = nxt",
            "    if i < len(path) - 1:",
            "        try:",
            "            invoke_action(cur)",
            "        except Exception:",
            "            pass",
            "invoke_action(cur)",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), *menu_path],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _finish_helper(proc: subprocess.Popen[str]) -> None:
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2.0)


def _dismiss_dialogs(app: Any, main_frame: Any) -> int:
    dismissed = 0
    for dlg in _find_visible_dialogs(app, main_frame):
        for btn_name in ("Cancel", "Close", "OK", "No"):
            btn = find_first(dlg, role="button", name=btn_name, max_depth=8)
            if btn is not None and is_enabled(btn):
                try:
                    invoke_action(btn, "Press")
                except Exception:
                    pass
                dismissed += 1
                break
    return dismissed


def _assert_frame_responsive(frame: Any) -> None:
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Main frame lost its menu bar")
    file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
    if file_menu is None or not is_enabled(file_menu):
        raise AssertionError("File menu is missing or disabled")


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiSessionsAndResilienceLive(unittest.TestCase):
    """Live AT-SPI2 tests for session save/reload, layout recovery, and negative error resilience."""

    def test_01_session_save_reload_and_layout_recovery(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        with tempfile.TemporaryDirectory(prefix="gridlock-session-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "sample.c").write_text("int main(int argc, char **argv) { return argc; }\n", encoding="utf-8")

            c17_src = REPO_ROOT / "build" / "bin" / "c17_demo"
            if c17_src.is_file():
                shutil.copy2(c17_src, ws_dir / "c17_demo")

            saved_session_path: Path | None = None
            explicit_save_target = tmp_path / "saved_session.toml"
            snapshot_name = "e2e_snap"

            # Phase A: Add breakpoint + watch, save session, and test layout recovery actions
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                self.assertIsNotNone(bp_edit)
                self.assertIsNotNone(bp_add)
                set_text(bp_edit, "main")
                invoke_action(bp_add, "Press")

                watch_panel = find_first(session.frame, role="panel", name="Watch", max_depth=3)
                watch_edit = find_first(watch_panel, role="text", name="Watch expression", max_depth=6)
                watch_add = find_first(watch_panel, role="button", name="+ Watch", max_depth=6)
                self.assertIsNotNone(watch_edit)
                self.assertIsNotNone(watch_add)
                set_text(watch_edit, "argc")
                invoke_action(watch_add, "Press")

                # Verify File -> Save Session As... & File -> Load Session... exist and are enabled
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                self.assertIsNotNone(file_menu)
                save_as_item = find_first(file_menu, role="menu item", name="Save Session As...", max_depth=5)
                load_item = find_first(file_menu, role="menu item", name="Load Session...", max_depth=5)
                self.assertIsNotNone(save_as_item)
                self.assertIsNotNone(load_item)
                self.assertTrue(is_enabled(save_as_item))
                self.assertTrue(is_enabled(load_item))

                # Trigger File -> Save Session As... and save if Qt renders an in-app QFileDialog
                save_helper = _trigger_menu_subprocess(session.pid, "File", "Save Session As...")
                try:
                    time.sleep(0.5)
                    dlgs = _find_visible_dialogs(session.app, session.frame)
                    if dlgs:
                        dlg = dlgs[0]
                        edits = find_all(dlg, role="text", max_depth=8)
                        save_btn = find_first(dlg, role="button", name="Save", max_depth=8)
                        if edits and save_btn is not None and is_enabled(save_btn):
                            set_text(edits[0], str(explicit_save_target))
                            invoke_action(save_btn, "Press")
                            wait_for(
                                lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
                                timeout=5.0,
                                interval=0.1,
                                description="Save Session As dialog closed",
                            )
                            if verify_session_file_created(explicit_save_target):
                                saved_session_path = explicit_save_target
                        else:
                            _dismiss_dialogs(session.app, session.frame)
                finally:
                    _finish_helper(save_helper)

                # Always also save a named workspace snapshot (in-process QInputDialog -> .gridlock/sessions/<name>.toml)
                snap_helper = _trigger_menu_subprocess(
                    session.pid, "File", "Session Snapshots", "Save Named Snapshot..."
                )
                try:
                    dlg = wait_for(
                        lambda: (ds[0] if (ds := _find_visible_dialogs(session.app, session.frame)) else None),
                        timeout=5.0,
                        interval=0.1,
                        description="Save Session Snapshot dialog",
                    )
                    edits = find_all(dlg, role="text", max_depth=6)
                    ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
                    self.assertGreater(len(edits), 0, "Expected text input in Save Session Snapshot dialog")
                    self.assertIsNotNone(ok_btn, "Expected OK button in Save Session Snapshot dialog")
                    set_text(edits[0], snapshot_name)
                    invoke_action(ok_btn, "Press")
                    wait_for(
                        lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
                        timeout=5.0,
                        interval=0.1,
                        description="Save Session Snapshot dialog closed",
                    )
                finally:
                    _finish_helper(snap_helper)

                snap_file = ws_dir / ".gridlock" / "sessions" / f"{snapshot_name}.toml"
                wait_for(
                    lambda: verify_session_file_created(snap_file),
                    timeout=5.0,
                    interval=0.1,
                    description=f"Session snapshot written to {snap_file}",
                )
                if saved_session_path is None:
                    saved_session_path = snap_file

                # Layout reset & view recovery: ZEN Editing Mode (on -> off), Redock All, Reset Default Layout
                view_menu = find_first(mb, role="menu item", name="View", max_depth=2)
                self.assertIsNotNone(view_menu, "View menu not found")
                zen_item = find_first(view_menu, role="menu item", name="ZEN Editing Mode", max_depth=5)
                redock_item = find_first(view_menu, role="menu item", name="Redock All Floating Panels", max_depth=5)
                reset_item = find_first(view_menu, role="menu item", name="Reset Default Window Layout", max_depth=5)
                self.assertIsNotNone(zen_item, "View -> ZEN Editing Mode not found")
                self.assertIsNotNone(redock_item, "View -> Redock All Floating Panels not found")
                self.assertIsNotNone(reset_item, "View -> Reset Default Window Layout not found")

                invoke_action(zen_item)
                time.sleep(0.25)
                _assert_frame_responsive(session.frame)
                invoke_action(zen_item)
                time.sleep(0.25)
                _assert_frame_responsive(session.frame)

                invoke_action(redock_item)
                time.sleep(0.2)
                _assert_frame_responsive(session.frame)

                reset_helper = _trigger_menu_subprocess(session.pid, "View", "Reset Default Window Layout")
                try:
                    time.sleep(0.35)
                    # Confirm if a reset layout dialog appears, or continue cleanly if immediate
                    for dlg in _find_visible_dialogs(session.app, session.frame):
                        ok_or_yes = (
                            find_first(dlg, role="button", name="Yes", max_depth=6)
                            or find_first(dlg, role="button", name="OK", max_depth=6)
                            or find_first(dlg, role="button", name="Cancel", max_depth=6)
                        )
                        if ok_or_yes is not None and is_enabled(ok_or_yes):
                            invoke_action(ok_or_yes, "Press")
                finally:
                    _finish_helper(reset_helper)
                _assert_frame_responsive(session.frame)

            self.assertIsNotNone(saved_session_path)
            assert saved_session_path is not None
            self.assertTrue(verify_session_file_created(saved_session_path))

            # Phase B: Launch fresh GridLockSession with same isolated config-dir & reload saved session
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir), "--session", snapshot_name],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as reloaded:
                _assert_frame_responsive(reloaded.frame)
                self.assertEqual(
                    len(_find_visible_dialogs(reloaded.app, reloaded.frame)),
                    0,
                    "Unexpected modal dialog hang after session reload",
                )
                mb = find_first(reloaded.frame, role="menu bar", max_depth=3)
                file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                recent_menu = find_first(file_menu, role="menu item", name="Recent Sessions", max_depth=5)
                if recent_menu is None:
                    recent_menu = find_first(file_menu, role="menu", name="Recent Sessions", max_depth=5)
                self.assertIsNotNone(recent_menu, "File -> Recent Sessions submenu not found")

                # Verify File -> Load Session... dialog opens and dismisses cleanly if in-app
                load_helper = _trigger_menu_subprocess(reloaded.pid, "File", "Load Session...")
                try:
                    time.sleep(0.45)
                    _dismiss_dialogs(reloaded.app, reloaded.frame)
                finally:
                    _finish_helper(load_helper)
                _assert_frame_responsive(reloaded.frame)

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")

    def test_02_negative_resilience_missing_target_corrupt_toml_and_empty_workspace(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        with tempfile.TemporaryDirectory(prefix="gridlock-resilience-") as tmp:
            tmp_path = Path(tmp)

            # 1. Missing target binary must exit cleanly with clear error (no segfault or hang)
            cfg_missing = tmp_path / "cfg_missing"
            ws_missing = tmp_path / "ws_missing"
            cfg_missing.mkdir(parents=True, exist_ok=True)
            ws_missing.mkdir(parents=True, exist_ok=True)
            missing_target = "/tmp/nonexistent_gridlock_target_99999"
            missing_proc = subprocess.run(
                [gridlock_bin, missing_target, "--config-dir", str(cfg_missing)],
                cwd=str(ws_missing),
                capture_output=True,
                text=True,
                timeout=10.0,
                shell=False,
                check=False,
            )
            self.assertGreaterEqual(
                missing_proc.returncode,
                0,
                f"GridLock crashed with signal {-missing_proc.returncode} on missing target",
            )
            self.assertNotEqual(
                missing_proc.returncode,
                0,
                "Expected non-zero exit when launching nonexistent target binary",
            )
            combined_err = f"{missing_proc.stdout}\n{missing_proc.stderr}".lower()
            self.assertTrue(
                "does not exist" in combined_err or "not found" in combined_err or "error" in combined_err,
                f"Expected clear missing-target error message, got: {combined_err!r}",
            )

            # 2. Corrupt config TOML must recover cleanly without crashing
            corrupt_cfg = prepare_corrupt_config_dir(tmp_path / "cfg_corrupt")
            ws_corrupt = tmp_path / "ws_corrupt"
            ws_corrupt.mkdir(parents=True, exist_ok=True)
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_corrupt,
                extra_args=["--config-dir", str(corrupt_cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                self.assertIsNone(session.proc.poll(), "GridLock crashed on corrupt settings.toml")
                _dismiss_dialogs(session.app, session.frame)
                _assert_frame_responsive(session.frame)

            # 3. Empty temp workspace must load cleanly with zero crashes
            cfg_empty = tmp_path / "cfg_empty"
            ws_empty = tmp_path / "ws_empty"
            cfg_empty.mkdir(parents=True, exist_ok=True)
            ws_empty.mkdir(parents=True, exist_ok=True)
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_empty,
                extra_args=["--config-dir", str(cfg_empty)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                self.assertIsNone(session.proc.poll(), "GridLock crashed on empty workspace")
                _assert_frame_responsive(session.frame)

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")


if __name__ == "__main__":
    unittest.main()
