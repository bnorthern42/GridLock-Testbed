"""Live AT-SPI2 mixin tests for real ZEN mode hide/restore and layout profiles.

Mixed into ``TestGuiSessionsAndResilienceLive`` in
``e2e/config/test_gui_sessions_and_resilience.py`` (T-046).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.atspi_primitives import (  # noqa: E402
    _safe_children,
    _safe_node_role,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.sessions_resilience_helpers import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _is_showing,
    _open_menu_dialog,
    _snapshot_child_pids,
    detect_child_orphans,
    find_visible_dialog,
    validate_state_toml,
    verify_session_file_created,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


def _find_button(dlg: Any, name: str, max_depth: int = 12) -> Any | None:
    """Locate a push/generic button inside a dialog by exact accessible name."""
    return find_first(dlg, role="push button", name=name, max_depth=max_depth) or find_first(
        dlg, role="button", name=name, max_depth=max_depth
    )


def _select_combo_option(combo: Any, option_text: str) -> None:
    """Select an option from a Qt6 QComboBox via AT-SPI2 list items + keys."""
    items = find_all(combo, role="list item", max_depth=5)
    target_idx = next(
        (
            idx
            for idx, it in enumerate(items)
            if _safe_node_name(it).strip() == option_text
        ),
        -1,
    )
    if target_idx < 0:
        seen = [_safe_node_name(it) for it in items]
        raise AssertionError(
            f"Combo box option {option_text!r} not found under "
            f"{_safe_node_name(combo)!r} (seen: {seen})"
        )
    if _safe_node_name(combo).strip() == option_text:
        return
    xdotool = shutil.which("xdotool")
    if not xdotool:
        invoke_action(items[target_idx])
        time.sleep(0.15)
        return
    invoke_action(combo)
    time.sleep(0.2)
    keys = ["Home"] + (["Down"] * target_idx) + ["Return"]
    subprocess.run(
        [xdotool, "key", "--delay", "45", *keys],
        shell=False,
        check=False,
        timeout=5.0,
    )
    wait_for(
        lambda: _safe_node_name(combo).strip() == option_text,
        timeout=5.0,
        interval=0.1,
        description=f"Combo box switched to {option_text!r}",
    )


def _drag_editor_gutter_wider(
    frame: Any, filename: str = "sample.c", delta_px: int = 55
) -> bool:
    """Drag the LineNumberArea gutter resize handle right to persist width.

    Returns ``True`` if an xdotool drag was executed on the gutter handle.
    """
    if not shutil.which("xdotool"):
        return False

    tab = next(
        (
            t
            for t in find_all(frame, role="page tab", max_depth=10)
            if filename.lower() in _safe_node_name(t).lower() and _is_showing(t)
        ),
        None,
    )
    if tab is None:
        return False
    tab_bar = getattr(tab, "parent", None)
    tab_widget = getattr(tab_bar, "parent", None) if tab_bar is not None else None
    lp = (
        next(
            (
                c
                for c in _safe_children(tab_widget)
                if _safe_node_role(c) == "layered pane"
            ),
            None,
        )
        if tab_widget is not None
        else None
    )
    if lp is None:
        return False
    gutter = next(
        (
            sub
            for sub in find_all(lp, max_depth=4)
            if _is_showing(sub)
            and 30 <= int(sub.queryComponent().getExtents(0).width) <= 130
            and int(sub.queryComponent().getExtents(0).height) >= 120
        ),
        None,
    )
    if gutter is None:
        return False

    gext = gutter.queryComponent().getExtents(0)
    x0 = max(24, int(gext.x + gext.width - 2))
    y = max(32, int(gext.y + gext.height // 2))
    x1 = int(x0 + delta_px)
    subprocess.run(
        [
            "xdotool",
            "mousemove",
            str(x0),
            str(y),
            "mousedown",
            "1",
            "mousemove",
            str(x1),
            str(y),
            "mouseup",
            "1",
        ],
        check=False,
    )
    time.sleep(0.25)
    return True


class SessionsZenLayoutCasesMixin:
    """Mixin adding real ZEN hide/restore and layout_profiles/state.toml tests."""

    def test_04_real_zen_mode_hides_and_restores_docks_toolbars_and_chrome(
        self: Any,
    ) -> None:
        """Assert ZEN Editing Mode actually hides docks/toolbars/chrome and
        restores all of them cleanly on toggle off.
        """
        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_zen_mode_") as tmp:
                root = Path(tmp).resolve()
                cfg_dir = root / "cfg"
                ws_dir = root / "ws"
                cfg_dir.mkdir()
                ws_dir.mkdir()
                sample_c = ws_dir / "sample.c"
                sample_c.write_text(
                    "int main(void) {\n    return 0;\n}\n", encoding="utf-8"
                )

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir), str(sample_c)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    _assert_frame_responsive(s.frame)
                    mb = find_first(s.frame, role="menu bar", max_depth=3)
                    tb = find_first(
                        s.frame, role="tool bar", name="Main Toolbar", max_depth=3
                    )
                    self.assertIsNotNone(mb, "Menu bar not found")
                    self.assertIsNotNone(tb, "Main Toolbar not found")
                    self.assertTrue(_is_showing(mb), "Menu bar initially showing")
                    self.assertTrue(_is_showing(tb), "Main Toolbar initially showing")

                    # Record which side/bottom docks are showing before ZEN.
                    pre_docks: list[str] = []
                    for dock_name in (
                        "Project / Files",
                        "Breakpoints",
                        "Variables",
                        "Watch",
                        "Call Stack",
                        "Symbols",
                    ):
                        panel = find_first(
                            s.frame, role="panel", name=dock_name, max_depth=4
                        )
                        if panel is not None and _is_showing(panel):
                            pre_docks.append(dock_name)
                    self.assertGreaterEqual(
                        len(pre_docks),
                        1,
                        "Expected at least 1 showing side dock before ZEN mode",
                    )

                    view_menu = find_first(
                        mb, role="menu item", name="View", max_depth=2
                    )
                    zen_item = find_first(
                        view_menu,
                        role="menu item",
                        name="ZEN Editing Mode",
                        max_depth=5,
                    )
                    self.assertIsNotNone(
                        zen_item, "View -> ZEN Editing Mode missing"
                    )

                    # Toggle ZEN ON and assert chrome/docks/toolbars actually hide.
                    invoke_action(zen_item)
                    wait_for(
                        lambda: not _is_showing(tb) and not _is_showing(mb),
                        timeout=4.0,
                        interval=0.05,
                        description="Main Toolbar and menu bar hidden in ZEN mode",
                    )
                    for dock_name in pre_docks:
                        wait_for(
                            lambda dn=dock_name: (
                                (
                                    p := find_first(
                                        s.frame,
                                        role="panel",
                                        name=dn,
                                        max_depth=4,
                                    )
                                )
                                is None
                                or not _is_showing(p)
                            ),
                            timeout=3.0,
                            interval=0.05,
                            description=f"Dock {dock_name!r} hidden in ZEN mode",
                        )

                    # Toggle ZEN OFF and assert all chrome and docks restore.
                    invoke_action(zen_item)
                    wait_for(
                        lambda: _is_showing(tb) and _is_showing(mb),
                        timeout=4.0,
                        interval=0.05,
                        description="Main Toolbar and menu bar restored after ZEN",
                    )
                    for dock_name in pre_docks:
                        wait_for(
                            lambda dn=dock_name: (
                                (
                                    p := find_first(
                                        s.frame,
                                        role="panel",
                                        name=dn,
                                        max_depth=4,
                                    )
                                )
                                is not None
                                and _is_showing(p)
                            ),
                            timeout=4.0,
                            interval=0.05,
                            description=f"Dock {dock_name!r} restored after ZEN",
                        )
                    _assert_frame_responsive(s.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes: {leaked}")

    def test_05_layout_profiles_and_state_toml_persistence(self: Any) -> None:
        """Save/switch/restore custom [layout_profiles] and verify state.toml."""
        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_layout_prof_") as tmp:
                root = Path(tmp).resolve()
                cfg_dir = root / "cfg"
                ws_dir = root / "ws"
                cfg_dir.mkdir()
                ws_dir.mkdir()
                sample_c = ws_dir / "sample.c"
                sample_c.write_text(
                    "int main(void) {\n    int x = 1;\n    return x - 1;\n}\n",
                    encoding="utf-8",
                )
                profile_name = "E2E Custom Layout"
                profile_id = "e2e_custom_layout"
                snapshot_name = "state_toml_snap"

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir), str(sample_c)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    assert s.pid is not None
                    _assert_frame_responsive(s.frame)

                    # 1. Save a named snapshot to populate recent_sessions in
                    # state.toml.
                    snap_dlg, snap_helper = _open_menu_dialog(
                        s.app,
                        s.frame,
                        s.pid,
                        "File",
                        "Session Snapshots",
                        "Save Named Snapshot...",
                        title_contains="Save Session Snapshot",
                        timeout=6.0,
                        retries=2,
                    )
                    try:
                        edits = find_all(snap_dlg, role="text", max_depth=6)
                        ok_btn = _find_button(snap_dlg, "OK", max_depth=6)
                        self.assertGreater(len(edits), 0)
                        self.assertIsNotNone(ok_btn)
                        set_text(edits[0], snapshot_name)
                        invoke_action(ok_btn)
                        wait_for(
                            lambda: len(_find_visible_dialogs(s.app, s.frame))
                            == 0,
                            timeout=5.0,
                            interval=0.1,
                            description="Save Session Snapshot closed",
                        )
                    finally:
                        _finish_helper(snap_helper)

                    snap_file = (
                        ws_dir / ".gridlock" / "sessions" / f"{snapshot_name}.toml"
                    )
                    wait_for(
                        lambda: verify_session_file_created(snap_file),
                        timeout=5.0,
                        interval=0.1,
                        description="snapshot file created",
                    )

                    # 2. Drag editor gutter wider to persist user_gutter_width_px
                    # in state.toml.
                    if shutil.which("xdotool"):
                        _drag_editor_gutter_wider(s.frame, delta_px=55)

                    # 3. Open View -> Docks & Panels... -> create custom layout
                    # profile, save it, switch to Debug, then restore custom.
                    def _open_docks_prefs() -> tuple[Any, Any]:
                        return _open_menu_dialog(
                            s.app,
                            s.frame,
                            s.pid,
                            "View",
                            "Docks & Panels...",
                            title_contains="Preferences",
                            timeout=8.0,
                        )

                    dlg, helper = _open_docks_prefs()
                    try:
                        new_btn = wait_for(
                            lambda: _find_button(dlg, "New...", max_depth=14),
                            timeout=5.0,
                            interval=0.1,
                            description="Layout Profile New... button",
                        )
                        invoke_action(new_btn)
                        name_dlg = wait_for(
                            lambda: find_visible_dialog(
                                s.app, s.frame, title_contains="New Layout Profile"
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="New Layout Profile input dialog",
                        )
                        name_edits = find_all(name_dlg, role="text", max_depth=6)
                        name_ok = _find_button(name_dlg, "OK", max_depth=6)
                        self.assertGreater(len(name_edits), 0)
                        self.assertIsNotNone(name_ok)
                        set_text(name_edits[0], profile_name)
                        invoke_action(name_ok)
                        wait_for(
                            lambda: find_visible_dialog(
                                s.app, s.frame, title_contains="New Layout Profile"
                            )
                            is None,
                            timeout=5.0,
                            interval=0.1,
                            description="New Layout Profile dialog closed",
                        )

                        save_btn = _find_button(dlg, "Save", max_depth=14)
                        self.assertIsNotNone(save_btn)
                        invoke_action(save_btn)
                        time.sleep(0.1)

                        ok_btn = _find_button(dlg, "OK", max_depth=10)
                        self.assertIsNotNone(ok_btn)
                        invoke_action(ok_btn)
                        wait_for(
                            lambda: find_visible_dialog(
                                s.app, s.frame, title_contains="Preferences"
                            )
                            is None,
                            timeout=5.0,
                            interval=0.1,
                            description="Preferences closed after saving profile",
                        )
                    finally:
                        _dismiss_dialogs(s.app, s.frame)
                        _finish_helper(helper)

                    # Switch to built-in Debug profile, then switch back to
                    # E2E Custom Layout to verify switch + restore.
                    for target_prof in ("Debug", profile_name):
                        dlg2, helper2 = _open_docks_prefs()
                        try:
                            combo = wait_for(
                                lambda: next(
                                    (
                                        c
                                        for c in find_all(
                                            dlg2, role="combo box", max_depth=14
                                        )
                                        if _is_showing(c) and is_enabled(c)
                                    ),
                                    None,
                                ),
                                timeout=5.0,
                                interval=0.1,
                                description="Showing Layout Profile combo box",
                            )
                            _select_combo_option(combo, target_prof)
                            ok_btn = _find_button(dlg2, "OK", max_depth=10)
                            self.assertIsNotNone(ok_btn)
                            invoke_action(ok_btn)
                            wait_for(
                                lambda: find_visible_dialog(
                                    s.app, s.frame, title_contains="Preferences"
                                )
                                is None,
                                timeout=5.0,
                                interval=0.1,
                                description=f"Preferences closed for {target_prof}",
                            )
                        finally:
                            _dismiss_dialogs(s.app, s.frame)
                            _finish_helper(helper2)

                # 4. Verify [layout_profiles] in config.toml and strict
                # state.toml persistence after clean shutdown.
                config_toml = cfg_dir / "config.toml"
                self.assertTrue(config_toml.is_file(), "config.toml not written")
                cfg_data = tomllib.loads(config_toml.read_text(encoding="utf-8"))
                profiles = cfg_data.get("layout_profiles", {}).get("profiles", [])
                self.assertTrue(
                    any(
                        isinstance(p, dict) and p.get("id") == profile_id
                        for p in profiles
                    ),
                    f"Custom profile {profile_id!r} missing from config.toml "
                    f"[layout_profiles]: {profiles!r}",
                )

                state_toml = cfg_dir / "state" / "state.toml"
                ok, errors, parsed_state = validate_state_toml(
                    state_toml,
                    expected_active_profile=profile_id,
                    expected_session_substr=str(ws_dir),
                    expected_profile_state_id=profile_id,
                    min_gutter_width_px=60 if shutil.which("xdotool") else 0,
                )
                self.assertTrue(
                    ok,
                    f"state.toml persistence check failed: {errors}\n"
                    f"parsed={parsed_state!r}",
                )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes: {leaked}")
