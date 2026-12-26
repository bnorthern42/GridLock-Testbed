"""Live pyatspi GUI tests for session persistence, layout recovery, and negative
resilience paths.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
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


def prepare_corrupt_workspace_settings_dir(tmp_dir: str | Path) -> Path:
    """Create a disposable workspace containing a syntactically malformed
    .gridlock/settings.toml.
    """
    ws_dir = Path(tmp_dir).resolve()
    gl_dir = ws_dir / ".gridlock"
    gl_dir.mkdir(parents=True, exist_ok=True)
    (gl_dir / "settings.toml").write_text("[broken = {{{\nnot valid toml = = =\n", encoding="utf-8")
    return ws_dir


def prepare_corrupt_config_toml_dir(tmp_dir: str | Path) -> Path:
    """Create an isolated config directory containing a syntactically malformed
    config.toml.
    """
    cfg_dir = Path(tmp_dir).resolve()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.toml").write_text(
        "[appearance\nbroken_key = {{{ not valid toml\n",
        encoding="utf-8",
    )
    return cfg_dir


def prepare_corrupt_state_toml_dir(tmp_dir: str | Path) -> Path:
    """Create an isolated config directory containing a syntactically malformed
    state/state.toml.
    """
    cfg_dir = Path(tmp_dir).resolve()
    state_dir = cfg_dir / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "state.toml").write_text(
        "[window\ncorrupt_state = [[[ invalid toml\n",
        encoding="utf-8",
    )
    return cfg_dir


def verify_restored_session_docks(
    bp_texts: Sequence[str],
    watch_texts: Sequence[str],
    *,
    expected_bp: str = "main",
    expected_watch: str = "argc",
) -> tuple[bool, str]:
    """Verify that expected_bp appears in Breakpoints dock items and
    expected_watch in Watch dock items.
    """
    bp_clean = [str(t or "").strip() for t in bp_texts if str(t or "").strip()]
    watch_clean = [str(t or "").strip() for t in watch_texts if str(t or "").strip()]
    bp_ok = any(expected_bp in t for t in bp_clean)
    watch_ok = any(expected_watch in t for t in watch_clean)
    missing: list[str] = []
    if not bp_ok:
        missing.append(f"breakpoint '{expected_bp}' missing from Breakpoints dock (got {bp_clean!r})")
    if not watch_ok:
        missing.append(f"watch '{expected_watch}' missing from Watch dock (got {watch_clean!r})")
    if missing:
        return False, "; ".join(missing)
    return True, ""


def _safe_query_text(node: Any) -> str:
    try:
        txt = node.queryText()
        if txt is not None:
            return str(txt.getText(0, -1) or "")
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    return ""


def _collect_container_item_texts(
    container: Any,
    *,
    max_depth: int = 6,
) -> list[str]:
    """Collect visible/accessible item strings from table cells, tree items, and
    column headers.
    """
    if container is None:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for node in find_all(container, max_depth=max_depth):
        role = _safe_role_name(node)
        if role not in ("table cell", "tree item", "table column header", "list item", "label"):
            continue
        for candidate in (_safe_node_name(node).strip(), _safe_query_text(node).strip()):
            if candidate and candidate not in seen:
                seen.add(candidate)
                out.append(candidate)
    return out


def verify_session_file_created(path: str | Path) -> bool:
    """Return True iff path exists as a regular file with non-zero byte size."""
    p = Path(path)
    return p.is_file() and p.stat().st_size > 0


def detect_child_orphans(
    before_pids: dict[int, str],
    after_pids: dict[int, str],
) -> list[tuple[int, str]]:
    """Return sorted list of (pid, comm) entries present in after_pids but absent
    from before_pids.
    """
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


def find_visible_dialog(
    app: Any,
    main_frame: Any,
    *,
    title_contains: str | None = None,
) -> Any | None:
    """Return the first visible dialog (optionally matching case-insensitive
    title_contains).
    """
    needle = title_contains.strip().lower() if title_contains else None
    for dlg in _find_visible_dialogs(app, main_frame):
        if needle is None or needle in _safe_node_name(dlg).lower():
            return dlg
    return None


def walk_and_trigger_menu(
    menu_bar: Any,
    menu_path: Sequence[str],
    *,
    step_timeout: float = 3.0,
    interval: float = 0.05,
) -> Any:
    """Walk a Qt6 menu/submenu path waiting for lazy QMenu::aboutToShow
    population, then invoke leaf.
    """
    if menu_bar is None:
        raise AssertionError("Menu bar node is None")
    path = [str(label) for label in menu_path if str(label)]
    if not path:
        raise ValueError("menu_path must not be empty")

    cur = menu_bar
    for idx, label in enumerate(path):
        depth = 2 if idx == 0 else 5

        def _find_child(
            parent_node: Any = cur,
            lbl: str = label,
            d: int = depth,
        ) -> Any | None:
            found = find_first(parent_node, role="menu item", name=lbl, max_depth=d)
            if found is None:
                found = find_first(parent_node, role="menu", name=lbl, max_depth=d)
            return found

        nxt = wait_for(
            _find_child,
            timeout=step_timeout,
            interval=interval,
            description=f"menu entry '{label}' under '{' -> '.join(path[:idx]) or 'menu bar'}'",
        )
        cur = nxt
        if idx < len(path) - 1:
            try:
                invoke_action(cur)
            except Exception:
                # Best-effort AT-SPI2/UI probe; continue on transient error.
                pass

    invoke_action(cur)
    return cur


def _trigger_menu_subprocess(
    target_pid: int,
    *menu_path: str,
) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.common.pyatspi_harness import find_first, wait_for",
            "from e2e.config.test_gui_sessions_and_resilience import walk_and_trigger_menu",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "mb = wait_for(lambda: find_first(app[0], role='menu bar', max_depth=3), timeout=3.0, interval=0.05, description='menu bar')",
            "walk_and_trigger_menu(mb, sys.argv[2:], step_timeout=3.0, interval=0.05)",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), *menu_path],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
    )


def _finish_helper(proc: subprocess.Popen[str]) -> tuple[int | None, str]:
    stderr_out = ""
    try:
        _, stderr_out = proc.communicate(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        _, stderr_out = proc.communicate(timeout=2.0)
    return proc.returncode, (stderr_out or "").strip()


def _open_menu_dialog(
    app: Any,
    main_frame: Any,
    target_pid: int,
    *menu_path: str,
    title_contains: str | None = None,
    timeout: float = 6.0,
    retries: int = 2,
) -> tuple[Any, subprocess.Popen[str]]:
    """Invoke a modal menu action in a helper subprocess and wait for its visible
    dialog.
    """
    last_err = ""
    attempts = max(1, int(retries))
    for attempt in range(1, attempts + 1):
        if _find_visible_dialogs(app, main_frame):
            _dismiss_dialogs(app, main_frame)
            time.sleep(0.15)
        helper = _trigger_menu_subprocess(target_pid, *menu_path)
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            dlg = find_visible_dialog(app, main_frame, title_contains=title_contains)
            if dlg is not None:
                return dlg, helper
            rc = helper.poll()
            if rc is not None:
                _, err_txt = _finish_helper(helper)
                # Re-check once in case dialog appeared right as helper exited
                dlg = find_visible_dialog(app, main_frame, title_contains=title_contains)
                if dlg is not None:
                    return dlg, helper
                last_err = f"attempt {attempt}/{attempts} helper rc={rc} stderr={err_txt!r}"
                break
            time.sleep(0.1)
        else:
            rc, err_txt = _finish_helper(helper)
            last_err = f"attempt {attempt}/{attempts} timed out after {timeout:.1f}s (helper rc={rc} stderr={err_txt!r})"

    label = title_contains or " -> ".join(menu_path)
    raise TimeoutError(f"Timed out waiting for {label} dialog ({last_err})")


def _dismiss_dialogs(app: Any, main_frame: Any) -> int:
    dismissed = 0
    for dlg in _find_visible_dialogs(app, main_frame):
        for btn_name in ("Cancel", "Close", "OK", "No"):
            btn = find_first(dlg, role="button", name=btn_name, max_depth=8)
            if btn is not None and is_enabled(btn):
                try:
                    invoke_action(btn, "Press")
                except Exception:
                    # Best-effort AT-SPI2/UI probe; continue on transient error.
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
    """Live AT-SPI2 tests for session save/reload, layout recovery, and negative
    error resilience.
    """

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

            # Phase A: Add breakpoint + watch, save session, and test layout
            # recovery actions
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
                bp_tree = find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
                self.assertIsNotNone(bp_tree, "Breakpoints list tree not found in Phase A")
                wait_for(
                    lambda: any("main" in t for t in _collect_container_item_texts(bp_tree)),
                    timeout=4.0,
                    interval=0.1,
                    description="'main' breakpoint added in Phase A",
                )

                watch_panel = find_first(session.frame, role="panel", name="Watch", max_depth=3)
                watch_edit = find_first(watch_panel, role="text", name="Watch expression", max_depth=6)
                watch_add = find_first(watch_panel, role="button", name="+ Watch", max_depth=6)
                self.assertIsNotNone(watch_edit)
                self.assertIsNotNone(watch_add)
                set_text(watch_edit, "argc")
                invoke_action(watch_add, "Press")
                watch_table = find_first(watch_panel, role="table", name="Watch expressions", max_depth=6)
                self.assertIsNotNone(watch_table, "Watch expressions table not found in Phase A")
                wait_for(
                    lambda: any("argc" in t for t in _collect_container_item_texts(watch_table)),
                    timeout=4.0,
                    interval=0.1,
                    description="'argc' watch expression added in Phase A",
                )

                # Verify File -> Save Session As... & File -> Load Session...
                # exist and are enabled
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                self.assertIsNotNone(file_menu)
                save_as_item = find_first(file_menu, role="menu item", name="Save Session As...", max_depth=5)
                load_item = find_first(file_menu, role="menu item", name="Load Session...", max_depth=5)
                self.assertIsNotNone(save_as_item)
                self.assertIsNotNone(load_item)
                self.assertTrue(is_enabled(save_as_item))
                self.assertTrue(is_enabled(load_item))

                # Trigger File -> Save Session As... and save if Qt renders an
                # in-app QFileDialog
                save_helper = _trigger_menu_subprocess(session.pid, "File", "Save Session As...")
                try:
                    save_deadline = time.monotonic() + 2.5
                    dlg = None
                    while time.monotonic() < save_deadline:
                        dlg = find_visible_dialog(session.app, session.frame, title_contains="Save Session")
                        if dlg is not None:
                            break
                        if save_helper.poll() is not None:
                            break
                        time.sleep(0.1)
                    if dlg is not None:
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
                            wait_for(
                                lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
                                timeout=5.0,
                                interval=0.1,
                                description="Save Session As dialog dismissed",
                            )
                finally:
                    _finish_helper(save_helper)

                # Always also save a named workspace snapshot (in-process
                # QInputDialog -> .gridlock/sessions/<name>.toml)
                dlg, snap_helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "File",
                    "Session Snapshots",
                    "Save Named Snapshot...",
                    title_contains="Save Session Snapshot",
                    timeout=6.0,
                    retries=2,
                )
                try:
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

                # Layout reset & view recovery: ZEN Editing Mode (on -> off),
                # Redock All, Reset Default Layout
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
                    # Confirm if a reset layout dialog appears, or continue
                    # cleanly if immediate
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

            # Phase B: Launch fresh GridLockSession with same isolated
            # config-dir & reload saved session.
            # Use --session=<name> so Qt6 QGuiApplication does not intercept
            # space-separated "--session <name>"
            # as its X11/XSMP session-restoration flag before
            # CliParser::process(app) runs.
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir), f"--session={snapshot_name}"],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as reloaded:
                _assert_frame_responsive(reloaded.frame)
                self.assertEqual(
                    len(_find_visible_dialogs(reloaded.app, reloaded.frame)),
                    0,
                    "Unexpected modal dialog hang after session reload",
                )

                # Explicitly assert main breakpoint and argc watch expression
                # restored in their docks
                bp_panel_b = find_first(reloaded.frame, role="panel", name="Breakpoints", max_depth=3)
                self.assertIsNotNone(bp_panel_b, "Breakpoints dock panel missing after --session reload")
                bp_tree_b = find_first(bp_panel_b, role="tree", name="Breakpoints list", max_depth=6)
                self.assertIsNotNone(bp_tree_b, "Breakpoints list tree missing after --session reload")

                watch_panel_b = find_first(reloaded.frame, role="panel", name="Watch", max_depth=3)
                self.assertIsNotNone(watch_panel_b, "Watch dock panel missing after --session reload")
                watch_table_b = find_first(watch_panel_b, role="table", name="Watch expressions", max_depth=6)
                self.assertIsNotNone(watch_table_b, "Watch expressions table missing after --session reload")

                def _check_restored() -> tuple[list[str], list[str]] | None:
                    bps = _collect_container_item_texts(bp_tree_b)
                    watches = _collect_container_item_texts(watch_table_b)
                    ok, _ = verify_restored_session_docks(
                        bps, watches, expected_bp="main", expected_watch="argc"
                    )
                    return (bps, watches) if ok else None

                try:
                    wait_for(
                        _check_restored,
                        timeout=6.0,
                        interval=0.15,
                        description="restored 'main' breakpoint and 'argc' watch expression",
                    )
                except TimeoutError:
                    bps_now = _collect_container_item_texts(bp_tree_b)
                    watches_now = _collect_container_item_texts(watch_table_b)
                    ok, reason = verify_restored_session_docks(
                        bps_now, watches_now, expected_bp="main", expected_watch="argc"
                    )
                    self.assertTrue(ok, f"Session restore check failed: {reason}")

                # Expand File -> Recent Sessions and click a real
                # recent-session entry
                mb = find_first(reloaded.frame, role="menu bar", max_depth=3)
                file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                self.assertIsNotNone(file_menu, "File menu not found")
                recent_menu = find_first(file_menu, role="menu item", name="Recent Sessions", max_depth=5)
                if recent_menu is None:
                    recent_menu = find_first(file_menu, role="menu", name="Recent Sessions", max_depth=5)
                self.assertIsNotNone(recent_menu, "File -> Recent Sessions submenu not found")

                try:
                    invoke_action(file_menu)
                    time.sleep(0.1)
                    invoke_action(recent_menu)
                except Exception:
                    # Best-effort AT-SPI2/UI probe; continue on transient error.
                    pass

                def _find_clickable_recent_item() -> Any | None:
                    for item in find_all(recent_menu, role="menu item", max_depth=4):
                        nm = _safe_node_name(item).strip()
                        low = nm.lower()
                        if not nm or low in (
                            "recent sessions",
                            "(no recent sessions)",
                            "clear recent sessions",
                        ):
                            continue
                        if is_enabled(item):
                            return item
                    return None

                recent_entry = wait_for(
                    _find_clickable_recent_item,
                    timeout=4.0,
                    interval=0.1,
                    description="enabled entry inside File -> Recent Sessions",
                )
                invoke_action(recent_entry)
                time.sleep(0.35)
                _dismiss_dialogs(reloaded.app, reloaded.frame)
                _assert_frame_responsive(reloaded.frame)

                # Verify File -> Load Session... dialog opens and dismisses
                # cleanly if in-app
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

            # 1. Missing target binary must exit cleanly with clear error (no
            # segfault or hang)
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

            # 2. Corrupt workspace <ws>/.gridlock/settings.toml must recover
            # cleanly without crashing
            cfg_corrupt = tmp_path / "cfg_corrupt"
            cfg_corrupt.mkdir(parents=True, exist_ok=True)
            ws_corrupt = prepare_corrupt_workspace_settings_dir(tmp_path / "ws_corrupt")
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_corrupt,
                extra_args=["--config-dir", str(cfg_corrupt)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                self.assertIsNone(session.proc.poll(), "GridLock crashed on corrupt .gridlock/settings.toml")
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

    def test_03_corrupt_config_toml_and_state_toml_startup(self) -> None:
        """Verify GridLock recovers cleanly at startup from corrupt config.toml
        and corrupt state.toml.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        with tempfile.TemporaryDirectory(prefix="gridlock-corrupt-toml-") as tmp:
            tmp_path = Path(tmp)

            # 1. Corrupt config.toml under isolated --config-dir
            corrupt_config_dir = prepare_corrupt_config_toml_dir(tmp_path / "cfg_bad_config")
            ws_a = tmp_path / "ws_bad_config"
            ws_a.mkdir(parents=True, exist_ok=True)
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_a,
                extra_args=["--config-dir", str(corrupt_config_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                self.assertIsNone(session.proc.poll(), "GridLock crashed on corrupt config.toml")
                _dismiss_dialogs(session.app, session.frame)
                _assert_frame_responsive(session.frame)

            # 2. Corrupt state.toml under isolated --config-dir/state/state.toml
            corrupt_state_dir = prepare_corrupt_state_toml_dir(tmp_path / "cfg_bad_state")
            ws_b = tmp_path / "ws_bad_state"
            ws_b.mkdir(parents=True, exist_ok=True)
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_b,
                extra_args=["--config-dir", str(corrupt_state_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                self.assertIsNone(session.proc.poll(), "GridLock crashed on corrupt state.toml")
                _dismiss_dialogs(session.app, session.frame)
                _assert_frame_responsive(session.frame)

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")


if __name__ == "__main__":
    unittest.main()
