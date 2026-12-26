"""Offline unit tests for e2e/test_gui_hpc_execution.py (no live display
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

from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    parse_disasm_address_header,
    verify_call_stack_has_frame,
    verify_registers_populated,
    verify_target_present,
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


class TestGuiHpcExecutionOffline(unittest.TestCase):
    """Validates DISASM, Registers, Call Stack, and target-list helpers offline."""

    def test_parse_disasm_address_header_extracts_hex_and_rejects_missing(self) -> None:
        frame = _MockNode(
            "GridLock",
            "frame",
            [
                _MockNode(
                    "",
                    "split pane",
                    [
                        _MockNode("DISASM", "label"),
                        _MockNode("sym.main @ 0x40054e", "label"),
                    ],
                )
            ],
        )
        addr = parse_disasm_address_header(frame)
        self.assertEqual(addr, "0x40054e")

        empty_frame = _MockNode("GridLock", "frame", [_MockNode("DISASM", "label")])
        with self.assertRaises(AssertionError):
            parse_disasm_address_header(empty_frame)

    def test_verify_registers_populated_passes_with_arch_regs_and_hex_and_fails_empty(self) -> None:
        reg_panel = _MockNode(
            "Registers",
            "panel",
            [
                _MockNode("rax", "table cell"),
                _MockNode("0x0000000000000000", "table cell"),
                _MockNode("rip", "table cell"),
                _MockNode("0x000000000040054e", "table cell"),
                _MockNode("rsp", "table cell"),
                _MockNode("0x00007fffffff9e00", "table cell"),
            ],
        )
        frame = _MockNode("GridLock", "frame", [reg_panel])
        found = verify_registers_populated(frame)
        self.assertGreaterEqual(found["hex_count"], 3)
        self.assertIn("rip", found["arch_regs"])

        empty_panel = _MockNode("Registers", "panel", [_MockNode("No registers", "label")])
        with self.assertRaises(AssertionError):
            verify_registers_populated(_MockNode("GridLock", "frame", [empty_panel]))

    def test_verify_call_stack_has_frame_matches_main_and_rejects_empty(self) -> None:
        cs_table = _MockNode(
            "Call stack frames",
            "table",
            [
                _MockNode("Function", "table column header"),
                _MockNode("▶ #0", "table cell"),
                _MockNode("main", "table cell"),
                _MockNode("mpi_halo.c:31", "table cell"),
                _MockNode("0x0040054e", "table cell"),
            ],
        )
        cs_panel = _MockNode("Call Stack", "panel", [cs_table])
        frame = _MockNode("GridLock", "frame", [cs_panel])
        matched = verify_call_stack_has_frame(frame, "main")
        self.assertIn("main", matched)

        empty_cs = _MockNode("Call Stack", "panel", [_MockNode("Call stack frames", "table", [])])
        with self.assertRaises(AssertionError):
            verify_call_stack_has_frame(_MockNode("GridLock", "frame", [empty_cs]), "main")

    def test_verify_target_present_finds_hpc_targets_and_reports_missing(self) -> None:
        target_combo = _MockNode(
            "asm_host_demo (build/bin)",
            "combo box",
            [
                _MockNode(
                    "",
                    "list",
                    [
                        _MockNode("asm_host_demo (build/bin)", "list item"),
                        _MockNode("hpc_c_omp_parallel (build/bin)", "list item"),
                        _MockNode("hpc_c_mpi_halo (build/bin)", "list item"),
                    ],
                )
            ],
        )
        toolbar = _MockNode("Main Toolbar", "tool bar", [target_combo])
        frame = _MockNode("GridLock", "frame", [toolbar])

        omp = verify_target_present(frame, "hpc_c_omp_parallel (build/bin)")
        mpi = verify_target_present(frame, "hpc_c_mpi_halo (build/bin)")
        self.assertEqual(omp.name, "hpc_c_omp_parallel (build/bin)")
        self.assertEqual(mpi.name, "hpc_c_mpi_halo (build/bin)")

        with self.assertRaises(AssertionError) as ctx:
            verify_target_present(frame, "nonexistent_target (build/bin)")
        self.assertIn("nonexistent_target (build/bin)", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
