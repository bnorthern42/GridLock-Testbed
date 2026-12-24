"""Offline unit tests for e2e/test_gui_all_dialogs.py (no live display required)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_all_dialogs import (  # noqa: E402
    count_interactive_controls,
    find_dismiss_button,
    format_dialog_coverage_report,
)


class _MockStateVal:
    def __init__(self, nick: str) -> None:
        self.value_nick = nick

    def __str__(self) -> str:
        return self.value_nick


class _MockStateSet:
    def __init__(self, states: list[str]) -> None:
        self._states = [_MockStateVal(s) for s in states]

    def getStates(self) -> list[_MockStateVal]:
        return list(self._states)


class _MockNode:
    def __init__(
        self,
        name: str,
        role: str,
        children: list[_MockNode] | None = None,
        states: list[str] | None = None,
    ) -> None:
        self.name = name
        self._role = role
        self._children = children or []
        self._states = _MockStateSet(states if states is not None else ["enabled"])

    def getRoleName(self) -> str:
        return self._role

    @property
    def childCount(self) -> int:
        return len(self._children)

    def __len__(self) -> int:
        return len(self._children)

    def __getitem__(self, idx: int) -> _MockNode:
        return self._children[idx]

    def getState(self) -> _MockStateSet:
        return self._states


class TestGuiAllDialogsOffline(unittest.TestCase):
    """Validates dialog widget auditing, safe dismiss-button selection, and coverage table formatting."""

    def test_count_interactive_controls_counts_all_six_roles(self) -> None:
        dlg = _MockNode(
            "Sample Dialog",
            "dialog",
            [
                _MockNode("Filter", "text"),
                _MockNode("Enable feature", "check box"),
                _MockNode("Mode", "combo box"),
                _MockNode("Count", "spin button"),
                _MockNode("Cancel", "button"),
                _MockNode("OK", "button"),
                _MockNode("General", "page tab"),
                _MockNode("Decorative label", "label"),
                _MockNode("", "filler"),
            ],
        )
        counts = count_interactive_controls(dlg)
        self.assertEqual(counts["text"], 1)
        self.assertEqual(counts["check box"], 1)
        self.assertEqual(counts["combo box"], 1)
        self.assertEqual(counts["spin button"], 1)
        self.assertEqual(counts["button"], 2)
        self.assertEqual(counts["page tab"], 1)
        self.assertEqual(counts["total"], 7)

    def test_find_dismiss_button_prefers_cancel_then_close_then_ok_and_skips_destructive(self) -> None:
        dlg_all = _MockNode(
            "Prefs",
            "dialog",
            [
                _MockNode("Delete", "button"),
                _MockNode("Reset Defaults", "button"),
                _MockNode("Apply", "button"),
                _MockNode("OK", "button"),
                _MockNode("Close", "button"),
                _MockNode("Cancel", "button"),
            ],
        )
        btn = find_dismiss_button(dlg_all)
        self.assertIsNotNone(btn)
        assert btn is not None
        self.assertEqual(btn.name, "Cancel")

        dlg_close = _MockNode(
            "Calculator",
            "dialog",
            [
                _MockNode("Save", "button"),
                _MockNode("OK", "button"),
                _MockNode("Close", "button"),
            ],
        )
        btn2 = find_dismiss_button(dlg_close)
        self.assertIsNotNone(btn2)
        assert btn2 is not None
        self.assertEqual(btn2.name, "Close")

        dlg_ok = _MockNode(
            "About",
            "alert",
            [
                _MockNode("Restart", "button"),
                _MockNode("OK", "button"),
            ],
        )
        btn3 = find_dismiss_button(dlg_ok)
        self.assertIsNotNone(btn3)
        assert btn3 is not None
        self.assertEqual(btn3.name, "OK")

        dlg_only_destructive = _MockNode(
            "Danger",
            "dialog",
            [
                _MockNode("Delete", "button"),
                _MockNode("Reset", "button"),
                _MockNode("Apply", "button"),
                _MockNode("Save", "button"),
                _MockNode("Restart", "button"),
            ],
        )
        self.assertIsNone(find_dismiss_button(dlg_only_destructive))

    def test_format_dialog_coverage_report_renders_table_columns(self) -> None:
        rows = [
            {"dialog_name": "File -> Project Settings...", "opened": True, "controls": 14, "closed": True},
            {"dialog_name": "Help -> About GridLock", "opened": True, "controls": 2, "closed": True},
        ]
        table = format_dialog_coverage_report(rows)
        self.assertIn("dialog_name", table)
        self.assertIn("opened", table)
        self.assertIn("controls", table)
        self.assertIn("closed", table)
        self.assertIn("File -> Project Settings...", table)
        self.assertIn("Help -> About GridLock", table)


if __name__ == "__main__":
    unittest.main()
