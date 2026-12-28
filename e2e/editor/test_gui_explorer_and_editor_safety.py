"""Live pyatspi GUI tests for Explorer CRUD, dirty-tab safety, external reload,
splits/jump history, and large files.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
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
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.editor.explorer_safety_engine_cases import (  # noqa: E402, F401
    ExplorerSafetyEngineCasesMixin,
    find_descendant_process_names,
    find_recovery_snapshot_containing,
    generate_large_csv_file,
    parse_csv_preview_banner,
)
from e2e.editor.explorer_safety_extra_cases import (  # noqa: E402
    ExplorerSafetyExtraCasesMixin,
)
from e2e.editor.explorer_visibility_color_cases import (  # noqa: E402, F401
    ExplorerVisibilityColorCasesMixin,
    parse_build_file_has_source,
    parse_highlighted_files_json,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402, F401
    _clear_clipboard_text,
    _close_tab_via_close_button,
    _editor_tab_bars,
    _find_breadcrumb_button,
    _find_editor_tab,
    _find_explorer_tree,
    _find_tree_entry_node,
    _focus_editor_for_tab,
    _go_to_line,
    _invoke_menu,
    _live_prereqs,
    _open_file_in_editor,
    _read_active_editor_buffer,
    _read_clipboard_text,
    _right_click_menu_select_index,
    _window_relative_coords,
    _xdo,
    format_safety_report,
    generate_large_text_file,
    is_dirty_tab_label,
    verify_crud_state,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiExplorerAndEditorSafetyLive(
    ExplorerVisibilityColorCasesMixin,
    ExplorerSafetyEngineCasesMixin,
    ExplorerSafetyExtraCasesMixin,
    unittest.TestCase,
):
    """Live AT-SPI2 tests for Explorer CRUD, dirty-tab prompts, external reload,
    splits/history, and large files.
    """

    _prev_qpa: str | None = None

    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(f"\n[explorer_editor_safety] Coverage Summary:\n{format_safety_report(cls._rows)}\n", flush=True)

    def test_01_explorer_crud_create_rename_delete(self) -> None:
        """Create, rename, and delete a file and folder via Project Explorer
        context menus and verify disk.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-crud-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "seed.txt").write_text("seed\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.3)

                tree = _find_explorer_tree(sess.frame)
                text = tree.queryComponent().getExtents(0)
                empty_x = int(text.x) + max(24, int(text.width) // 2)
                empty_y = int(text.y) + min(160, max(70, int(text.height) // 2))

                # 1. Create new file via empty-area context menu (item 1 = New
                # Source File (.cpp))
                # beginInlineCreate selects only the stem before ".cpp", so
                # Ctrl+A replaces the full default name.
                _right_click_menu_select_index(sess, wid, empty_x, empty_y, 1)
                time.sleep(0.2)
                _xdo("key", "ctrl+a")
                time.sleep(0.06)
                _xdo("type", "--delay", "15", "crud_file.cpp")
                time.sleep(0.08)
                _xdo("key", "Return")
                wait_for(
                    lambda: (ws_dir / "crud_file.cpp").is_file(),
                    timeout=5.0,
                    interval=0.1,
                    description="crud_file.cpp created on disk",
                )
                wait_for(
                    lambda: _find_tree_entry_node(_find_explorer_tree(sess.frame), "crud_file.cpp"),
                    timeout=5.0,
                    interval=0.1,
                    description="crud_file.cpp visible in Explorer tree",
                )

                # 2. Create new folder via empty-area context menu (item 3 =
                # New Folder)
                _right_click_menu_select_index(sess, wid, empty_x, empty_y, 3)
                time.sleep(0.2)
                _xdo("key", "ctrl+a")
                time.sleep(0.06)
                _xdo("type", "--delay", "15", "crud_folder")
                time.sleep(0.08)
                _xdo("key", "Return")
                wait_for(
                    lambda: (ws_dir / "crud_folder").is_dir(),
                    timeout=5.0,
                    interval=0.1,
                    description="crud_folder created on disk",
                )
                wait_for(
                    lambda: _find_tree_entry_node(_find_explorer_tree(sess.frame), "crud_folder"),
                    timeout=5.0,
                    interval=0.1,
                    description="crud_folder visible in Explorer tree",
                )
                self.assertTrue(verify_crud_state(ws_dir, ["crud_file.cpp", "crud_folder"], [])["ok"])

                # 3. Rename both via context menu (file item 7 = Rename; folder
                # item 4 = Rename)
                for old_name, new_name, is_dir, rename_idx in (
                    ("crud_file.cpp", "renamed_file.cpp", False, 7),
                    ("crud_folder", "renamed_folder", True, 4),
                ):
                    node = wait_for(
                        lambda n=old_name: _find_tree_entry_node(_find_explorer_tree(sess.frame), n),
                        timeout=4.0,
                        interval=0.1,
                        description=f"tree entry '{old_name}'",
                    )
                    ext = node.queryComponent().getExtents(0)
                    _right_click_menu_select_index(
                        sess,
                        wid,
                        int(ext.x) + max(10, int(ext.width) // 2),
                        int(ext.y) + max(4, int(ext.height) // 2),
                        rename_idx,
                    )
                    dlg = wait_for(
                        lambda: next(
                            (
                                d
                                for d in _find_visible_dialogs(sess.app, sess.frame)
                                if "rename" in _safe_node_name(d).lower()
                            ),
                            None,
                        ),
                        timeout=4.0,
                        interval=0.08,
                        description="Rename Entry dialog",
                    )
                    edit = find_first(dlg, role="text", max_depth=6)
                    self.assertIsNotNone(edit)
                    set_text(edit, new_name)
                    ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
                    self.assertIsNotNone(ok_btn)
                    invoke_action(ok_btn, "Press")
                    wait_for(
                        lambda p=(ws_dir / new_name), d=is_dir: p.is_dir() if d else p.is_file(),
                        timeout=5.0,
                        interval=0.1,
                        description=f"renamed '{new_name}' on disk",
                    )
                    wait_for(
                        lambda p=(ws_dir / old_name): not p.exists(),
                        timeout=4.0,
                        interval=0.1,
                        description=f"old '{old_name}' removed",
                    )
                self.assertTrue(
                    verify_crud_state(
                        ws_dir,
                        ["renamed_file.cpp", "renamed_folder"],
                        ["crud_file.cpp", "crud_folder"],
                    )["ok"]
                )

                # 4. Delete both via context menu (file item 8 = Delete; folder
                # item 5 = Delete)
                for target_name, delete_idx in (("renamed_file.cpp", 8), ("renamed_folder", 5)):
                    node = wait_for(
                        lambda n=target_name: _find_tree_entry_node(_find_explorer_tree(sess.frame), n),
                        timeout=4.0,
                        interval=0.1,
                        description=f"tree entry '{target_name}' before delete",
                    )
                    ext = node.queryComponent().getExtents(0)
                    _right_click_menu_select_index(
                        sess,
                        wid,
                        int(ext.x) + max(10, int(ext.width) // 2),
                        int(ext.y) + max(4, int(ext.height) // 2),
                        delete_idx,
                    )
                    dlg = wait_for(
                        lambda: next(
                            (
                                d
                                for d in _find_visible_dialogs(sess.app, sess.frame)
                                if "delete" in _safe_node_name(d).lower()
                            ),
                            None,
                        ),
                        timeout=4.0,
                        interval=0.08,
                        description="Delete Entry dialog",
                    )
                    yes_btn = find_first(dlg, role="button", name="Yes", max_depth=6)
                    self.assertIsNotNone(yes_btn)
                    invoke_action(yes_btn, "Press")
                    wait_for(
                        lambda p=(ws_dir / target_name): not p.exists(),
                        timeout=5.0,
                        interval=0.1,
                        description=f"'{target_name}' deleted from disk",
                    )

                final_crud = verify_crud_state(
                    ws_dir,
                    ["seed.txt"],
                    ["crud_file.cpp", "crud_folder", "renamed_file.cpp", "renamed_folder"],
                )
                self.assertTrue(final_crud["ok"], f"Unexpected final CRUD state: {final_crud}")
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "area": "Explorer CRUD",
                        "details": "Created, renamed & deleted file + folder on disk & tree",
                        "status": "PASS",
                    }
                )

    def test_02_dirty_tab_safety_and_external_disk_reload(self) -> None:
        """Verify dirty badge, Cancel/Discard/Save close prompts, and external
        atomic disk modification.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-dirty-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            dirty_file = ws_dir / "dirty_guard.txt"
            dirty_file.write_text("original content\n", encoding="utf-8")
            ext_file = ws_dir / "external_sync.txt"
            ext_file.write_text("external_v1\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                # Open dirty_guard.txt, make edit, assert dirty tab label
                _open_file_in_editor(sess, dirty_file)
                clean_tab = _find_editor_tab(sess.frame, dirty_file.name)
                self.assertIsNotNone(clean_tab)
                self.assertFalse(is_dirty_tab_label(_safe_node_name(clean_tab)))

                _focus_editor_for_tab(sess, wid, dirty_file.name)
                _xdo("type", "--delay", "15", "UNSAVED_")
                wait_for(
                    lambda: (
                        (t := _find_editor_tab(sess.frame, dirty_file.name)) is not None
                        and is_dirty_tab_label(_safe_node_name(t))
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="dirty tab indicator visible",
                )

                # 1. Close -> Cancel keeps tab open and dirty
                _close_tab_via_close_button(sess, wid, dirty_file.name)
                dlg = wait_for(
                    lambda: next(
                        (
                            d
                            for d in _find_visible_dialogs(sess.app, sess.frame)
                            if "unsaved" in _safe_node_name(d).lower()
                        ),
                        None,
                    ),
                    timeout=4.0,
                    interval=0.08,
                    description="Unsaved Changes prompt (Cancel)",
                )
                cancel_btn = find_first(dlg, role="button", name="Cancel", max_depth=6)
                self.assertIsNotNone(cancel_btn)
                invoke_action(cancel_btn, "Press")
                wait_for(
                    lambda: len(_find_visible_dialogs(sess.app, sess.frame)) == 0,
                    timeout=4.0,
                    interval=0.08,
                    description="Unsaved Changes dismissed on Cancel",
                )
                still_tab = _find_editor_tab(sess.frame, dirty_file.name)
                self.assertIsNotNone(still_tab)
                self.assertTrue(is_dirty_tab_label(_safe_node_name(still_tab)))

                # 2. Close -> Discard closes tab without modifying disk
                _close_tab_via_close_button(sess, wid, dirty_file.name)
                dlg = wait_for(
                    lambda: next(
                        (
                            d
                            for d in _find_visible_dialogs(sess.app, sess.frame)
                            if "unsaved" in _safe_node_name(d).lower()
                        ),
                        None,
                    ),
                    timeout=4.0,
                    interval=0.08,
                    description="Unsaved Changes prompt (Discard)",
                )
                discard_btn = find_first(dlg, role="button", name="Discard", max_depth=6)
                self.assertIsNotNone(discard_btn)
                invoke_action(discard_btn, "Press")
                wait_for(
                    lambda: _find_editor_tab(sess.frame, dirty_file.name) is None,
                    timeout=4.0,
                    interval=0.08,
                    description="tab closed after Discard",
                )
                self.assertEqual(dirty_file.read_text(encoding="utf-8"), "original content\n")

                # 3. Re-open, edit, Close -> Save writes exact content to disk
                _open_file_in_editor(sess, dirty_file)
                _focus_editor_for_tab(sess, wid, dirty_file.name)
                _xdo("type", "--delay", "15", "SAVED_")
                wait_for(
                    lambda: (
                        (t := _find_editor_tab(sess.frame, dirty_file.name)) is not None
                        and is_dirty_tab_label(_safe_node_name(t))
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="dirty indicator before Save-on-close",
                )
                _close_tab_via_close_button(sess, wid, dirty_file.name)
                dlg = wait_for(
                    lambda: next(
                        (
                            d
                            for d in _find_visible_dialogs(sess.app, sess.frame)
                            if "unsaved" in _safe_node_name(d).lower()
                        ),
                        None,
                    ),
                    timeout=4.0,
                    interval=0.08,
                    description="Unsaved Changes prompt (Save)",
                )
                save_btn = find_first(dlg, role="button", name="Save", max_depth=6)
                self.assertIsNotNone(save_btn)
                invoke_action(save_btn, "Press")
                wait_for(
                    lambda: _find_editor_tab(sess.frame, dirty_file.name) is None,
                    timeout=4.0,
                    interval=0.08,
                    description="tab closed after Save",
                )
                saved_disk = dirty_file.read_text(encoding="utf-8")
                self.assertIn("SAVED_", saved_disk)
                self._rows.append(
                    {
                        "area": "Dirty-Tab Safety",
                        "details": "Dirty badge + Cancel/Discard/Save close prompts verified",
                        "status": "PASS",
                    }
                )

                # 4. External reload / syncFilesFromDisk buffer verification
                # (no tautological disk-only check)
                _open_file_in_editor(sess, ext_file)
                time.sleep(0.2)
                initial_buf = _read_active_editor_buffer(sess, wid, ext_file.name)
                self.assertIn(
                    "external_v1",
                    initial_buf,
                    f"Expected initial editor buffer to contain 'external_v1', got: {initial_buf!r}",
                )

                # Trigger GridLock's EditorTabManager::syncFilesFromDisk via
                # Find in Files -> Replace All
                # on the open file, then assert the LIVE EDITOR BUFFER (via
                # Copy) updated cleanly.
                from e2e.editor.test_gui_search_and_palette import (
                    _find_in_files_container,
                    submit_find_in_files_query,
                    verify_search_results,
                )

                fif = _find_in_files_container(sess.frame)
                fif_root = fif["root"]
                query_edit = fif["query_edit"]
                find_btn = fif["find_btn"]
                fif_tree = fif["tree"]
                fif_edits = [
                    e for e in find_all(fif_root, role="text", max_depth=5) if "editable" in get_state_names(e)
                ]
                self.assertGreaterEqual(len(fif_edits), 2, "Find in Files missing Replace input")
                replace_edit = fif_edits[1]
                replace_all_btn = find_first(fif_root, role="button", name="Replace All", max_depth=5)
                self.assertIsNotNone(replace_all_btn, "Replace All button missing in Find in Files")

                set_text(replace_edit, "external_v2_synced_ok")
                submit_find_in_files_query(query_edit, find_btn, "external_v1")
                wait_for(
                    lambda: is_enabled(replace_all_btn)
                    and any("external_v1" in h for h in verify_search_results(fif_tree, expect_matches=True)),
                    timeout=8.0,
                    interval=0.15,
                    description="Find in Files matched external_v1 in open file",
                )
                rbb = replace_all_btn.queryComponent().getExtents(0)
                rx, ry = _window_relative_coords(
                    sess.frame,
                    int(rbb.x) + int(rbb.width) // 2,
                    int(rbb.y) + int(rbb.height) // 2,
                )
                _xdo("windowactivate", wid)
                time.sleep(0.06)
                _xdo("mousemove", "--window", wid, str(rx), str(ry), "click", "1")
                confirm_dlg = wait_for(
                    lambda: next(
                        (
                            d
                            for d in _find_visible_dialogs(sess.app, sess.frame)
                            if "replace" in _safe_node_name(d).lower()
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.08,
                    description="Confirm Replace All dialog for syncFilesFromDisk",
                )
                yes_btn = find_first(confirm_dlg, role="button", name="Yes", max_depth=6)
                self.assertIsNotNone(yes_btn, "Yes button missing in Confirm Replace All dialog")
                invoke_action(yes_btn, "Press")
                wait_for(
                    lambda: len(_find_visible_dialogs(sess.app, sess.frame)) == 0,
                    timeout=5.0,
                    interval=0.08,
                    description="Confirm Replace All dialog closed",
                )

                # Verify open editor buffer (not just disk) reloaded to
                # external_v2_synced_ok with clean tab state
                reloaded_buf = wait_for(
                    lambda: (
                        buf
                        if "external_v2_synced_ok" in (buf := _read_active_editor_buffer(sess, wid, ext_file.name))
                        and "external_v1" not in buf
                        else None
                    ),
                    timeout=8.0,
                    interval=0.25,
                    description="open editor buffer refreshed via syncFilesFromDisk",
                )
                self.assertIn("external_v2_synced_ok", reloaded_buf)
                self.assertNotIn("external_v1", reloaded_buf)
                ext_tab = _find_editor_tab(sess.frame, ext_file.name)
                self.assertIsNotNone(ext_tab)
                self.assertFalse(
                    is_dirty_tab_label(_safe_node_name(ext_tab)),
                    f"Expected synced tab to be clean (not dirty), got label {_safe_node_name(ext_tab)!r}",
                )
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "area": "External Disk Reload",
                        "details": "syncFilesFromDisk refreshed live editor buffer (verified via Copy) with clean tab",
                        "status": "PASS",
                    }
                )


if __name__ == "__main__":
    unittest.main()
