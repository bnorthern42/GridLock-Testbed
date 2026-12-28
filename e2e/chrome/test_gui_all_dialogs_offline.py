"""Offline unit tests for e2e/test_gui_all_dialogs.py (no live display required)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.all_dialogs_helpers import (  # noqa: E402
    audit_prefs_pages_coverage,
    REMAINING_ELEVEN_PREFS_PAGES,
)
from e2e.chrome.test_gui_all_dialogs import (  # noqa: E402
    collect_dialog_label_texts,
    count_interactive_controls,
    detect_validation_error_text,
    find_dismiss_button,
    format_dialog_coverage_report,
    verify_setting_cancel_vs_persist,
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
    """Validates dialog widget auditing, safe dismiss-button selection, and
    coverage table formatting.
    """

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

    def test_verify_setting_cancel_vs_persist_detects_rollback_and_persistence(self) -> None:
        ok, reason = verify_setting_cancel_vs_persist(
            initial=False,
            after_cancel=False,
            expected_changed=True,
            after_restart=True,
        )
        self.assertTrue(ok, reason)

        ok_cancel_fail, reason_cancel = verify_setting_cancel_vs_persist(
            initial=False,
            after_cancel=True,
            expected_changed=True,
            after_restart=True,
        )
        self.assertFalse(ok_cancel_fail)
        self.assertIn("cancel", reason_cancel.lower())

        ok_persist_fail, reason_persist = verify_setting_cancel_vs_persist(
            initial=False,
            after_cancel=False,
            expected_changed=True,
            after_restart=False,
        )
        self.assertFalse(ok_persist_fail)
        self.assertIn("restart", reason_persist.lower())

    def test_detect_validation_error_text_and_collect_dialog_label_texts(self) -> None:
        dlg = _MockNode(
            "Programmer's Calculator",
            "dialog",
            [
                _MockNode("HEX", "label"),
                _MockNode("Invalid HEX input", "label"),
                _MockNode("Evaluate Expression", "button"),
            ],
        )
        texts = collect_dialog_label_texts(dlg)
        self.assertIn("Invalid HEX input", texts)
        err = detect_validation_error_text(texts)
        self.assertEqual(err, "Invalid HEX input")
        self.assertIsNone(detect_validation_error_text(["Ready", "64-bit unsigned", "HEX"]))
        self.assertEqual(
            detect_validation_error_text(
                ["Environment", "Invalid variable entry '=bad': variable name before '=' cannot be empty."]
            ),
            "Invalid variable entry '=bad': variable name before '=' cannot be empty.",
        )

    def test_audit_prefs_pages_coverage_validates_eleven_pages(self) -> None:
        self.assertEqual(len(REMAINING_ELEVEN_PREFS_PAGES), 11)
        full = {p: 4 for p in REMAINING_ELEVEN_PREFS_PAGES}
        ok, errs = audit_prefs_pages_coverage(full)
        self.assertTrue(ok, f"Unexpected errors: {errs}")

        no_docsets = {p: 3 for p in REMAINING_ELEVEN_PREFS_PAGES if p != "Docsets"}
        ok_opt, errs_opt = audit_prefs_pages_coverage(
            no_docsets, skipped_optional=["Docsets"]
        )
        self.assertTrue(ok_opt, f"Unexpected optional errors: {errs_opt}")

        bad_ok, bad_errs = audit_prefs_pages_coverage({"Toolbar": 2})
        self.assertFalse(bad_ok)
        self.assertTrue(any("Keybindings" in e for e in bad_errs))


if __name__ == "__main__":
    unittest.main()
