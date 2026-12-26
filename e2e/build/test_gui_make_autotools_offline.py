#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_make_autotools.py (no display or GridLock
binary required).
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

from e2e.build.test_gui_make_autotools import (  # noqa: E402
    BROKEN_SUB_C_ERROR_LINE,
    detect_optional_make_tools,
    format_make_autotools_report,
    verify_make_settings_persisted,
    write_autotools_project,
    write_plain_make_project,
)


class TestGuiMakeAutotoolsOffline(unittest.TestCase):
    """Verify PlainMake/Autotools temp fixture generators, settings parser, and
    tool detection.
    """

    def test_write_plain_make_project_creates_recursive_makefile_and_sentinel(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_plainmake_off_") as td:
            root = Path(td)
            ws = root / "ws"
            sentinel = root / "untrusted_make.sentinel"
            info = write_plain_make_project(ws, sentinel)

            self.assertTrue(info["makefile"].is_file())
            self.assertTrue(info["sub_makefile"].is_file())
            self.assertTrue(info["broken_c"].is_file())
            self.assertTrue(info["ok_c"].is_file())
            self.assertFalse(sentinel.exists())

            root_mk = info["makefile"].read_text(encoding="utf-8")
            self.assertIn("all:", root_mk)
            self.assertIn("clean:", root_mk)
            self.assertIn("sentinel_probe:", root_mk)
            self.assertIn("$(MAKE) -C sub", root_mk)
            self.assertIn(str(sentinel.resolve()), root_mk)

            broken_lines = info["broken_c"].read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(broken_lines), BROKEN_SUB_C_ERROR_LINE)
            self.assertIn("undeclared_make_symbol", broken_lines[BROKEN_SUB_C_ERROR_LINE - 1])

    def test_write_autotools_project_creates_configure_ac_makefile_am_and_main_c(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_autotools_off_") as td:
            ws = Path(td) / "ws_auto"
            info = write_autotools_project(ws)

            self.assertTrue(info["configure_ac"].is_file())
            self.assertTrue(info["makefile_am"].is_file())
            self.assertTrue(info["main_c"].is_file())

            cfg_ac = info["configure_ac"].read_text(encoding="utf-8")
            self.assertIn("AC_INIT", cfg_ac)
            self.assertIn("AM_INIT_AUTOMAKE", cfg_ac)
            self.assertIn("AC_PROG_CC", cfg_ac)
            self.assertIn("AC_CONFIG_FILES([Makefile])", cfg_ac)
            self.assertIn("AC_OUTPUT", cfg_ac)

            mk_am = info["makefile_am"].read_text(encoding="utf-8")
            self.assertIn("bin_PROGRAMS", mk_am)
            self.assertIn("main.c", mk_am)

    def test_verify_make_settings_persisted_parses_make_autotools_table(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_make_toml_") as td:
            ws = Path(td)
            self.assertFalse(verify_make_settings_persisted(ws))

            settings_path = ws / ".gridlock" / "settings.toml"
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings_path.write_text(
                "[make_autotools]\n"
                'build_directory = "."\n'
                'active_goal = "all"\n'
                "jobs = 2\n"
                'extra_make_vars = "V=1"\n'
                'configure_args = "--enable-debug"\n'
                "trace = false\n",
                encoding="utf-8",
            )
            self.assertTrue(verify_make_settings_persisted(ws))
            self.assertTrue(
                verify_make_settings_persisted(
                    ws,
                    expected={"jobs": 2, "extra_make_vars": "V=1", "configure_args": "--enable-debug"},
                )
            )
            self.assertFalse(verify_make_settings_persisted(ws, expected={"jobs": 8}))

            # Malformed TOML returns False cleanly.
            settings_path.write_text("[make_autotools\nbroken = [[\n", encoding="utf-8")
            self.assertFalse(verify_make_settings_persisted(ws))

    def test_detect_optional_make_tools_and_report_formatter(self) -> None:
        tools = detect_optional_make_tools()
        for key in ("make", "autoconf", "automake", "autoreconf", "bear", "compiledb"):
            self.assertIn(key, tools)
            self.assertIsInstance(tools[key], bool)
        table = format_make_autotools_report(
            [{"check": "plainmake_static", "details": "targets visible, 0 sentinel", "status": "PASS"}]
        )
        self.assertIn("plainmake_static", table)
        self.assertIn("PASS", table)


if __name__ == "__main__":
    unittest.main()
