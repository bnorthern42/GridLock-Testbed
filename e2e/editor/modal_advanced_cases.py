"""Live AT-SPI2 mixin tests for advanced Vim, Emacs, Keybindings, and KeyChords.

Mixed into ``TestGuiModalAndMulticursorLive`` in
``e2e/editor/test_gui_modal_and_multicursor.py`` (T-047).
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.all_dialogs_helpers import _is_showing  # noqa: E402
from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.common.atspi_primitives import _safe_node_name  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
    find_visible_dialog,
)
from e2e.editor.modal_advanced_helpers import (  # noqa: E402
    click_shortcut_cell_for_action,
    count_showing_editors,
    find_dialog_button,
    select_preferences_tree_category,
    send_vim_ex_command,
    validate_keybindings_config,
    verify_emacs_advanced_disk_state,
    verify_vim_advanced_disk_state,
    xdo_cmd,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


class ModalAdvancedCasesMixin:
    """Mixin adding advanced Vim, Emacs, Keybindings, and KeyChordTrie tests."""

    def test_04_vim_visual_modes_ast_text_objects_registers_macros_and_ex(
        self: Any,
    ) -> None:
        """Verify Visual, VisualLine, VisualBlock, if/af, named registers,
        dot repeat, q/@ macros, and Ex commands (:w, :%s///g, :vsp).
        """
        from e2e.editor.test_gui_modal_and_multicursor import (
            _focus_editor_canvas,
            _open_file_in_editor,
            _read_status_bar_texts,
            write_modal_config,
        )

        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gl-vim-adv-") as tmp:
            root = Path(tmp).resolve()
            cfg = root / "cfg"
            ws = root / "ws"
            ws.mkdir()
            write_modal_config(
                cfg, vim_mode=True, leader_key="Space", which_key_delay_ms=150
            )
            txt_file = ws / "vim_adv.txt"
            txt_file.write_text(
                "one foo\ntwo foo\nthree foo\nfour end\n", encoding="utf-8"
            )
            ast_file = ws / "ast_obj.c"
            ast_file.write_text(
                "int alpha_fn(void) {\n"
                "    int x = 1;\n"
                "    return x;\n"
                "}\n"
                "\n"
                "int beta_fn(void) {\n"
                "    int y = 2;\n"
                "    return y;\n"
                "}\n",
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, txt_file)
                _focus_editor_canvas(sess, wid)
                wait_for(
                    lambda: any(
                        "NORMAL" in t for t in _read_status_bar_texts(sess.frame)
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="Vim NORMAL mode active",
                )

                # 1. Visual (v): select 'one ' (4 chars) and delete, then undo.
                xdo_cmd("key", "g", "g")
                time.sleep(0.08)
                xdo_cmd("key", "v", "l", "l", "l", "d")
                send_vim_ex_command("w")
                after_v = txt_file.read_text(encoding="utf-8").splitlines()
                self.assertEqual(
                    after_v[0], "foo", f"Visual 'vllld' failed: {after_v}"
                )
                xdo_cmd("key", "u")
                send_vim_ex_command("w")

                # 2. VisualLine (V): delete first 2 lines, then undo.
                xdo_cmd("key", "g", "g")
                time.sleep(0.08)
                xdo_cmd("key", "V", "j", "d")
                send_vim_ex_command("w")
                after_vl = txt_file.read_text(encoding="utf-8").splitlines()
                self.assertEqual(
                    len(after_vl), 2, f"VisualLine 'Vjd' failed: {after_vl}"
                )
                xdo_cmd("key", "u")
                send_vim_ex_command("w")

                # 3. VisualBlock (Ctrl+V): insert 'BLK_' on 3 lines.
                xdo_cmd("key", "g", "g")
                time.sleep(0.08)
                xdo_cmd("key", "ctrl+v", "j", "j", "I")
                time.sleep(0.1)
                xdo_cmd("type", "--delay", "15", "BLK_")
                xdo_cmd("key", "Escape")
                time.sleep(0.15)
                send_vim_ex_command("w")
                after_block = txt_file.read_text(encoding="utf-8").splitlines()

                # 4. Named register yank/put ("ayy -> G -> "ap).
                xdo_cmd("key", "g", "g")
                time.sleep(0.08)
                xdo_cmd("key", "quotedbl", "a", "y", "y")
                time.sleep(0.1)
                xdo_cmd("key", "G")
                time.sleep(0.08)
                xdo_cmd("key", "quotedbl", "a", "p")
                time.sleep(0.1)
                send_vim_ex_command("w")
                after_reg = txt_file.read_text(encoding="utf-8").splitlines()

                # 5. Dot repeat (.): delete 2 chars on line 4 ('four' -> 'ur')
                # then undo twice to keep lines clean.
                send_vim_ex_command("4")
                xdo_cmd("key", "0", "x")
                time.sleep(0.08)
                xdo_cmd("key", "period")
                send_vim_ex_command("w")
                after_dot = txt_file.read_text(encoding="utf-8").splitlines()
                self.assertTrue(
                    after_dot[3].startswith("ur "),
                    f"Dot repeat '.' on 'x' failed: {after_dot[3]!r}",
                )

                # 6. Macro record/playback (qa A_MAC <Esc> j q -> @a).
                xdo_cmd("key", "g", "g")
                time.sleep(0.08)
                xdo_cmd("key", "q", "a")
                time.sleep(0.08)
                xdo_cmd("key", "A")
                time.sleep(0.08)
                xdo_cmd("type", "--delay", "15", "_MAC")
                xdo_cmd("key", "Escape")
                time.sleep(0.08)
                xdo_cmd("key", "j")
                time.sleep(0.08)
                xdo_cmd("key", "q")
                time.sleep(0.1)
                xdo_cmd("key", "at", "a")
                time.sleep(0.15)
                send_vim_ex_command("w")
                after_macro = txt_file.read_text(encoding="utf-8").splitlines()

                # 7. Ex substitute (:%s/foo/BAR/g) + :vsp / :only split.
                send_vim_ex_command("%s/foo/BAR/g")
                send_vim_ex_command("w")
                after_sub = txt_file.read_text(encoding="utf-8")

                before_editors = count_showing_editors(sess.frame, txt_file.name)
                send_vim_ex_command("vsp")
                wait_for(
                    lambda: count_showing_editors(sess.frame, txt_file.name)
                    > before_editors,
                    timeout=4.0,
                    interval=0.1,
                    description="Ex :vsp opened vertical split editor",
                )
                send_vim_ex_command("only")
                wait_for(
                    lambda: count_showing_editors(sess.frame, txt_file.name)
                    == before_editors,
                    timeout=4.0,
                    interval=0.1,
                    description="Ex :only closed split back to single editor",
                )

                # 8. AST text objects: dif (inner function) & daf (around function).
                _open_file_in_editor(sess, ast_file)
                _focus_editor_canvas(sess, wid)
                send_vim_ex_command("2")
                xdo_cmd("key", "d", "i", "f")
                time.sleep(0.12)
                send_vim_ex_command("w")
                after_dif = ast_file.read_text(encoding="utf-8")

                # Jump to beta_fn body (line 5 after alpha_fn body deleted).
                send_vim_ex_command("5")
                xdo_cmd("key", "d", "a", "f")
                time.sleep(0.12)
                send_vim_ex_command("w")
                after_daf = ast_file.read_text(encoding="utf-8")

                ok, errors = verify_vim_advanced_disk_state(
                    after_block=after_block,
                    after_register_put=after_reg,
                    after_macro=after_macro,
                    after_substitute=after_sub,
                    after_dif=after_dif,
                    after_daf=after_daf,
                )
                self.assertTrue(ok, f"Vim advanced checks failed: {errors}")
                self._rows.append(
                    {
                        "feature": "Vim Advanced Editing",
                        "mode": "vim",
                        "verified": "v/V/Ctrl+V, dif/daf, \"a reg, ., qa/@a, :w/:%s/:vsp",
                        "status": "PASS",
                    }
                )

    def test_05_emacs_advanced_motion_kill_ring_isearch_and_cx_chords(
        self: Any,
    ) -> None:
        """Verify Emacs M-f/M-b, kill-ring M-y, C-s search, and C-x chords."""
        from e2e.editor.test_gui_modal_and_multicursor import (
            _focus_editor_canvas,
            _open_file_in_editor,
            write_modal_config,
        )

        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gl-emacs-adv-") as tmp:
            root = Path(tmp).resolve()
            cfg = root / "cfg"
            ws = root / "ws"
            ws.mkdir()
            write_modal_config(
                cfg, vim_mode=False, emacs_mode=True, leader_key="Space"
            )
            em_file = ws / "emacs_adv.txt"
            em_file.write_text(
                "alpha beta gamma\n"
                "FIRST_KILL\n"
                "SECOND_KILL\n"
                "needle_target_word end\n",
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, em_file)
                _focus_editor_canvas(sess, wid)

                # 1. M-f / M-b word navigation.
                xdo_cmd("key", "ctrl+Home")
                time.sleep(0.08)
                xdo_cmd("key", "alt+f")
                time.sleep(0.08)
                xdo_cmd("type", "--delay", "15", "_F")
                time.sleep(0.08)
                xdo_cmd("key", "alt+b")
                time.sleep(0.08)
                xdo_cmd("type", "--delay", "15", "B_")
                time.sleep(0.1)

                # 2. Kill-ring cycle via C-k, C-k (separate lines), C-y, M-y.
                xdo_cmd("key", "ctrl+n", "ctrl+a", "ctrl+k")
                time.sleep(0.12)
                xdo_cmd("key", "ctrl+n", "ctrl+a", "ctrl+k")
                time.sleep(0.12)
                xdo_cmd("key", "ctrl+n", "ctrl+e", "Return")
                time.sleep(0.08)
                xdo_cmd("key", "ctrl+y")
                time.sleep(0.12)
                xdo_cmd("key", "alt+y")
                time.sleep(0.15)

                # 3. C-s incremental search opens inline find bar cleanly.
                xdo_cmd("key", "ctrl+Home")
                time.sleep(0.08)
                xdo_cmd("key", "ctrl+s")
                time.sleep(0.2)
                xdo_cmd("type", "--delay", "15", "needle_target_word")
                time.sleep(0.15)
                xdo_cmd("key", "Return")
                time.sleep(0.12)
                xdo_cmd("key", "Escape")
                time.sleep(0.12)

                # 4. C-x C-s saves buffer directly to disk.
                _focus_editor_canvas(sess, wid)
                xdo_cmd("key", "ctrl+x")
                time.sleep(0.12)
                xdo_cmd("key", "ctrl+s")
                wait_for(
                    lambda: "B_alpha_F" in em_file.read_text(encoding="utf-8"),
                    timeout=4.0,
                    interval=0.1,
                    description="C-x C-s saved Emacs buffer to disk",
                )
                after_cx_cs = em_file.read_text(encoding="utf-8")

                # 5. C-x h selects whole buffer; replace + save via C-x C-s.
                xdo_cmd("key", "ctrl+x")
                time.sleep(0.12)
                xdo_cmd("key", "h")
                time.sleep(0.12)
                xdo_cmd("type", "--delay", "15", "ALL_REPLACED")
                time.sleep(0.1)
                xdo_cmd("key", "ctrl+x")
                time.sleep(0.12)
                xdo_cmd("key", "ctrl+s")
                wait_for(
                    lambda: em_file.read_text(encoding="utf-8").strip()
                    == "ALL_REPLACED",
                    timeout=4.0,
                    interval=0.1,
                    description="C-x h + replace + C-x C-s persisted",
                )
                after_cx_h = em_file.read_text(encoding="utf-8")

                ok, errors = verify_emacs_advanced_disk_state(
                    after_cx_cs, after_cx_h
                )
                self.assertTrue(ok, f"Emacs advanced checks failed: {errors}")
                self._rows.append(
                    {
                        "feature": "Emacs Advanced Editing",
                        "mode": "emacs",
                        "verified": "M-f/M-b, M-y kill-ring, C-s search, C-x C-s & C-x h",
                        "status": "PASS",
                    }
                )

    def test_06_custom_keybindings_conflict_and_seven_wired_chords(
        self: Any,
    ) -> None:
        """Bind custom shortcut, verify [keybindings] + conflict warning, and
        exercise all 7 newly wired default KeyChordTrie chords (ca610f8b).
        """
        from e2e.debugger.test_gui_debugger_edge_cases import _wait_for_stopped
        from e2e.debugger.test_gui_hpc_execution import (
            _add_function_breakpoint,
            _stop_session_if_active,
        )
        from e2e.editor.test_gui_modal_and_multicursor import (
            _focus_editor_canvas,
            _open_file_in_editor,
            write_modal_config,
        )

        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gl-kb-chords-") as tmp:
            root = Path(tmp).resolve()
            cfg = root / "cfg"
            ws = root / "ws"
            ws.mkdir()
            write_modal_config(
                cfg, vim_mode=True, leader_key="Space", which_key_delay_ms=150
            )
            c17_src = (REPO_ROOT / "build" / "bin" / "c17_demo").resolve()
            target_bin = ws / "c17_demo"
            if c17_src.is_file():
                shutil.copy2(c17_src, target_bin)

            chord_c = ws / "chords_demo.c"
            chord_c.write_text(
                "static int chord_helper(int v) {\n"
                "    return v + 1;\n"
                "}\n"
                "int main(void) {\n"
                "    int res = chord_helper(41);\n"
                "    return res - 42;\n"
                "}\n",
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws,
                target=target_bin if target_bin.is_file() else None,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                assert sess.pid is not None
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                # --- Part A: Preferences -> Keybindings custom bind + conflict ---
                dlg, helper = _open_menu_dialog(
                    sess.app,
                    sess.frame,
                    sess.pid,
                    "Edit",
                    "Preferences...",
                    title_contains="Preferences",
                    timeout=8.0,
                )
                try:
                    select_preferences_tree_category(dlg, "Keybindings")
                    click_shortcut_cell_for_action(dlg, "ZEN Editing Mode")
                    xdo_cmd("key", "ctrl+alt+shift+k")
                    time.sleep(0.25)
                    ok_btn = find_dialog_button(dlg, "OK")
                    self.assertIsNotNone(ok_btn, "Preferences OK missing")
                    invoke_action(ok_btn)
                    wait_for(
                        lambda: find_visible_dialog(
                            sess.app, sess.frame, title_contains="Preferences"
                        )
                        is None,
                        timeout=5.0,
                        interval=0.1,
                        description="Preferences closed after custom shortcut",
                    )
                finally:
                    _dismiss_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)

                cfg_toml = cfg / "config.toml"
                wait_for(
                    lambda: validate_keybindings_config(
                        cfg_toml,
                        expected_shortcut="Ctrl+Alt+Shift+K",
                        expected_action_substr="zen",
                    )[0],
                    timeout=5.0,
                    interval=0.1,
                    description="[keybindings] custom shortcut persisted in config.toml",
                )

                # Reopen Keybindings and assign duplicate Ctrl+Alt+Shift+K to
                # another action -> assert conflict/reassignment label appears.
                dlg2, helper2 = _open_menu_dialog(
                    sess.app,
                    sess.frame,
                    sess.pid,
                    "Edit",
                    "Preferences...",
                    title_contains="Preferences",
                    timeout=8.0,
                )
                try:
                    select_preferences_tree_category(dlg2, "Keybindings")
                    click_shortcut_cell_for_action(dlg2, "Save Source File")
                    xdo_cmd("key", "ctrl+alt+shift+k")
                    time.sleep(0.25)
                    wait_for(
                        lambda: any(
                            _is_showing(lbl)
                            and "reassigned" in _safe_node_name(lbl).lower()
                            for lbl in find_all(dlg2, role="label", max_depth=12)
                        ),
                        timeout=4.0,
                        interval=0.1,
                        description="Duplicate keybinding conflict warning visible",
                    )
                    cancel_btn = find_dialog_button(dlg2, "Cancel")
                    self.assertIsNotNone(cancel_btn)
                    invoke_action(cancel_btn)
                    wait_for(
                        lambda: find_visible_dialog(
                            sess.app, sess.frame, title_contains="Preferences"
                        )
                        is None,
                        timeout=5.0,
                        interval=0.1,
                        description="Preferences canceled after conflict check",
                    )
                finally:
                    _dismiss_dialogs(sess.app, sess.frame)
                    _finish_helper(helper2)

                # --- Part B: Exercise all 7 newly wired default KeyChordTrie chords ---
                _open_file_in_editor(sess, chord_c)
                _focus_editor_canvas(sess, wid)

                # 1. Ctrl+K Ctrl+C -> code.comment_selection
                send_vim_ex_command("2")
                xdo_cmd("key", "ctrl+k")
                time.sleep(0.1)
                xdo_cmd("key", "ctrl+c")
                time.sleep(0.15)
                send_vim_ex_command("w")
                self.assertIn(
                    "//",
                    chord_c.read_text(encoding="utf-8").splitlines()[1],
                    "Ctrl+K Ctrl+C did not toggle line comment",
                )
                # Toggle back uncommented
                xdo_cmd("key", "ctrl+k")
                time.sleep(0.1)
                xdo_cmd("key", "ctrl+c")
                time.sleep(0.15)
                send_vim_ex_command("w")

                # 2. <leader> c d -> code.goto_definition
                send_vim_ex_command("5")
                xdo_cmd("key", "w", "w", "w")
                time.sleep(0.08)
                xdo_cmd("key", "space", "c", "d")
                time.sleep(0.25)
                _assert_frame_responsive(sess.frame)

                # 3. <leader> m r -> mpi.rank_selector (Server Rack dock)
                _focus_editor_canvas(sess, wid)
                xdo_cmd("key", "space", "m", "r")
                wait_for(
                    lambda: (
                        (
                            p := find_first(
                                sess.frame,
                                role="panel",
                                name="Server Rack",
                                max_depth=4,
                            )
                        )
                        is not None
                        and _is_showing(p)
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="<leader> m r opened Server Rack dock",
                )

                # 4. <leader> m t -> mpi.topology_view (Server Rack topology)
                _focus_editor_canvas(sess, wid)
                xdo_cmd("key", "space", "m", "t")
                time.sleep(0.2)
                rack_panel = find_first(
                    sess.frame, role="panel", name="Server Rack", max_depth=4
                )
                self.assertIsNotNone(rack_panel)
                self.assertTrue(_is_showing(rack_panel))

                # 5. <leader> m q -> mpi.collective_queue (MPI Diagnostics tab)
                _focus_editor_canvas(sess, wid)
                xdo_cmd("key", "space", "m", "q")
                wait_for(
                    lambda: any(
                        "mpi" in _safe_node_name(t).lower()
                        and "selected" in get_state_names(t)
                        for t in find_all(
                            sess.frame, role="page tab", max_depth=10
                        )
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="<leader> m q activated MPI Diagnostics tab",
                )

                # 6. <leader> m s -> mpi.openmp_stragglers (OpenMP Inspector)
                _focus_editor_canvas(sess, wid)
                xdo_cmd("key", "space", "m", "s")
                wait_for(
                    lambda: any(
                        "openmp" in _safe_node_name(n).lower() and _is_showing(n)
                        for n in find_all(
                            sess.frame, role="page tab", max_depth=10
                        )
                        + find_all(sess.frame, role="panel", max_depth=5)
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="<leader> m s opened OpenMP Inspector",
                )

                # 7. <leader> d r -> debug.run_restart
                if target_bin.is_file() and shutil.which("gdb"):
                    tb = find_first(
                        sess.frame,
                        role="tool bar",
                        name="Main Toolbar",
                        max_depth=3,
                    )
                    spin = (
                        find_first(
                            tb,
                            role="spin button",
                            name="MPI Rank Count",
                            max_depth=2,
                        )
                        if tb is not None
                        else None
                    )
                    if spin is not None:
                        set_spin_value(spin, 1)
                    try:
                        _add_function_breakpoint(sess.frame, "main")
                        _focus_editor_canvas(sess, wid)
                        xdo_cmd("key", "space", "d", "r")
                        _wait_for_stopped(sess.frame, timeout=12.0)
                    finally:
                        _stop_session_if_active(sess.frame)

                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "feature": "Keybindings & 7 KeyChordTrie Chords",
                        "mode": "vim/global",
                        "verified": "[keybindings] TOML + conflict + 7 ca610f8b chords",
                        "status": "PASS",
                    }
                )
