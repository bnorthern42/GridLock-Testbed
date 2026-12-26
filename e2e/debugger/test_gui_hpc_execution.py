"""Live pyatspi GUI tests for real OpenMP & MPI execution, DISASM, Registers, Call
Stack, and Watch.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


HEX_ADDR_RE = re.compile(r"0x[0-9a-fA-F]+")
ARCH_REG_NAMES: frozenset[str] = frozenset(
    {
        "rax",
        "rbx",
        "rcx",
        "rdx",
        "rsi",
        "rdi",
        "rbp",
        "rsp",
        "rip",
        "x0",
        "x1",
        "sp",
        "pc",
        "lr",
    }
)


def parse_disasm_address_header(frame: Any) -> str:
    """Extract a valid 0x... address from DISASM / address-space labels in frame."""
    for lbl in find_all(frame, role="label", max_depth=8):
        text = _safe_node_name(lbl)
        if not text:
            continue
        if "@" in text or ".text" in text or "PC/SEEK:" in text:
            m = HEX_ADDR_RE.search(text)
            if m:
                return m.group(0)
    raise AssertionError("No DISASM symbol/address header containing a 0x... address was found")


def verify_registers_populated(frame: Any) -> dict[str, Any]:
    """Verify Registers dock exposes architecture register names and 0x... hex
    values.
    """
    reg_panel = find_first(frame, role="panel", name="Registers", max_depth=3)
    if reg_panel is None:
        raise AssertionError("Registers dock panel not found")

    cells = [_safe_node_name(c).strip() for c in find_all(reg_panel, role="table cell", max_depth=6)]
    non_empty = [c for c in cells if c]
    if not non_empty:
        raise AssertionError("Registers dock has zero populated table cells")

    arch_regs = sorted({c.lower() for c in non_empty if c.lower() in ARCH_REG_NAMES})
    # Also accept ABI entry cells mentioning ($rdi)/($rsi)/($rdx)/($rcx) if GP
    # table is scrolled
    if not arch_regs:
        arch_regs = sorted(
            {
                reg
                for c in non_empty
                for reg in ARCH_REG_NAMES
                if f"(${reg})" in c.lower()
            }
        )
    hex_values = [c for c in non_empty if HEX_ADDR_RE.search(c)]

    if not arch_regs:
        raise AssertionError(f"Registers dock missing architecture register names (sample: {non_empty[:12]})")
    if not hex_values:
        raise AssertionError(f"Registers dock missing 0x... hex values (sample: {non_empty[:12]})")

    return {
        "cell_count": len(non_empty),
        "arch_regs": arch_regs,
        "hex_count": len(hex_values),
    }


def verify_call_stack_has_frame(frame: Any, symbol: str = "main") -> list[str]:
    """Verify Call stack frames table contains at least one cell referencing
    symbol.
    """
    cs_panel = find_first(frame, role="panel", name="Call Stack", max_depth=3)
    if cs_panel is None:
        raise AssertionError("Call Stack dock panel not found")

    cs_table = find_first(cs_panel, role="table", name="Call stack frames", max_depth=6)
    if cs_table is None:
        raise AssertionError("Call stack frames table not found")

    cells = [_safe_node_name(c).strip() for c in find_all(cs_table, role="table cell", max_depth=4)]
    non_empty = [c for c in cells if c]
    if not any(symbol in c for c in non_empty):
        raise AssertionError(
            f"Call stack frames table does not reference '{symbol}' (seen cells: {non_empty[:12]})"
        )
    return non_empty


def verify_target_present(frame: Any, target_label: str) -> Any:
    """Locate target_label among the list items of the Main Toolbar target combo
    box.
    """
    toolbar = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if toolbar is None:
        raise AssertionError("Main Toolbar not found")

    combos = find_all(toolbar, role="combo box", max_depth=2)
    target_combo = next(
        (c for c in combos if _safe_node_name(c) not in ("Default Config", "All Ranks", "")),
        None,
    )
    if target_combo is None:
        raise AssertionError("Main Toolbar target combo box not found")

    items = find_all(target_combo, role="list item", max_depth=4)
    hit = next((it for it in items if _safe_node_name(it) == target_label), None)
    if hit is None:
        sample = [_safe_node_name(it) for it in items[:20]]
        raise AssertionError(f"Target '{target_label}' not found in target combo box (sample: {sample})")
    return hit


def _read_text_widget(node: Any, max_chars: int = 4000) -> str:
    try:
        ti = node.queryText()
        count = int(getattr(ti, "characterCount", 0))
        if count <= 0:
            return ""
        return str(ti.getText(0, min(count, max_chars)) or "")
    except Exception:
        return ""


def _add_function_breakpoint(frame: Any, symbol: str) -> Any:
    bp_panel = find_first(frame, role="panel", name="Breakpoints", max_depth=3)
    if bp_panel is None:
        raise AssertionError("Breakpoints dock panel not found")
    bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
    bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
    bp_tree = find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
    if bp_edit is None or bp_add is None or bp_tree is None:
        raise AssertionError("Breakpoints dock missing input, + Add button, or list tree")

    set_text(bp_edit, symbol)
    invoke_action(bp_add, "Press")
    wait_for(
        lambda: any(symbol in _safe_node_name(c) for c in find_all(bp_tree, role="table cell", max_depth=4)),
        timeout=5.0,
        interval=0.1,
        description=f"breakpoint '{symbol}' in Breakpoints list",
    )
    return bp_tree


def _stop_session_if_active(frame: Any) -> None:
    tb = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if tb is None:
        return
    stop_btn = find_first(tb, role="button", name="Stop Session", max_depth=2)
    if stop_btn is not None and is_enabled(stop_btn):
        try:
            invoke_action(stop_btn)
            wait_for(
                lambda: not is_enabled(stop_btn),
                timeout=6.0,
                interval=0.1,
                description="Stop Session disabled after stop",
            )
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    omp_bin = REPO_ROOT / "build" / "bin" / "hpc_c_omp_parallel"
    mpi_bin = REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo"
    if not omp_bin.is_file() or not mpi_bin.is_file():
        return False, f"Compiled HPC fixtures missing ({omp_bin}, {mpi_bin})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiHpcExecutionLive(unittest.TestCase):
    """Live AT-SPI2 end-to-end debugging tests for OpenMP and MPI fixtures in
    GridLock.
    """

    def test_01_workspace_target_combo_lists_hpc_fixtures(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-hpc-combo-cfg-") as cfg_dir:
            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=REPO_ROOT,
                extra_args=["--config-dir", cfg_dir],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                verify_target_present(session.frame, "hpc_c_omp_parallel (build/bin)")
                verify_target_present(session.frame, "hpc_c_mpi_halo (build/bin)")

    def test_02_openmp_breakpoint_stepping_disasm_and_registers(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="gridlock-hpc-omp-")
        self.addCleanup(tmp.cleanup)
        cfg_dir = Path(tmp.name) / "cfg"
        ws_dir = Path(tmp.name) / "ws"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        ws_dir.mkdir(parents=True, exist_ok=True)
        iso_omp = ws_dir / "hpc_c_omp_parallel"
        shutil.copy2((REPO_ROOT / "build" / "bin" / "hpc_c_omp_parallel").resolve(), iso_omp)
        with GridLockSession(
            gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
            workspace=ws_dir,
            target=iso_omp,
            extra_args=["--config-dir", str(cfg_dir)],
            timeout=15.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        ) as session:
            try:
                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                self.assertIsNotNone(spin)
                self.assertEqual(set_spin_value(spin, 1), 1.0)

                _add_function_breakpoint(session.frame, "main")

                run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                step_into = find_first(tb, role="push button menu", name="Step Into", max_depth=2)
                if step_into is None:
                    step_into = next(
                        (
                            n
                            for n in find_all(tb, role="push button menu", max_depth=2)
                            if find_first(n, role="menu item", name="Step Instruction (stepi)", max_depth=4)
                            is not None
                        ),
                        None,
                    )
                self.assertIsNotNone(run_btn)
                self.assertIsNotNone(step_over)
                self.assertIsNotNone(step_into)

                invoke_action(run_btn)

                # Wait until Call Stack shows main and Step Over is enabled
                wait_for(
                    lambda: is_enabled(step_over) and verify_call_stack_has_frame(session.frame, "main"),
                    timeout=15.0,
                    interval=0.25,
                    description="OpenMP execution paused at main",
                )

                # Switch to DEBUG perspective to verify Registers + DISASM +
                # CFG/Decompile
                dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2)
                self.assertIsNotNone(dbg_btn)
                invoke_action(dbg_btn, "Press")
                wait_for(lambda: is_checked(dbg_btn), timeout=3.0, interval=0.05, description="DEBUG active")

                reg_info = wait_for(
                    lambda: verify_registers_populated(session.frame),
                    timeout=6.0,
                    interval=0.2,
                    description="Registers dock populated",
                )
                self.assertGreaterEqual(reg_info["hex_count"], 1)

                addr = parse_disasm_address_header(session.frame)
                self.assertRegex(addr, HEX_ADDR_RE)

                # Toggle CFG (Space) and Decompile and verify non-empty
                # content, then restore
                for toggle_name in ("CFG (Space)", "Decompile"):
                    chk = find_first(session.frame, role="check box", name=toggle_name, max_depth=8)
                    self.assertIsNotNone(chk)
                    before = is_checked(chk)
                    invoke_action(chk, "Press")
                    wait_for(
                        lambda c=chk, b=before: is_checked(c) != b,
                        timeout=3.0,
                        interval=0.05,
                        description=f"{toggle_name} toggled",
                    )
                    if toggle_name == "Decompile":
                        split_root = find_first(session.frame, role="split pane", max_depth=3) or session.frame
                        wait_for(
                            lambda sr=split_root: any(
                                len(_read_text_widget(t, 400).strip()) > 0
                                for t in find_all(sr, role="text", max_depth=8)
                            ),
                            timeout=3.0,
                            interval=0.1,
                            description="Decompile non-empty text",
                        )
                    invoke_action(chk, "Press")
                    wait_for(
                        lambda c=chk, b=before: is_checked(c) == b,
                        timeout=3.0,
                        interval=0.05,
                        description=f"{toggle_name} restored",
                    )

                # Exercise Step Over, Step Instruction (stepi), and Step Over
                # Instruction (nexti) with live $pc checks
                from e2e.debugger.test_gui_debugger_edge_cases import _read_live_pc_hex, verify_ip_changed

                pc_before_over = _read_live_pc_hex(session.frame)
                self.assertRegex(pc_before_over, HEX_ADDR_RE)

                invoke_action(step_over)
                time.sleep(0.35)
                wait_for(
                    lambda: is_enabled(step_over),
                    timeout=8.0,
                    interval=0.1,
                    description="Step Over completed (paused)",
                )
                pc_after_over = _read_live_pc_hex(session.frame)
                verify_ip_changed(pc_before_over, pc_after_over)

                stepi = find_first(step_into, role="menu item", name="Step Instruction (stepi)", max_depth=4)
                nexti = find_first(
                    step_into, role="menu item", name_regex=r"^Step Over Instruction \(nexti\)", max_depth=4
                )
                self.assertIsNotNone(stepi)
                self.assertIsNotNone(nexti)

                invoke_action(stepi)
                time.sleep(0.35)
                wait_for(
                    lambda: is_enabled(step_over),
                    timeout=8.0,
                    interval=0.1,
                    description="stepi completed (paused)",
                )
                pc_after_stepi = _read_live_pc_hex(session.frame)
                verify_ip_changed(pc_after_over, pc_after_stepi)

                invoke_action(nexti)
                time.sleep(0.35)
                wait_for(
                    lambda: is_enabled(step_over),
                    timeout=8.0,
                    interval=0.1,
                    description="nexti completed (paused)",
                )
                pc_after_nexti = _read_live_pc_hex(session.frame)
                verify_ip_changed(pc_after_stepi, pc_after_nexti)
            finally:
                _stop_session_if_active(session.frame)

    def test_03_mpi_two_rank_merged_stack_watch_and_program_output(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="gridlock-hpc-mpi-")
        self.addCleanup(tmp.cleanup)
        cfg_dir = Path(tmp.name) / "cfg"
        ws_dir = Path(tmp.name) / "ws"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        ws_dir.mkdir(parents=True, exist_ok=True)
        iso_mpi = ws_dir / "hpc_c_mpi_halo"
        shutil.copy2((REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo").resolve(), iso_mpi)
        with GridLockSession(
            gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
            workspace=ws_dir,
            target=iso_mpi,
            extra_args=["--ranks", "2", "--config-dir", str(cfg_dir)],
            timeout=15.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        ) as session:
            try:
                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                self.assertIsNotNone(spin)
                self.assertEqual(float(spin.queryValue().currentValue), 2.0)

                _add_function_breakpoint(session.frame, "main")

                # Add watch expression 'argc'
                watch_panel = find_first(session.frame, role="panel", name="Watch", max_depth=3)
                self.assertIsNotNone(watch_panel)
                watch_edit = find_first(watch_panel, role="text", name="Watch expression", max_depth=6)
                add_watch_btn = find_first(watch_panel, role="button", name="+ Watch", max_depth=6)
                watch_table = find_first(watch_panel, role="table", name="Watch expressions", max_depth=6)
                self.assertIsNotNone(watch_edit)
                self.assertIsNotNone(add_watch_btn)
                self.assertIsNotNone(watch_table)
                set_text(watch_edit, "argc")
                invoke_action(add_watch_btn, "Press")
                wait_for(
                    lambda: any(
                        "argc" in _safe_node_name(n)
                        for n in find_all(watch_table, max_depth=3)
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="argc column/row in Watch expressions",
                )

                # Run MPI session
                run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                self.assertIsNotNone(run_btn)
                self.assertIsNotNone(cont_btn)
                invoke_action(run_btn)

                wait_for(
                    lambda: verify_call_stack_has_frame(session.frame, "main"),
                    timeout=15.0,
                    interval=0.25,
                    description="MPI execution paused at main",
                )

                # Switch to DEBUG perspective and verify Registers + DISASM
                dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2)
                self.assertIsNotNone(dbg_btn)
                invoke_action(dbg_btn, "Press")
                wait_for(lambda: is_checked(dbg_btn), timeout=3.0, interval=0.05, description="DEBUG active")

                verify_registers_populated(session.frame)
                addr = parse_disasm_address_header(session.frame)
                self.assertRegex(addr, HEX_ADDR_RE)

                # Switch Call Stack to Merged parallel call stack mode and
                # verify ranks
                cs_panel = find_first(session.frame, role="panel", name="Call Stack", max_depth=3)
                self.assertIsNotNone(cs_panel)
                merged_btn = find_first(
                    cs_panel, role="check box", name="Merged parallel call stack mode", max_depth=6
                )
                merged_tree = find_first(
                    cs_panel, role="tree", name="Merged parallel call stack tree", max_depth=6
                )
                self.assertIsNotNone(merged_btn)
                self.assertIsNotNone(merged_tree)
                invoke_action(merged_btn, "Press")
                wait_for(
                    lambda: any(
                        "Rank" in _safe_node_name(c)
                        for c in find_all(merged_tree, role="table cell", max_depth=4)
                    ),
                    timeout=6.0,
                    interval=0.2,
                    description="Merged parallel call stack tree populated with ranks",
                )

                # Select Program Output tab and Continue to completion
                tab_lists = [
                    tl
                    for tl in find_all(session.frame, role="page tab list", max_depth=6)
                    if find_all(tl, role="page tab", max_depth=2)
                ]
                tab_lists.sort(key=lambda tl: len(find_all(tl, role="page tab", max_depth=2)), reverse=True)
                po_tab = find_first(tab_lists[0], role="page tab", name="Program Output", max_depth=2)
                self.assertIsNotNone(po_tab)
                invoke_action(po_tab, "Press")

                if is_enabled(cont_btn):
                    invoke_action(cont_btn)

                split_root = find_first(session.frame, role="split pane", max_depth=3) or session.frame
                matched_output = wait_for(
                    lambda: next(
                        (
                            txt
                            for n in find_all(split_root, role="text", max_depth=8)
                            if "hpc_c_mpi_halo" in (txt := _read_text_widget(n, 4000))
                        ),
                        None,
                    ),
                    timeout=12.0,
                    interval=0.25,
                    description="Program Output containing hpc_c_mpi_halo",
                )
                self.assertIn("hpc_c_mpi_halo", matched_output)
            finally:
                _stop_session_if_active(session.frame)


if __name__ == "__main__":
    unittest.main()
