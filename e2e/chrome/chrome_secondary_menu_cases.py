"""Live E2E mixin for secondary File, Edit, and Tools menu bar actions (T-052).

Mixed into ``TestGuiChromeAndMenusLive`` in
``e2e/chrome/test_gui_chrome_and_menus.py``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from e2e.chrome.chrome_menu_hygiene_helpers import _direct_menu_items
from e2e.common.pyatspi_harness import (
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_spin_value,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (
    _assert_frame_responsive,
    _finish_helper,
)
from e2e.debugger.hpc_tools_helpers import (
    _click_dialog_button_async,
    _complete_save_dialog_to_path,
    _dismiss_dialog,
    _find_visible_dialogs,
    _trigger_menu_subprocess,
    check_trace_sanitized,
)
from e2e.editor.explorer_safety_helpers import (
    _clear_clipboard_text,
    _find_editor_tab,
    _focus_editor_for_tab,
    _invoke_menu,
    _open_file_in_editor,
    _read_clipboard_text,
    _xdo,
    is_dirty_tab_label,
)
from e2e.pyatspi_smoke import _safe_node_name

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent


def _read_spin_value(spin_node: Any) -> int:
    """Read integer value from an AT-SPI2 spin button node."""
    try:
        return int(round(float(spin_node.queryValue().currentValue)))
    except Exception:
        # Fallback if Value interface unavailable on spin button.
        raw = _safe_node_name(spin_node).strip()
        digits = "".join(ch for ch in raw if ch.isdigit())
        return int(digits) if digits else -1


def _open_file_submenu(frame: Any, submenu_name: str) -> Any:
    """Open ``File`` -> ``submenu_name`` via AT-SPI2 so aboutToShow populates it."""
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
    if file_menu is None:
        raise AssertionError("File top-level menu not found")
    invoke_action(file_menu)
    time.sleep(0.15)
    sub = find_first(file_menu, role="menu item", name=submenu_name, max_depth=4)
    if sub is None:
        sub = find_first(file_menu, role="menu", name=submenu_name, max_depth=4)
    if sub is None:
        raise AssertionError(f"File -> {submenu_name!r} submenu not found")
    try:
        invoke_action(sub)
    except Exception:
        # Qt submenus may populate on ShowMenu/hover even if action raises.
        pass
    time.sleep(0.2)
    return sub


def _read_editable_editor_text(frame: Any) -> str:
    """Read text directly from the showing editable SourceCodeView without touching clipboard."""
    best = ""
    for node in find_all(frame, role="text", max_depth=10):
        states = get_state_names(node)
        if "showing" not in states or "editable" not in states or "multi-line" not in states:
            continue
        try:
            qt = node.queryText()
            txt = str(qt.getText(0, qt.characterCount) or "")
        except Exception:
            continue
        if len(txt) >= len(best):
            best = txt
    return best


def _close_open_menus() -> None:
    if shutil.which("xdotool"):
        subprocess.run(["xdotool", "key", "Escape", "Escape"], check=False)
        time.sleep(0.1)


class ChromeSecondaryMenuCasesMixin:
    """Secondary File, Edit, and Tools menu E2E tests for T-052."""

    def test_13_file_workspace_save_all_sessions_and_snapshot_restore(self) -> None:
        """Exercise File -> Save All, Save Session, Session Snapshots click,
        Clear Recent Sessions, and Open Workspace... dialog.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required for File menu/editor interactions")

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_sec_file_") as td:
                root = Path(td).resolve()
                ws1 = root / "ws_primary"
                ws2 = root / "ws_secondary"
                cfg = root / "cfg"
                ws1.mkdir()
                ws2.mkdir()
                cfg.mkdir()

                alpha = ws1 / "alpha.c"
                beta = ws1 / "beta.c"
                alpha.write_text("int alpha(void) { return 1; }\n", encoding="utf-8")
                beta.write_text("int beta(void) { return 2; }\n", encoding="utf-8")
                (ws2 / "gamma.c").write_text("int gamma(void) { return 3; }\n", encoding="utf-8")

                # Seed a named session snapshot with [workspace] rank_count = 3
                # so clicking it produces an observable MPI Rank Count change.
                snaps_dir = ws1 / ".gridlock" / "sessions"
                snaps_dir.mkdir(parents=True, exist_ok=True)
                (snaps_dir / "snap_restore_t052.toml").write_text(
                    f'[workspace]\nworking_directory = "{ws1}"\nrank_count = 3\n',
                    encoding="utf-8",
                )

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws1,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    from e2e.chrome.test_gui_chrome_and_menus import _find_x11_window_id

                    wid = _find_x11_window_id(s.pid or 0)
                    if wid:
                        subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
                        time.sleep(0.15)

                    # 1. Open both alpha.c and beta.c, dirty both, and invoke File -> Save All.
                    for fpath, marker in ((alpha, "// SAVED_A"), (beta, "// SAVED_B")):
                        _open_file_in_editor(s, fpath)
                        _focus_editor_for_tab(s, wid or "", fpath.name)
                        _xdo("key", "ctrl+End", "Return")
                        time.sleep(0.08)
                        _xdo("type", "--delay", "15", marker)
                        wait_for(
                            lambda fn=fpath.name: (
                                (t := _find_editor_tab(s.frame, fn)) is not None
                                and is_dirty_tab_label(_safe_node_name(t))
                            ),
                            timeout=4.0,
                            interval=0.05,
                            description=f"{fpath.name} marked dirty",
                        )

                    _invoke_menu(s.frame, "File", "Save All")
                    wait_for(
                        lambda: "SAVED_A" in alpha.read_text(encoding="utf-8")
                        and "SAVED_B" in beta.read_text(encoding="utf-8"),
                        timeout=5.0,
                        interval=0.1,
                        description="File -> Save All persisted both dirty files",
                    )
                    wait_for(
                        lambda: not is_dirty_tab_label(
                            _safe_node_name(_find_editor_tab(s.frame, "alpha.c"))
                        )
                        and not is_dirty_tab_label(
                            _safe_node_name(_find_editor_tab(s.frame, "beta.c"))
                        ),
                        timeout=4.0,
                        interval=0.05,
                        description="Dirty indicators cleared on both tabs after Save All",
                    )

                    # 2. Invoke File -> Session Actions -> Save Session.
                    _invoke_menu(s.frame, "File", "Save Session")
                    time.sleep(0.3)
                    session_files = list((ws1 / ".gridlock").glob("*.toml")) + list(
                        cfg.glob("*session*.toml")
                    )
                    self.assertTrue(
                        session_files or (cfg / "state.toml").exists(),
                        "Expected File -> Session Actions -> Save Session to persist session/state TOML",
                    )

                    # 3. Click saved snapshot in File -> Session Snapshots and assert rank_count -> 3.
                    tb = find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb, "Main Toolbar missing")
                    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                    self.assertIsNotNone(spin, "MPI Rank Count spin button missing")
                    set_spin_value(spin, 1)
                    self.assertEqual(_read_spin_value(spin), 1)

                    snaps_sub = _open_file_submenu(s.frame, "Session Snapshots")
                    snap_item = wait_for(
                        lambda: next(
                            (
                                it
                                for it in _direct_menu_items(snaps_sub)
                                if _safe_node_name(it).strip() == "snap_restore_t052"
                            ),
                            None,
                        ),
                        timeout=4.0,
                        interval=0.1,
                        description="snap_restore_t052 in File -> Session Snapshots",
                    )
                    invoke_action(snap_item)
                    _close_open_menus()
                    wait_for(
                        lambda: _read_spin_value(spin) == 3,
                        timeout=5.0,
                        interval=0.1,
                        description="Clicking snap_restore_t052 restored MPI Rank Count=3",
                    )

                    # 4. Exercise File -> Recent Sessions -> Clear Recent Sessions.
                    recent_sub = _open_file_submenu(s.frame, "Recent Sessions")
                    clear_item = wait_for(
                        lambda: next(
                            (
                                it
                                for it in _direct_menu_items(recent_sub)
                                if _safe_node_name(it).strip() == "Clear Recent Sessions"
                            ),
                            None,
                        ),
                        timeout=4.0,
                        interval=0.1,
                        description="Clear Recent Sessions item in File -> Recent Sessions",
                    )
                    self.assertTrue(
                        is_enabled(clear_item), "Clear Recent Sessions should be enabled"
                    )
                    invoke_action(clear_item)
                    _close_open_menus()

                    recent_sub_after = _open_file_submenu(s.frame, "Recent Sessions")
                    after_names = [
                        _safe_node_name(it).strip()
                        for it in _direct_menu_items(recent_sub_after)
                    ]
                    _close_open_menus()
                    self.assertIn(
                        "(No Recent Sessions)",
                        after_names,
                        f"Expected '(No Recent Sessions)' after Clear Recent Sessions, got: {after_names}",
                    )

                    # 5. Exercise File -> Open Workspace... dialog cleanly and cancel.
                    before_dlgs = {id(d) for d in _find_visible_dialogs(s.app, s.frame)}
                    trig = _trigger_menu_subprocess(
                        s.pid or 0, "File", "Open Workspace..."
                    )
                    try:
                        open_ws_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(s.app, s.frame)
                                    if id(d) not in before_dlgs
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="Open Workspace directory dialog",
                        )
                        _dismiss_dialog(s.app, s.frame, open_ws_dlg)
                    finally:
                        _finish_helper(trig)
                    _assert_frame_responsive(s.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_14_edit_cut_copy_paste_revert_patches_and_tools_diagnostics(self) -> None:
        """Exercise Edit -> Cut/Copy/Paste, Revert All Binary Patches,
        Tools -> Export Sanitized GDB/MI Trace..., and Clean Stale HPC Shared Memory...
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required for Edit/Tools menu interactions")

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_sec_edit_tools_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir()
                cfg.mkdir()

                probe = ws / "edit_probe.c"
                original_line = "int t052_edit_marker = 4242;"
                probe.write_text(f"{original_line}\n", encoding="utf-8")
                trace_out = root / "t052_sanitized_trace.mi.log"

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    from e2e.chrome.test_gui_chrome_and_menus import _find_x11_window_id

                    wid = _find_x11_window_id(s.pid or 0)
                    if wid:
                        subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
                        time.sleep(0.15)

                    # 1. Edit -> Select All, Copy, Cut, Paste round trip.
                    _clear_clipboard_text()
                    _open_file_in_editor(s, probe)
                    _focus_editor_for_tab(s, wid or "", "edit_probe.c")
                    _invoke_menu(s.frame, "Edit", "Select All")
                    time.sleep(0.1)
                    _invoke_menu(s.frame, "Edit", "Copy")
                    wait_for(
                        lambda: original_line in (_read_clipboard_text() or ""),
                        timeout=4.0,
                        interval=0.1,
                        description="Edit -> Copy placed line on clipboard",
                    )

                    _focus_editor_for_tab(s, wid or "", "edit_probe.c")
                    _invoke_menu(s.frame, "Edit", "Select All")
                    time.sleep(0.1)
                    _invoke_menu(s.frame, "Edit", "Cut")
                    time.sleep(0.15)
                    _invoke_menu(s.frame, "File", "Save Source File")
                    wait_for(
                        lambda: original_line not in probe.read_text(encoding="utf-8"),
                        timeout=4.0,
                        interval=0.1,
                        description="Edit -> Cut removed selected line from buffer",
                    )

                    _focus_editor_for_tab(s, wid or "", "edit_probe.c")
                    _invoke_menu(s.frame, "Edit", "Paste")
                    time.sleep(0.15)
                    _invoke_menu(s.frame, "File", "Save Source File")
                    wait_for(
                        lambda: original_line in probe.read_text(encoding="utf-8"),
                        timeout=4.0,
                        interval=0.1,
                        description="Edit -> Paste restored line into buffer",
                    )

                    # 2. Verify Edit -> Code & Formatting -> Revert All Binary Patches exists
                    #    and is disabled when no binary patches are active.
                    mb = find_first(s.frame, role="menu bar", max_depth=3)
                    self.assertIsNotNone(mb, "Menu bar missing")
                    edit_menu = find_first(mb, role="menu item", name="Edit", max_depth=2)
                    self.assertIsNotNone(edit_menu, "Edit menu missing")
                    revert_act = find_first(
                        edit_menu,
                        role="menu item",
                        name="Revert All Binary Patches",
                        max_depth=5,
                    )
                    self.assertIsNotNone(
                        revert_act,
                        "Edit -> Code & Formatting -> Revert All Binary Patches missing",
                    )
                    self.assertFalse(
                        is_enabled(revert_act),
                        "Revert All Binary Patches should be disabled with zero patches",
                    )

                    # 3. Tools -> Diagnostics & Automation -> Export Sanitized GDB/MI Trace...
                    before_dlgs = {id(d) for d in _find_visible_dialogs(s.app, s.frame)}
                    exp_trig = _trigger_menu_subprocess(
                        s.pid or 0,
                        "Tools",
                        "Export Sanitized GDB/MI Trace...",
                    )
                    try:
                        save_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(s.app, s.frame)
                                    if id(d) not in before_dlgs
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="Export Sanitized GDB/MI Trace save dialog",
                        )
                        _complete_save_dialog_to_path(s, trace_out, save_dlg)
                    finally:
                        _finish_helper(exp_trig)

                    wait_for(
                        lambda: trace_out.is_file() and trace_out.stat().st_size > 0,
                        timeout=6.0,
                        interval=0.1,
                        description="Exported sanitized GDB/MI trace file written",
                    )
                    trace_txt = trace_out.read_text(encoding="utf-8", errors="replace")
                    ok_san, san_errs = check_trace_sanitized(trace_txt)
                    self.assertTrue(
                        ok_san, f"Exported MI trace failed sanitization check: {san_errs}"
                    )

                    # 4. Tools -> Diagnostics & Automation -> Clean Stale HPC Shared Memory...
                    #    Qt AT-SPI2 renders the '_' mnemonic in 'psm3_shm' as a space.
                    shm_item_name = "Clean Stale HPC Shared Memory (/dev/shm/psm3 shm.*)..."
                    before_dlgs = {id(d) for d in _find_visible_dialogs(s.app, s.frame)}
                    cancel_trig = _trigger_menu_subprocess(s.pid or 0, "Tools", shm_item_name)
                    try:
                        q_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(s.app, s.frame)
                                    if id(d) not in before_dlgs
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="Clean Stale HPC Shared Memory confirmation dialog",
                        )
                        _dismiss_dialog(s.app, s.frame, q_dlg)
                    finally:
                        _finish_helper(cancel_trig)

                    before_dlgs = {id(d) for d in _find_visible_dialogs(s.app, s.frame)}
                    yes_trig = _trigger_menu_subprocess(s.pid or 0, "Tools", shm_item_name)
                    try:
                        q_dlg2 = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(s.app, s.frame)
                                    if id(d) not in before_dlgs
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="Clean Stale HPC Shared Memory question dialog (Yes)",
                        )
                        yes_click = _click_dialog_button_async(
                            s.pid or 0, "Clean Stale HPC Shared Memory", "Yes"
                        )
                        try:
                            info_dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(s.app, s.frame)
                                        if any(
                                            "psm3_shm" in _safe_node_name(lbl).lower()
                                            and "removed" in _safe_node_name(lbl).lower()
                                            for lbl in find_all(d, role="label", max_depth=6)
                                        )
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description="Clean Stale HPC Shared Memory summary info dialog",
                            )
                            _dismiss_dialog(s.app, s.frame, info_dlg)
                        finally:
                            _finish_helper(yes_click)
                    finally:
                        _finish_helper(yes_trig)
                    _assert_frame_responsive(s.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa
