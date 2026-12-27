"""Additional live test case mixin for e2e/editor/test_gui_refactoring.py."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _find_visible_dialogs,
    _finish_helper,
)
from e2e.editor.refactoring_helpers import (  # noqa: E402
    _click_preview_button,
    _compile_cpp_file,
    _find_line_number_containing,
    _go_to_line_via_menu,
    _inspect_refactor_menu_states,
    _open_and_wait_tab,
    _read_preview_diff_text,
    _save_active_file,
    _save_all_files,
    _trigger_dynamic_refactor_action_async,
    _validate_polyglot_file_syntax,
    _wait_for_refactor_preview_dialog,
    CPP_REFACTOR_MENU_PREFIXES,
    detect_polyglot_toolchains,
    format_refactor_summary_table,
    verify_refactor_diff_preview,
    write_polyglot_refactor_fixtures,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


class RefactoringExtraCasesMixin:
    """Additional live test cases mixed into TestGuiRefactoringLive."""

    def test_03_cpp_generators_move_header_source_and_comment_toggle(self) -> None:
        """Exercise Constructor, Rule of 5, Comparison Operators, Move Definition
        to Source, and C++ Toggle Comment.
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
            with tempfile.TemporaryDirectory(prefix="gridlock-ref-cpp-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                scratch = root / "scratch"
                ws.mkdir()
                cfg.mkdir()
                scratch.mkdir()
                fixtures = write_polyglot_refactor_fixtures(ws)
                hpp_path = fixtures["cpp_header"]
                cpp_path = fixtures["cpp_source"]
                rows: list[dict[str, str]] = []

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=16.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    _open_and_wait_tab(session, hpp_path)

                    def _run_picker_generator(
                        menu_prefix: str,
                        dialog_title_sub: str,
                        expected_diff_tokens: tuple[str, ...],
                        expected_disk_regex: str,
                    ) -> None:
                        before_text = hpp_path.read_text(encoding="utf-8")
                        field_ln = _find_line_number_containing(hpp_path, "double mass;")

                        # Pass 1: Picker -> Generate -> RefactorPreviewDialog
                        # -> Cancel (must not modify disk)
                        _go_to_line_via_menu(session, field_ln)
                        hc = _trigger_dynamic_refactor_action_async(session.pid or 0, menu_prefix)
                        try:
                            picker = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if dialog_title_sub.lower() in _safe_node_name(d).lower()
                                        and find_first(d, role="button", name_regex=r"^Generate", max_depth=8)
                                        is not None
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description=f"FieldMethodPickerDialog for {menu_prefix}",
                            )
                            gen_btn = find_first(picker, role="button", name_regex=r"^Generate", max_depth=8)
                            self.assertIsNotNone(gen_btn)
                            invoke_action(gen_btn, "Press")

                            prev_dlg = _wait_for_refactor_preview_dialog(session)
                            diff_txt = _read_preview_diff_text(prev_dlg)
                            verify_refactor_diff_preview(diff_txt, expected_tokens=expected_diff_tokens)
                            _click_preview_button(session, prev_dlg, "Cancel")
                        finally:
                            _finish_helper(hc)

                        _save_active_file(session.frame)
                        self.assertEqual(
                            hpp_path.read_text(encoding="utf-8"),
                            before_text,
                            f"Cancelling {menu_prefix} preview must leave {hpp_path.name} unchanged",
                        )

                        # Pass 2: Picker -> Generate -> RefactorPreviewDialog
                        # -> Apply -> Save -> g++ compile
                        _go_to_line_via_menu(session, field_ln)
                        ha = _trigger_dynamic_refactor_action_async(session.pid or 0, menu_prefix)
                        try:
                            picker2 = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if dialog_title_sub.lower() in _safe_node_name(d).lower()
                                        and find_first(d, role="button", name_regex=r"^Generate", max_depth=8)
                                        is not None
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description=f"FieldMethodPickerDialog (Apply) for {menu_prefix}",
                            )
                            gen_btn2 = find_first(picker2, role="button", name_regex=r"^Generate", max_depth=8)
                            invoke_action(gen_btn2, "Press")

                            prev_dlg2 = _wait_for_refactor_preview_dialog(session)
                            diff_txt2 = _read_preview_diff_text(prev_dlg2)
                            verify_refactor_diff_preview(diff_txt2, expected_tokens=expected_diff_tokens)
                            _click_preview_button(session, prev_dlg2, "Apply")
                        finally:
                            _finish_helper(ha)

                        _save_active_file(session.frame)
                        after_text = hpp_path.read_text(encoding="utf-8")
                        self.assertNotEqual(after_text, before_text)
                        self.assertRegex(
                            after_text,
                            expected_disk_regex,
                            f"{menu_prefix} output missing expected pattern {expected_disk_regex!r}:\n{after_text}",
                        )
                        comp = _compile_cpp_file(gxx, cpp_path, scratch / "particle_model.o")
                        self.assertEqual(
                            comp.returncode,
                            0,
                            f"{menu_prefix} produced non-compiling C++:\n{comp.stderr}\n---\n{after_text}",
                        )
                        rows.append({"language": "cpp", "action": menu_prefix, "status": "PASS", "details": "Cancel+Apply+g++ ok"})

                    _run_picker_generator(
                        "Generate Constructor...",
                        "Generate Constructor",
                        ("ParticleState(",),
                        r"ParticleState\s*\(",
                    )
                    _run_picker_generator(
                        "Generate Special Members (Rule of 5)...",
                        "Special Members",
                        ("~ParticleState",),
                        r"~ParticleState\s*\(",
                    )
                    _run_picker_generator(
                        "Generate Comparison Operators...",
                        "Comparison Operators",
                        ("operator",),
                        r"operator\s*(?:==|<=>)",
                    )

                    # Move Definition to Source (multi-file .hpp -> .cpp with
                    # Cancel then Apply + g++ compile)
                    # Place cursor on the method body line so byte offset at
                    # col 0 lies inside [declStartByte, defEndByte].
                    before_hpp = hpp_path.read_text(encoding="utf-8")
                    before_cpp = cpp_path.read_text(encoding="utf-8")
                    ke_ln = _find_line_number_containing(hpp_path, "return 0.5 * mass * velocity * velocity;")

                    _go_to_line_via_menu(session, ke_ln)
                    hm_cancel = _trigger_dynamic_refactor_action_async(session.pid, "Move Definition to Source")
                    try:
                        prev_m1 = _wait_for_refactor_preview_dialog(session)
                        files_list = find_first(prev_m1, role="list", name="Affected files", max_depth=8)
                        if files_list is not None:
                            f_items = find_all(files_list, role="list item", max_depth=3)
                            self.assertGreaterEqual(
                                len(f_items),
                                2,
                                f"Expected 2 affected files in Move Definition preview, got {len(f_items)}",
                            )
                        verify_refactor_diff_preview(_read_preview_diff_text(prev_m1), expected_tokens=("kinetic_energy",))
                        _click_preview_button(session, prev_m1, "Cancel")
                    finally:
                        _finish_helper(hm_cancel)

                    _save_all_files(session.frame)
                    self.assertEqual(hpp_path.read_text(encoding="utf-8"), before_hpp)
                    self.assertEqual(cpp_path.read_text(encoding="utf-8"), before_cpp)

                    _go_to_line_via_menu(session, ke_ln)
                    hm_apply = _trigger_dynamic_refactor_action_async(session.pid, "Move Definition to Source")
                    try:
                        prev_m2 = _wait_for_refactor_preview_dialog(session)
                        verify_refactor_diff_preview(_read_preview_diff_text(prev_m2), expected_tokens=("kinetic_energy",))
                        _click_preview_button(session, prev_m2, "Apply")
                    finally:
                        _finish_helper(hm_apply)

                    _save_all_files(session.frame)
                    after_hpp = hpp_path.read_text(encoding="utf-8")
                    after_cpp = cpp_path.read_text(encoding="utf-8")
                    self.assertIn(
                        "ParticleState::kinetic_energy",
                        after_cpp,
                        f"Expected out-of-line ParticleState::kinetic_energy in {cpp_path.name}:\n{after_cpp}",
                    )
                    self.assertIn(
                        "double kinetic_energy() const;",
                        after_hpp,
                        f"Expected declaration 'double kinetic_energy() const;' in {hpp_path.name}:\n{after_hpp}",
                    )
                    comp_move = _compile_cpp_file(gxx, cpp_path, scratch / "particle_moved.o")
                    self.assertEqual(
                        comp_move.returncode,
                        0,
                        f"Moved definition failed g++ compile:\n{comp_move.stderr}\nHPP:\n{after_hpp}\nCPP:\n{after_cpp}",
                    )
                    rows.append({"language": "cpp", "action": "Move Definition to Source", "status": "PASS", "details": "2-file Cancel+Apply+g++ ok"})

                    # C++ Toggle Comment roundtrip ('//') on particle_model.cpp
                    _open_and_wait_tab(session, cpp_path)
                    self._run_comment_toggle_check(session, cpp_path, "return p.mass * p.velocity;", "//")
                    rows.append({"language": "cpp", "action": "Toggle Comment (//)", "status": "PASS", "details": "roundtrip ok"})

                print("\n" + format_refactor_summary_table(rows) + "\n", flush=True)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_04_polyglot_refactor_refusal_fortran_nasm_comments_and_toolchains(self) -> None:
        """Verify Fortran (!) & NASM (;) comment toggles, safe C++-only Refactor
        refusal across all 6 polyglot targets, and toolchain syntax checks.
        """
        toolchains = detect_polyglot_toolchains()
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ref-poly-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                scratch = root / "scratch"
                ws.mkdir()
                cfg.mkdir()
                scratch.mkdir()
                fixtures = write_polyglot_refactor_fixtures(ws)
                rows: list[dict[str, str]] = []

                # 1. Verify baseline fixture syntax with installed polyglot
                # toolchains (explicitly SKIP missing ones)
                for lang_key in ("fortran", "asm_x86_64", "asm_aarch64", "odin", "rust", "zig"):
                    st, detail = _validate_polyglot_file_syntax(lang_key, fixtures[lang_key], toolchains, scratch)
                    rows.append({"language": lang_key, "action": "Toolchain Check", "status": st, "details": detail[:60]})
                    if st == "FAIL":
                        self.fail(f"Baseline polyglot fixture '{lang_key}' failed syntax check: {detail}")

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=16.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    # 2. Fortran (.f90): verify '!' Toggle Comment roundtrip +
                    # post-toggle gfortran check + C++ actions disabled
                    f90 = fixtures["fortran"]
                    _open_and_wait_tab(session, f90)
                    self._run_comment_toggle_check(session, f90, "res = a + b", "!")
                    f_st, f_det = _validate_polyglot_file_syntax("fortran", f90, toolchains, scratch)
                    self.assertNotEqual(f_st, "FAIL", f"Fortran post-toggle syntax check failed: {f_det}")
                    rows.append({"language": "fortran", "action": "Toggle Comment (!)", "status": "PASS", "details": f"roundtrip + {f_st}"})

                    f90_menu = _inspect_refactor_menu_states(session)
                    self.assertTrue(
                        f90_menu.get("Toggle Line Comment", False),
                        f"Expected 'Toggle Line Comment' enabled on Fortran file: {f90_menu}",
                    )
                    for prefix in CPP_REFACTOR_MENU_PREFIXES:
                        matched = [en for nm, en in f90_menu.items() if nm.startswith(prefix)]
                        self.assertFalse(
                            any(matched),
                            f"C++-only action '{prefix}' must be absent or disabled on Fortran: {f90_menu}",
                        )

                    # 3. NASM ASM (.nasm): verify ';' Toggle Comment roundtrip
                    # + C++ actions disabled
                    nasm_file = fixtures["asm_nasm"]
                    _open_and_wait_tab(session, nasm_file)
                    self._run_comment_toggle_check(session, nasm_file, "add rax, rsi", ";")
                    rows.append({"language": "asm_nasm", "action": "Toggle Comment (;)", "status": "PASS", "details": "roundtrip ok"})

                    # 4. Verify native polyglot structural Refactor actions are
                    # populated (replacing stale C++-only refusal assumption)
                    # and inspecting the menu leaves disk untouched.
                    for lang_key, marker, expected_native_action in (
                        ("asm_x86_64", "addq %rsi, %rax", "Organize Header Directives"),
                        ("asm_aarch64", "add x0, x0, x1", "Organize Header Directives"),
                        ("odin", "sum := a + b", "Prune `import`s"),
                        ("rust", "let sum = a + b;", "Organize `use` Imports"),
                        ("zig", "const sum = a + b;", "Prune `@import`s"),
                    ):
                        fpath = fixtures[lang_key]
                        orig = fpath.read_text(encoding="utf-8")
                        _open_and_wait_tab(session, fpath)
                        _go_to_line_via_menu(session, _find_line_number_containing(fpath, marker))
                        menu_states = _inspect_refactor_menu_states(session)
                        matched_native = [
                            nm for nm in menu_states if expected_native_action.lower() in nm.lower()
                        ]
                        self.assertTrue(
                            matched_native,
                            f"Expected native polyglot Refactor action {expected_native_action!r} on {lang_key}: {menu_states}",
                        )
                        self.assertEqual(
                            fpath.read_text(encoding="utf-8"),
                            orig,
                            f"Inspecting Refactor menu corrupted {fpath.name} on disk",
                        )
                        rows.append(
                            {
                                "language": lang_key,
                                "action": "Native Refactor Menu",
                                "status": "PASS",
                                "details": f"{matched_native[0]} present, disk clean",
                            }
                        )

                print("\n" + format_refactor_summary_table(rows) + "\n", flush=True)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_05_polyglot_comment_toggle_odin_rust_zig_and_gas_asm(self) -> None:
        """Verify Edit -> Toggle Comment roundtrip across Odin (//), Rust (//),
        Zig (//), x86_64 GAS (#), and AArch64 GAS (//).
        """
        toolchains = detect_polyglot_toolchains()
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ref-poly-cmt-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                scratch = root / "scratch"
                ws.mkdir()
                cfg.mkdir()
                scratch.mkdir()
                fixtures = write_polyglot_refactor_fixtures(ws)
                rows: list[dict[str, str]] = []
                failures: list[str] = []

                targets: tuple[tuple[str, str, str], ...] = (
                    ("odin", "sum := a + b", "//"),
                    ("rust", "let sum = a + b;", "//"),
                    ("zig", "const sum = a + b;", "//"),
                    ("asm_x86_64", "addq %rsi, %rax", "#"),
                    ("asm_aarch64", "add x0, x0, x1", "//"),
                )

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=16.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    for lang_key, marker, expected_prefix in targets:
                        fpath = fixtures[lang_key]
                        _open_and_wait_tab(session, fpath)
                        try:
                            self._run_comment_toggle_check(session, fpath, marker, expected_prefix)
                            st, det = _validate_polyglot_file_syntax(lang_key, fpath, toolchains, scratch)
                            self.assertNotEqual(st, "FAIL", f"{lang_key} syntax failed after Toggle Comment: {det}")
                            rows.append(
                                {
                                    "language": lang_key,
                                    "action": f"Toggle Comment ({expected_prefix})",
                                    "status": "PASS",
                                    "details": f"roundtrip + {st}",
                                }
                            )
                        except AssertionError as exc:
                            rows.append(
                                {
                                    "language": lang_key,
                                    "action": f"Toggle Comment ({expected_prefix})",
                                    "status": "FAIL",
                                    "details": str(exc)[:72],
                                }
                            )
                            failures.append(f"{lang_key} ({fpath.name}, prefix={expected_prefix!r}): {exc}")

                print("\n" + format_refactor_summary_table(rows) + "\n", flush=True)
                if failures:
                    self.fail(
                        "Edit -> Toggle Comment failed for polyglot language(s):\n- "
                        + "\n- ".join(failures)
                    )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa
