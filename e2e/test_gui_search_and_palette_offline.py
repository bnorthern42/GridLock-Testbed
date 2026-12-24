"""Offline unit tests for e2e/test_gui_search_and_palette.py (no live display required)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_search_and_palette import (  # noqa: E402
    classify_palette_command,
    filter_palette_items,
    verify_search_results,
)


class _MockNode:
    def __init__(self, name: str, role: str, children: list[_MockNode] | None = None) -> None:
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


class TestGuiSearchAndPaletteOffline(unittest.TestCase):
    """Validates Find in Files result helpers and Command Palette classification/filtering offline."""

    def test_classify_palette_command_separates_safe_and_destructive(self) -> None:
        for safe_cmd in (
            "View: Breakpoints",
            "Help: About GridLock",
            "Edit: Preferences...",
            "Tools: Programmer's Calculator...",
            "View: Command Palette...",
        ):
            allowed, reason = classify_palette_command(safe_cmd)
            self.assertTrue(allowed, f"Expected '{safe_cmd}' to be safe, got skip reason: {reason}")
            self.assertEqual(reason, "")

        for destructive_cmd in (
            "File: Exit",
            "Tools: Clean Target",
            "Tools: Rebuild Target",
            "Edit: Revert All Binary Patches",
            "VCS: Push",
            "Restart GridLock Now",
            "Delete Breakpoints",
            "Remove Watch",
        ):
            allowed, reason = classify_palette_command(destructive_cmd)
            self.assertFalse(allowed, f"Expected '{destructive_cmd}' to be skipped as destructive")
            self.assertTrue(reason, f"Expected non-empty skip reason for '{destructive_cmd}'")

    def test_verify_search_results_handles_populated_and_empty_trees(self) -> None:
        populated_tree = _MockNode(
            "",
            "tree",
            [
                _MockNode("hpc/c/mpi_halo.c (2)", "table cell"),
                _MockNode("L31:5", "table cell"),
                _MockNode("MPI_Init(&argc, &argv);", "table cell"),
            ],
        )
        empty_tree = _MockNode("", "tree", [])

        hits = verify_search_results(populated_tree, expect_matches=True)
        self.assertEqual(len(hits), 3)

        empty_hits = verify_search_results(empty_tree, expect_matches=False)
        self.assertEqual(empty_hits, [])

        with self.assertRaises(AssertionError):
            verify_search_results(empty_tree, expect_matches=True)

        with self.assertRaises(AssertionError):
            verify_search_results(populated_tree, expect_matches=False)

    def test_filter_palette_items_narrows_case_insensitively(self) -> None:
        items = [
            "File: New Project...",
            "View: Breakpoints",
            "Debug: Add Function Breakpoint...",
            "Help: About GridLock",
        ]
        narrowed = filter_palette_items(items, "breakpoint")
        self.assertEqual(
            narrowed,
            ["View: Breakpoints", "Debug: Add Function Breakpoint..."],
        )
        self.assertEqual(filter_palette_items(items, ""), items)
        self.assertEqual(filter_palette_items(items, "nonexistent_xyz"), [])


if __name__ == "__main__":
    unittest.main()
