"""Live pyatspi GUI tests for GridLock C/C++ Refactoring Engines (T-028) and
Polyglot Refactoring / Comment Toggles (T-058).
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
from typing import Any, Callable, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_chrome_and_menus import (  # noqa: E402
    _find_x11_window_id,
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
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.editor.refactoring_extra_cases import (  # noqa: E402
    RefactoringExtraCasesMixin,
)
from e2e.editor.refactoring_helpers import (  # noqa: E402, F401
    _ASM_AARCH64_SRC,
    _ASM_NASM_SRC,
    _ASM_X86_64_SRC,
    _C_CALC_C,
    _C_CALC_H,
    _click_preview_button,
    _compile_c_file,
    _compile_cpp_file,
    _FALLBACK_FLUX_CPP,
    _FALLBACK_FLUX_HPP,
    _find_line_number_containing,
    _FORTRAN_SRC,
    _go_to_line_via_menu,
    _inspect_refactor_menu_states,
    _invoke_menu_sync,
    _live_prereqs,
    _ODIN_SRC,
    _open_and_wait_tab,
    _PARTICLE_MODEL_CPP,
    _PARTICLE_MODEL_HPP,
    _read_preview_diff_text,
    _read_text_node,
    _RUST_SRC,
    _save_active_file,
    _save_all_files,
    _trigger_dynamic_refactor_action_async,
    _validate_polyglot_file_syntax,
    _wait_for_refactor_preview_dialog,
    _ZIG_SRC,
    CPP_CLASS_ONLY_MENU_PREFIXES,
    CPP_REFACTOR_MENU_PREFIXES,
    detect_polyglot_toolchains,
    format_refactor_summary_table,
    POLYGLOT_TOOLCHAINS,
    verify_comment_toggle_roundtrip,
    verify_refactor_diff_preview,
    write_polyglot_refactor_fixtures,
)
from e2e.editor.test_gui_treesitter_polyglot import (  # noqa: E402
    _open_file_in_editor,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiRefactoringLive(RefactoringExtraCasesMixin, unittest.TestCase):
    """Live AT-SPI2 E2E suite for C/C++ refactoring engines (T-028) and polyglot
    comment/refusal checks (T-058).
    """

    def _run_comment_toggle_check(
        self,
        session: GridLockSession,
        file_path: Path,
        target_substring: str,
        expected_prefix: str,
    ) -> None:
        original = file_path.read_text(encoding="utf-8")
        line_num = _find_line_number_containing(file_path, target_substring)
        _go_to_line_via_menu(session, line_num)

        # Toggle ON -> Save -> read disk
        _invoke_menu_sync(session.frame, "Edit", "Toggle Comment")
        time.sleep(0.25)
        _save_active_file(session.frame)
        commented = file_path.read_text(encoding="utf-8")

        # Toggle OFF -> Save -> read disk (only when first toggle actually
        # changed content)
        if commented != original:
            _invoke_menu_sync(session.frame, "Edit", "Toggle Comment")
            time.sleep(0.25)
            _save_active_file(session.frame)
        restored = file_path.read_text(encoding="utf-8")

        verify_comment_toggle_roundtrip(original, commented, restored, expected_prefix)

    def test_01_cpp_extract_function_cancel_and_apply_compiles(self) -> None:
        """Exercise Extract Function on flux_solver.cpp with RefactorPreviewDialog
        Cancel (no-op) and Apply (g++ compiles).
        """
        toolchains = detect_polyglot_toolchains()
        gxx = toolchains["g++"]
        if not gxx:
            self.skipTest("g++ not installed")

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ref-extract-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                scratch = root / "scratch"
                ws.mkdir()
                cfg.mkdir()
                scratch.mkdir()
                fixtures = write_polyglot_refactor_fixtures(ws)
                flux_cpp = fixtures["flux_source"]
                orig_text = flux_cpp.read_text(encoding="utf-8")

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=16.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    wid = _find_x11_window_id(session.pid)
                    self.assertIsNotNone(wid, "No visible X11 window found for GridLock")
                    assert wid is not None
                    _open_and_wait_tab(session, flux_cpp)

                    def _select_extract_loop() -> None:
                        start_ln = _find_line_number_containing(flux_cpp, "for (std::size_t i = 1;")
                        end_ln = _find_line_number_containing(flux_cpp, "total_flux += delta;") + 2
                        line_span = max(2, end_ln - start_ln)
                        _go_to_line_via_menu(session, start_ln)
                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", wid],
                            shell=False,
                            check=False,
                            timeout=4.0,
                        )
                        time.sleep(0.1)
                        keys = ["Home"] + ["shift+Down"] * line_span
                        subprocess.run(
                            ["xdotool", "key", "--delay", "35", *keys],
                            shell=False,
                            check=False,
                            timeout=6.0,
                        )
                        time.sleep(0.2)

                    # 1. Extract Function -> ExtractDialog ->
                    # RefactorPreviewDialog -> Cancel leaves disk untouched
                    _select_extract_loop()
                    h1 = _trigger_dynamic_refactor_action_async(session.pid, "Extract Function")
                    try:
                        ext_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if "extract" in _safe_node_name(d).lower()
                                    and find_first(d, role="text", name="Extracted function name", max_depth=8)
                                    is not None
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="ExtractDialog opened for Extract Function",
                        )
                        name_edit = find_first(ext_dlg, role="text", name="Extracted function name", max_depth=8)
                        self.assertIsNotNone(name_edit)
                        set_text(name_edit, "accumulate_face_flux")
                        ext_btn = find_first(ext_dlg, role="button", name_regex=r"^Extract", max_depth=8)
                        self.assertIsNotNone(ext_btn)
                        self.assertTrue(is_enabled(ext_btn))
                        invoke_action(ext_btn, "Press")

                        prev_dlg = _wait_for_refactor_preview_dialog(session)
                        diff_txt = _read_preview_diff_text(prev_dlg)
                        verify_refactor_diff_preview(diff_txt, expected_tokens=("accumulate_face_flux",))
                        _click_preview_button(session, prev_dlg, "Cancel")
                    finally:
                        _finish_helper(h1)

                    _save_active_file(session.frame)
                    self.assertEqual(
                        flux_cpp.read_text(encoding="utf-8"),
                        orig_text,
                        "Cancelling Extract Function preview must leave flux_solver.cpp unchanged on disk",
                    )

                    # 2. Extract Function -> Apply -> Save -> verify disk
                    # updated & compiles cleanly with g++
                    _select_extract_loop()
                    h2 = _trigger_dynamic_refactor_action_async(session.pid, "Extract Function")
                    try:
                        ext_dlg2 = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if "extract" in _safe_node_name(d).lower()
                                    and find_first(d, role="text", name="Extracted function name", max_depth=8)
                                    is not None
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="ExtractDialog opened for Apply pass",
                        )
                        name_edit2 = find_first(ext_dlg2, role="text", name="Extracted function name", max_depth=8)
                        set_text(name_edit2, "accumulate_face_flux")
                        ext_btn2 = find_first(ext_dlg2, role="button", name_regex=r"^Extract", max_depth=8)
                        invoke_action(ext_btn2, "Press")

                        prev_dlg2 = _wait_for_refactor_preview_dialog(session)
                        diff_txt2 = _read_preview_diff_text(prev_dlg2)
                        verify_refactor_diff_preview(diff_txt2, expected_tokens=("accumulate_face_flux",))
                        _click_preview_button(session, prev_dlg2, "Apply")
                    finally:
                        _finish_helper(h2)

                    _save_active_file(session.frame)
                    updated_text = flux_cpp.read_text(encoding="utf-8")
                    self.assertNotEqual(updated_text, orig_text)
                    self.assertIn("accumulate_face_flux", updated_text)

                    comp = _compile_cpp_file(gxx, flux_cpp, scratch / "flux_solver.o")
                    self.assertEqual(
                        comp.returncode,
                        0,
                        f"Extracted flux_solver.cpp failed g++ compile:\n{comp.stderr}\n---\n{updated_text}",
                    )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_02_c_extract_function_toggle_comment_and_cpp_generator_refusal(self) -> None:
        """Exercise pure C17 Extract Function (Cancel+Apply+gcc compile), Toggle
        Comment (//), and C++-only generator refusal.
        """
        toolchains = detect_polyglot_toolchains()
        gcc = toolchains["gcc"] or shutil.which("cc")
        if not gcc:
            self.skipTest("gcc/cc not installed")

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ref-c17-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                scratch = root / "scratch"
                ws.mkdir()
                cfg.mkdir()
                scratch.mkdir()
                fixtures = write_polyglot_refactor_fixtures(ws)
                c_path = fixtures["c_source"]
                orig_text = c_path.read_text(encoding="utf-8")

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=16.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    wid = _find_x11_window_id(session.pid)
                    self.assertIsNotNone(wid, "No visible X11 window found for GridLock")
                    assert wid is not None
                    _open_and_wait_tab(session, c_path)

                    # 1. C17 Toggle Comment ('//') roundtrip + gcc compile
                    # verification
                    self._run_comment_toggle_check(session, c_path, "int term = vals[i] * 2;", "//")
                    self.assertEqual(c_path.read_text(encoding="utf-8"), orig_text)

                    # 2. Verify C provider actions are present and C++-only
                    # class generators are omitted or disabled on pure C files.
                    menu_states = _inspect_refactor_menu_states(session)
                    self.assertTrue(
                        any(nm.startswith("Extract Function") for nm in menu_states),
                        f"Expected C 'Extract Function' entry on C file: {menu_states}",
                    )
                    self.assertTrue(
                        menu_states.get("Toggle Line Comment", False),
                        f"Expected 'Toggle Line Comment' enabled on C file: {menu_states}",
                    )
                    for prefix in CPP_CLASS_ONLY_MENU_PREFIXES:
                        matched = [en for nm, en in menu_states.items() if nm.startswith(prefix)]
                        self.assertFalse(
                            any(matched),
                            f"C++-only generator '{prefix}' must be absent or disabled on pure C file: {menu_states}",
                        )

                    # 3. Extract Function in pure C17: Cancel (no-op) then
                    # Apply + Save + strict gcc -std=c17 compile
                    def _select_c_loop() -> None:
                        start_ln = _find_line_number_containing(c_path, "for (int i = 0; i < count; ++i)")
                        end_ln = _find_line_number_containing(c_path, "total += term + 1;") + 2
                        line_span = max(2, end_ln - start_ln)
                        _go_to_line_via_menu(session, start_ln)
                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", wid],
                            shell=False,
                            check=False,
                            timeout=4.0,
                        )
                        time.sleep(0.1)
                        keys = ["Home"] + ["shift+Down"] * line_span
                        subprocess.run(
                            ["xdotool", "key", "--delay", "35", *keys],
                            shell=False,
                            check=False,
                            timeout=6.0,
                        )
                        time.sleep(0.2)

                    _select_c_loop()
                    hc = _trigger_dynamic_refactor_action_async(session.pid, "Extract Function")
                    try:
                        ext_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if "extract" in _safe_node_name(d).lower()
                                    and find_first(d, role="text", name="Extracted function name", max_depth=8)
                                    is not None
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="ExtractDialog opened for pure C file",
                        )
                        set_text(
                            find_first(ext_dlg, role="text", name="Extracted function name", max_depth=8),
                            "accumulate_doubled",
                        )
                        invoke_action(find_first(ext_dlg, role="button", name_regex=r"^Extract", max_depth=8), "Press")

                        prev_dlg = _wait_for_refactor_preview_dialog(session)
                        verify_refactor_diff_preview(
                            _read_preview_diff_text(prev_dlg),
                            expected_tokens=("accumulate_doubled",),
                        )
                        _click_preview_button(session, prev_dlg, "Cancel")
                    finally:
                        _finish_helper(hc)

                    _save_active_file(session.frame)
                    self.assertEqual(
                        c_path.read_text(encoding="utf-8"),
                        orig_text,
                        "Cancelling C Extract Function preview must leave c_calc.c unchanged on disk",
                    )

                    _select_c_loop()
                    ha = _trigger_dynamic_refactor_action_async(session.pid, "Extract Function")
                    try:
                        ext_dlg2 = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if "extract" in _safe_node_name(d).lower()
                                    and find_first(d, role="text", name="Extracted function name", max_depth=8)
                                    is not None
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="ExtractDialog (Apply) opened for pure C file",
                        )
                        set_text(
                            find_first(ext_dlg2, role="text", name="Extracted function name", max_depth=8),
                            "accumulate_doubled",
                        )
                        invoke_action(find_first(ext_dlg2, role="button", name_regex=r"^Extract", max_depth=8), "Press")

                        prev_dlg2 = _wait_for_refactor_preview_dialog(session)
                        verify_refactor_diff_preview(
                            _read_preview_diff_text(prev_dlg2),
                            expected_tokens=("accumulate_doubled",),
                        )
                        _click_preview_button(session, prev_dlg2, "Apply")
                    finally:
                        _finish_helper(ha)

                    _save_active_file(session.frame)
                    updated_c = c_path.read_text(encoding="utf-8")
                    self.assertNotEqual(updated_c, orig_text)
                    self.assertIn("accumulate_doubled", updated_c)
                    comp = _compile_c_file(gcc, c_path, scratch / "c_calc.o")
                    self.assertEqual(
                        comp.returncode,
                        0,
                        f"Extracted c_calc.c failed gcc -std=c17 compile:\n{comp.stderr}\n---\n{updated_c}",
                    )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa


if __name__ == "__main__":
    unittest.main()
