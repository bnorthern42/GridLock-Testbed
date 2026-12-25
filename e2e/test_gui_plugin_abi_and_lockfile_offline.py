#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_plugin_abi_and_lockfile.py.

Verifies native .so plugin discovery, isolated Lua watchdog/sandbox script
generators, and TOML manifest/lockfile/enablement validation without launching
a live display or GridLock process.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_plugin_abi_and_lockfile import (  # noqa: E402
    NATIVE_PLUGIN_PATTERNS,
    PLUGIN_ABI_V21_VERSION,
    build_abi_probe_c_source,
    discover_native_plugins,
    parse_verify_plugin_result,
    verify_lockfile_entry,
    write_infinite_loop_lua,
    write_sandbox_escape_lua,
)


class PluginAbiAndLockfileOfflineTests(unittest.TestCase):
    def test_discover_native_plugins_uses_real_in_tree_plugins_only(self) -> None:
        self.assertEqual(
            set(NATIVE_PLUGIN_PATTERNS.keys()),
            {"libgridlock_lua.so", "libsparse_matrix_viz.so"},
        )
        self.assertNotIn("libgridlock_stl_inspector.so", NATIVE_PLUGIN_PATTERNS)
        self.assertNotIn("gridlock-tetris", NATIVE_PLUGIN_PATTERNS)

        with tempfile.TemporaryDirectory(prefix="gl_plug_disc_") as td:
            root = Path(td)
            lua_so = root / "build-cmake" / "plugins" / "gridlock_lua" / "libgridlock_lua.so"
            lua_so.parent.mkdir(parents=True, exist_ok=True)
            lua_so.write_bytes(b"\x7fELF_lua")

            found = discover_native_plugins(root)
            self.assertEqual(found["libgridlock_lua.so"], lua_so.resolve())
            self.assertIsNone(found["libsparse_matrix_viz.so"])

            # Add sparse_matrix_viz shared object in build-cmake and verify detection.
            sparse_so = root / "build-cmake" / "plugins" / "examples" / "libsparse_matrix_viz.so"
            sparse_so.parent.mkdir(parents=True, exist_ok=True)
            sparse_so.write_bytes(b"\x7fELF_sparse")
            found2 = discover_native_plugins(root)
            self.assertEqual(found2["libsparse_matrix_viz.so"], sparse_so.resolve())

    def test_discover_native_plugins_prefers_bazel_bin_over_build_cmake(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_plug_pref_") as td:
            root = Path(td)
            bazel_lua = root / "bazel-bin" / "plugins" / "libgridlock_lua.so"
            cmake_lua = root / "build-cmake" / "plugins" / "libgridlock_lua.so"
            bazel_lua.parent.mkdir(parents=True, exist_ok=True)
            cmake_lua.parent.mkdir(parents=True, exist_ok=True)
            bazel_lua.write_bytes(b"\x7fELF_bazel")
            cmake_lua.write_bytes(b"\x7fELF_cmake")

            found = discover_native_plugins(root)
            self.assertEqual(found["libgridlock_lua.so"], bazel_lua.resolve())

    def test_abi_v21_probe_source_generation(self) -> None:
        self.assertEqual(PLUGIN_ABI_V21_VERSION, 0x00020001)

        valid_src = build_abi_probe_c_source(
            "valid_v21",
            plugin_id="org.gridlock.e2e_valid_v21",
            plugin_name="E2E Valid v2.1 Probe",
        )
        self.assertIn("0x00020001u", valid_src)
        self.assertIn("out_desc->reserved_flags = 0u;", valid_src)
        self.assertIn("org.gridlock.e2e_valid_v21", valid_src)
        self.assertIn("gridlock_plugin_init(", valid_src)

        bad_desc = build_abi_probe_c_source("bad_abi_v1_desc")
        self.assertIn("(1u << 16) | 0u", bad_desc)

        bad_sym = build_abi_probe_c_source("bad_abi_v1_sym")
        self.assertIn("gridlock_plugin_init_v1(", bad_sym)
        self.assertNotIn("gridlock_plugin_init(", bad_sym)

        bad_flags = build_abi_probe_c_source("bad_reserved_flags")
        self.assertIn("0x00020001u", bad_flags)
        self.assertIn("out_desc->reserved_flags = 0x1u;", bad_flags)

        with self.assertRaises(ValueError):
            build_abi_probe_c_source("unknown_probe_kind")

    def test_parse_verify_plugin_result_parses_pass_and_fail_outputs(self) -> None:
        pass_out = (
            "[PASS] E2E Valid v2.1 Probe 1.0.0 (/tmp/libvalid_v21.so)\n"
            "  id=org.gridlock.e2e_valid_v21 abi=2.1 actions=0 outstanding_alloc_bytes=0\n"
        )
        ok_res = parse_verify_plugin_result(0, pass_out, "")
        self.assertTrue(ok_res["passed"])
        self.assertEqual(ok_res["returncode"], 0)
        self.assertEqual(ok_res["plugin_id"], "org.gridlock.e2e_valid_v21")
        self.assertEqual(ok_res["abi"], "2.1")
        self.assertEqual(ok_res["errors"], [])

        fail_err = (
            "[FAIL] libbad_reserved_flags.so (/tmp/libbad_reserved_flags.so)\n"
            "  error: gridlock_plugin_descriptor_t reserved_flags must be 0 in ABI v2.0.\n"
        )
        bad_res = parse_verify_plugin_result(1, "", fail_err)
        self.assertFalse(bad_res["passed"])
        self.assertEqual(bad_res["returncode"], 1)
        self.assertEqual(len(bad_res["errors"]), 1)
        self.assertIn("reserved_flags", bad_res["errors"][0])

    def test_write_infinite_loop_and_sandbox_escape_lua_scripts(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_lua_gen_") as td:
            tmp = Path(td)
            loop_path = write_infinite_loop_lua(tmp)
            self.assertTrue(loop_path.is_file())
            self.assertEqual(loop_path.parent.resolve(), tmp.resolve())
            loop_src = loop_path.read_text(encoding="utf-8")
            self.assertIn("while true do", loop_src)
            self.assertIn("end", loop_src)

            sentinel = tmp / "sandbox_escape_sentinel.txt"
            escape_path = write_sandbox_escape_lua(tmp, sentinel_path=sentinel)
            self.assertTrue(escape_path.is_file())
            self.assertEqual(escape_path.parent.resolve(), tmp.resolve())
            escape_src = escape_path.read_text(encoding="utf-8")
            self.assertIn("os.execute", escape_src)
            self.assertIn("io.popen", escape_src)
            self.assertIn(str(sentinel), escape_src)
            self.assertFalse(sentinel.exists())

    def test_verify_lockfile_entry_supports_manifest_lockfile_and_config_toml(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_lock_toml_") as td:
            tmp = Path(td)

            # 1. Declarative plugins.toml ([[plugins]] with repo + enabled)
            manifest = tmp / "plugins.toml"
            manifest.write_text(
                '# GridLock Declarative Plugin Manifest\n'
                '[[plugins]]\n'
                'repo = "bnorthern42/gridlock-lua"\n'
                'ref = "main"\n'
                'build = "auto"\n'
                'enabled = true\n\n'
                '[[plugins]]\n'
                'repo = "bnorthern42/sparse-matrix-viz"\n'
                'enabled = false\n',
                encoding="utf-8",
            )
            self.assertTrue(verify_lockfile_entry(manifest, "bnorthern42/gridlock-lua", True))
            self.assertFalse(verify_lockfile_entry(manifest, "bnorthern42/gridlock-lua", False))
            self.assertTrue(verify_lockfile_entry(manifest, "bnorthern42/sparse-matrix-viz", False))
            self.assertFalse(verify_lockfile_entry(manifest, "missing/plugin", True))

            # 2. Pinned plugins-lock.toml ([[plugins]] with binary_name + binary_sha256)
            lockfile = tmp / "plugins-lock.toml"
            lockfile.write_text(
                '# GridLock Plugin Lockfile\n'
                '[[plugins]]\n'
                'repo = "https://github.com/bnorthern42/gridlock-lua.git"\n'
                'scope = "global"\n'
                'commit_sha = "0123456789abcdef0123456789abcdef01234567"\n'
                'binary_name = "libgridlock_lua.so"\n'
                'binary_sha256 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n',
                encoding="utf-8",
            )
            self.assertTrue(verify_lockfile_entry(lockfile, "libgridlock_lua.so", True))
            self.assertFalse(verify_lockfile_entry(lockfile, "libgridlock_lua.so", False))
            self.assertFalse(verify_lockfile_entry(lockfile, "libmissing.so", True))

            # 3. GridLock config.toml ([plugins] disabled_ids)
            cfg = tmp / "config.toml"
            cfg.write_text(
                '[plugins]\n'
                'disabled_ids = ["org.gridlock.lua"]\n',
                encoding="utf-8",
            )
            self.assertTrue(verify_lockfile_entry(cfg, "org.gridlock.lua", False))
            self.assertFalse(verify_lockfile_entry(cfg, "org.gridlock.lua", True))
            self.assertTrue(verify_lockfile_entry(cfg, "org.gridlock.other", True))

            # Missing file returns False cleanly.
            self.assertFalse(verify_lockfile_entry(tmp / "nonexistent.toml", "org.gridlock.lua", True))


if __name__ == "__main__":
    unittest.main()
