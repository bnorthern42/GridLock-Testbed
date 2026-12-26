"""Offline unit tests for e2e/test_gui_lsp_and_editor.py (no live display
required).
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

from e2e.editor.test_gui_lsp_and_editor import (  # noqa: E402
    parse_status_bar_diagnostics,
    prepare_temp_source_copy,
    verify_diagnostics_populated,
)


class _MockNode:
    def __init__(
        self,
        name: str,
        role: str,
        children: list[_MockNode] | None = None,
    ) -> None:
        self.name = name
        self._role = role
        self._children = children or []

    def getRoleName(self) -> str:
        return self._role

    @property
    def childCount(self) -> int:
        return len(self._children)

    def __len__(self) -> int:
        return len(self._children)

    def __getitem__(self, idx: int) -> _MockNode:
        return self._children[idx]


class TestGuiLspAndEditorOffline(unittest.TestCase):
    """Validates LSP diagnostics parsing, diagnostics panel checks, and temp
    source copy isolation.
    """

    def test_parse_status_bar_diagnostics_parses_valid_and_rejects_malformed(self) -> None:
        self.assertEqual(parse_status_bar_diagnostics("0 Errors  5 Warnings"), (0, 5))
        self.assertEqual(parse_status_bar_diagnostics("3 Errors 12 Warnings"), (3, 12))
        self.assertEqual(parse_status_bar_diagnostics("0 Errors  0 Warnings"), (0, 0))

        for bad in ("", "Ready", "ARCH: x86_64", "Errors Warnings"):
            with self.assertRaises(ValueError):
                parse_status_bar_diagnostics(bad)

    def test_verify_diagnostics_populated_passes_with_rows_or_nonzero_counts_and_fails_empty(self) -> None:
        populated_panel = _MockNode(
            "Code Diagnostics",
            "panel",
            [
                _MockNode(
                    "",
                    "tree",
                    [
                        _MockNode("diagnostics_demo.c:12", "table cell"),
                        _MockNode("unused variable 'unused_local'", "table cell"),
                    ],
                )
            ],
        )
        summary = verify_diagnostics_populated(populated_panel)
        self.assertGreaterEqual(summary["total"], 1)

        count_panel = _MockNode(
            "Code Diagnostics (5)",
            "panel",
            [
                _MockNode("0 Errors  5 Warnings", "button"),
            ],
        )
        summary_counts = verify_diagnostics_populated(count_panel)
        self.assertEqual(summary_counts["warnings"], 5)

        empty_panel = _MockNode(
            "Code Diagnostics",
            "panel",
            [
                _MockNode("0 Errors  0 Warnings", "button"),
                _MockNode("", "tree", []),
            ],
        )
        with self.assertRaises(AssertionError):
            verify_diagnostics_populated(empty_panel)

    def test_prepare_temp_source_copy_isolates_edits_from_original(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-copy-") as tmp:
            tmp_path = Path(tmp)
            orig = REPO_ROOT / "c" / "c17" / "diagnostics_demo.c"
            orig_bytes = orig.read_bytes()

            copied = prepare_temp_source_copy(orig, tmp_path)
            self.assertTrue(copied.is_file())
            self.assertNotEqual(copied.resolve(), orig.resolve())
            self.assertEqual(copied.read_bytes(), orig_bytes)

            # Mutating the disposable copy must leave the repository fixture
            # untouched
            copied.write_text("// modified temp copy\n", encoding="utf-8")
            self.assertEqual(orig.read_bytes(), orig_bytes)


if __name__ == "__main__":
    unittest.main()
