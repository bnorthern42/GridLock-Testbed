"""Additional live test case mixin for e2e/editor/test_gui_lsp_full.py."""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.editor.lsp_full_helpers import (  # noqa: E402
    _find_child_pids_by_name,
    _find_completion_popup,
    _find_preview_drawer,
    _focus_editor_for_tab,
    _invoke_menu,
    _open_file_in_editor,
    _read_completion_popup_items,
    _write_compile_commands,
    _xdo,
    detect_lsp_servers,
    verify_rename_applied,
    write_lsp_config,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


class LspFullRenameCasesMixin:
    """Additional live test cases mixed into TestGuiLspFullLive."""

    def test_02_lsp_rename_symbol_and_format_on_save(self) -> None:
        """Verify LSP Rename Symbol updates all occurrences and format_on_save
        formats unformatted C on disk.
        """
        servers = detect_lsp_servers()
        if not servers["clangd"]:
            self.skipTest("clangd binary not installed on host")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-rename-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_lsp_config(cfg_dir, completion_preview_mode="hover_only", min_chars=2, format_on_save=True)

            before_src = (
                "/** Sample target function for LSP rename and hover_only preview verification. */\n"
                "int old_target_fn(int x) {\n"
                "    return x + 1;\n"
                "}\n\n"
                "int main(void) {\n"
                "    return old_target_fn(41);\n"
                "}\n"
            )
            rename_file = ws_dir / "rename_sample.c"
            rename_file.write_text(before_src, encoding="utf-8")

            unformatted_src = "int   messy_sum( int   a,int   b ){return a+b;}\nint main(void){return messy_sum(1,2);}\n"
            fmt_file = ws_dir / "messy_format.c"
            fmt_file.write_text(unformatted_src, encoding="utf-8")
            _write_compile_commands(ws_dir, [rename_file, fmt_file])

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

                _open_file_in_editor(sess, rename_file)
                wait_for(
                    lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                    timeout=8.0,
                    interval=0.2,
                    description="clangd active for rename",
                )
                time.sleep(1.0)

                # Position cursor on 'old_target_fn' (line 2, col 6)
                _focus_editor_for_tab(sess, wid, rename_file.name)
                _xdo("key", "ctrl+Home")
                _xdo("key", "Down")
                for _ in range(6):
                    _xdo("key", "Right")
                time.sleep(0.15)

                # Open Refactor -> [LSP] Rename Symbol... via non-blocking
                # modal dialog helper
                rename_dlg, helper = _open_menu_dialog(
                    sess.app,
                    sess.frame,
                    sess.pid,
                    "Refactor",
                    "[LSP] Rename Symbol...",
                    title_contains="Rename",
                    timeout=6.0,
                    retries=2,
                )
                try:
                    edit = find_first(rename_dlg, role="text", max_depth=6)
                    self.assertIsNotNone(edit)
                    set_text(edit, "renamed_target_fn")
                    ok_btn = find_first(rename_dlg, role="button", name="OK", max_depth=6)
                    self.assertIsNotNone(ok_btn)
                    invoke_action(ok_btn, "Press")

                    # Accept Refactor Preview dialog if shown
                    try:
                        preview_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(sess.app, sess.frame)
                                    if d != rename_dlg
                                ),
                                None,
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="Rename Symbol preview dialog",
                        )
                        apply_btn = None
                        for lbl in ("Apply", "Apply Changes", "OK", "Yes"):
                            cand = find_first(preview_dlg, role="button", name=lbl, max_depth=8)
                            if cand is not None and is_enabled(cand):
                                apply_btn = cand
                                break
                        if apply_btn is None:
                            apply_btn = find_first(preview_dlg, role="button", name_regex=r"(?i)apply|ok", max_depth=8)
                        self.assertIsNotNone(apply_btn, "Rename preview dialog missing Apply/OK button")
                        invoke_action(apply_btn, "Press")
                        wait_for(
                            lambda: len(_find_visible_dialogs(sess.app, sess.frame)) == 0,
                            timeout=4.0,
                            interval=0.1,
                            description="Rename preview dialog closed",
                        )
                    except TimeoutError:
                        # Best-effort wait; caller validates final state
                        # explicitly.
                        pass
                finally:
                    _finish_helper(helper)

                time.sleep(0.25)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.35)
                after_rename = rename_file.read_text(encoding="utf-8")
                rn_res = verify_rename_applied(before_src, after_rename, "old_target_fn", "renamed_target_fn")
                self.assertTrue(rn_res["ok"], f"Expected full LSP rename on disk, got {rn_res}: {after_rename!r}")
                self._rows.append(
                    {
                        "feature": "LSP Rename Symbol",
                        "server": "clangd",
                        "details": f"renamed {rn_res['new_count']} occurrences (0 strays)",
                        "status": "PASS",
                    }
                )

                # 2. Verify min_chars=2 auto-triggers at 3 chars AND
                # preview_mode="hover_only" keeps drawer hidden
                _focus_editor_for_tab(sess, wid, rename_file.name)
                _xdo("mousemove", "--window", wid, "500", "40")
                _xdo("key", "ctrl+End")
                _xdo("key", "Up")
                _xdo("key", "Home")
                _xdo("key", "Return")
                _xdo("key", "Up")
                _xdo("type", "--delay", "20", "    int k = ren")
                hover_popup = wait_for(
                    lambda: (
                        p
                        if (p := _find_completion_popup(sess.app, sess.frame)) is not None
                        and any("renamed_target_fn" in item for item in _read_completion_popup_items(p))
                        else None
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="LSP completion popup auto-triggered at 3 chars under min_chars=2",
                )
                time.sleep(0.5)
                drawer_hover_only = _find_preview_drawer(sess.app, sess.frame, hover_popup)
                self.assertIsNone(
                    drawer_hover_only,
                    "LspCompletionPreviewDrawer unexpectedly visible without hover under [editor.completion] preview_mode='hover_only'",
                )
                _xdo("key", "Escape")
                wait_for(
                    lambda: _find_completion_popup(sess.app, sess.frame) is None,
                    timeout=3.0,
                    interval=0.08,
                    description="hover_only completion popup dismissed",
                )
                time.sleep(0.15)
                self._rows.append(
                    {
                        "feature": "Completion Config Modes",
                        "server": "clangd",
                        "details": "min_chars=2 triggered at 3 chars; preview_mode=hover_only suppressed drawer",
                        "status": "PASS",
                    }
                )

                # 3. format_on_save=true strictly on Ctrl+S alone (no Edit ->
                # Format Document fallback)
                _open_file_in_editor(sess, fmt_file)
                time.sleep(0.4)
                _focus_editor_for_tab(sess, wid, fmt_file.name)
                _xdo("key", "ctrl+End")
                _xdo("key", "Return")
                time.sleep(0.15)
                _xdo("key", "ctrl+s")
                wait_for(
                    lambda: "int   messy_sum( int   a,int   b )" not in fmt_file.read_text(encoding="utf-8"),
                    timeout=5.0,
                    interval=0.15,
                    description="format_on_save normalizing messy_format.c on Ctrl+S",
                )
                after_fmt = fmt_file.read_text(encoding="utf-8")
                self.assertNotIn(
                    "int   messy_sum( int   a,int   b )",
                    after_fmt,
                    f"Expected format_on_save on Ctrl+S alone to normalize spacing, got {after_fmt!r}",
                )
                self._rows.append(
                    {
                        "feature": "format_on_save",
                        "server": "clang-format",
                        "details": "unformatted C normalized on disk via Ctrl+S alone",
                        "status": "PASS",
                    }
                )
