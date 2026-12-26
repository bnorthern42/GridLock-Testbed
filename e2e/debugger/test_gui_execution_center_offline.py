"""Offline unit tests for e2e/test_gui_execution_center.py (no live display
required).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.debugger.test_gui_execution_center import (  # noqa: E402
    audit_ecc_dialog_controls,
    classify_ecc_control,
    format_ecc_coverage_report,
    parse_gdb_breakpoint_enabled,
    parse_gdb_signal_disposition,
    parse_per_rank_pc,
    parse_timepoint_elapsed_metrics,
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
        self._states = _MockStateSet(states if states is not None else ["enabled", "showing", "visible"])

    def getRoleName(self) -> str:
        return self._role

    def getState(self) -> _MockStateSet:
        return self._states

    @property
    def childCount(self) -> int:
        return len(self._children)

    def __len__(self) -> int:
        return len(self._children)

    def __getitem__(self, idx: int) -> _MockNode:
        return self._children[idx]


class TestGuiExecutionCenterOffline(unittest.TestCase):
    """Covers ECC control classification, dialog control auditing, and coverage
    table formatting.
    """

    def test_classify_ecc_control_separates_safe_and_destructive(self) -> None:
        for role, name in (
            ("text", "Filter event points"),
            ("check box", "Enabled"),
            ("spin button", "Timeout"),
            ("page tab", "Conditions"),
            ("combo box", "All MPI ranks (lockstep)"),
            ("table", ""),
            ("button", "Breakpoints"),
            ("button", "Groups & Presets"),
        ):
            is_safe, reason = classify_ecc_control(role, name)
            self.assertTrue(is_safe, f"Expected ({role}, {name!r}) to be safe, got skip reason: {reason}")
            self.assertEqual(reason, "")

        for role, name in (
            ("button", "Kill"),
            ("button", "Delete Selected"),
            ("button", "Reset Stats"),
            ("button", "Clear All"),
            ("button", "Abort"),
            ("button", "Browse..."),
            ("button", "Close EXECUTION CONTROL CENTER"),
            ("button", "Redock Execution Control Center"),
        ):
            is_safe, reason = classify_ecc_control(role, name)
            self.assertFalse(is_safe, f"Expected ({role}, {name!r}) to be skipped")
            self.assertTrue(reason, f"Expected non-empty skip reason for ({role}, {name!r})")

    def test_audit_ecc_dialog_controls_counts_and_groups_controls(self) -> None:
        dlg = _MockNode(
            "Execution Control Center",
            "frame",
            [
                _MockNode("Breakpoints", "button"),
                _MockNode("Execution Scope", "button"),
                _MockNode("General", "page tab"),
                _MockNode("Conditions", "page tab"),
                _MockNode("Filter", "text", states=["editable", "enabled", "showing", "visible"]),
                _MockNode("Enabled", "check box", states=["checkable", "checked", "enabled", "showing"]),
                _MockNode("Rank Delay", "spin button", states=["editable", "enabled", "showing"]),
                _MockNode("All MPI ranks (lockstep)", "combo box"),
                _MockNode("Events", "table"),
                _MockNode("Reset Stats", "button"),
                _MockNode("Close EXECUTION CONTROL CENTER", "button"),
            ],
        )
        audit = audit_ecc_dialog_controls(dlg)
        self.assertEqual(audit["total"], 11)
        self.assertEqual(audit["by_role"]["button"], 4)
        self.assertEqual(audit["by_role"]["page tab"], 2)
        self.assertEqual(audit["by_role"]["text"], 1)
        self.assertEqual(audit["by_role"]["check box"], 1)
        self.assertEqual(audit["by_role"]["spin button"], 1)
        self.assertEqual(audit["by_role"]["combo box"], 1)
        self.assertEqual(audit["by_role"]["table"], 1)
        self.assertEqual(len(audit["safe"]), 9)
        self.assertEqual(len(audit["skipped"]), 2)
        self.assertEqual(audit["tabs"], ["General", "Conditions"])

    def test_format_ecc_coverage_report_renders_aligned_table(self) -> None:
        rows = [
            {
                "section": "Breakpoints",
                "controls_found": 14,
                "exercised": 4,
                "skipped": 2,
                "status": "PASS",
            },
            {
                "section": "Execution Scope",
                "controls_found": 6,
                "exercised": 2,
                "skipped": 0,
                "status": "PASS",
            },
            {
                "section": "Paused MPI (2 ranks)",
                "controls_found": 47,
                "exercised": 6,
                "skipped": 4,
                "status": "PASS",
            },
        ]
        table = format_ecc_coverage_report(rows)
        for col in ("section", "controls_found", "exercised", "skipped", "status"):
            self.assertIn(col, table)
        self.assertIn("Breakpoints", table)
        self.assertIn("Execution Scope", table)
        self.assertIn("Paused MPI (2 ranks)", table)
        self.assertEqual(len(table.splitlines()), 5)

    def test_parse_gdb_signal_disposition_parses_stop_print_pass(self) -> None:
        sample = (
            "Signal        Stop\tPrint\tPass to program\tDescription\n"
            "SIGUSR1       Yes\tYes\tYes\t\tUser defined signal 1\n"
        )
        parsed = parse_gdb_signal_disposition(sample, "SIGUSR1")
        self.assertEqual(parsed, {"stop": True, "print": True, "pass": True})

        sample_no = "SIGUSR1       No\tYes\tYes\t\tUser defined signal 1\n"
        self.assertEqual(
            parse_gdb_signal_disposition(sample_no, "SIGUSR1"),
            {"stop": False, "print": True, "pass": True},
        )
        self.assertIsNone(parse_gdb_signal_disposition("No matching signal", "SIGUSR1"))

        bp_on = "1       breakpoint     keep y   0x0000000000400503 in main at mpi_halo.c:31\n"
        bp_off = "1       breakpoint     keep n   0x0000000000400503 in main at mpi_halo.c:31\n"
        self.assertIs(parse_gdb_breakpoint_enabled(bp_on, "main"), True)
        self.assertIs(parse_gdb_breakpoint_enabled(bp_off, "main"), False)
        self.assertIsNone(parse_gdb_breakpoint_enabled("No breakpoints.", "main"))

        # Multi-rank prefixed GDB console output (latest entry wins)
        prefixed_sig = (
            "[Rank 0] Signal        Stop\tPrint\tPass to program\tDescription\n"
            "[Rank 0] SIGUSR1       Yes\tYes\tNo\t\tUser defined signal 1\n"
        )
        self.assertEqual(
            parse_gdb_signal_disposition(prefixed_sig, "SIGUSR1"),
            {"stop": True, "print": True, "pass": False},
        )
        prefixed_bp = (
            "[Rank 0] 1       breakpoint     keep y   0x0000000000401200 in main at mpi_halo.c:31\n"
            "[Rank 0] 1       breakpoint     keep n   0x0000000000401200 in main at mpi_halo.c:31\n"
        )
        self.assertIs(parse_gdb_breakpoint_enabled(prefixed_bp, "main"), False)

    def test_parse_timepoint_elapsed_metrics_and_per_rank_pc(self) -> None:
        summary = "Samples: 2 \u00b7 Avg: 1.45 ms \u00b7 Min: 1.10 ms \u00b7 Max: 1.80 ms \u00b7 Skew: 24.1%"
        cells = ["0", "1.10", "1.10", "1.10", "1.10", "1", "0.42 ms", "185 us", "0.002 s"]
        parsed = parse_timepoint_elapsed_metrics(summary, cells)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["samples"], 2)
        self.assertAlmostEqual(parsed["avg_ms"], 1.45, places=3)
        self.assertAlmostEqual(parsed["min_ms"], 1.10, places=3)
        self.assertAlmostEqual(parsed["max_ms"], 1.80, places=3)
        self.assertAlmostEqual(parsed["skew_pct"], 24.1, places=2)
        self.assertEqual(len(parsed["cell_durations_ms"]), 3)
        self.assertAlmostEqual(parsed["cell_durations_ms"][0], 0.42, places=3)
        self.assertAlmostEqual(parsed["cell_durations_ms"][1], 0.185, places=4)
        self.assertAlmostEqual(parsed["cell_durations_ms"][2], 2.0, places=3)

        # Cell-only fallback when summary label has not refreshed yet
        cell_only = parse_timepoint_elapsed_metrics("No timing samples recorded yet.", ["12:00:01.000", "0", "T0 -> T1", "3.50 ms"])
        self.assertIsNotNone(cell_only)
        assert cell_only is not None
        self.assertGreaterEqual(cell_only["samples"], 1)
        self.assertAlmostEqual(cell_only["avg_ms"], 3.50, places=3)

        # Empty / zero samples must return None
        self.assertIsNone(parse_timepoint_elapsed_metrics("No timing samples recorded yet.", []))
        self.assertIsNone(parse_timepoint_elapsed_metrics("", ["Rank", "Last (ms)", "LOG"]))

        # Per-rank $pc parser returns latest hex PC for each MPI rank
        gdb_pcs = (
            "[Rank 0] $1 = 0x401200\n"
            "[Rank 1] $1 = 0x401200\n"
            "[Rank 0] $2 = 0x401218\n"
            "[Rank 1] $2 = 0x401200\n"
        )
        self.assertEqual(parse_per_rank_pc(gdb_pcs), {0: "0x401218", 1: "0x401200"})
        self.assertEqual(parse_per_rank_pc("no rank pc output"), {})


if __name__ == "__main__":
    unittest.main()
