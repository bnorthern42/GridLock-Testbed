#!/usr/bin/env python3
"""Offline unit tests for e2e/plugins/test_gui_plugin_abi_v22.py.

Validates pure-C99 ABI v2.1/v2.2/v1.0/undersized-struct/untrusted-sentinel
fixture generators, synthetic `.foo` document creation, probe log parsing, and
report formatting without requiring a live display or GridLock binary.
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

from e2e.plugins.test_gui_plugin_abi_v22 import (  # noqa: E402
    EXPECTED_FOO_DROPPED_OUTLINE_LABELS,
    EXPECTED_FOO_VALID_OUTLINE_LABELS,
    FOO_NESTED_HELPER_JUMP_LINE,
    format_v22_report,
    parse_v22_probe_log,
    write_abi_v10_rejected_plugin_source,
    write_abi_v21_compat_plugin_source,
    write_foo_lang_provider_plugin_source,
    write_sample_foo_document,
    write_undersized_struct_plugin_source,
    write_untrusted_sentinel_v22_plugin_source,
)


class TestGuiPluginAbiV22Offline(unittest.TestCase):
    """Offline contract tests for ABI v2.2 compat, lang API, and trust gate."""

    def test_v21_v10_and_undersized_struct_fixture_generators(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_abi22_off_compat_") as td:
            root = Path(td)
            v21_log = root / "v21.log"
            v21_src = write_abi_v21_compat_plugin_source(root / "v21", v21_log)
            v10_src = write_abi_v10_rejected_plugin_source(root / "v10")
            under_src = write_undersized_struct_plugin_source(root / "under")

            self.assertTrue(v21_src.is_file())
            self.assertTrue(v10_src.is_file())
            self.assertTrue(under_src.is_file())

            v21_txt = v21_src.read_text(encoding="utf-8")
            self.assertIn('#include "gridlock/plugin_api.h"', v21_txt)
            self.assertIn("0x00020001u", v21_txt)
            self.assertIn("ABI21-COMPAT", v21_txt)
            self.assertIn("gridlock_plugin_init", v21_txt)
            self.assertIn("SHUTDOWN|ok=1", v21_txt)

            v10_txt = v10_src.read_text(encoding="utf-8")
            self.assertIn("0x00010000u", v10_txt)
            self.assertIn("gridlock_plugin_init", v10_txt)

            under_txt = under_src.read_text(encoding="utf-8")
            self.assertIn("0x00020002u", under_txt)
            self.assertIn("out_desc->struct_size = 16u", under_txt)

    def test_foo_lang_provider_and_sample_doc_generators(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_abi22_off_lang_") as td:
            root = Path(td)
            log_path = root / "foo_lang.log"
            src_path = write_foo_lang_provider_plugin_source(root / "src", log_path)
            doc_path = write_sample_foo_document(root / "ws")

            self.assertTrue(src_path.is_file())
            self.assertTrue(doc_path.is_file())
            self.assertEqual(doc_path.suffix, ".foo")

            src_txt = src_path.read_text(encoding="utf-8")
            self.assertIn("0x00020002u", src_txt)
            self.assertIn("host->lang", src_txt)
            self.assertIn("register_highlight_provider", src_txt)
            self.assertIn("register_outline_provider", src_txt)
            self.assertIn("emit_spans", src_txt)
            self.assertIn("emit_injections", src_txt)
            self.assertIn("emit_folds", src_txt)
            self.assertIn("emit_entries", src_txt)
            self.assertIn('"cpp"', src_txt)
            self.assertIn("DESTROY_HIGHLIGHT|ok=1", src_txt)
            self.assertIn("DESTROY_OUTLINE|ok=1", src_txt)

            for label in EXPECTED_FOO_VALID_OUTLINE_LABELS:
                self.assertIn(label, src_txt, f"Missing valid outline entry {label}")
            for bad_label in EXPECTED_FOO_DROPPED_OUTLINE_LABELS:
                self.assertIn(bad_label, src_txt, f"Missing malformed outline probe {bad_label}")

            doc_lines = doc_path.read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(doc_lines), 22)
            self.assertIn("[[BEGIN_CPP]]", "\n".join(doc_lines))
            self.assertIn("[[END_CPP]]", "\n".join(doc_lines))
            self.assertGreaterEqual(FOO_NESTED_HELPER_JUMP_LINE, 2)
            self.assertLessEqual(FOO_NESTED_HELPER_JUMP_LINE, len(doc_lines))

    def test_untrusted_sentinel_plugin_generator_has_ctor_and_init_markers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_abi22_off_untrusted_") as td:
            root = Path(td)
            sentinel = root / "untrusted_v22.sentinel"
            src_path = write_untrusted_sentinel_v22_plugin_source(root, sentinel)
            self.assertTrue(src_path.is_file())
            txt = src_path.read_text(encoding="utf-8")
            self.assertIn("__attribute__((constructor))", txt)
            self.assertIn("0x00020002u", txt)
            self.assertIn("UntrustedFooSymbol", txt)
            self.assertIn(str(sentinel.resolve()), txt)

    def test_parse_v22_probe_log_and_report_formatter(self) -> None:
        raw = "\n".join(
            [
                "INIT|host_abi=0x00020002|reported_abi=0x00020002",
                "REGISTER|highlight_rc=0|highlight_id=1|outline_rc=0|outline_id=2",
                "PROVIDE_DOC|rev=1|len=512",
                "PROVIDE_OUTLINE|rev=1|len=512",
                "PROVIDE_DOC|rev=2|len=520",
                "DESTROY_HIGHLIGHT|ok=1",
                "DESTROY_OUTLINE|ok=1",
                "SHUTDOWN|ok=1",
            ]
        )
        parsed = parse_v22_probe_log(raw)
        self.assertEqual(parsed["host_abi"], "0x00020002")
        self.assertEqual(parsed["reported_abi"], "0x00020002")
        self.assertEqual(parsed["highlight_rc"], "0")
        self.assertEqual(parsed["outline_rc"], "0")
        self.assertEqual(parsed["highlight_id"], "1")
        self.assertEqual(parsed["outline_id"], "2")
        self.assertEqual(parsed["provide_doc_count"], 2)
        self.assertEqual(parsed["provide_outline_count"], 1)
        self.assertTrue(parsed["destroy_highlight"])
        self.assertTrue(parsed["destroy_outline"])
        self.assertTrue(parsed["shutdown"])

        partial = parse_v22_probe_log("INIT|host_abi=0x00020002|reported_abi=0x00020001\n")
        self.assertEqual(partial["reported_abi"], "0x00020001")
        self.assertEqual(partial["provide_doc_count"], 0)
        self.assertFalse(partial["destroy_highlight"])
        self.assertFalse(partial["shutdown"])

        table = format_v22_report(
            [
                {"check": "abi_v21_compat", "details": "loaded cleanly", "status": "PASS"},
                {"check": "untrusted_gate", "details": "blocked pre-dlopen", "status": "PASS"},
            ]
        )
        self.assertIn("abi_v21_compat", table)
        self.assertIn("untrusted_gate", table)
        self.assertIn("PASS", table)


if __name__ == "__main__":
    unittest.main()
