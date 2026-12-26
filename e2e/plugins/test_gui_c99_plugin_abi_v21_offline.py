#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_c99_plugin_abi_v21.py (no display or
GridLock binary required).
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.plugins.test_gui_c99_plugin_abi_v21 import (  # noqa: E402
    EXPECTED_DBG_NULL_SLOTS,
    EXPECTED_HOST_VTABLES,
    EXPECTED_LIFECYCLE_HOOKS,
    find_sparse_matrix_viz_so,
    parse_probe_log,
    write_c99_abi_v21_probe_source,
    write_single_file_cpp_plugin_source,
)


class TestGuiC99PluginAbiV21Offline(unittest.TestCase):
    """Verify pure-C99 ABI v2.1 probe generation, log parser, sparse_matrix_viz
    discovery, and C++23 plugin builder.
    """

    def test_write_c99_abi_v21_probe_source_contains_abi_v21_and_all_hooks_and_vtables(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_c99_src_") as td:
            root = Path(td)
            log_path = root / "probe.log"
            src_path = write_c99_abi_v21_probe_source(root, log_path)
            self.assertTrue(src_path.is_file())
            src = src_path.read_text(encoding="utf-8")

            self.assertIn('#include "gridlock/plugin_api.h"', src)
            self.assertIn("0x00020001u", src)
            self.assertIn("GRIDLOCK_PLUGIN_API_VERSION", src)
            for hook in EXPECTED_LIFECYCLE_HOOKS:
                self.assertIn(hook, src, f"Missing lifecycle callback '{hook}' in C99 probe source")
            for vt in EXPECTED_HOST_VTABLES:
                self.assertIn(f"host->{vt}", src, f"Missing host vtable '{vt}' in C99 probe source")
            for v21_fn in (
                "register_launch_hook",
                "focus_rank",
                "set_file_diagnostics",
                "publish_profile_dataset",
                "publish_profile_artifact",
            ):
                self.assertIn(v21_fn, src, f"Missing ABI v2.1 slot '{v21_fn}' in C99 probe source")
            for null_slot in EXPECTED_DBG_NULL_SLOTS:
                self.assertIn(null_slot, src, f"Missing F-019/F-023 null-slot probe '{null_slot}'")

    def test_parse_probe_log_extracts_callbacks_vtables_and_f023_tracking(self) -> None:
        sample = "\n".join(
            [
                "INIT|api_version=0x00020001",
                "VTABLE|core|ok=1|defer_rc=0",
                "VTABLE|core_defer|fired=1",
                "VTABLE|buf|ok=1|buf_id=1|lines=3",
                "VTABLE|keymap|ok=1|reg_rc=0|inv_rc=0",
                "CMD_INVOKED|id=e2e.c99.probe_cmd|args=ping",
                "VTABLE|autocmd|ok=1|sub_rc=0",
                "DBG_NULL_SLOTS|read_memory=1|write_memory=1|query_type_info=1|resolve_contiguous_range=1|register_variable_action=1|null_count=5",
                "VTABLE|dbg|ok=1|lhook_rc=0|vis_rc=0",
                "VTABLE|ui|ok=1|table_rc=0|canvas_rc=0|status_rc=0|toast_rc=0|prof_ds_rc=0|prof_art_rc=0",
                "VTABLE|marks_regs|ok=1|set_m_rc=0|get_r_rc=0|reg_val=e2e_c99_reg_value",
                "VTABLE|diag|ok=1|buf_diag_rc=0|file_diag_rc=0",
                "VTABLE|mcp|ok=1|tool_rc=0|res_rc=0",
                "F023_MISMATCH|buf_line_zero_rc=-1|buf_line_one_rc=0",
                "F023_MISMATCH|focus_tab_ignored=1",
                "LAUNCH_HOOK_FIRED|ranks=1|target=c17_demo",
                "LIFECYCLE|on_session_start|ranks=1",
                "LIFECYCLE|on_rank_stopped|rank=0|line=10|func=main",
                "VTABLE|dbg_v21_focus_rank|rc=0",
                "LIFECYCLE|on_session_end",
                "LIFECYCLE|on_theme_changed|theme=solarized_dark|dark=1",
                "LIFECYCLE|shutdown",
            ]
        )
        parsed = parse_probe_log(sample)
        self.assertEqual(parsed["api_version"], "0x00020001")
        self.assertEqual(parsed["missing_lifecycle"], [])
        self.assertEqual(parsed["missing_vtables"], [])
        self.assertTrue(parsed["cmd_invoked"])
        self.assertTrue(parsed["launch_hook_fired"])
        self.assertTrue(parsed["defer_fired"])
        self.assertEqual(parsed["dbg_null_slots"]["null_count"], "5")
        self.assertEqual(parsed["f023"]["buf_line_zero_rc"], "-1")
        self.assertEqual(parsed["f023"]["focus_tab_ignored"], "1")

        # Partial log must report missing lifecycle callbacks and vtables
        # accurately.
        partial = parse_probe_log("INIT|api_version=0x00020001\nVTABLE|core|ok=1\n")
        self.assertIn("on_session_start", partial["missing_lifecycle"])
        self.assertIn("shutdown", partial["missing_lifecycle"])
        self.assertIn("mcp", partial["missing_vtables"])

    def test_find_sparse_matrix_viz_so_discovers_and_prefers_bazel_bin(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_sparse_find_") as td:
            root = Path(td)
            self.assertIsNone(find_sparse_matrix_viz_so(root))

            cmake_so = root / "build-cmake" / "plugins" / "examples" / "libsparse_matrix_viz.so"
            cmake_so.parent.mkdir(parents=True, exist_ok=True)
            cmake_so.write_bytes(b"\x7fELF_cmake")
            self.assertEqual(find_sparse_matrix_viz_so(root), cmake_so.resolve())

            bazel_so = root / "bazel-bin" / "plugins" / "libsparse_matrix_viz.so"
            bazel_so.parent.mkdir(parents=True, exist_ok=True)
            bazel_so.write_bytes(b"\x7fELF_bazel")
            self.assertEqual(find_sparse_matrix_viz_so(root), bazel_so.resolve())

    def test_write_single_file_cpp_plugin_source_emits_cpp23_extern_c_plugin(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_cpp23_src_") as td:
            root = Path(td)
            sentinel = root / "cpp_loaded.txt"
            src_path = write_single_file_cpp_plugin_source(root, sentinel)
            self.assertTrue(src_path.is_file())
            self.assertEqual(src_path.suffix, ".cpp")
            src = src_path.read_text(encoding="utf-8")
            self.assertIn('extern "C"', src)
            self.assertIn("gridlock_plugin_init", src)
            self.assertIn("GRIDLOCK_PLUGIN_API_VERSION", src)
            self.assertIn(str(sentinel.resolve()), src)


if __name__ == "__main__":
    unittest.main()
