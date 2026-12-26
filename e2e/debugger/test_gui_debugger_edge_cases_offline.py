#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_debugger_edge_cases.py.

Verifies bulk breakpoint generation, hex instruction pointer change assertions,
and direct-child gdb/lldb-dap PID discovery without launching a live display.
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

from e2e.debugger.test_gui_debugger_edge_cases import (  # noqa: E402
    compute_disasm_row_click_y,
    count_breakpoints_dock_rows_for_location,
    count_gdb_breakpoints_for_location,
    find_child_debugger_pids,
    generate_bulk_breakpoints_list,
    gutter_remove_menu_step,
    open_x11_popup_menu_with_retry,
    verify_ip_changed,
)


class DebuggerEdgeCasesOfflineTests(unittest.TestCase):
    def test_generate_bulk_breakpoints_list_produces_unique_entries(self) -> None:
        bps = generate_bulk_breakpoints_list(count=250)
        self.assertEqual(len(bps), 250)
        self.assertEqual(len(set(bps)), 250)
        self.assertTrue(all(isinstance(b, str) and b.strip() for b in bps))

        bps_custom = generate_bulk_breakpoints_list(count=10, prefix="c/c17/main.c:")
        self.assertEqual(len(bps_custom), 10)
        self.assertTrue(all(b.startswith("c/c17/main.c:") for b in bps_custom))

    def test_verify_ip_changed_checks_valid_hex_progression(self) -> None:
        self.assertTrue(verify_ip_changed("0x401120", "0x401128"))
        self.assertTrue(verify_ip_changed("0x00005555555551a0", "0x00005555555551b4"))

        with self.assertRaises(AssertionError):
            verify_ip_changed("0x401120", "0x401120")

        with self.assertRaises(AssertionError):
            verify_ip_changed("not_hex", "0x401128")

        with self.assertRaises(AssertionError):
            verify_ip_changed("0x401120", "")

    def test_find_child_debugger_pids_finds_only_direct_children_and_descendants(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_proc_mock_") as td:
            proc_root = Path(td)

            def _make_proc(
                pid: int,
                ppid: int,
                comm: str,
                cmdline: str,
            ) -> None:
                pdir = proc_root / str(pid)
                pdir.mkdir(parents=True, exist_ok=True)
                (pdir / "stat").write_text(f"{pid} ({comm}) S {ppid} 1 1 0 -1 0\n", encoding="utf-8")
                (pdir / "cmdline").write_bytes(cmdline.replace(" ", "\x00").encode("utf-8") + b"\x00")

            # Parent GridLock process (PID 1000)
            _make_proc(1000, 1, "gridlock", "gridlock /tmp/ws")
            # Direct child gdb (MUST match)
            _make_proc(1001, 1000, "gdb", "/usr/bin/gdb --interpreter=mi3")
            # Direct child lldb-dap (MUST match)
            _make_proc(1002, 1000, "lldb-dap", "/usr/bin/lldb-dap")
            # Direct child clangd (NOT a debugger -> must NOT match)
            _make_proc(1003, 1000, "clangd", "/usr/bin/clangd")
            # Unrelated gdb owned by PID 9999 (must NOT match!)
            _make_proc(2001, 9999, "gdb", "/usr/bin/gdb --interpreter=mi3")
            # Grandchild gdb under wrapper PID 1004 (direct_only=False matches,
            # direct_only=True skips)
            _make_proc(1004, 1000, "sh", "/bin/sh -c gdb")
            _make_proc(1005, 1004, "gdb", "/usr/bin/gdb --interpreter=mi3")

            direct = find_child_debugger_pids(1000, proc_root=proc_root, direct_only=True)
            self.assertEqual(direct, [1001, 1002])

            subtree = find_child_debugger_pids(1000, proc_root=proc_root, direct_only=False)
            self.assertEqual(subtree, [1001, 1002, 1005])

    def test_gutter_remove_menu_step_and_breakpoint_row_counters(self) -> None:
        self.assertEqual(gutter_remove_menu_step(is_logpoint=False), 4)
        self.assertEqual(gutter_remove_menu_step(is_logpoint=True), 5)

        cells = [
            "[fn] main",
            "All",
            "main.c:64",
            "All",
            "main.c:640",
            "All",
            '[log] main.c:63 -> "LP_STEP={step}"',
            "All",
        ]
        self.assertEqual(count_breakpoints_dock_rows_for_location(cells, "main.c", 64), 1)
        self.assertEqual(count_breakpoints_dock_rows_for_location(cells, "main.c", 63), 1)
        self.assertEqual(count_breakpoints_dock_rows_for_location(cells, "main.c", 62), 0)
        self.assertEqual(
            count_breakpoints_dock_rows_for_location(cells + ["main.c:64", "All"], "main.c", 64),
            2,
        )

        gdb_single = (
            "Num     Type           Disp Enb Address            What\n"
            "1       breakpoint     keep y   0x000000000040050c in main at c/c17/main.c:33\n"
            "2       breakpoint     keep y   0x00000000004007cb in main at c/c17/main.c:62\n"
            "\tstop only if step == 2\n"
        )
        self.assertEqual(count_gdb_breakpoints_for_location(gdb_single, "main.c", 62), 1)
        self.assertEqual(count_gdb_breakpoints_for_location(gdb_single, "main.c", 64), 0)

        gdb_dup = (
            gdb_single
            + "3       breakpoint     keep y   0x00000000004007cb in main at c/c17/main.c:62\n"
        )
        self.assertEqual(count_gdb_breakpoints_for_location(gdb_dup, "main.c", 62), 2)

    def test_open_x11_popup_menu_with_retry_recovers_and_fails_loudly(self) -> None:
        # Case 1: First right-click produces no popup; second attempt opens
        # popup window "202"
        clock = [0.0]
        clicks = [0]

        def _fake_monotonic() -> float:
            return clock[0]

        def _fake_sleep(dt: float) -> None:
            clock[0] += dt

        def _fake_click() -> None:
            clicks[0] += 1

        def _fake_list_wins() -> list[str]:
            if clicks[0] >= 2:
                return ["100", "202"]
            return ["100"]

        opened = open_x11_popup_menu_with_retry(
            _fake_list_wins,
            _fake_click,
            description="disasm menu",
            max_attempts=3,
            poll_timeout=0.2,
            poll_interval=0.05,
            retry_delay=0.05,
            sleep_fn=_fake_sleep,
            monotonic_fn=_fake_monotonic,
        )
        self.assertEqual(opened, {"202"})
        self.assertEqual(clicks[0], 2)

        # Case 2: Exhausted retries must raise AssertionError with explicit
        # diagnostic message
        clicks_fail = [0]
        clock_fail = [0.0]

        with self.assertRaises(AssertionError) as ctx:
            open_x11_popup_menu_with_retry(
                lambda: ["100"],
                lambda: clicks_fail.__setitem__(0, clicks_fail[0] + 1),
                description="DisassemblyTextEdit menu",
                max_attempts=3,
                poll_timeout=0.1,
                poll_interval=0.05,
                retry_delay=0.05,
                sleep_fn=lambda dt: clock_fail.__setitem__(0, clock_fail[0] + dt),
                monotonic_fn=lambda: clock_fail[0],
            )
        self.assertEqual(clicks_fail[0], 3)
        self.assertIn("DisassemblyTextEdit menu", str(ctx.exception))
        self.assertIn("3 attempt(s)", str(ctx.exception))

    def test_compute_disasm_row_click_y_validates_scroll_and_viewport_bounds(self) -> None:
        # Line 5 with scroll_value=4, line_height=17 inside node_y=700..1100 ->
        # 700 + 1*17 + 8 = 725
        self.assertEqual(compute_disasm_row_click_y(700, 400, 5, 4, 17), 725)
        self.assertEqual(compute_disasm_row_click_y(700, 400, 4, 4, 17), 708)

        # Target line scrolled above first visible block must raise
        # AssertionError
        with self.assertRaises(AssertionError):
            compute_disasm_row_click_y(700, 400, 3, 4, 17)

        # Target line below viewport bottom must raise AssertionError
        with self.assertRaises(AssertionError):
            compute_disasm_row_click_y(700, 100, 20, 4, 17)

        # Invalid degenerate extents must raise AssertionError
        with self.assertRaises(AssertionError):
            compute_disasm_row_click_y(700, 0, 5, 4, 17)


if __name__ == "__main__":
    unittest.main()
