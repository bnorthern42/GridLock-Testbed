"""Offline unit tests for e2e/test_gui_catchpoints_and_timepoints.py (no live
display required).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.debugger.test_gui_catchpoints_and_timepoints import (  # noqa: E402
    detect_catchpoint_stop_reason,
    discover_timepoint_actions,
    format_catchpoint_timepoint_report,
    parse_gdb_int_value,
    verify_catchpoint_entry_present,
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


class TestGuiCatchpointsAndTimepointsOffline(unittest.TestCase):
    """Covers catchpoint table verification, timepoint/tracepoint/checkpoint
    discovery, and report formatting.
    """

    def test_verify_catchpoint_entry_present_matches_and_raises_on_missing(self) -> None:
        table = _MockNode(
            "",
            "table",
            [
                _MockNode("2", "table cell"),
                _MockNode("C++ throw", "table cell"),
                _MockNode("<all>", "table cell"),
                _MockNode("SIGUSR1", "table cell"),
            ],
        )
        matched = verify_catchpoint_entry_present(table, "throw")
        self.assertIn("C++ throw", matched)
        sig_matched = verify_catchpoint_entry_present(table, "sigusr1")
        self.assertIn("SIGUSR1", sig_matched)

        with self.assertRaises(AssertionError):
            verify_catchpoint_entry_present(table, "nonexistent_catchpoint")

        with self.assertRaises(AssertionError):
            verify_catchpoint_entry_present(None, "throw")

    def test_discover_timepoint_actions_matches_case_insensitively(self) -> None:
        commands = [
            "File: Open Workspace...",
            "Debug: Process Checkpoints...",
            "Debug: Signals & Catchpoints...",
            "Debug: Add Timepoint...",
            "Debug: Configure TRACEPOINT Buffer",
            "View: Breakpoints",
        ]
        found = discover_timepoint_actions(commands)
        self.assertEqual(
            found["checkpoint"],
            ["Debug: Process Checkpoints..."],
        )
        self.assertEqual(
            found["timepoint"],
            ["Debug: Add Timepoint..."],
        )
        self.assertEqual(
            found["tracepoint"],
            ["Debug: Configure TRACEPOINT Buffer"],
        )
        self.assertEqual(len(found["all"]), 3)

        empty = discover_timepoint_actions(["File: Exit", "View: Git Panel"])
        self.assertEqual(empty["all"], [])

    def test_format_catchpoint_timepoint_report_renders_aligned_table(self) -> None:
        rows = [
            {
                "feature": "Signals & Catchpoints",
                "controls_found": 22,
                "action_verified": "Added C++ throw catchpoint; SIGUSR1 matrix verified",
                "status": "PASS",
            },
            {
                "feature": "Process Checkpoints",
                "controls_found": 8,
                "action_verified": "Enabled while paused at main; CoW action invoked",
                "status": "PASS",
            },
            {
                "feature": "Command Palette Timepoints",
                "controls_found": 0,
                "action_verified": "No standalone timepoint command in Command Palette",
                "status": "SKIP",
            },
        ]
        table = format_catchpoint_timepoint_report(rows)
        for col in ("feature", "controls_found", "action_verified", "status"):
            self.assertIn(col, table)
        self.assertIn("Signals & Catchpoints", table)
        self.assertIn("Process Checkpoints", table)
        self.assertIn("SKIP", table)
        self.assertEqual(len(table.splitlines()), 5)

    def test_parse_gdb_int_value_and_catchpoint_stop_reason_detection(self) -> None:
        self.assertEqual(parse_gdb_int_value("$1 = 111\n$2 = 999\n"), 999)
        self.assertEqual(parse_gdb_int_value("[Rank 0] $3 = 111\n"), 111)
        self.assertIsNone(parse_gdb_int_value("No symbol in current context."))

        self.assertTrue(detect_catchpoint_stop_reason("Program received signal SIGUSR1, User defined signal 1.", ("sigusr1",)))
        self.assertTrue(detect_catchpoint_stop_reason("Catchpoint 2 (exception thrown), __cxa_throw ()", ("__cxa_throw", "throw")))
        self.assertTrue(detect_catchpoint_stop_reason("Catchpoint 3 (call to syscall mmap)", ("mmap",)))
        self.assertFalse(detect_catchpoint_stop_reason("Breakpoint 1, main ()", ("sigusr1", "mmap")))


if __name__ == "__main__":
    unittest.main()
