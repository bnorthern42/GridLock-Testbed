#!/usr/bin/env python3
"""Offline unit tests for optional build features E2E helpers (T-036).

Validates feature badge parsing, ``ldd`` library detection, binary fallback
resolution, host Lua ``gridlock.*`` probe generation, and Capstone vs.
``objdump`` disassembly parity helpers without requiring a live display.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.build.test_gui_optional_build_features import (  # noqa: E402
    HOST_LUA_SYMBOLS,
    compare_disasm_with_objdump,
    detect_linked_features,
    extract_objdump_mnemonics,
    format_optional_features_report,
    generate_host_lua_probe_script,
    merge_feature_matrix,
    parse_about_badges,
    resolve_optional_gridlock_bin,
)


class TestOptionalBuildFeaturesOffline(unittest.TestCase):
    """Offline contract tests for T-036 optional build feature detection."""

    def test_parse_about_badges_from_markdown_and_dialog_text(self) -> None:
        """Parses Compiled Features badges from both Markdown and dialog text."""
        md = (
            "### GridLock System Information\n"
            "- **GridLock Version:** v0.9.0 (Plugin C99 ABI v2.2)\n"
            "- **Compiled Features:** SQL, SVG, QTermWidget, LuaJIT, Capstone, "
            "Tree-sitter, DWARF/ELF, OpenMP/OMPD, STAT Stack Trie\n"
        )
        badges = parse_about_badges(md)
        for expected in (
            "SQL",
            "SVG",
            "QTermWidget",
            "LuaJIT",
            "Capstone",
            "Tree-sitter",
            "DWARF/ELF",
            "OpenMP/OMPD",
            "STAT Stack Trie",
        ):
            self.assertIn(expected, badges)

        minimal = (
            "About GridLock\n"
            "Compiled Features: SQL, DWARF/ELF, OpenMP/OMPD, STAT Stack Trie\n"
            "License: MIT\n"
        )
        min_badges = parse_about_badges(minimal)
        self.assertIn("SQL", min_badges)
        self.assertIn("DWARF/ELF", min_badges)
        self.assertNotIn("LuaJIT", min_badges)
        self.assertNotIn("Capstone", min_badges)
        self.assertNotIn("Tree-sitter", min_badges)

    def test_parse_about_badges_handles_empty_or_missing_line(self) -> None:
        """Returns an empty frozenset when no Compiled Features text exists."""
        self.assertEqual(parse_about_badges(""), frozenset())
        self.assertEqual(parse_about_badges("GridLock IDE v1.0"), frozenset())

    def test_detect_linked_features_full_and_minimal_ldd(self) -> None:
        """Detects optional shared libraries from ldd output accurately."""
        full_ldd = (
            "\tlinux-vdso.so.1 (0x00007fff12345000)\n"
            "\tlibcapstone.so.5 => /usr/lib64/libcapstone.so.5 (0x0001)\n"
            "\tlibdw.so.1 => /usr/lib64/libdw.so.1 (0x0002)\n"
            "\tlibtree-sitter.so.0 => /usr/lib64/libtree-sitter.so.0 (0x0003)\n"
            "\tlibluajit-5.1.so.2 => /usr/lib64/libluajit-5.1.so.2 (0x0004)\n"
            "\tlibhwloc.so.15 => /usr/lib64/libhwloc.so.15 (0x0005)\n"
            "\tlibqtermwidget6.so.2 => /usr/lib64/libqtermwidget6.so.2 (0x0006)\n"
            "\tlibQt6Sql.so.6 => /usr/lib64/libQt6Sql.so.6 (0x0007)\n"
            "\tlibQt6Svg.so.6 => /usr/lib64/libQt6Svg.so.6 (0x0008)\n"
        )
        full = detect_linked_features(full_ldd)
        self.assertTrue(full["capstone"])
        self.assertTrue(full["libdw"])
        self.assertTrue(full["treesitter"])
        self.assertTrue(full["lua"])
        self.assertTrue(full["hwloc"])
        self.assertTrue(full["qtermwidget6"])
        self.assertTrue(full["qt_sql"])
        self.assertTrue(full["qt_svg"])

        bazel_ldd = (
            "\tlibQt6Widgets.so.6 => /usr/lib64/libQt6Widgets.so.6 (0x0001)\n"
            "\tlibQt6Sql.so.6 => /usr/lib64/libQt6Sql.so.6 (0x0002)\n"
        )
        minimal = detect_linked_features(bazel_ldd)
        self.assertFalse(minimal["capstone"])
        self.assertFalse(minimal["libdw"])
        self.assertFalse(minimal["treesitter"])
        self.assertFalse(minimal["lua"])
        self.assertFalse(minimal["hwloc"])
        self.assertFalse(minimal["qtermwidget6"])
        self.assertTrue(minimal["qt_sql"])
        self.assertFalse(minimal["qt_svg"])

    def test_detect_linked_features_accepts_plain_liblua_and_not_found_guard(self) -> None:
        """Accepts liblua5.4 while ignoring unresolved 'not found' lines."""
        ldd_text = (
            "\tliblua-5.4.so => /usr/lib64/liblua-5.4.so (0x0010)\n"
            "\tlibcapstone.so.5 => not found\n"
        )
        detected = detect_linked_features(ldd_text)
        self.assertTrue(detected["lua"])
        self.assertFalse(detected["capstone"])

    def test_merge_feature_matrix_combines_about_and_ldd(self) -> None:
        """Merges AboutDialog badges and ldd output into unified flags."""
        badges = frozenset({"LuaJIT", "Tree-sitter", "SQL", "DWARF/ELF"})
        linked = {
            "capstone": False,
            "libdw": True,
            "treesitter": False,
            "lua": True,
            "hwloc": False,
            "qtermwidget6": False,
            "qt_sql": True,
            "qt_svg": False,
        }
        merged = merge_feature_matrix(badges, linked)
        self.assertFalse(merged["capstone"])
        self.assertTrue(merged["libdw"])
        self.assertTrue(merged["treesitter"])
        self.assertTrue(merged["lua"])
        self.assertFalse(merged["hwloc"])
        self.assertTrue(merged["qt_sql"])

    def test_generate_host_lua_probe_script_covers_all_9_symbols(self) -> None:
        """Generated init.lua probe exercises all 9 gridlock.* host symbols."""
        self.assertEqual(
            HOST_LUA_SYMBOLS,
            (
                "config_dir",
                "set",
                "settings",
                "theme",
                "import_theme",
                "snippets",
                "plugin",
                "keymap",
                "log",
            ),
        )
        with tempfile.TemporaryDirectory(prefix="gl_opt_lua_probe_") as td:
            report_path = Path(td) / "host_lua_report.txt"
            script = generate_host_lua_probe_script(
                report_path,
                theme_name="dark_teal",
                snippet_path="snippets.json",
                import_theme_path="missing_probe_theme.yaml",
            )
            for sym in HOST_LUA_SYMBOLS:
                self.assertIn(
                    f"gridlock.{sym}",
                    script,
                    f"Missing required host Lua symbol gridlock.{sym}",
                )
            # Must stay sandbox-safe under InitLuaLoader (os/io stripped)
            self.assertIn("pcall(", script)
            self.assertIn("HOST_LUA_PROBE_PASS", script)
            self.assertIn("gridlock.log(", script)
            self.assertIn(str(report_path), script)

    def test_resolve_optional_gridlock_bin_priority_order(self) -> None:
        """Prefers GRIDLOCK_OPTIONAL_BIN, then GRIDLOCK_CMAKE_BIN, then GRIDLOCK_BIN."""
        with tempfile.TemporaryDirectory(prefix="gl_opt_bin_res_") as td:
            root = Path(td)
            opt_bin = root / "gridlock_opt"
            cmake_bin = root / "gridlock_cmake"
            base_bin = root / "gridlock_base"
            for b in (opt_bin, cmake_bin, base_bin):
                b.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                os.chmod(b, 0o755)

            chosen = resolve_optional_gridlock_bin(
                env={
                    "GRIDLOCK_OPTIONAL_BIN": str(opt_bin),
                    "GRIDLOCK_CMAKE_BIN": str(cmake_bin),
                    "GRIDLOCK_BIN": str(base_bin),
                },
                repo_root=root,
            )
            self.assertEqual(chosen, opt_bin.resolve())

            chosen_cmake = resolve_optional_gridlock_bin(
                env={
                    "GRIDLOCK_CMAKE_BIN": str(cmake_bin),
                    "GRIDLOCK_BIN": str(base_bin),
                },
                repo_root=root,
            )
            self.assertEqual(chosen_cmake, cmake_bin.resolve())

            chosen_base = resolve_optional_gridlock_bin(
                env={"GRIDLOCK_BIN": str(base_bin)},
                repo_root=root,
            )
            self.assertEqual(chosen_base, base_bin.resolve())

    def test_compare_disasm_with_objdump_verifies_mnemonic_overlap(self) -> None:
        """Extracts objdump mnemonics and verifies disassembly overlap."""
        objdump_out = (
            "0000000000401136 <main>:\n"
            "  401136: f3 0f 1e fa           endbr64\n"
            "  40113a: 55                    push   %rbp\n"
            "  40113b: 48 89 e5              mov    %rsp,%rbp\n"
            "  40113e: 83 c0 01              add    $0x1,%eax\n"
            "  401141: 5d                    pop    %rbp\n"
            "  401142: c3                    ret\n"
        )
        mnemonics = extract_objdump_mnemonics(objdump_out)
        self.assertIn("push", mnemonics)
        self.assertIn("mov", mnemonics)
        self.assertIn("ret", mnemonics)

        disasm_ui = (
            "0x40113a  push rbp\n"
            "0x40113b  mov rbp, rsp\n"
            "0x40113e  add eax, 1\n"
            "0x401141  pop rbp\n"
            "0x401142  ret\n"
        )
        parity = compare_disasm_with_objdump(disasm_ui, objdump_out)
        self.assertTrue(parity["matched"])
        self.assertGreaterEqual(parity["overlap_count"], 3)

        bad_parity = compare_disasm_with_objdump("no instructions here", objdump_out)
        self.assertFalse(bad_parity["matched"])
        self.assertEqual(bad_parity["overlap_count"], 0)

    def test_format_optional_features_report_renders_table(self) -> None:
        """Formats feature pass/skip matrix cleanly without em-dashes."""
        table = format_optional_features_report(
            [
                {
                    "feature": "GRIDLOCK_HAS_LIBDW",
                    "status": "PASS",
                    "details": "StructLayoutDialog populated",
                },
                {
                    "feature": "GRIDLOCK_HAS_CAPSTONE",
                    "status": "SKIP",
                    "details": "compiled out (GRIDLOCK_HAS_CAPSTONE=0)",
                },
            ]
        )
        self.assertIn("GRIDLOCK_HAS_LIBDW", table)
        self.assertIn("GRIDLOCK_HAS_CAPSTONE", table)
        self.assertIn("PASS", table)
        self.assertIn("SKIP", table)
        self.assertNotIn("\u2014", table)


if __name__ == "__main__":
    unittest.main()
