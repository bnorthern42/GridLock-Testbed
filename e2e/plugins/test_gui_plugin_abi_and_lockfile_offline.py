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

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.plugins.test_gui_plugin_abi_and_lockfile import (  # noqa: E402
    assert_lua_sandbox_probe_safe,
    build_abi_probe_c_source,
    build_gnu_unique_probe_cpp_source,
    create_local_c99_git_plugin_repo,
    discover_native_plugins,
    NATIVE_PLUGIN_PATTERNS,
    parse_lockfile_entries,
    parse_lua_sandbox_probe_line,
    parse_verify_plugin_result,
    PLUGIN_ABI_V21_VERSION,
    tamper_lockfile_sha256,
    verify_lockfile_entry,
    write_infinite_loop_lua,
    write_raw_lua_plugin_fixture,
    write_sandbox_escape_lua,
    write_trusted_lua_canary,
    write_untrusted_gl_sandbox_probe_lua,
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

            # Add sparse_matrix_viz shared object in build-cmake and verify
            # detection.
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

            # 2. Pinned plugins-lock.toml ([[plugins]] with binary_name +
            # binary_sha256)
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

    def test_write_trusted_lua_canary_and_untrusted_gl_sandbox_probe(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_lua_sec_gen_") as td:
            tmp = Path(td)
            canary_out = tmp / "trusted_canary.txt"
            canary_lua, sha = write_trusted_lua_canary(tmp / "trusted_ws", canary_out)
            self.assertTrue(canary_lua.is_file())
            self.assertEqual(len(sha), 64)
            canary_src = canary_lua.read_text(encoding="utf-8")
            self.assertIn("gl.core.is_workspace_trusted", canary_src)
            self.assertIn("TRUSTED_LUA_CANARY_OK", canary_src)
            self.assertIn("gl.git", canary_src)
            self.assertIn("send_mi_async", canary_src)
            self.assertIn("register_tool", canary_src)

            sentinel = tmp / "untrusted_escape.sentinel"
            patch_dir = tmp / "patches"
            probe_lua = write_untrusted_gl_sandbox_probe_lua(
                tmp / "untrusted_ws",
                sentinel_path=sentinel,
                git_repo_dir=tmp / "repo",
                patch_out_dir=patch_dir,
            )
            self.assertTrue(probe_lua.is_file())
            probe_src = probe_lua.read_text(encoding="utf-8")
            self.assertIn("GL_SANDBOX_PROBE|", probe_src)
            self.assertIn("gl.git", probe_src)
            self.assertIn("send_mi_async", probe_src)
            self.assertIn("register_tool", probe_src)
            self.assertIn("os.execute", probe_src)
            self.assertIn("io.popen", probe_src)
            self.assertFalse(sentinel.exists())

    def test_parse_and_validate_lua_sandbox_probe_report(self) -> None:
        sample_log = (
            "[HPC] [PluginLog:org.gridlock.lua] "
            "GL_SANDBOX_PROBE|trusted=false|os=nil|io=nil|gl_git=nil|gl_git_escaped=false|"
            "gl_send_mi_async=nil|gl_mi_escaped=false|gl_register_tool=nil|gl_mcp_escaped=false|"
            "gl_ro_blocked=true\n"
        )
        parsed = parse_lua_sandbox_probe_line(sample_log)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(assert_lua_sandbox_probe_safe(parsed), [])

        # Missing marker returns None.
        self.assertIsNone(parse_lua_sandbox_probe_line("unrelated log output"))

        # Reachable gl.git, send_mi_async, or register_tool must report
        # violations.
        escaped = dict(parsed)
        escaped["gl_git"] = "table"
        escaped["gl_send_mi_async"] = "function"
        escaped["gl_register_tool"] = "function"
        escaped["gl_ro_blocked"] = "false"
        violations = assert_lua_sandbox_probe_safe(escaped)
        self.assertGreaterEqual(len(violations), 4)
        joined = " ".join(violations)
        self.assertIn("gl.git", joined)
        self.assertIn("send_mi_async", joined)
        self.assertIn("register_tool", joined)

    def test_valid_v21_ctor_sentinel_probe_source_generation(self) -> None:
        src = build_abi_probe_c_source(
            "valid_v21_ctor_sentinel",
            plugin_id="org.gridlock.e2e_sec_probe",
            plugin_name="E2E Security Probe",
            sentinel_path="/tmp/e2e_ctor_sentinel.txt",
        )
        self.assertIn("__attribute__((constructor))", src)
        self.assertIn("/tmp/e2e_ctor_sentinel.txt", src)
        self.assertIn("0x00020001u", src)
        self.assertIn("gridlock_plugin_init(", src)

    def test_tamper_lockfile_sha256_and_parse_lockfile_entries(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_tamper_lock_") as td:
            lock_path = Path(td) / "plugins-lock.toml"
            orig_sha = "a" * 64
            fake_sha = "0" * 64
            lock_path.write_text(
                '# GridLock Plugin Lockfile\n\n'
                '[[plugins]]\n'
                'repo = "file:///tmp/e2e_c99_git_plug"\n'
                'scope = "global"\n'
                'ref = "main"\n'
                'commit_sha = "1111111111111111111111111111111111111111"\n'
                'binary_name = "libe2e_c99_git_plug.so"\n'
                f'binary_sha256 = "{orig_sha}"\n',
                encoding="utf-8",
            )
            entries_before = parse_lockfile_entries(lock_path)
            self.assertEqual(len(entries_before), 1)
            self.assertEqual(entries_before[0]["binary_sha256"], orig_sha)

            returned_orig = tamper_lockfile_sha256(lock_path, "libe2e_c99_git_plug.so", fake_sha256=fake_sha)
            self.assertEqual(returned_orig, orig_sha)
            entries_after = parse_lockfile_entries(lock_path)
            self.assertEqual(entries_after[0]["binary_sha256"], fake_sha)

            with self.assertRaises(KeyError):
                tamper_lockfile_sha256(lock_path, "libnonexistent.so", fake_sha256=fake_sha)

    def test_create_local_c99_git_repo_raw_lua_and_gnu_unique_fixtures(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_inst_fix_") as td:
            root = Path(td)
            repo_dir = root / "e2e_git_c99_plug"
            log_path = root / "c99_lifecycle.log"
            src_c = create_local_c99_git_plugin_repo(repo_dir, log_path)
            self.assertTrue(src_c.is_file())
            self.assertTrue((repo_dir / ".git").is_dir())
            c_text = src_c.read_text(encoding="utf-8")
            self.assertIn("gridlock_plugin_init", c_text)
            self.assertIn("SHUTDOWN|ok=1", c_text)
            self.assertIn(str(log_path.resolve()), c_text)

            raw_lua = write_raw_lua_plugin_fixture(root, filename="e2e_raw_plug.lua")
            self.assertTrue(raw_lua.is_file())
            self.assertEqual(raw_lua.suffix, ".lua")
            self.assertIn("gl.api.log", raw_lua.read_text(encoding="utf-8"))

            cpp_src = build_gnu_unique_probe_cpp_source("org.gridlock.e2e_gnu_unique", "E2E GNU Unique Probe")
            self.assertIn("template", cpp_src)
            self.assertIn("gridlock_plugin_init", cpp_src)
            self.assertIn("org.gridlock.e2e_gnu_unique", cpp_src)


if __name__ == "__main__":
    unittest.main()
