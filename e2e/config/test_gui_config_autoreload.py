"""Live pyatspi GUI tests for GridLock config editor launch, template seeding, and
debounced TOML autoreload.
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

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _capture_window_screenshot,
    _find_x11_window_id,
    detect_capture_and_ocr_tools,
)
from e2e.chrome.test_gui_themes import (  # noqa: E402
    analyze_image_contrast,
    find_compiled_qss_path,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    wait_for,
)
from e2e.config.config_extended_keys_cases import (  # noqa: E402, F401
    ConfigExtendedKeysCasesMixin,
)
from e2e.config.config_autoreload_helpers import (  # noqa: E402, F401
    _inspect_live_hot_reload_ui,
    _live_prereqs,
    _read_spin_int,
    _read_status_bar_texts,
    _select_preferences_category,
    atomic_write_text,
    build_extended_config_toml,
    build_hot_reload_test_toml,
    find_config_actions,
    parse_restart_required_status,
    verify_config_file_seeded,
    verify_hot_reload_ui_state,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiConfigAutoreloadLive(
    ConfigExtendedKeysCasesMixin, unittest.TestCase
):
    """Live AT-SPI2 tests for config editor launch, template seeding, debounced
    autoreload, and invalid TOML recovery.
    """

    def test_config_entry_points_seeding_autoreload_and_invalid_toml_resilience(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-cfg-reload-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                # 1. Inspect File menu for global and workspace config open
                # actions
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb, "Menu bar not found")
                file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                self.assertIsNotNone(file_menu, "File menu not found")
                file_nodes = find_all(file_menu, role="menu item", max_depth=5)
                file_names = [_safe_node_name(n).strip() for n in file_nodes if _safe_node_name(n).strip()]
                file_hits = find_config_actions(file_names)

                if not file_hits["global"] and not file_hits["workspace"]:
                    self.skipTest(
                        "Config editor actions not present in GRIDLOCK_BIN File menu "
                        f"(searched for 'Open Global Config' / 'Open Workspace Config'; saw {file_names})"
                    )

                self.assertTrue(
                    file_hits["global"],
                    f"Missing Open Global Config item in File menu (saw {file_names})",
                )
                self.assertTrue(
                    file_hits["workspace"],
                    f"Missing Open Workspace Config item in File menu (saw {file_names})",
                )

                # Verify Command Palette exposes matching global & workspace
                # config actions
                pal_dlg, pal_helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "View",
                    "Command Palette...",
                    title_contains="Search Everywhere",
                    timeout=6.0,
                    retries=2,
                )
                try:
                    pl = find_first(pal_dlg, role="list", max_depth=6)
                    pal_names = (
                        [_safe_node_name(i).strip() for i in find_all(pl, role="list item", max_depth=2)]
                        if pl is not None
                        else []
                    )
                    pal_hits = find_config_actions(pal_names)
                    self.assertTrue(
                        pal_hits["global"],
                        f"Missing Global Config action in Command Palette (matched={pal_hits})",
                    )
                    self.assertTrue(
                        pal_hits["workspace"],
                        f"Missing Workspace Config action in Command Palette (matched={pal_hits})",
                    )
                    esc_btn = find_first(pal_dlg, role="button", name="ESC", max_depth=6)
                    if esc_btn is not None:
                        invoke_action(esc_btn)
                    else:
                        _dismiss_dialogs(session.app, session.frame)
                finally:
                    _finish_helper(pal_helper)

                # Verify Edit -> Preferences... exposes the Open Config File
                # button
                pref_dlg, pref_helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Edit",
                    "Preferences...",
                    title_contains="Preferences",
                    timeout=6.0,
                    retries=2,
                )
                try:
                    pref_btn_names = [
                        _safe_node_name(b).strip()
                        for b in find_all(pref_dlg, role="button", max_depth=10)
                        if _safe_node_name(b).strip()
                    ]
                    pref_hits = find_config_actions(pref_btn_names)
                    self.assertTrue(
                        pref_hits["global"],
                        f"Missing Open Config File button in Preferences (buttons={pref_btn_names})",
                    )
                    _dismiss_dialogs(session.app, session.frame)
                finally:
                    _finish_helper(pref_helper)

                # 2. Missing-file template seeding & opening both configs in
                # editor tabs
                global_cfg_path = cfg_dir / "config.toml"
                ws_cfg_candidates = [
                    ws_dir / ".gridlock" / "workspace.toml",
                    ws_dir / ".gridlock" / "settings.toml",
                ]
                self.assertFalse(
                    any(p.exists() for p in ws_cfg_candidates),
                    "Expected fresh temp workspace to start without .gridlock/*.toml",
                )

                global_menu_node = find_first(file_menu, role="menu item", name=file_hits["global"][0], max_depth=5)
                ws_menu_node = find_first(file_menu, role="menu item", name=file_hits["workspace"][0], max_depth=5)
                self.assertIsNotNone(global_menu_node)
                self.assertIsNotNone(ws_menu_node)

                invoke_action(global_menu_node)
                wait_for(
                    lambda: verify_config_file_seeded(global_cfg_path),
                    timeout=5.0,
                    interval=0.1,
                    description=f"global config seeded at {global_cfg_path}",
                )
                wait_for(
                    lambda: any(
                        "config.toml" in _safe_node_name(t).lower()
                        for t in find_all(session.frame, role="page tab", max_depth=10)
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="config.toml editor tab opened",
                )

                invoke_action(ws_menu_node)
                seeded_ws_cfg = wait_for(
                    lambda: next((p for p in ws_cfg_candidates if verify_config_file_seeded(p)), None),
                    timeout=5.0,
                    interval=0.1,
                    description="workspace config seeded under .gridlock/",
                )
                ws_cfg_name = seeded_ws_cfg.name.lower()
                wait_for(
                    lambda: any(
                        ws_cfg_name in _safe_node_name(t).lower()
                        for t in find_all(session.frame, role="page tab", max_depth=10)
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description=f"{seeded_ws_cfg.name} editor tab opened",
                )

                # 3. Valid TOML autoreload (atomic write + debounce)
                original_toml = global_cfg_path.read_text(encoding="utf-8")
                updated_toml = (
                    original_toml.rstrip()
                    + "\n\n[editor.gutter]\nrelative_line_numbers = true\n"
                )
                atomic_write_text(global_cfg_path, updated_toml)
                reloaded_msg = wait_for(
                    lambda: next(
                        (
                            txt
                            for txt in _read_status_bar_texts(session.frame)
                            if "reloaded" in txt.lower() and "config.toml" in txt.lower()
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="status bar valid config.toml reload confirmation",
                )
                _assert_frame_responsive(session.frame)

                # 4. Invalid TOML resilience: no crash, no overwrite,
                # non-blocking error notice
                malformed_toml = "[broken = {{{\ninvalid = = =\n"
                atomic_write_text(global_cfg_path, malformed_toml)
                error_msg = wait_for(
                    lambda: next(
                        (
                            txt
                            for txt in _read_status_bar_texts(session.frame)
                            if (
                                ("failed" in txt.lower() or "error" in txt.lower())
                                and "config.toml" in txt.lower()
                            )
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="status bar invalid config.toml reload error notice",
                )
                self.assertIsNone(
                    session.proc.poll(),
                    "GridLock crashed after atomic write of malformed config.toml",
                )
                self.assertEqual(
                    len(_find_visible_dialogs(session.app, session.frame)),
                    0,
                    "Unexpected blocking modal dialog on malformed config.toml reload",
                )
                self.assertEqual(
                    global_cfg_path.read_text(encoding="utf-8"),
                    malformed_toml,
                    "GridLock must not overwrite the user's malformed config.toml on reload error",
                )
                _assert_frame_responsive(session.frame)

                # Restore valid TOML and confirm clean recovery
                atomic_write_text(global_cfg_path, original_toml)
                recovered_msg = wait_for(
                    lambda: next(
                        (
                            txt
                            for txt in _read_status_bar_texts(session.frame)
                            if "reloaded" in txt.lower() and "config.toml" in txt.lower()
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="status bar config.toml recovery confirmation",
                )

                # 5. Internal UI write via Preferences OK must not trigger a
                # reload error loop
                pref2, pref2_helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Edit",
                    "Preferences...",
                    title_contains="Preferences",
                    timeout=6.0,
                    retries=2,
                )
                try:
                    ok_btn = find_first(pref2, role="button", name="OK", max_depth=8)
                    self.assertIsNotNone(ok_btn, "OK button missing in Preferences")
                    self.assertTrue(is_enabled(ok_btn))
                    invoke_action(ok_btn, "Press")
                    wait_for(
                        lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
                        timeout=5.0,
                        interval=0.1,
                        description="Preferences closed after OK",
                    )
                finally:
                    _finish_helper(pref2_helper)

                time.sleep(0.5)
                self.assertIsNone(session.proc.poll(), "GridLock crashed after Preferences internal save")
                post_save_status = _read_status_bar_texts(session.frame)
                self.assertFalse(
                    any("config reload failed" in txt.lower() for txt in post_save_status),
                    f"Unexpected config reload failure loop after Preferences save: {post_save_status}",
                )
                _assert_frame_responsive(session.frame)

                print(
                    f"\n[config_autoreload] PASS | global={global_cfg_path.name} ws={seeded_ws_cfg.name} | "
                    f"valid={reloaded_msg!r} | invalid={error_msg!r} | recovered={recovered_msg!r}\n",
                    flush=True,
                )

    def test_02_hot_reload_ui_side_effects_across_all_six_keys(self) -> None:
        """Verify hot-reloaded relative_line_numbers, edge_column, toolbar.layout,
        reduced_motion, theme, and [treesitter] reflect in live UI.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        tools = detect_capture_and_ocr_tools()

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-cfg-effects-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                (ws_dir / "sample.c").write_text(
                    "int main(void) {\n"
                    "    int total = 0;\n"
                    "    for (int i = 0; i < 4; ++i) total += i;\n"
                    "    return total;\n"
                    "}\n",
                    encoding="utf-8",
                )

                default_layout = [
                    "target_selector",
                    "config_menu",
                    "rank_spin",
                    "separator",
                    "build",
                    "run",
                    "perspective_toggles",
                ]
                minimal_layout = [
                    "target_selector",
                    "build",
                    "run",
                    "perspective_toggles",
                ]

                global_cfg_path = cfg_dir / "config.toml"
                atomic_write_text(
                    global_cfg_path,
                    build_hot_reload_test_toml(
                        theme="gridlock_slate",
                        reduced_motion=False,
                        relative_line_numbers=False,
                        edge_column=80,
                        toolbar_layout=default_layout,
                        treesitter_enabled=True,
                        treesitter_highlight=True,
                        treesitter_max_kb=512,
                    ),
                )

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    wid = _find_x11_window_id(session.pid) if use_xcb else None

                    # Baseline: verify default UI state and dark theme
                    # luminance before hot-reload
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb)
                    rank_spin_init = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=4)
                    self.assertIsNotNone(rank_spin_init)
                    self.assertIn(
                        "showing",
                        get_state_names(rank_spin_init),
                        "Expected MPI Rank Count showing in default Main Toolbar before hot-reload",
                    )

                    dark_mean: float | None = None
                    if wid and tools.get("screenshot_bin"):
                        dark_png = tmp_path / "before_reload_dark.png"
                        if _capture_window_screenshot(dark_png, wid=wid, tools=tools)[0]:
                            st_dark = analyze_image_contrast(dark_png)
                            if st_dark is not None:
                                dark_mean = float(st_dark["mean"])

                    # Phase 1: Hot-reload all 6 keys via atomic write to
                    # config.toml
                    atomic_write_text(
                        global_cfg_path,
                        build_hot_reload_test_toml(
                            theme="solarized_light",
                            reduced_motion=True,
                            relative_line_numbers=True,
                            edge_column=104,
                            toolbar_layout=minimal_layout,
                            treesitter_enabled=False,
                            treesitter_highlight=False,
                            treesitter_max_kb=256,
                        ),
                    )
                    wait_for(
                        lambda: any(
                            "reloaded" in txt.lower() and "config.toml" in txt.lower()
                            for txt in _read_status_bar_texts(session.frame)
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="status bar config.toml reload confirmation (Phase 1)",
                    )
                    # Wait for toolbar.layout change to hide MPI Rank Count on
                    # Main Toolbar
                    wait_for(
                        lambda: (
                            (sp := find_first(tb, role="spin button", name="MPI Rank Count", max_depth=4)) is None
                            or "showing" not in get_state_names(sp)
                        ),
                        timeout=4.0,
                        interval=0.1,
                        description="MPI Rank Count hidden by hot-reloaded toolbar.layout",
                    )
                    # Wait for solarized_light QSS to compile/apply
                    wait_for(
                        lambda: find_compiled_qss_path(cfg_dir, "solarized_light") is not None,
                        timeout=5.0,
                        interval=0.1,
                        description="solarized_light QSS compiled after hot-reload",
                    )
                    time.sleep(0.25)

                    # Verify rendered luminance actually shifted from dark to
                    # light on appearance.theme hot-reload
                    light_mean: float | None = None
                    if wid and tools.get("screenshot_bin"):
                        light_png = tmp_path / "after_reload_light.png"
                        if _capture_window_screenshot(light_png, wid=wid, tools=tools)[0]:
                            st_light = analyze_image_contrast(light_png)
                            if st_light is not None:
                                light_mean = float(st_light["mean"])
                    if dark_mean is not None and light_mean is not None:
                        self.assertGreater(
                            light_mean - dark_mean,
                            80.0,
                            f"Expected hot-reloaded appearance.theme='solarized_light' to shift rendered window "
                            f"from dark to light (before mean={dark_mean:.1f}, after mean={light_mean:.1f})",
                        )

                    observed_p1 = _inspect_live_hot_reload_ui(session, cfg_dir, "solarized_light")
                    expected_p1 = {
                        "rank_spin_showing": False,
                        "theme_qss_applied": True,
                        "reduced_motion_checked": True,
                        "relative_line_numbers_checked": True,
                        "edge_column_value": 104,
                        "treesitter_enabled_checked": False,
                        "treesitter_highlight_checked": False,
                        "treesitter_max_kb_value": 256,
                    }
                    ok_p1, mismatches_p1 = verify_hot_reload_ui_state(observed_p1, expected_p1)
                    self.assertTrue(
                        ok_p1,
                        f"Hot-reloaded UI did not reflect Phase 1 config.toml keys: {mismatches_p1}",
                    )

                    # Phase 2: Revert all 6 keys via atomic write and verify
                    # live UI reverts cleanly
                    atomic_write_text(
                        global_cfg_path,
                        build_hot_reload_test_toml(
                            theme="gridlock_slate",
                            reduced_motion=False,
                            relative_line_numbers=False,
                            edge_column=80,
                            toolbar_layout=default_layout,
                            treesitter_enabled=True,
                            treesitter_highlight=True,
                            treesitter_max_kb=512,
                        ),
                    )
                    wait_for(
                        lambda: (
                            (sp := find_first(tb, role="spin button", name="MPI Rank Count", max_depth=4)) is not None
                            and "showing" in get_state_names(sp)
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="MPI Rank Count restored by reverted toolbar.layout",
                    )
                    time.sleep(0.25)

                    observed_p2 = _inspect_live_hot_reload_ui(session, cfg_dir, "gridlock_slate")
                    expected_p2 = {
                        "rank_spin_showing": True,
                        "theme_qss_applied": True,
                        "reduced_motion_checked": False,
                        "relative_line_numbers_checked": False,
                        "edge_column_value": 80,
                        "treesitter_enabled_checked": True,
                        "treesitter_highlight_checked": True,
                        "treesitter_max_kb_value": 512,
                    }
                    ok_p2, mismatches_p2 = verify_hot_reload_ui_state(observed_p2, expected_p2)
                    self.assertTrue(
                        ok_p2,
                        f"Hot-reloaded UI did not revert cleanly in Phase 2: {mismatches_p2}",
                    )

                    print(
                        f"\n[config_autoreload_effects] PASS | dark_mean={dark_mean} -> light_mean={light_mean} | "
                        f"phase1={observed_p1} | phase2={observed_p2}\n",
                        flush=True,
                    )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa


if __name__ == "__main__":
    unittest.main()
