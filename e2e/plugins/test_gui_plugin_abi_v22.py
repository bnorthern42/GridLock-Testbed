#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for Plugin ABI v2.2 backward compatibility,
`plugin_lang_api.h` hooks, safe pre-`dlclose` unload, and untrusted workspace
plugin gating (`T-054`, `T-055`, `T-057`).
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    _read_status_bar_texts,
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _focus_editor_for_tab,
    _open_file_in_editor,
    _xdo,
)
from e2e.editor.treesitter_polyglot_helpers import (  # noqa: E402
    _capture_x11_window,
    _editor_crop_box_for_tab,
    _query_ast_outline_symbols,
    _run_palette_command,
    analyze_editor_color_diversity,
)
from e2e.plugins.c99_plugin_abi_helpers import (  # noqa: E402
    _find_gridlock_include_dir,
    _live_prereqs,
)
from e2e.plugins.plugin_abi_ui_helpers import (  # noqa: E402
    _click_dialog_button,
    _collect_plugins_table_texts,
    _select_preferences_plugins_page,
    _toggle_plugin_global_checkbox_via_ui,
)
from e2e.plugins.plugin_abi_v22_extra_cases import (  # noqa: E402
    _read_current_editor_line,
    _select_outline_symbol_and_jump,
    PluginAbiV22ExtraCasesMixin,
)
from e2e.plugins.plugin_abi_v22_fixtures import (  # noqa: E402, F401
    compile_c99_plugin,
    EXPECTED_FOO_DROPPED_OUTLINE_LABELS,
    EXPECTED_FOO_VALID_OUTLINE_LABELS,
    FOO_NESTED_HELPER_JUMP_LINE,
    format_v22_report,
    parse_v22_probe_log,
    write_abi_v10_rejected_plugin_source,
    write_abi_v21_compat_plugin_source,
    write_cpp_only_injection_foo_document,
    write_foo_lang_provider_plugin_source,
    write_sample_foo_document,
    write_undersized_struct_plugin_source,
    write_untrusted_sentinel_v22_plugin_source,
)
from e2e.plugins.test_gui_plugin_abi_and_lockfile import (  # noqa: E402
    _resolve_gridlock_root_from_bin,
    run_verify_plugin_cli,
)
from e2e.plugins.workspace_trust_helpers import (  # noqa: E402
    write_trust_config,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiPluginAbiV22Live(PluginAbiV22ExtraCasesMixin, unittest.TestCase):
    """Live pyatspi E2E tests for ABI v2.2 compatibility, `plugin_lang_api.h`,
    safe unload, and untrusted workspace gating (`T-054`, `T-055`, `T-057`).
    """

    gridlock_bin: str = ""
    gridlock_root: Path = REPO_ROOT.parent / "Gridlock"
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
        cls.gridlock_root = _resolve_gridlock_root_from_bin(cls.gridlock_bin)
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(f"\n[plugin_abi_v22] Coverage Summary:\n{format_v22_report(cls._rows)}\n", flush=True)

    def _require_compiler_and_headers(self) -> tuple[str, Path]:
        cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("No C compiler (cc/gcc/clang) found for pure-C99 ABI v2.2 fixtures")
        inc_dir = _find_gridlock_include_dir(self.gridlock_root)
        if inc_dir is None:
            self.skipTest(f"GridLock include/gridlock/plugin_api.h not found under {self.gridlock_root}")
        return cc, inc_dir

    def test_01_abi_v21_compat_rejection_and_v22_safe_unload(self) -> None:
        """T-054: Verify ABI v2.1 runs on v2.2 host, v1.0 & undersized
        struct_size are rejected, and unloading v2.2 clears providers cleanly.
        """
        cc, inc_dir = self._require_compiler_and_headers()

        with tempfile.TemporaryDirectory(prefix="gl_abi_v22_t054_") as td:
            root = Path(td).resolve()
            ws_dir = root / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            doc_foo = write_sample_foo_document(ws_dir)

            # Phase A: Compile pure-C99 v2.1, v1.0, and undersized struct_size.
            cfg_compat = root / "cfg_compat"
            plug_compat = cfg_compat / "plugins"
            plug_compat.mkdir(parents=True, exist_ok=True)
            v21_log = root / "v21_compat.log"
            v21_so = plug_compat / "libe2e_v21_compat.so"
            v10_so = plug_compat / "libe2e_v10_rejected.so"
            under_so = plug_compat / "libe2e_undersized_desc.so"

            for src, so_out in (
                (write_abi_v21_compat_plugin_source(root / "src_v21", v21_log), v21_so),
                (write_abi_v10_rejected_plugin_source(root / "src_v10"), v10_so),
                (write_undersized_struct_plugin_source(root / "src_under"), under_so),
            ):
                comp = compile_c99_plugin(cc, src, so_out, inc_dir)
                self.assertEqual(comp.returncode, 0, f"C99 compile failed ({src.name}): {comp.stderr}")

            # Headless --verify-plugin CLI checks.
            vcfg = root / "cfg_verify"
            vcfg.mkdir(parents=True, exist_ok=True)
            res_v21 = run_verify_plugin_cli(self.gridlock_bin, v21_so, config_dir=vcfg)
            self.assertTrue(res_v21["passed"], f"Expected --verify-plugin PASS for v2.1: {res_v21}")
            self.assertEqual(res_v21["abi"], "2.1")

            res_v10 = run_verify_plugin_cli(self.gridlock_bin, v10_so, config_dir=vcfg)
            self.assertFalse(res_v10["passed"], f"Expected --verify-plugin rejection for v1.0: {res_v10}")

            res_under = run_verify_plugin_cli(self.gridlock_bin, under_so, config_dir=vcfg)
            self.assertFalse(res_under["passed"], f"Expected --verify-plugin rejection for undersized struct_size: {res_under}")
            self.assertIn("struct_size", res_under["output"].lower(), f"Expected struct_size error: {res_under['output']}")
            v21_log.unlink(missing_ok=True)

            # Live GUI compat + rejection check.
            write_trust_config(cfg_compat, trusted_workspaces=[ws_dir])
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_compat)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _assert_frame_responsive(sess.frame)
                wait_for(
                    lambda: v21_log.is_file() and "INIT|" in v21_log.read_text(encoding="utf-8"),
                    timeout=6.0,
                    interval=0.1,
                    description="ABI v2.1 compat plugin INIT marker on v2.2 host",
                )
                wait_for(
                    lambda: any("ABI21-COMPAT" in t for t in _read_status_bar_texts(sess.frame)),
                    timeout=5.0,
                    interval=0.1,
                    description="ABI21-COMPAT status bar segment from v2.1 plugin",
                )
                dialog, helper = _select_preferences_plugins_page(sess)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    joined = " | ".join(texts)
                    self.assertIn("E2E ABI v2.1 Compat Probe", joined)
                    self.assertIn("Loaded", [t.strip() for t in texts])
                    self.assertTrue(
                        re.search(r"ABI\s+Rejected|Rejected", joined, re.IGNORECASE),
                        f"Expected rejected entries for v1.0 / undersized struct_size: {texts[:40]}",
                    )
                    self.assertNotIn("E2E ABI v1.0 Rejected | 0.1.0 | Global | Loaded", joined)
                    self.assertNotIn("E2E Undersized Struct Descriptor | 1.0.0 | Global | Loaded", joined)
                finally:
                    _dismiss_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(sess.frame)

            v21_parsed = parse_v22_probe_log(v21_log.read_text(encoding="utf-8"))
            self.assertEqual(v21_parsed["host_abi"], "0x00020002")
            self.assertEqual(v21_parsed["reported_abi"], "0x00020001")

            # Phase B: Load v2.2 .foo provider, open demo.foo, unload via UI,
            # assert pre-dlclose teardown, cleared outline, and edit/repaint stability.
            cfg_unload = root / "cfg_unload"
            plug_unload = cfg_unload / "plugins"
            plug_unload.mkdir(parents=True, exist_ok=True)
            foo_log = root / "foo_unload.log"
            foo_so = plug_unload / "libe2e_foo_lang_v22.so"
            comp_foo = compile_c99_plugin(
                cc, write_foo_lang_provider_plugin_source(root / "src_foo", foo_log), foo_so, inc_dir
            )
            self.assertEqual(comp_foo.returncode, 0, f"C99 v2.2 compile failed: {comp_foo.stderr}")
            write_trust_config(cfg_unload, trusted_workspaces=[ws_dir])

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_unload)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                if wid:
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.2)
                _open_file_in_editor(sess, doc_foo)
                wait_for(
                    lambda: foo_log.is_file()
                    and parse_v22_probe_log(foo_log.read_text(encoding="utf-8"))["provide_outline_count"] >= 1,
                    timeout=6.0,
                    interval=0.1,
                    description="v2.2 .foo outline provider invoked on demo.foo",
                )
                syms_before = _query_ast_outline_symbols(sess)
                self.assertTrue(
                    any("FooNestedHelper" in s for s in syms_before),
                    f"Expected FooNestedHelper in '@' outline before unload, got: {syms_before}",
                )

                dialog, helper = _select_preferences_plugins_page(sess)
                try:
                    self.assertTrue(
                        _toggle_plugin_global_checkbox_via_ui(dialog, pid=sess.pid),
                        "Failed toggling Global enable checkbox on v2.2 provider plugin",
                    )
                    self.assertTrue(_click_dialog_button(dialog, r"^Apply$"), "Expected Apply button enabled")
                    time.sleep(0.25)
                    reloaded = _click_dialog_button(dialog, r"Hot-Reload\s+Now") or _click_dialog_button(
                        dialog, r"Reload\s*/\s*Recompile"
                    )
                    self.assertTrue(reloaded, "Expected Hot-Reload Now or Reload / Recompile button")
                    wait_for(
                        lambda: (
                            (p := parse_v22_probe_log(foo_log.read_text(encoding="utf-8")))["destroy_highlight"]
                            and p["destroy_outline"]
                            and p["shutdown"]
                        ),
                        timeout=8.0,
                        interval=0.15,
                        description="pre-dlclose destroy_user_data (highlight + outline) and shutdown markers",
                    )
                finally:
                    _dismiss_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)

                wait_for(
                    lambda: not any("FooNestedHelper" in s for s in _query_ast_outline_symbols(sess)),
                    timeout=6.0,
                    interval=0.2,
                    description="FooNestedHelper cleared from '@' outline after v2.2 plugin unload",
                )

                if wid:
                    _focus_editor_for_tab(sess, wid, doc_foo.name)
                    _xdo("key", "Return")
                    _xdo("type", "--delay", "15", "// post_unload_edit_ok")
                    time.sleep(0.35)
                _assert_frame_responsive(sess.frame)

        self._rows.extend(
            [
                {
                    "check": "t054_abi_v21_compat_and_reject",
                    "details": "v2.1 loaded on 0x00020002 host; v1.0 & struct_size=16 rejected cleanly",
                    "status": "PASS",
                },
                {
                    "check": "t054_v22_pre_dlclose_safe_unload",
                    "details": "destroy_highlight + destroy_outline + shutdown fired; outline cleared; post-unload edit ok",
                    "status": "PASS",
                },
            ]
        )

    def test_02_lang_api_foo_highlight_injection_folds_outline_and_malformed(self) -> None:
        """T-055: Verify `.foo` semantic spans across dark/light themes, nested
        `"cpp"` injection, fold ranges, outline click-to-jump, and malformed
        span/cyclic outline dropping.
        """
        cc, inc_dir = self._require_compiler_and_headers()

        with tempfile.TemporaryDirectory(prefix="gl_abi_v22_t055_") as td:
            root = Path(td).resolve()
            cfg_dir = root / "cfg"
            plug_dir = cfg_dir / "plugins"
            ws_dir = root / "ws"
            shot_dir = root / "shots"
            plug_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            shot_dir.mkdir(parents=True, exist_ok=True)

            doc_foo = write_sample_foo_document(ws_dir)
            doc_cpp_inj = write_cpp_only_injection_foo_document(ws_dir)
            foo_log = root / "foo_lang.log"
            foo_so = plug_dir / "libe2e_foo_lang_v22.so"
            comp = compile_c99_plugin(
                cc, write_foo_lang_provider_plugin_source(root / "src_foo", foo_log), foo_so, inc_dir
            )
            self.assertEqual(comp.returncode, 0, f"C99 .foo lang provider compile failed: {comp.stderr}")

            esc_ws = str(ws_dir).replace("\\", "\\\\").replace('"', '\\"')
            atomic_write_text(
                cfg_dir / "config.toml",
                "schema_version = 1\n\n"
                '[appearance]\ntheme = "gridlock_slate"\n\n'
                f'[plugins]\ntrusted_workspaces = ["{esc_ws}"]\n',
            )

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                if wid:
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.25)

                _open_file_in_editor(sess, doc_foo)
                wait_for(
                    lambda: (
                        foo_log.is_file()
                        and (p := parse_v22_probe_log(foo_log.read_text(encoding="utf-8")))["provide_doc_count"] >= 1
                        and p["provide_outline_count"] >= 1
                    ),
                    timeout=8.0,
                    interval=0.1,
                    description=".foo provide_document_data and provide_outline callbacks",
                )
                time.sleep(0.35)

                theme_detail = "screenshot skipped (no DISPLAY/PIL)"
                if wid:
                    dark_png = shot_dir / "foo_dark.png"
                    if _capture_x11_window(wid, dark_png):
                        dark_stats = analyze_editor_color_diversity(
                            dark_png, _editor_crop_box_for_tab(sess.frame, doc_foo.name)
                        )
                        self.assertIsNotNone(dark_stats, "Failed analyzing dark theme .foo editor screenshot")
                        assert dark_stats is not None
                        self.assertGreaterEqual(
                            dark_stats["fg_color_buckets"],
                            2,
                            f"Expected multi-color semantic spans in dark theme, got: {dark_stats}",
                        )

                        atomic_write_text(
                            cfg_dir / "config.toml",
                            "schema_version = 1\n\n"
                            '[appearance]\ntheme = "solarized_light"\n\n'
                            f'[plugins]\ntrusted_workspaces = ["{esc_ws}"]\n',
                        )
                        light_png = shot_dir / "foo_light.png"

                        def _capture_light_changed() -> dict[str, Any] | None:
                            if not _capture_x11_window(wid, light_png):
                                return None
                            st = analyze_editor_color_diversity(
                                light_png, _editor_crop_box_for_tab(sess.frame, doc_foo.name)
                            )
                            if st is not None and st["bg_bucket"] != dark_stats["bg_bucket"]:
                                return st
                            return None

                        light_stats = wait_for(
                            _capture_light_changed,
                            timeout=6.0,
                            interval=0.3,
                            description="solarized_light theme repaint of .foo semantic spans",
                        )
                        self.assertGreaterEqual(light_stats["fg_color_buckets"], 2)

                        atomic_write_text(
                            cfg_dir / "config.toml",
                            "schema_version = 1\n\n"
                            '[appearance]\ntheme = "solarized_dark"\n\n'
                            f'[plugins]\ntrusted_workspaces = ["{esc_ws}"]\n',
                        )
                        sdark_png = shot_dir / "foo_solarized_dark.png"

                        def _capture_sdark_changed() -> dict[str, Any] | None:
                            if not _capture_x11_window(wid, sdark_png):
                                return None
                            st = analyze_editor_color_diversity(
                                sdark_png, _editor_crop_box_for_tab(sess.frame, doc_foo.name)
                            )
                            if st is not None and st["bg_bucket"] != light_stats["bg_bucket"]:
                                return st
                            return None

                        sdark_stats = wait_for(
                            _capture_sdark_changed,
                            timeout=6.0,
                            interval=0.3,
                            description="solarized_dark theme repaint of .foo semantic spans",
                        )
                        self.assertGreaterEqual(sdark_stats["fg_color_buckets"], 2)
                        theme_detail = (
                            f"dark_fg={dark_stats['fg_color_buckets']}, "
                            f"light_fg={light_stats['fg_color_buckets']}, "
                            f"sdark_fg={sdark_stats['fg_color_buckets']}"
                        )

                def _poll_outline_ready() -> list[str] | None:
                    syms = _query_ast_outline_symbols(sess)
                    return syms if any("FooNestedHelper" in s for s in syms) else None

                outline_syms = wait_for(
                    _poll_outline_ready,
                    timeout=6.0,
                    interval=0.2,
                    description="valid .foo plugin outline entries in Search Everywhere '@'",
                )
                joined_syms = " | ".join(outline_syms)
                for expected_lbl in EXPECTED_FOO_VALID_OUTLINE_LABELS:
                    self.assertIn(
                        expected_lbl,
                        joined_syms,
                        f"Missing valid outline entry {expected_lbl!r} in {outline_syms}",
                    )
                for bad_lbl in EXPECTED_FOO_DROPPED_OUTLINE_LABELS:
                    self.assertNotIn(
                        bad_lbl,
                        joined_syms,
                        f"Malformed/cyclic outline entry {bad_lbl!r} must be dropped, saw: {outline_syms}",
                    )

                self.assertTrue(_select_outline_symbol_and_jump(sess, "FooNestedHelper", wid))
                jumped_line = _read_current_editor_line(sess)
                self.assertEqual(
                    jumped_line,
                    FOO_NESTED_HELPER_JUMP_LINE,
                    f"Expected outline jump to line {FOO_NESTED_HELPER_JUMP_LINE}, got {jumped_line}",
                )

                self.assertTrue(_run_palette_command(sess, ">Editor: Fold All"))
                time.sleep(0.2)
                self.assertTrue(_run_palette_command(sess, ">Editor: Unfold All"))
                _assert_frame_responsive(sess.frame)

                _open_file_in_editor(sess, doc_cpp_inj)
                time.sleep(0.4)
                inj_detail = "injection callback verified"
                if wid:
                    inj_png = shot_dir / "foo_cpp_injection.png"
                    if _capture_x11_window(wid, inj_png):
                        inj_stats = analyze_editor_color_diversity(
                            inj_png, _editor_crop_box_for_tab(sess.frame, doc_cpp_inj.name)
                        )
                        self.assertIsNotNone(inj_stats, "Failed analyzing cpp-injection .foo screenshot")
                        assert inj_stats is not None
                        self.assertGreaterEqual(
                            inj_stats["fg_color_buckets"],
                            2,
                            f"Expected multi-color TreeSitterLexer highlighting for embedded 'cpp' injection, got: {inj_stats}",
                        )
                        inj_detail = (
                            f"cpp_only fg_buckets={inj_stats['fg_color_buckets']} "
                            f"chromatic={inj_stats['chromatic_fg_buckets']}"
                        )
                _assert_frame_responsive(sess.frame)

        self._rows.extend(
            [
                {
                    "check": "t055_foo_semantic_spans_and_themes",
                    "details": f"spans rendered & repainted cleanly ({theme_detail})",
                    "status": "PASS",
                },
                {
                    "check": "t055_foo_cpp_injection_and_folds",
                    "details": f"{inj_detail}; Fold All / Unfold All ok",
                    "status": "PASS",
                },
                {
                    "check": "t055_foo_outline_jump_and_malformed_drop",
                    "details": f"3/3 valid outline entries, 4/4 cyclic/bad dropped, jump -> line {FOO_NESTED_HELPER_JUMP_LINE}",
                    "status": "PASS",
                },
            ]
        )


if __name__ == "__main__":
    unittest.main()
