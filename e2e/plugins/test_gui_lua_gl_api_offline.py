#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_lua_gl_api.py (no display or GridLock
binary required).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.plugins.test_gui_lua_gl_api import (  # noqa: E402
    find_mpi_workflow_example,
    format_lua_gl_report,
    generate_gl_probe_script,
    LUA_GL_NAMESPACES,
    parse_gl_probe_report,
)


class TestGuiLuaGlApiOffline(unittest.TestCase):
    """Verify Lua gl.* 14-namespace registry, probe generator, report parser, and
    example discovery.
    """

    def test_lua_gl_namespaces_cover_all_14_namespaces_and_apis(self) -> None:
        expected_ns = {
            "api",
            "keymap",
            "autocmd",
            "buf",
            "regs",
            "diag",
            "marks",
            "editor",
            "dbg",
            "ui",
            "mcp",
            "git",
            "colors",
            "layout",
        }
        self.assertEqual(set(LUA_GL_NAMESPACES.keys()), expected_ns)
        self.assertEqual(len(LUA_GL_NAMESPACES), 14)
        total_apis = sum(len(apis) for apis in LUA_GL_NAMESPACES.values())
        self.assertGreaterEqual(total_apis, 99, f"Expected >= 99 bound gl.* APIs, got {total_apis}")
        self.assertIn("abi_version", LUA_GL_NAMESPACES["api"])
        self.assertIn("create_canvas", LUA_GL_NAMESPACES["ui"])
        self.assertIn("add_menu_item", LUA_GL_NAMESPACES["ui"])
        self.assertIn("send_email_available", LUA_GL_NAMESPACES["git"])
        self.assertIn("list_panes", LUA_GL_NAMESPACES["layout"])

    def test_generate_gl_probe_script_covers_all_namespaces_with_pcall(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_lua_probe_src_") as td:
            root = Path(td)
            report_path = root / "gl_probe_report.json"
            script_path = generate_gl_probe_script(root, report_path)
            self.assertTrue(script_path.is_file())
            self.assertEqual(script_path.name, "init.lua")
            src = script_path.read_text(encoding="utf-8")

            self.assertIn("pcall(", src)
            self.assertIn(str(report_path.resolve()), src)
            self.assertIn("gl.core", src)
            self.assertIn("gl.mpi", src)
            self.assertIn("gl.ui.panes", src)
            for ns in LUA_GL_NAMESPACES:
                self.assertIn(f'"{ns}"', src, f"Probe script missing namespace '{ns}'")
            for api_name in (
                "register_command",
                "open_virtual",
                "create_canvas",
                "canvas_draw",
                "canvas_heatmap",
                "set_status_segment",
                "add_menu_item",
                "register_tool",
                "send_email_available",
                "list_panes",
            ):
                self.assertIn(api_name, src, f"Probe script missing API call '{api_name}'")

    def test_parse_gl_probe_report_detects_passing_failing_and_missing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_lua_rep_") as td:
            rep_path = Path(td) / "report.json"

            # 1. All 14 namespaces passing cleanly.
            full_payload = {
                "abi_version": 131073,
                "aliases": {"core": True, "mpi": True, "ui_panes": True},
                "namespaces": {
                    ns: {
                        "present": len(apis),
                        "expected": len(apis),
                        "missing": [],
                        "call_ok": True,
                        "error": "",
                    }
                    for ns, apis in LUA_GL_NAMESPACES.items()
                },
            }
            rep_path.write_text(json.dumps(full_payload), encoding="utf-8")
            parsed = parse_gl_probe_report(rep_path)
            self.assertTrue(parsed["all_passed"])
            self.assertEqual(len(parsed["passing_namespaces"]), 14)
            self.assertEqual(parsed["failing_namespaces"], [])
            self.assertEqual(parsed["missing_namespaces"], [])
            self.assertEqual(parsed["missing_apis"], [])

            # 2. Partial report with one missing namespace, one missing API,
            # and one call error.
            broken_ns = dict(full_payload["namespaces"])
            broken_ns.pop("layout")
            broken_ns["mcp"] = {
                "present": 4,
                "expected": 5,
                "missing": ["unregister_resource"],
                "call_ok": True,
                "error": "",
            }
            broken_ns["colors"] = {
                "present": 8,
                "expected": 8,
                "missing": [],
                "call_ok": False,
                "error": "color service unavailable",
            }
            broken_payload = {
                "abi_version": 131073,
                "aliases": {"core": True, "mpi": True, "ui_panes": False},
                "namespaces": broken_ns,
            }
            rep_path.write_text(json.dumps(broken_payload), encoding="utf-8")
            parsed_bad = parse_gl_probe_report(rep_path)
            self.assertFalse(parsed_bad["all_passed"])
            self.assertEqual(parsed_bad["missing_namespaces"], ["layout"])
            self.assertIn("mcp", parsed_bad["failing_namespaces"])
            self.assertIn("colors", parsed_bad["failing_namespaces"])
            self.assertIn("gl.mcp.unregister_resource", parsed_bad["missing_apis"])

            table = format_lua_gl_report(parsed_bad)
            self.assertIn("layout", table)
            self.assertIn("MISSING", table)
            self.assertIn("FAIL", table)

    def test_find_mpi_workflow_example_discovers_init_lua(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_mpi_ex_") as td:
            root = Path(td)
            self.assertIsNone(find_mpi_workflow_example(root))
            ex = root / "plugins" / "examples" / "mpi_workflow_lua" / "init.lua"
            ex.parent.mkdir(parents=True, exist_ok=True)
            ex.write_text("-- example\n", encoding="utf-8")
            self.assertEqual(find_mpi_workflow_example(root), ex.resolve())


if __name__ == "__main__":
    unittest.main()
