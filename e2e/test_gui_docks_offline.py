"""Offline unit tests for e2e/test_gui_docks.py (no live display required)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_docks import (  # noqa: E402
    check_breakpoints_dock,
    check_call_stack_dock,
    check_dock_headers,
    check_floating_dock_window,
    check_project_files_dock,
    check_variables_dock,
    check_watch_dock,
    extract_table_rows,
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


def _make_header_nodes(label: str, pop_out: str, close: str) -> list[_MockNode]:
    return [
        _MockNode(pop_out, "button"),
        _MockNode(label, "label"),
        _MockNode(close, "button"),
    ]


def _make_full_docks_frame() -> _MockNode:
    project_panel = _MockNode(
        "Project / Files",
        "panel",
        [
            _MockNode("Files", "check box", states=["enabled", "checked"]),
            _MockNode("Symbols", "check box"),
            _MockNode("Strings", "check box"),
            _MockNode("Filter project files", "text"),
            _MockNode("Project file tree", "tree"),
            _MockNode("Binary symbols", "table"),
            _MockNode("Binary strings", "table"),
            *_make_header_nodes("PROJECT / FILES", "Pop Out Project / Files", "Close PROJECT / FILES"),
        ],
    )
    registers_panel = _MockNode(
        "Registers",
        "panel",
        _make_header_nodes("REGISTERS", "Pop Out Registers", "Close REGISTERS"),
    )
    watch_panel = _MockNode(
        "Watch",
        "panel",
        [
            _MockNode("Watch expression", "text"),
            _MockNode("+ Watch", "button"),
            _MockNode("All (MPI_COMM_WORLD)", "combo box"),
            _MockNode("Write", "combo box"),
            _MockNode("+ Watchpoint", "button"),
            _MockNode("Watch expressions", "table"),
            *_make_header_nodes("WATCH", "Pop Out Watch", "Close WATCH"),
        ],
    )
    symbols_panel = _MockNode(
        "Symbols",
        "panel",
        _make_header_nodes("SYMBOLS / STRINGS", "Pop Out Symbols / Strings", "Close SYMBOLS / STRINGS"),
    )
    server_rack_panel = _MockNode(
        "Server Rack",
        "panel",
        _make_header_nodes("SERVER RACK", "Pop Out Server Rack", "Close SERVER RACK"),
    )
    plugin_reports_panel = _MockNode(
        "Plugin Reports",
        "panel",
        _make_header_nodes("PLUGIN REPORTS", "Pop Out Plugin Reports", "Close PLUGIN REPORTS"),
    )
    variables_panel = _MockNode(
        "Variables",
        "panel",
        [
            _MockNode("Scope:", "label"),
            _MockNode("Rank 0 (Master)", "combo box"),
            _MockNode("Filter variables", "text"),
            _MockNode(
                "Local variables",
                "tree",
                [
                    _MockNode("Name", "table column header"),
                    _MockNode("Value", "table column header"),
                    _MockNode("Type", "table column header"),
                ],
            ),
            *_make_header_nodes("VARIABLES", "Pop Out Variables", "Close VARIABLES"),
        ],
    )
    breakpoints_panel = _MockNode(
        "Breakpoints",
        "panel",
        [
            _MockNode("Function breakpoint symbol", "text"),
            _MockNode("+ Add", "button"),
            _MockNode(
                "Breakpoints list",
                "tree",
                [
                    _MockNode("Breakpoint", "table column header"),
                    _MockNode("Scope", "table column header"),
                ],
            ),
            *_make_header_nodes("BREAKPOINTS", "Pop Out Breakpoints", "Close BREAKPOINTS"),
        ],
    )
    call_stack_panel = _MockNode(
        "Call Stack",
        "panel",
        [
            _MockNode("Thread:", "label"),
            _MockNode("Thread #1 [idle]", "combo box"),
            _MockNode("Single-rank call stack mode", "check box", states=["enabled", "checked"]),
            _MockNode("Merged parallel call stack mode", "check box"),
            _MockNode("Group merged stack frames by symbol only", "check box"),
            _MockNode("Hide internal OpenMP runtime frames", "check box"),
            _MockNode("Call stack frames", "table"),
            _MockNode("Merged parallel call stack tree", "tree"),
            *_make_header_nodes("CALL STACK", "Pop Out Call Stack", "Close CALL STACK"),
        ],
    )
    return _MockNode(
        "GridLock - gridlock-testbed",
        "frame",
        [
            project_panel,
            registers_panel,
            watch_panel,
            symbols_panel,
            server_rack_panel,
            plugin_reports_panel,
            variables_panel,
            breakpoints_panel,
            call_stack_panel,
        ],
    )


class TestGuiDocksOffline(unittest.TestCase):
    """Validates dock-level AT-SPI2 verification helpers offline."""

    def test_project_files_dock_passes_and_reports_missing_control(self) -> None:
        frame = _make_full_docks_frame()
        found = check_project_files_dock(frame)
        self.assertIn("Project file tree", found)
        self.assertIn("Binary symbols", found)
        self.assertIn("Binary strings", found)

        # Remove Binary strings table
        frame[0]._children = [c for c in frame[0]._children if c.name != "Binary strings"]
        with self.assertRaises(AssertionError) as ctx:
            check_project_files_dock(frame)
        self.assertIn("Binary strings", str(ctx.exception))

    def test_variables_dock_checks_scope_filter_and_tree_columns(self) -> None:
        frame = _make_full_docks_frame()
        found = check_variables_dock(frame)
        self.assertIn("Filter variables", found)
        self.assertIn("Local variables", found)

        # Remove Type column header
        vars_tree = found["Local variables"]
        vars_tree._children = [c for c in vars_tree._children if c.name != "Type"]
        with self.assertRaises(AssertionError) as ctx:
            check_variables_dock(frame)
        self.assertIn("Type", str(ctx.exception))

    def test_watch_dock_checks_inputs_buttons_and_table(self) -> None:
        frame = _make_full_docks_frame()
        found = check_watch_dock(frame)
        self.assertIn("Watch expression", found)
        self.assertIn("+ Watch", found)
        self.assertIn("+ Watchpoint", found)
        self.assertIn("Watch expressions", found)

        frame[2]._children = [c for c in frame[2]._children if c.name != "+ Watchpoint"]
        with self.assertRaises(AssertionError) as ctx:
            check_watch_dock(frame)
        self.assertIn("+ Watchpoint", str(ctx.exception))

    def test_breakpoints_dock_checks_input_button_and_columns(self) -> None:
        frame = _make_full_docks_frame()
        found = check_breakpoints_dock(frame)
        self.assertIn("Function breakpoint symbol", found)
        self.assertIn("+ Add", found)
        self.assertIn("Breakpoints list", found)

        bp_tree = found["Breakpoints list"]
        bp_tree._children = [c for c in bp_tree._children if c.name != "Scope"]
        with self.assertRaises(AssertionError) as ctx:
            check_breakpoints_dock(frame)
        self.assertIn("Scope", str(ctx.exception))

    def test_call_stack_dock_checks_thread_modes_table_and_tree(self) -> None:
        frame = _make_full_docks_frame()
        found = check_call_stack_dock(frame)
        self.assertIn("Single-rank call stack mode", found)
        self.assertIn("Merged parallel call stack mode", found)
        self.assertIn("Call stack frames", found)
        self.assertIn("Merged parallel call stack tree", found)

        frame[8]._children = [c for c in frame[8]._children if c.name != "Call stack frames"]
        with self.assertRaises(AssertionError) as ctx:
            check_call_stack_dock(frame)
        self.assertIn("Call stack frames", str(ctx.exception))

    def test_dock_headers_verify_pop_out_and_close_enabled(self) -> None:
        frame = _make_full_docks_frame()
        headers = check_dock_headers(frame)
        self.assertEqual(len(headers), 9)
        self.assertIn("SERVER RACK", headers)

        # Disable Pop Out Server Rack
        for c in frame[4]._children:
            if c.name == "Pop Out Server Rack":
                c._states = _MockStateSet([])
        with self.assertRaises(AssertionError) as ctx:
            check_dock_headers(frame)
        self.assertIn("Pop Out Server Rack", str(ctx.exception))

    def test_extract_table_rows_and_floating_dock_detection(self) -> None:
        tbl = _MockNode(
            "Binary symbols",
            "table",
            [
                _MockNode("SYMBOL", "table column header"),
                _MockNode("ADDRESS", "table column header"),
                _MockNode("SIZE", "table column header"),
                _MockNode("1", "table row header"),
                _MockNode("main", "table cell"),
                _MockNode("0x00400503", "table cell"),
                _MockNode("64", "table cell"),
                _MockNode("2", "table row header"),
                _MockNode("helper_fn", "table cell"),
                _MockNode("0x00400580", "table cell"),
                _MockNode("32", "table cell"),
            ],
        )
        rows = extract_table_rows(tbl, columns=3)
        self.assertEqual(
            rows,
            [
                ("main", "0x00400503", "64"),
                ("helper_fn", "0x00400580", "32"),
            ],
        )

        main_frame = _MockNode("GridLock - gridlock-testbed", "frame", [])
        floating_watch = _MockNode("Watch", "frame", [])
        app = _MockNode("gridlock", "application", [main_frame, floating_watch])
        found_float = check_floating_dock_window(app, main_frame, "Watch")
        self.assertIs(found_float, floating_watch)
        self.assertIsNone(check_floating_dock_window(app, main_frame, "Registers"))


if __name__ == "__main__":
    unittest.main()
