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
    discover_native_plugins,
    verify_lockfile_entry,
    write_infinite_loop_lua,
    write_sandbox_escape_lua,
)


class PluginAbiAndLockfileOfflineTests(unittest.TestCase):
    def test_discover_native_plugins_finds_built_and_marks_missing_none(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_plug_disc_") as td:
            root = Path(td)
            lua_so = root / "build-cmake" / "plugins" / "gridlock_lua" / "libgridlock_lua.so"
            lua_so.parent.mkdir(parents=True, exist_ok=True)
            lua_so.write_bytes(b"\x7fELF_lua")

            stl_so = root / "bazel-bin" / "plugins" / "stl_inspector" / "libgridlock_stl_inspector.so"
            stl_so.parent.mkdir(parents=True, exist_ok=True)
            stl_so.write_bytes(b"\x7fELF_stl")

            found = discover_native_plugins(root)
            self.assertEqual(found["libgridlock_lua.so"], lua_so.resolve())
            self.assertEqual(found["libgridlock_stl_inspector.so"], stl_so.resolve())
            self.assertIsNone(found["gridlock-tetris"])

            # Add tetris shared object in bazel-bin and verify detection.
            tetris_so = root / "bazel-bin" / "plugins" / "tetris" / "libgridlock_tetris.so"
            tetris_so.parent.mkdir(parents=True, exist_ok=True)
            tetris_so.write_bytes(b"\x7fELF_tetris")
            found2 = discover_native_plugins(root)
            self.assertEqual(found2["gridlock-tetris"], tetris_so.resolve())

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
                'repo = "bnorthern42/gridlock-stl-inspector"\n'
                'enabled = false\n',
                encoding="utf-8",
            )
            self.assertTrue(verify_lockfile_entry(manifest, "bnorthern42/gridlock-lua", True))
            self.assertFalse(verify_lockfile_entry(manifest, "bnorthern42/gridlock-lua", False))
            self.assertTrue(verify_lockfile_entry(manifest, "bnorthern42/gridlock-stl-inspector", False))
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
