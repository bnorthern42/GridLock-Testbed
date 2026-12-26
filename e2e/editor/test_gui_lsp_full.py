"""Live pyatspi GUI tests for full GridLock LSP workflows (completion, hover,
signature, rename, format-on-save, crash recovery).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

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
    set_spin_value,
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
from e2e.editor.lsp_full_extra_cases import LspFullExtraCasesMixin  # noqa: E402
from e2e.editor.lsp_full_helpers import (  # noqa: E402, F401
    _close_command_palette,
    _collect_node_texts,
    _DIAG_LOC_RE,
    _DIAG_SEVERITIES,
    _execute_palette_command,
    _find_child_pids_by_name,
    _find_code_action_popup,
    _find_completion_popup,
    _find_editor_tab,
    _find_hierarchy_explorer,
    _find_hover_tooltip_popup,
    _find_preview_drawer,
    _find_signature_popup,
    _focus_editor_for_tab,
    _invoke_menu,
    _is_editor_tab_selected,
    _live_prereqs,
    _navigate_to_line_dialog,
    _open_command_palette,
    _open_file_in_editor,
    _read_code_diagnostics_rows,
    _read_completion_popup_items,
    _read_cursor_line_dialog,
    _select_code_diagnostics_panel,
    _visible_app_popups,
    _write_compile_commands,
    _xdo,
    detect_lsp_servers,
    format_lsp_report,
    LSP_SERVER_BINARIES,
    verify_rename_applied,
    write_lsp_config,
)
from e2e.editor.test_gui_search_and_palette import (  # noqa: E402
    _activate_search_everywhere_window,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiLspFullLive(LspFullExtraCasesMixin, unittest.TestCase):
    """Live AT-SPI2 tests for full clangd LSP workflows, format_on_save, optional
    LSPs, and crash recovery.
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
            print(f"\n[lsp_full] Coverage Summary:\n{format_lsp_report(cls._rows)}\n", flush=True)

    def test_01_completion_signature_definition_header_switch_code_actions_and_hierarchy(self) -> None:
        """Verify clangd symbols, Switch Header/Source, F12 Go to Definition,
        Call/Type Hierarchy, Autocomplete, Signature Help, and Quick Fix Code
        Action.
        """
        servers = detect_lsp_servers()
        if not servers["clangd"]:
            self.skipTest("clangd binary not installed on host")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-core-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_lsp_config(cfg_dir, completion_preview_mode="always", min_chars=5, format_on_save=False)

            hdr = ws_dir / "lsp_probe.hpp"
            hdr.write_text(
                "#pragma once\n\n"
                "class BaseFlux {\n"
                "public:\n"
                "    virtual ~BaseFlux() = default;\n"
                "    virtual double step(double x) const = 0;\n"
                "};\n\n"
                "class DerivedFlux : public BaseFlux {\n"
                "public:\n"
                "    double step(double x) const override;\n"
                "};\n\n"
                "/** Adds two integers with scaling. */\n"
                "int compute_lsp_sum(int lhs, int rhs);\n",
                encoding="utf-8",
            )
            src = ws_dir / "lsp_probe.cpp"
            src.write_text(
                '#include "lsp_probe.hpp"\n\n'
                "double DerivedFlux::step(double x) const {\n"
                "    return x * 2.0;\n"
                "}\n\n"
                "/** Adds two integers with scaling. */\n"
                "int compute_lsp_sum(int lhs, int rhs) {\n"
                "    return (lhs + rhs) * 2;\n"
                "}\n\n"
                "/** Unique helper scaling and incrementing input v. */\n"
                "int helper_lsp_unique_token(int v) {\n"
                "    return compute_lsp_sum(v, 1);\n"
                "}\n\n"
                "int main() {\n"
                "    DerivedFlux solver;\n"
                "    int x = compute_lsp_sum(3, 4);\n"
                "    return x + static_cast<int>(solver.step(1.0));\n"
                "}\n",
                encoding="utf-8",
            )
            qf_src = ws_dir / "quickfix_probe.cpp"
            qf_src.write_text(
                "int main() {\n"
                "    std::vector<int> items = {1, 2, 3};\n"
                "    return static_cast<int>(items.size());\n"
                "}\n",
                encoding="utf-8",
            )
            _write_compile_commands(ws_dir, [src, qf_src])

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

                _open_file_in_editor(sess, src)
                clangd_pids = wait_for(
                    lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                    timeout=8.0,
                    interval=0.2,
                    description="child clangd process spawned",
                )
                self.assertGreater(len(clangd_pids), 0)
                time.sleep(1.2)  # Allow clangd initial parse and background index

                # 1. Document / Workspace symbols via Command Palette '@'
                _dlg, fedit, plist, esc_btn = _open_command_palette(sess)
                try:
                    set_text(fedit, "@compute_lsp_sum")
                    def _read_sym_hits() -> list[str] | None:
                        names = [_safe_node_name(i) for i in find_all(plist, role="list item", max_depth=2)]
                        return names if any("compute_lsp_sum" in n for n in names) else None

                    sym_hits = wait_for(
                        _read_sym_hits,
                        timeout=4.0,
                        interval=0.1,
                        description="Document/Workspace symbol 'compute_lsp_sum'",
                    )
                    self.assertTrue(any("compute_lsp_sum" in s for s in sym_hits))
                finally:
                    _close_command_palette(sess, esc_btn)

                # 2. File -> Switch Header / Source (.cpp <-> .hpp tab switch)
                self.assertTrue(_is_editor_tab_selected(sess.frame, src.name))
                _invoke_menu(sess.frame, "File", "Switch Header / Source")
                wait_for(
                    lambda: _is_editor_tab_selected(sess.frame, hdr.name),
                    timeout=5.0,
                    interval=0.1,
                    description="Switch Header / Source activated lsp_probe.hpp",
                )
                self.assertTrue(_is_editor_tab_selected(sess.frame, hdr.name))
                _invoke_menu(sess.frame, "File", "Switch Header / Source")
                wait_for(
                    lambda: _is_editor_tab_selected(sess.frame, src.name),
                    timeout=5.0,
                    interval=0.1,
                    description="Switch Header / Source returned to lsp_probe.cpp",
                )
                self.assertTrue(_is_editor_tab_selected(sess.frame, src.name))
                self._rows.append(
                    {
                        "feature": "Switch Header/Source",
                        "server": "clangd",
                        "details": "lsp_probe.cpp <-> lsp_probe.hpp tab roundtrip verified",
                        "status": "PASS",
                    }
                )

                # 3. Go to Definition (F12 action) from call site line 19 ->
                # definition line 8
                # Invoke via Edit -> Go to Definition (the F12 QAction) rather
                # than raw XTest F12
                # to avoid colliding with KDE Plasma's Show Desktop (Ctrl+F12)
                # global shortcut.
                _navigate_to_line_dialog(sess, 19)
                self.assertEqual(_read_cursor_line_dialog(sess), 19)
                # Re-confirm line 19 with OK so MainWindow calls
                # srcView->setFocus() with caret at col 0.
                _navigate_to_line_dialog(sess, 19)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                for _ in range(16):  # Col 16: inside 'compute_lsp_sum' on '    int x = compute_lsp_sum(3, 4);'
                    _xdo("key", "Right")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "Edit", "Go to Definition")
                def_line = wait_for(
                    lambda: (ln if (ln := _read_cursor_line_dialog(sess)) == 8 else None),
                    timeout=6.0,
                    interval=0.25,
                    description="Go to Definition (F12) jumped to line 8 (compute_lsp_sum)",
                )
                self.assertEqual(def_line, 8)
                self._rows.append(
                    {
                        "feature": "F12 Go to Definition",
                        "server": "clangd",
                        "details": "call site line 19 -> definition line 8 verified",
                        "status": "PASS",
                    }
                )

                # 4. Navigate: Show Call Hierarchy (HierarchyExplorerWidget)
                _navigate_to_line_dialog(sess, 8)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                for _ in range(8):  # Col 8: inside 'compute_lsp_sum' on line 8
                    _xdo("key", "Right")
                time.sleep(0.15)
                _execute_palette_command(sess, wid, "Navigate: Show Call Hierarchy")
                _h_node, call_cells, call_labels = wait_for(
                    lambda: (
                        res
                        if (res := _find_hierarchy_explorer(sess.frame)) is not None
                        and any("compute_lsp_sum" in c for c in res[1])
                        and any(("helper_lsp_unique_token" in c or "main" in c) for c in res[1])
                        else None
                    ),
                    timeout=8.0,
                    interval=0.2,
                    description="HierarchyExplorerWidget populated Call Hierarchy for compute_lsp_sum",
                )
                self.assertTrue(
                    any("compute_lsp_sum" in c for c in call_cells),
                    f"Call Hierarchy missing root compute_lsp_sum: cells={call_cells!r} labels={call_labels!r}",
                )
                self.assertTrue(
                    any(("helper_lsp_unique_token" in c or "main" in c) for c in call_cells),
                    f"Call Hierarchy missing callers: cells={call_cells!r} labels={call_labels!r}",
                )

                # 5. Navigate: Show Type Hierarchy (HierarchyExplorerWidget)
                _navigate_to_line_dialog(sess, 18)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                for _ in range(8):  # Col 8: inside 'DerivedFlux' on line 18
                    _xdo("key", "Right")
                time.sleep(0.15)
                _execute_palette_command(sess, wid, "Navigate: Show Type Hierarchy")
                _th_node, type_cells, type_labels = wait_for(
                    lambda: (
                        res
                        if (res := _find_hierarchy_explorer(sess.frame)) is not None
                        and any("DerivedFlux" in c for c in res[1])
                        and any("BaseFlux" in c for c in res[1])
                        else None
                    ),
                    timeout=8.0,
                    interval=0.2,
                    description="HierarchyExplorerWidget populated Type Hierarchy (DerivedFlux -> BaseFlux)",
                )
                self.assertTrue(any("DerivedFlux" in c for c in type_cells), f"Type Hierarchy cells={type_cells!r}")
                self.assertTrue(any("BaseFlux" in c for c in type_cells), f"Type Hierarchy cells={type_cells!r}")
                self._rows.append(
                    {
                        "feature": "Call & Type Hierarchy",
                        "server": "clangd",
                        "details": f"Callers={len(call_cells)} cells, Types={len(type_cells)} cells populated",
                        "status": "PASS",
                    }
                )

                # 6. Autocomplete: verify min_chars=5 gating,
                # preview_mode="always" drawer, and strict acceptance
                _focus_editor_for_tab(sess, wid, src.name)
                _xdo("mousemove", "--window", wid, "500", "40")
                _xdo("key", "ctrl+End")
                _xdo("key", "Up")
                _xdo("key", "Home")
                _xdo("key", "Return")
                _xdo("key", "Up")
                # 6a. Below min_chars=5 ('hel' = 3 chars): popup must NOT
                # auto-open
                _xdo("type", "--delay", "20", "    int y = hel")
                time.sleep(0.6)
                early_popup = _find_completion_popup(sess.app, sess.frame)
                self.assertIsNone(
                    early_popup,
                    "LSP completion popup auto-opened after 3 chars ('hel') despite [editor.completion] min_chars=5",
                )
                # 6b. Cross min_chars=5 ('helper_' = 7 chars): popup MUST
                # auto-open with helper_lsp_unique_token
                _xdo("type", "--delay", "20", "per_")
                comp_popup = wait_for(
                    lambda: (
                        p
                        if (p := _find_completion_popup(sess.app, sess.frame)) is not None
                        and any("helper_lsp_unique_token" in item for item in _read_completion_popup_items(p))
                        else None
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="LSP completion popup containing 'helper_lsp_unique_token' (min_chars=5)",
                )
                comp_items = _read_completion_popup_items(comp_popup)
                self.assertTrue(
                    any("helper_lsp_unique_token" in item for item in comp_items),
                    f"Completion popup missing 'helper_lsp_unique_token': {comp_items}",
                )
                # 6c. preview_mode="always" MUST show
                # LspCompletionPreviewDrawer without hovering
                drawer_always = wait_for(
                    lambda: _find_preview_drawer(sess.app, sess.frame, comp_popup),
                    timeout=3.0,
                    interval=0.1,
                    description="LspCompletionPreviewDrawer visible under preview_mode='always'",
                )
                self.assertIsNotNone(drawer_always)

                _xdo("key", "Return")
                time.sleep(0.2)
                _xdo("type", "--delay", "15", "(1);")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "File", "Save Source File")
                wait_for(
                    lambda: "helper_lsp_unique_token(1);" in src.read_text(encoding="utf-8"),
                    timeout=4.0,
                    interval=0.1,
                    description="accepted completion 'helper_lsp_unique_token(1);' saved to disk",
                )
                self._rows.append(
                    {
                        "feature": "Autocomplete",
                        "server": "clangd",
                        "details": "min_chars=5 gated, preview_mode=always drawer shown, token accepted on disk",
                        "status": "PASS",
                    }
                )

                # 7. Signature Help: open '(' on multi-arg compute_lsp_sum( and
                # assert parameter labels render
                _focus_editor_for_tab(sess, wid, src.name)
                _xdo("key", "End")
                _xdo("key", "Return")
                _xdo("type", "--delay", "18", "    int z = compute_lsp_sum(")
                _sig_popup, sig_texts = wait_for(
                    lambda: (
                        res
                        if (res := _find_signature_popup(sess.app, sess.frame)) is not None
                        and any(("lhs" in t and "rhs" in t) for t in res[1])
                        else None
                    ),
                    timeout=6.0,
                    interval=0.1,
                    description="LspSignaturePopup showing 'lhs' and 'rhs' parameter labels after '('",
                )
                joined_sig = " | ".join(sig_texts)
                self.assertIn("lhs", joined_sig, f"Signature Help missing 'lhs' parameter: {sig_texts!r}")
                self.assertIn("rhs", joined_sig, f"Signature Help missing 'rhs' parameter: {sig_texts!r}")
                _xdo("type", "--delay", "15", "1, ")
                time.sleep(0.25)
                sig_after_comma = _find_signature_popup(sess.app, sess.frame)
                self.assertIsNotNone(sig_after_comma, "Signature Help popup disappeared after typing comma")
                _xdo("key", "Escape")
                wait_for(
                    lambda: _find_signature_popup(sess.app, sess.frame) is None,
                    timeout=3.0,
                    interval=0.08,
                    description="LspSignaturePopup dismissed on Escape",
                )
                self._rows.append(
                    {
                        "feature": "Signature Help",
                        "server": "clangd",
                        "details": f"popup rendered parameter labels ({joined_sig[:70]})",
                        "status": "PASS",
                    }
                )

                # 8. LSP Code Action Quick Fix: verify Code Diagnostics table
                # rows > 0 and apply quick fix to disk
                _open_file_in_editor(sess, qf_src)
                diag_tree = _select_code_diagnostics_panel(sess.frame)
                qf_diag_rows, qf_diag_cells = wait_for(
                    lambda: (
                        res
                        if (res := _read_code_diagnostics_rows(diag_tree))[0] > 0
                        and any(qf_src.name in c for c in res[1])
                        else None
                    ),
                    timeout=10.0,
                    interval=0.2,
                    description="Code Diagnostics table rows > 0 for quickfix_probe.cpp",
                )
                self.assertGreater(qf_diag_rows, 0, f"Expected diagnostics rows > 0, got {qf_diag_cells!r}")

                _navigate_to_line_dialog(sess, 2)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                for _ in range(11):  # Col 11: inside 'vector' on '    std::vector<int> items = {1, 2, 3};'
                    _xdo("key", "Right")
                time.sleep(0.2)
                _xdo("key", "alt+Return")
                _ca_popup, ca_items = wait_for(
                    lambda: (
                        res
                        if (res := _find_code_action_popup(sess.app, sess.frame)) is not None
                        and any("vector" in it.lower() or "include" in it.lower() for it in res[1])
                        else None
                    ),
                    timeout=6.0,
                    interval=0.1,
                    description="LspCodeActionPopup showing Quick Fix for missing <vector>",
                )
                self.assertTrue(
                    any("vector" in it.lower() or "include" in it.lower() for it in ca_items),
                    f"Code Action popup missing <vector> quick fix: {ca_items!r}",
                )
                _xdo("key", "Return")
                wait_for(
                    lambda: _find_code_action_popup(sess.app, sess.frame) is None,
                    timeout=4.0,
                    interval=0.1,
                    description="LspCodeActionPopup closed after Return",
                )
                time.sleep(0.25)
                _invoke_menu(sess.frame, "File", "Save Source File")
                wait_for(
                    lambda: "#include <vector>" in qf_src.read_text(encoding="utf-8"),
                    timeout=5.0,
                    interval=0.15,
                    description="Quick Fix '#include <vector>' persisted to quickfix_probe.cpp on disk",
                )
                self.assertIn("#include <vector>", qf_src.read_text(encoding="utf-8"))
                self._rows.append(
                    {
                        "feature": "LSP Code Action Quick Fix",
                        "server": "clangd",
                        "details": f"diag_rows={qf_diag_rows}, applied {ca_items[0]!r} to disk",
                        "status": "PASS",
                    }
                )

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


if __name__ == "__main__":
    unittest.main()
