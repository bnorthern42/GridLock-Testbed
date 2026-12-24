"""Offline unit tests for e2e/test_gui_tabs_and_views.py (no live display required)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_tabs_and_views import (  # noqa: E402
    check_bottom_category_toggles,
    check_bottom_tabs,
    check_disasm_controls,
    check_status_bar,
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


def _make_full_views_frame() -> _MockNode:
    category_strip = _MockNode(
        "",
        "filler",
        [
            _MockNode("Build", "check box"),
            _MockNode("Debug", "check box"),
            _MockNode("MPI", "check box"),
            _MockNode("Threading", "check box"),
            _MockNode("Terminal", "check box"),
            _MockNode("Git", "check box"),
            _MockNode("Docs", "check box"),
        ],
    )
    bottom_tab_list = _MockNode(
        "Find in Files",
        "page tab list",
        [
            _MockNode("Build", "page tab"),
            _MockNode("Code Diagnostics", "page tab"),
            _MockNode("Find in Files", "page tab", states=["enabled", "selected"]),
            _MockNode("Program Output", "page tab"),
            _MockNode("GDB Console", "page tab"),
            _MockNode("Memory View", "page tab"),
            _MockNode("Evaluator", "page tab"),
            _MockNode("MPI Diagnostics", "page tab"),
            _MockNode("Caliper Report", "page tab"),
            _MockNode("OpenMP Inspector", "page tab"),
            _MockNode("OS Threads  Locks", "page tab"),
            _MockNode("Package Manager", "page tab"),
            _MockNode("Terminal", "page tab"),
            _MockNode("Git", "page tab"),
            _MockNode("Reference Manual", "page tab"),
            _MockNode("Scroll Left", "button"),
            _MockNode("Scroll Right", "button"),
        ],
    )
    bottom_container = _MockNode(
        "",
        "filler",
        [
            category_strip,
            bottom_tab_list,
            _MockNode("", "filler", [_MockNode("Pop Out Find in Files", "button")]),
        ],
    )
    disasm_header = _MockNode(
        "",
        "filler",
        [
            _MockNode("DISASM", "label"),
            _MockNode("StepI", "button"),
            _MockNode("NextI", "button"),
            _MockNode("Split", "check box"),
            _MockNode("CFG (Space)", "check box"),
            _MockNode("Decompile", "check box"),
            _MockNode("×", "button"),
        ],
    )
    disasm_container = _MockNode(
        "",
        "filler",
        [
            disasm_header,
            _MockNode("Revert All Patches", "button", states=[]),
        ],
    )
    split_root = _MockNode(
        "",
        "split pane",
        [
            _MockNode("", "split pane", [disasm_container]),
            _MockNode("", "filler", [bottom_container]),
        ],
    )
    status_bar = _MockNode(
        "",
        "status bar",
        [
            _MockNode(
                "ARCH: x86_64 | MPI RANK: 0 | PC/SEEK: 0x4019b6 | STATUS: IDLE",
                "label",
            ),
            _MockNode("0 Errors  0 Warnings", "button"),
            _MockNode("GIT: main*", "label"),
        ],
    )
    return _MockNode("GridLock - gridlock-testbed", "frame", [split_root, status_bar])


class TestGuiTabsAndViewsOffline(unittest.TestCase):
    """Validates bottom category toggles, 15 bottom tabs, DISASM controls, and status bar offline."""

    def test_bottom_category_toggles_pass_and_report_missing(self) -> None:
        frame = _make_full_views_frame()
        toggles = check_bottom_category_toggles(frame)
        self.assertEqual(len(toggles), 7)
        self.assertIn("Threading", toggles)

        # Remove Docs toggle
        cat_strip = frame[0][1][0][0]
        cat_strip._children = [c for c in cat_strip._children if c.name != "Docs"]
        with self.assertRaises(AssertionError) as ctx:
            check_bottom_category_toggles(frame)
        self.assertIn("Docs", str(ctx.exception))

    def test_bottom_tabs_match_all_15_tabs_scroll_and_pop_out(self) -> None:
        frame = _make_full_views_frame()
        info = check_bottom_tabs(frame)
        self.assertEqual(len(info["tabs"]), 15)
        self.assertIn("OS Threads Locks", info["tabs"])
        self.assertIsNotNone(info["scroll_left"])
        self.assertIsNotNone(info["scroll_right"])
        self.assertIsNotNone(info["pop_out"])

        # Remove Caliper Report tab
        tab_list = frame[0][1][0][1]
        tab_list._children = [c for c in tab_list._children if c.name != "Caliper Report"]
        with self.assertRaises(AssertionError) as ctx:
            check_bottom_tabs(frame)
        self.assertIn("Caliper Report", str(ctx.exception))

    def test_disasm_controls_verify_presence_and_enabled_state(self) -> None:
        frame = _make_full_views_frame()
        controls = check_disasm_controls(frame)
        self.assertIn("DISASM", controls)
        self.assertIn("CFG (Space)", controls)
        self.assertIn("Decompile", controls)
        self.assertIn("Revert All Patches", controls)

        # Remove Decompile check box
        disasm_hdr = frame[0][0][0][0]
        disasm_hdr._children = [c for c in disasm_hdr._children if c.name != "Decompile"]
        with self.assertRaises(AssertionError) as ctx:
            check_disasm_controls(frame)
        self.assertIn("Decompile", str(ctx.exception))

    def test_status_bar_matches_telemetry_diagnostics_and_git_regexes(self) -> None:
        frame = _make_full_views_frame()
        sb = check_status_bar(frame)
        self.assertIn("telemetry", sb)
        self.assertIn("diagnostics", sb)
        self.assertIn("git", sb)

        # Remove GIT label
        status_bar = frame[1]
        status_bar._children = [c for c in status_bar._children if not c.name.startswith("GIT:")]
        with self.assertRaises(AssertionError) as ctx:
            check_status_bar(frame)
        self.assertIn("GIT:", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
