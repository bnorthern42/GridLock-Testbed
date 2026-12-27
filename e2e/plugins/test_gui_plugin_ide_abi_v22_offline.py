#!/usr/bin/env python3
"""Offline unit tests for e2e/plugins/test_gui_plugin_ide_abi_v22.py.

Verifies `IDE_HOOK_PAIRS` completeness (all 7 `gridlock_ide_api_t` hooks),
pure-C99 probe source generation, `.bar`/`Barfile` workspace fixture creation,
`lang_pack_template` discovery, probe log parsing, and report formatting
without requiring a live display or GridLock binary.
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

from e2e.plugins.test_gui_plugin_ide_abi_v22 import (  # noqa: E402
    find_lang_pack_template_source,
    format_ide_abi_v22_report,
    IDE_HOOK_PAIRS,
    parse_ide_probe_log,
    write_bar_workspace_fixtures,
    write_ide_abi_v22_probe_source,
)


class TestGuiPluginIdeAbiV22Offline(unittest.TestCase):
    """Offline contract tests for ABI v2.2 `plugin_ide_api.h` 7-hook probe."""

    def test_ide_hook_pairs_lists_all_seven_register_and_unregister_hooks(self) -> None:
        self.assertEqual(len(IDE_HOOK_PAIRS), 7)
        expected_regs = {
            "register_build_provider",
            "register_refactor_provider",
            "register_lsp_server_profile",
            "register_formatter",
            "register_file_icon",
            "register_language_metadata",
            "register_diagnostic_parser",
        }
        actual_regs = {reg for reg, _unreg in IDE_HOOK_PAIRS}
        self.assertEqual(actual_regs, expected_regs)
        for reg, unreg in IDE_HOOK_PAIRS:
            self.assertEqual(unreg, f"un{reg}")

    def test_ide_probe_source_covers_all_seven_hooks_and_teardown_markers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_ide_v22_off_") as td:
            root = Path(td)
            log_path = root / "ide_probe.log"
            src_path = write_ide_abi_v22_probe_source(root / "src", log_path)
            self.assertTrue(src_path.is_file())
            txt = src_path.read_text(encoding="utf-8")

            self.assertIn('#include "gridlock/plugin_api.h"', txt)
            self.assertIn("0x00020002u", txt)
            self.assertIn("host->ide", txt)
            for reg, unreg in IDE_HOOK_PAIRS:
                self.assertIn(f"host->ide->{reg}", txt, f"Missing {reg} call in C99 probe")
                self.assertIn(f"host->ide->{unreg}", txt, f"Missing {unreg} call in C99 probe")
            for marker in (
                "INIT|",
                "HOOK|build|",
                "HOOK|refactor|",
                "HOOK|lsp|",
                "HOOK|formatter|",
                "HOOK|file_icon|",
                "HOOK|lang_metadata|",
                "HOOK|diag_parser|",
                "DESTROY|build|ok=1",
                "DESTROY|refactor|ok=1",
                "DESTROY|formatter|ok=1",
                "DESTROY|diag_parser|ok=1",
                "SHUTDOWN|ok=1",
            ):
                self.assertIn(marker, txt, f"Missing probe log marker {marker!r}")

    def test_write_bar_workspace_fixtures_creates_manifest_and_source(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_bar_ws_") as td:
            ws = Path(td)
            barfile, demo_bar = write_bar_workspace_fixtures(ws)
            self.assertTrue(barfile.is_file())
            self.assertTrue(demo_bar.is_file())
            self.assertEqual(barfile.name, "Barfile")
            self.assertEqual(demo_bar.name, "demo.bar")
            self.assertIn("UNFORMATTED_BAR_LINE", demo_bar.read_text(encoding="utf-8"))

    def test_parse_ide_probe_log_tracks_all_seven_hooks_and_teardown(self) -> None:
        sample = "\n".join(
            [
                "INIT|host_abi=0x00020002|reported_abi=0x00020002",
                "HOOK|build|rc=0|handle=1",
                "HOOK|refactor|rc=0|handle=2",
                "HOOK|lsp|rc=0|handle=3",
                "HOOK|formatter|rc=0|handle=4",
                "HOOK|file_icon|rc=0|handle=5",
                "HOOK|lang_metadata|rc=0|handle=6",
                "HOOK|diag_parser|rc=0|handle=7",
                "CALLBACK|build_detect|matched=1",
                "CALLBACK|build_emit|action=1",
                "CALLBACK|diag_parse|matched=1",
                "CALLBACK|formatter|ok=1",
                "CALLBACK|refactor_plan|ok=1",
                "DESTROY|build|ok=1",
                "DESTROY|refactor|ok=1",
                "DESTROY|formatter|ok=1",
                "DESTROY|diag_parser|ok=1",
                "SHUTDOWN|ok=1",
            ]
        )
        parsed = parse_ide_probe_log(sample)
        self.assertEqual(parsed["host_abi"], "0x00020002")
        self.assertEqual(parsed["missing_hooks"], [])
        self.assertEqual(parsed["failed_hooks"], [])
        self.assertEqual(parsed["missing_destroys"], [])
        self.assertTrue(parsed["shutdown"])
        self.assertGreaterEqual(parsed["callbacks"].get("formatter", 0), 1)
        self.assertGreaterEqual(parsed["callbacks"].get("refactor_plan", 0), 1)
        self.assertGreaterEqual(parsed["callbacks"].get("diag_parse", 0), 1)

        partial = parse_ide_probe_log("INIT|host_abi=0x00020002\nHOOK|build|rc=-1|handle=0\n")
        self.assertIn("build", partial["failed_hooks"])
        self.assertIn("formatter", partial["missing_hooks"])
        self.assertFalse(partial["shutdown"])

        report = format_ide_abi_v22_report(
            [{"check": "ide_7_hooks", "details": "7/7 registered", "status": "PASS"}]
        )
        self.assertIn("ide_7_hooks", report)
        self.assertIn("PASS", report)

    def test_find_lang_pack_template_source_discovers_c_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_lpt_find_") as td:
            root = Path(td)
            self.assertIsNone(find_lang_pack_template_source(root))
            c_file = root / "plugins" / "examples" / "lang_pack_template" / "lang_pack_template.c"
            c_file.parent.mkdir(parents=True, exist_ok=True)
            c_file.write_text("/* template */\n", encoding="utf-8")
            self.assertEqual(find_lang_pack_template_source(root), c_file.resolve())


if __name__ == "__main__":
    unittest.main()
