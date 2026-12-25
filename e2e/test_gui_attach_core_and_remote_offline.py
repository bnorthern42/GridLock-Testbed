#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_attach_core_and_remote.py.

Verifies ptrace_scope parsing, broken-C fixture generation, compiler diagnostic
parsing, and .gridlock/settings.toml launch-config verification without display.
"""

from __future__ import annotations

import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_attach_core_and_remote import (  # noqa: E402
    BROKEN_C_ERROR_LINE,
    check_ptrace_allowed,
    parse_build_error_line,
    verify_launch_config_toml,
    write_broken_c_fixture,
    write_workspace_source_map_toml,
)


class AttachCoreAndRemoteOfflineTests(unittest.TestCase):
    def test_check_ptrace_allowed_parses_yama_scopes(self) -> None:
        ok0, reason0 = check_ptrace_allowed("0\n")
        self.assertTrue(ok0)
        self.assertIn("0", reason0)

        ok1, reason1 = check_ptrace_allowed("1\n")
        self.assertFalse(ok1)
        self.assertIn("ptrace_scope=1", reason1)

        ok2, reason2 = check_ptrace_allowed("2")
        self.assertFalse(ok2)
        self.assertIn("ptrace_scope=2", reason2)

        ok3, reason3 = check_ptrace_allowed("3\n")
        self.assertFalse(ok3)
        self.assertIn("ptrace_scope=3", reason3)

        ok_missing, reason_missing = check_ptrace_allowed(None)
        self.assertTrue(ok_missing)
        self.assertIn("absent", reason_missing.lower())

        ok_bad, reason_bad = check_ptrace_allowed("not_an_int")
        self.assertFalse(ok_bad)
        self.assertIn("unrecognized", reason_bad.lower())

    def test_write_broken_c_fixture_emits_deterministic_error_line(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_broken_c_") as td:
            c_path, err_line = write_broken_c_fixture(td)
            self.assertTrue(c_path.is_file())
            self.assertEqual(c_path.name, "broken_demo.c")
            lines = c_path.read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(lines), err_line)
            self.assertIn("undeclared_gridlock_symbol", lines[err_line - 1])

    def test_parse_build_error_line_extracts_file_and_line(self) -> None:
        gcc_out = (
            "[ 50%] Building C object CMakeFiles/broken_demo.dir/broken_demo.c.o\n"
            "/tmp/ws/broken_demo.c: In function 'main':\n"
            "/tmp/ws/broken_demo.c:7:12: error: 'undeclared_gridlock_symbol' undeclared (first use in this function)\n"
            "    7 |     return undeclared_gridlock_symbol;\n"
            "      |            ^~~~~~~~~~~~~~~~~~~~~~~~~~\n"
        )
        parsed = parse_build_error_line(gcc_out, "broken_demo.c")
        self.assertEqual(parsed, ("broken_demo.c", 7))

        clang_out = "broken_demo.c:12:5: error: use of undeclared identifier 'foo'\n"
        self.assertEqual(parse_build_error_line(clang_out, "broken_demo.c"), ("broken_demo.c", 12))

        self.assertIsNone(parse_build_error_line("Build succeeded with 0 errors\n", "broken_demo.c"))

    def test_write_workspace_source_map_toml_targets_workspace_toml(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_srcmap_") as td:
            root = Path(td).resolve()
            ws_dir = root / "ws"
            sidecar_dir = root / "sidecar_src"
            ws_dir.mkdir(parents=True)
            sidecar_dir.mkdir(parents=True)

            out = write_workspace_source_map_toml(ws_dir, "/opt/external_build", sidecar_dir)
            self.assertEqual(out, ws_dir / ".gridlock" / "workspace.toml")
            self.assertTrue(out.is_file())
            self.assertFalse((ws_dir / "config.toml").exists())

            parsed = tomllib.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(parsed.get("schema_version"), 1)
            self.assertEqual(
                parsed.get("debugger", {}).get("source_map", {}).get("/opt/external_build"),
                str(sidecar_dir.resolve()),
            )

    def test_verify_launch_config_toml_validates_camelcase_keys_and_env(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_launch_toml_") as td:
            settings = Path(td) / "settings.toml"
            settings.write_text(
                '[[launch_config]]\n'
                'name = "E2E Remote Profile"\n'
                'programArgs = "--mesh fine.msh"\n'
                'mpiRanks = 2\n'
                'enablePmpiQueueSidecar = true\n'
                '\n'
                '[launch_config.env]\n'
                'E2E_ENV_VAR = "hello_world"\n',
                encoding="utf-8",
            )
            self.assertEqual(BROKEN_C_ERROR_LINE, 8)
            self.assertTrue(
                verify_launch_config_toml(
                    settings,
                    "E2E Remote Profile",
                    expected_args="--mesh fine.msh",
                    expected_mpi_ranks=2,
                    expected_env={"E2E_ENV_VAR": "hello_world"},
                )
            )
            self.assertFalse(
                verify_launch_config_toml(settings, "E2E Remote Profile", expected_args="--wrong")
            )
            self.assertFalse(
                verify_launch_config_toml(settings, "E2E Remote Profile", expected_mpi_ranks=4)
            )
            self.assertFalse(
                verify_launch_config_toml(
                    settings, "E2E Remote Profile", expected_env={"E2E_ENV_VAR": "wrong"}
                )
            )
            self.assertFalse(verify_launch_config_toml(settings, "Missing Profile"))
            self.assertFalse(verify_launch_config_toml(Path(td) / "missing.toml", "E2E Remote Profile"))

            # Stale snake_case args/mpi_ranks keys must not pass canonical camelCase validation
            legacy_settings = Path(td) / "legacy_settings.toml"
            legacy_settings.write_text(
                '[[launch_config]]\n'
                'name = "Legacy Profile"\n'
                'args = "--mesh fine.msh"\n'
                'mpi_ranks = 2\n',
                encoding="utf-8",
            )
            self.assertFalse(
                verify_launch_config_toml(
                    legacy_settings, "Legacy Profile", expected_args="--mesh fine.msh"
                )
            )
            self.assertFalse(
                verify_launch_config_toml(
                    legacy_settings, "Legacy Profile", expected_mpi_ranks=2
                )
            )


if __name__ == "__main__":
    unittest.main()
