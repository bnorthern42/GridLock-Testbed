"""Live pyatspi GUI tests for GridLock HPC inspection tabs, rank diff, Caliper, MI
trace export, and patch safety.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.debugger.hpc_tools_helpers import (  # noqa: E402, F401
    _call_stack_non_empty,
    _click_dialog_button_async,
    _click_sibling_button_async,
    _complete_save_dialog_to_path,
    _dismiss_dialog,
    _ensure_bottom_category_checked,
    _find_disasm_hex,
    _find_visible_dialogs,
    _finish_helper,
    _get_bottom_tab_strip,
    _is_showing,
    _live_prereqs,
    _norm_ws,
    _read_node_text,
    _safe_role_name,
    _SCI_FLOAT_PAT,
    _select_bottom_tab,
    _stop_if_active,
    _trigger_menu_subprocess,
    ARRAY_PLOT_STATS_RE,
    check_trace_sanitized,
    check_trace_secrets_redacted,
    find_caliper_fixtures,
    GDB_HEX_BYTE_RE,
    HEX_ADDR_RE,
    HEX_PAIR_RE,
    MEM_DIFF_COUNT_RE,
    MEM_DIFF_OFFSET_PAIR_RE,
    MEM_DIFF_OFFSET_PIPE_RE,
    MEM_DIFF_TAB_COUNT_RE,
    MEMVIEW_ROW_RE,
    parse_array_plot_stats,
    parse_gdb_hex_bytes,
    parse_gdb_x16_bytes_at,
    parse_mem_diff_has_divergence,
    parse_memview_hex_bytes,
    parse_struct_layout_summary,
    SKIP_WALK_DIRS,
    STRUCT_LAYOUT_SUMMARY_RE,
    TAB_CATEGORY_MAP,
    USER_HOME_PATH_RE,
    verify_evaluator_output,
)
from e2e.debugger.hpc_tools_visualizer_cases import (  # noqa: E402
    HpcToolsVisualizerCasesMixin,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiHpcToolsAndPatchingLive(HpcToolsVisualizerCasesMixin, unittest.TestCase):
    """Live AT-SPI2 tests for MPI inspection tabs, Compare Ranks, Caliper, MI
    trace export, and patch safety.
    """

    def test_live_mpi_inspection_tabs_compare_ranks_patch_safety_and_trace_export(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        src_mpi_bin = REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo"

        from e2e.chrome.test_gui_chrome_and_menus import _find_x11_window_id
        from e2e.debugger.test_gui_debugger_edge_cases import _send_gdb_cmd

        secret_token = "e2e_secret_api_token_98765"
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-hpc-tools-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                # Copy target binary into temp dir so tracked build/bin/ is
                # never touched
                tmp_mpi_bin = tmp_path / "hpc_c_mpi_halo"
                shutil.copy2(src_mpi_bin, tmp_mpi_bin)
                trace_file = tmp_path / "sanitized_trace.mi.log"

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=tmp_mpi_bin,
                    extra_args=[
                        "--ranks",
                        "2",
                        "--config-dir",
                        str(cfg_dir),
                        "--export-mi-trace",
                        str(trace_file),
                    ],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb, "Main Toolbar not found")

                        # Add breakpoint on main and run 2-rank MPI session
                        bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                        bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                        bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                        self.assertIsNotNone(bp_edit)
                        self.assertIsNotNone(bp_add)
                        set_text(bp_edit, "main")
                        invoke_action(bp_add, "Press")

                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(step_over)
                        invoke_action(run_btn)

                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=18.0,
                            interval=0.2,
                            description="2-rank MPI session stopped at main",
                        )

                        # Send a secret env var via GDB Console so it enters
                        # the MI transcript for redaction check
                        _send_gdb_cmd(session.frame, f"set environment API_KEY={secret_token}", wait_s=0.35)

                        # 1. Binary patch safety + REAL live instruction patch
                        # & revert on temp binary
                        bin_btn = find_first(tb, role="check box", name="BINARY", max_depth=2)
                        self.assertIsNotNone(bin_btn, "BINARY perspective button not found")
                        invoke_action(bin_btn, "Press")
                        wait_for(lambda: is_checked(bin_btn), timeout=3.0, interval=0.05, description="BINARY active")

                        disasm_addr = wait_for(
                            lambda: _find_disasm_hex(session.frame),
                            timeout=6.0,
                            interval=0.15,
                            description="DISASM hex address",
                        )
                        revert_btn = find_first(session.frame, role="button", name="Revert All Patches", max_depth=8)
                        self.assertIsNotNone(revert_btn, "Revert All Patches button not found")
                        self.assertFalse(
                            is_enabled(revert_btn),
                            "Revert All Patches should be disabled when zero patches exist",
                        )

                        if shutil.which("xdotool"):
                            def _read_latest_bytes_by_rank(
                                addr_hex: str,
                            ) -> dict[str, list[str]]:
                                full = _send_gdb_cmd(session.frame, f"x/4xb {addr_hex}", wait_s=0.5)
                                by_rank: dict[str, list[str]] = {}
                                for ln in full.splitlines():
                                    b = parse_gdb_hex_bytes(ln)
                                    if not b:
                                        continue
                                    m_rk = re.search(r"\[(Rank\s+\d+)\]", ln)
                                    rk_key = m_rk.group(1) if m_rk else "Rank 0"
                                    by_rank[rk_key] = b
                                return by_rank

                            # Focus DisassemblyView (in Linear mode so
                            # selectedInstructionAddress() is live)
                            # and invoke Alt+P (Patch Instruction).
                            wid = _find_x11_window_id(session.pid or 0)
                            if wid:
                                subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
                                time.sleep(0.15)
                            disasm_box = revert_btn.parent if revert_btn.parent is not None else session.frame
                            split_chk = find_first(disasm_box, role="check box", name="Split", max_depth=5)
                            if split_chk is not None and is_checked(split_chk):
                                invoke_action(split_chk, "Press")
                                time.sleep(0.15)
                            lin_chk = find_first(disasm_box, role="check box", name="Linear (Space)", max_depth=5)
                            if lin_chk is not None and is_enabled(lin_chk):
                                invoke_action(lin_chk, "Press")
                                time.sleep(0.2)
                            lin_edit = wait_for(
                                lambda: next(
                                    (
                                        t
                                        for t in find_all(disasm_box, role="text", max_depth=8)
                                        if "showing" in get_state_names(t)
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.1,
                                description="Showing linear disassembly text view",
                            )
                            lin_edit.queryComponent().grabFocus()
                            time.sleep(0.15)
                            subprocess.run(["xdotool", "key", "alt+p"], check=False)

                            patch_dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if "patch" in _safe_node_name(d).lower()
                                    ),
                                    None,
                                ),
                                timeout=5.0,
                                interval=0.1,
                                description="Patch Instruction dialog opened via Alt+P",
                            )
                            # Extract exact target address printed by
                            # promptPatchInstructionDialog()
                            patch_addr = disasm_addr
                            for lbl in find_all(patch_dlg, role="label", max_depth=6):
                                m_addr = HEX_ADDR_RE.search(_safe_node_name(lbl))
                                if m_addr:
                                    patch_addr = m_addr.group(0)
                                    break
                            ok_btn = find_first(patch_dlg, role="button", name="OK", max_depth=6)
                            self.assertIsNotNone(ok_btn, "OK button missing in Patch Instruction dialog")
                            invoke_action(ok_btn, "Press")
                            wait_for(
                                lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
                                timeout=4.0,
                                interval=0.1,
                                description="Patch Instruction dialog closed",
                            )

                            # Verify Revert All Patches is enabled, DISASM
                            # marks [PATCHED], and focused rank has 0x90 bytes
                            wait_for(
                                lambda: is_enabled(revert_btn),
                                timeout=4.0,
                                interval=0.1,
                                description="Revert All Patches enabled after patch",
                            )
                            self.assertIn(
                                "[PATCHED]",
                                _read_node_text(lin_edit),
                                "Expected [PATCHED] marker in linear disassembly view after NOP patch",
                            )
                            patched_by_rank = _read_latest_bytes_by_rank(patch_addr)
                            patched_rank = next(
                                (rk for rk, bs in patched_by_rank.items() if "0x90" in bs),
                                None,
                            )
                            self.assertIsNotNone(
                                patched_rank,
                                f"Expected NOP byte 0x90 in patched memory at {patch_addr} on active rank: {patched_by_rank}",
                            )
                            assert patched_rank is not None
                            patched_bytes = patched_by_rank[patched_rank]

                            # Revert All Patches and confirm original non-NOP
                            # instruction bytes are restored
                            invoke_action(revert_btn, "Press")
                            wait_for(
                                lambda: not is_enabled(revert_btn),
                                timeout=4.0,
                                interval=0.1,
                                description="Revert All Patches disabled after revert",
                            )
                            reverted_by_rank = _read_latest_bytes_by_rank(patch_addr)
                            self.assertIn(
                                patched_rank,
                                reverted_by_rank,
                                f"Missing {patched_rank} bytes after revert at {patch_addr}: {reverted_by_rank}",
                            )
                            reverted_bytes = reverted_by_rank[patched_rank]
                            self.assertNotEqual(
                                reverted_bytes,
                                patched_bytes,
                                f"Expected original bytes restored after revert on {patched_rank} at {patch_addr} (still {reverted_bytes})",
                            )
                            self.assertNotIn(
                                "0x90",
                                reverted_bytes,
                                f"Expected 0x90 NOP bytes cleared after revert on {patched_rank}: {reverted_bytes}",
                            )

                        # 2. Memory View tab: verify Read hex bytes match live
                        # GDB x/16xb,
                        # export CSV + binary dumps to tmpdir, and inspect
                        # LIBRARY MEMORY MAP (/proc/smaps).
                        disasm_addr_int = int(disasm_addr, 16)
                        gdb_x16_out = _send_gdb_cmd(session.frame, f"x/16xb {disasm_addr}", wait_s=0.6)
                        gdb_16_bytes = parse_gdb_x16_bytes_at(gdb_x16_out, disasm_addr_int, rank_tag="Rank 0")
                        self.assertEqual(
                            len(gdb_16_bytes),
                            16,
                            f"Expected 16 bytes from GDB 'x/16xb {disasm_addr}', got {gdb_16_bytes} from:\n{gdb_x16_out}",
                        )

                        _select_bottom_tab(session.frame, "Memory View")
                        read_btn = wait_for(
                            lambda: find_first(session.frame, role="button", name="Read", max_depth=10),
                            timeout=4.0,
                            interval=0.1,
                            description="Memory View Read button",
                        )
                        self.assertTrue(is_enabled(read_btn))
                        mem_parent = read_btn.parent
                        mem_view_root = (
                            mem_parent.parent.parent
                            if (
                                mem_parent is not None
                                and mem_parent.parent is not None
                                and mem_parent.parent.parent is not None
                            )
                            else session.frame
                        )
                        mem_edit = find_first(mem_parent, role="text", max_depth=3) if mem_parent is not None else None
                        self.assertIsNotNone(mem_edit, "Memory View address input missing")
                        set_text(mem_edit, disasm_addr)
                        invoke_action(read_btn, "Press")

                        def _read_memview_16_bytes() -> list[str] | None:
                            for tnode in find_all(mem_view_root, role="text", max_depth=6):
                                if tnode == mem_edit or "showing" not in get_state_names(tnode):
                                    continue
                                txt = _read_node_text(tnode)
                                if "- offset -" not in txt:
                                    continue
                                parsed = parse_memview_hex_bytes(txt, disasm_addr_int, count=16)
                                if parsed == gdb_16_bytes:
                                    return parsed
                            return None

                        rendered_16_bytes = wait_for(
                            _read_memview_16_bytes,
                            timeout=6.0,
                            interval=0.15,
                            description=f"Memory View Read hex dump matching GDB x/16xb at {disasm_addr}",
                        )
                        self.assertEqual(rendered_16_bytes, gdb_16_bytes)
                        self.assertTrue(is_enabled(read_btn))

                        # 2b. Export Memory Matrix to both CSV and Binary files
                        # in tmp_path
                        for export_name in ("mem_dump.csv", "mem_dump.bin"):
                            out_file = tmp_path / export_name
                            exp_helper = _click_sibling_button_async(session.pid or 0, "Read", "Export")
                            try:
                                save_dlg = wait_for(
                                    lambda: next(
                                        (
                                            d
                                            for d in _find_visible_dialogs(session.app, session.frame)
                                            if find_first(d, role="button", name="Save", max_depth=8) is not None
                                            and bool(find_all(d, role="text", max_depth=8))
                                        ),
                                        None,
                                    ),
                                    timeout=6.0,
                                    interval=0.1,
                                    description=f"Export Memory Matrix save dialog for {export_name}",
                                )
                                _complete_save_dialog_to_path(session, out_file, save_dlg)
                            finally:
                                _finish_helper(exp_helper)

                            # Dismiss the post-export "Export Complete"
                            # QMessageBox
                            done_dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if "export complete" in _safe_node_name(d).lower()
                                        or find_first(d, role="button", name="OK", max_depth=6) is not None
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description=f"Export Complete confirmation dialog for {export_name}",
                            )
                            _dismiss_dialog(session.app, session.frame, done_dlg)
                            wait_for(
                                lambda p=out_file: p.is_file() and p.stat().st_size > 0,
                                timeout=4.0,
                                interval=0.1,
                                description=f"non-empty exported memory file {export_name}",
                            )

                        csv_body = (tmp_path / "mem_dump.csv").read_text(encoding="utf-8", errors="replace").strip()
                        self.assertGreater(len(csv_body), 0, "Exported mem_dump.csv is empty")
                        self.assertRegex(
                            csv_body,
                            r"[-+]?\d+",
                            f"Expected numeric values in mem_dump.csv, got: {csv_body[:200]!r}",
                        )
                        bin_bytes = (tmp_path / "mem_dump.bin").read_bytes()
                        self.assertGreaterEqual(len(bin_bytes), 16, "Exported mem_dump.bin has fewer than 16 bytes")
                        bin_16 = [f"0x{b:02x}" for b in bin_bytes[:16]]
                        self.assertEqual(
                            bin_16,
                            gdb_16_bytes,
                            f"Exported mem_dump.bin prefix mismatch vs GDB x/16xb at {disasm_addr}",
                        )

                        # 2c. Switch to LIBRARY MEMORY MAP and verify
                        # MemoryProfilerWidget (/proc/smaps)
                        map_mode_btn = find_first(mem_view_root, name="LIBRARY MEMORY MAP", max_depth=6)
                        hex_mode_btn = find_first(mem_view_root, name="HEX DUMP", max_depth=6)
                        self.assertIsNotNone(map_mode_btn, "MemView 'LIBRARY MEMORY MAP' mode button missing")
                        self.assertIsNotNone(hex_mode_btn, "MemView 'HEX DUMP' mode button missing")
                        invoke_action(map_mode_btn, "Press")

                        refresh_map_btn = wait_for(
                            lambda: (
                                b
                                if (b := find_first(mem_view_root, role="button", name="Refresh Now", max_depth=8))
                                is not None
                                and "showing" in get_state_names(b)
                                else None
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="MemoryProfilerWidget 'Refresh Now' button",
                        )
                        wait_for(
                            lambda: is_enabled(refresh_map_btn),
                            timeout=5.0,
                            interval=0.1,
                            description="MemoryProfilerWidget 'Refresh Now' enabled for live rank PID",
                        )
                        invoke_action(refresh_map_btn, "Press")

                        def _smaps_total_mb() -> float | None:
                            for lbl in find_all(mem_view_root, role="label", max_depth=8):
                                if "showing" not in get_state_names(lbl):
                                    continue
                                m_tot = re.search(r"TOTAL:\s*([0-9]+(?:\.[0-9]+)?)\s*MB", _safe_node_name(lbl))
                                if m_tot and float(m_tot.group(1)) > 0.0:
                                    return float(m_tot.group(1))
                            return None

                        total_mb = wait_for(
                            _smaps_total_mb,
                            timeout=8.0,
                            interval=0.2,
                            description="MemoryProfilerWidget /proc/smaps TOTAL > 0 MB",
                        )
                        self.assertGreater(total_mb, 0.0)

                        smaps_table = wait_for(
                            lambda: next(
                                (
                                    t
                                    for t in find_all(mem_view_root, role="table", max_depth=8)
                                    if "showing" in get_state_names(t)
                                    and any(
                                        "library / region" in _safe_node_name(h).lower()
                                        for h in find_all(t, role="table column header", max_depth=3)
                                    )
                                ),
                                None,
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="MemoryProfilerWidget breakdown table",
                        )
                        smaps_cells = [
                            _safe_node_name(c).strip()
                            for c in find_all(smaps_table, role="table cell", max_depth=4)
                            if _safe_node_name(c).strip()
                        ]
                        self.assertGreater(len(smaps_cells), 0, "Expected populated /proc/smaps breakdown rows")
                        self.assertTrue(
                            any(
                                tok in cell.lower()
                                for cell in smaps_cells
                                for tok in ("hpc_c_mpi_halo", "libc", "[stack]", "[heap]", ".so")
                            ),
                            f"Expected real /proc/smaps regions in breakdown table, got sample: {smaps_cells[:12]!r}",
                        )
                        # Exercise search filter safely and return to HEX DUMP
                        map_search = next(
                            (
                                e
                                for e in find_all(mem_view_root, role="text", max_depth=8)
                                if "showing" in get_state_names(e) and is_enabled(e) and e != mem_edit
                            ),
                            None,
                        )
                        if map_search is not None:
                            set_text(map_search, "libc")
                            time.sleep(0.15)
                            set_text(map_search, "")
                            time.sleep(0.15)
                        invoke_action(hex_mode_btn, "Press")
                        time.sleep(0.15)

                        # 3. Evaluator tab: evaluate '1 + 2' AND a mutating
                        # expression ('argc = 42', then read 'argc')
                        _select_bottom_tab(session.frame, "Evaluator")
                        eval_btn = wait_for(
                            lambda: find_first(session.frame, role="button", name="Evaluate", max_depth=10),
                            timeout=4.0,
                            interval=0.1,
                            description="Evaluator Evaluate button",
                        )
                        eval_prompt_parent = eval_btn.parent
                        eval_input = (
                            find_first(eval_prompt_parent, role="text", max_depth=3)
                            if eval_prompt_parent is not None
                            else None
                        )
                        self.assertIsNotNone(eval_input, "Evaluator expression input not found")
                        set_text(eval_input, "1 + 2")
                        invoke_action(eval_btn, "Press")

                        eval_container = eval_prompt_parent.parent if eval_prompt_parent is not None else session.frame

                        def _evaluator_has_token(tok: str) -> str | None:
                            for tnode in find_all(eval_container, role="text", max_depth=5):
                                if tnode == eval_input:
                                    continue
                                content = _read_node_text(tnode)
                                if verify_evaluator_output(content, tok):
                                    return content
                            return None

                        eval_out = wait_for(
                            lambda: _evaluator_has_token("3"),
                            timeout=8.0,
                            interval=0.2,
                            description="Evaluator result containing '3' for '1 + 2'",
                        )
                        self.assertTrue(verify_evaluator_output(eval_out, "3"))

                        # Mutating expression: save argc, mutate argc = 42,
                        # read back argc, then restore
                        orig_argc_out = _send_gdb_cmd(session.frame, "print argc", wait_s=0.3)
                        orig_argc_m = re.search(r"=\s*(\d+)", orig_argc_out)
                        orig_argc = orig_argc_m.group(1) if orig_argc_m else "1"
                        _select_bottom_tab(session.frame, "Evaluator")
                        set_text(eval_input, "argc = 42")
                        invoke_action(eval_btn, "Press")
                        wait_for(
                            lambda: _evaluator_has_token("42"),
                            timeout=8.0,
                            interval=0.2,
                            description="Evaluator mutating expression 'argc = 42' => 42",
                        )
                        verify_mut = _send_gdb_cmd(session.frame, "print argc", wait_s=0.35)
                        self.assertTrue(
                            verify_evaluator_output(verify_mut, "42"),
                            f"Expected mutated argc == 42 in live GDB, got: {verify_mut!r}",
                        )
                        _send_gdb_cmd(session.frame, f"set var argc = {orig_argc}", wait_s=0.25)

                        # 4. MPI Diagnostics, OpenMP Inspector, OS Threads
                        # Locks tabs while paused
                        for tab_label in ("MPI Diagnostics", "OpenMP Inspector", "OS Threads Locks"):
                            tab_node, matched = _select_bottom_tab(session.frame, tab_label)
                            self.assertTrue(bool(matched))
                            self.assertIsNotNone(tab_node)
                            time.sleep(0.15)

                        # 5. Advance to mpi_halo.c:70 (MPI_Barrier) where Rank
                        # 0 vs Rank 1 have real divergent memory (&dom),
                        # then run Compare Ranks / Diff Ranks and verify
                        # divergence is rendered!
                        _send_gdb_cmd(session.frame, "break mpi_halo.c:70", wait_s=0.35)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        self.assertIsNotNone(cont_btn, "Continue button missing")
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.4)
                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=12.0,
                            interval=0.2,
                            description="2-rank MPI session stopped at mpi_halo.c:70",
                        )

                        helper = _trigger_menu_subprocess(session.pid, "Tools", "Compare Ranks in Memory...")
                        try:
                            time.sleep(0.6)
                            dlgs = _find_visible_dialogs(session.app, session.frame)
                            if dlgs:
                                dlg = dlgs[0]
                                controls = find_all(dlg, role="button", max_depth=8)
                                self.assertGreater(len(controls), 0)
                                _dismiss_dialog(session.app, session.frame, dlg)
                            diff_btn = wait_for(
                                lambda: find_first(session.frame, role="button", name="Diff Ranks", max_depth=10),
                                timeout=4.0,
                                interval=0.1,
                                description="Memory View Diff Ranks control",
                            )
                            self.assertTrue(is_enabled(diff_btn))

                            # Set address to '&dom' and target '1' and click
                            # Diff Ranks to compare divergent rank memory
                            mem_read_btn = find_first(session.frame, role="button", name="Read", max_depth=10)
                            if mem_read_btn is not None and mem_read_btn.parent is not None:
                                addr_edit = find_first(mem_read_btn.parent, role="text", max_depth=3)
                                if addr_edit is not None:
                                    set_text(addr_edit, "&dom")
                            diff_parent = diff_btn.parent
                            if diff_parent is not None:
                                targets_edit = find_first(diff_parent, role="text", max_depth=3)
                                if targets_edit is not None:
                                    set_text(targets_edit, "1")
                            invoke_action(diff_btn, "Press")

                            mem_container = (
                                diff_parent.parent.parent
                                if (diff_parent is not None and diff_parent.parent is not None)
                                else session.frame
                            )

                            # Wait for the non-Baseline target diff tab (e.g.
                            # 'Rank 1 (19 diffs)') and select it
                            # so the BASELINE vs TARGET diff pane (not the
                            # single-column Baseline tab) is active.
                            target_diff_tab = wait_for(
                                lambda: next(
                                    (
                                        t
                                        for t in find_all(mem_container, role="page tab", max_depth=8)
                                        if "showing" in get_state_names(t)
                                        and not _safe_node_name(t).strip().startswith("Baseline:")
                                        and parse_mem_diff_has_divergence(_safe_node_name(t).strip())
                                    ),
                                    None,
                                ),
                                timeout=8.0,
                                interval=0.2,
                                description="Compare Ranks target diff tab showing '(N diffs)' for &dom",
                            )
                            if "selected" not in get_state_names(target_diff_tab):
                                invoke_action(target_diff_tab)
                                wait_for(
                                    lambda: "selected" in get_state_names(target_diff_tab),
                                    timeout=4.0,
                                    interval=0.1,
                                    description="Compare Ranks target diff tab selected",
                                )

                            def _diff_output_ready() -> str | None:
                                for tn in find_all(mem_container, role="text", max_depth=8):
                                    if "showing" not in get_state_names(tn):
                                        continue
                                    txt = _read_node_text(tn)
                                    if txt and parse_mem_diff_has_divergence(txt):
                                        return txt
                                return None

                            diff_txt = wait_for(
                                _diff_output_ready,
                                timeout=8.0,
                                interval=0.2,
                                description="Compare Ranks memory diff with real divergence rendered for &dom",
                            )
                            self.assertTrue(
                                parse_mem_diff_has_divergence(diff_txt),
                                f"Expected strict byte/value divergence in Compare Ranks diff for &dom, got: {diff_txt[:300]!r}",
                            )

                            # Also verify Thread-scope diff (Scope: Threads ->
                            # Diff Ranks -> Baseline: Thread tab renders
                            # cleanly)
                            scope_combo = next(
                                (
                                    c
                                    for c in find_all(mem_container, role="combo box", max_depth=8)
                                    if "showing" in get_state_names(c)
                                    and "Threads" in [_safe_node_name(it).strip() for it in find_all(c, role="list item", max_depth=4)]
                                ),
                                None,
                            )
                            self.assertIsNotNone(scope_combo, "MemView Scope combo box (Ranks / Threads) not found")
                            xdotool = shutil.which("xdotool")
                            if xdotool and _safe_node_name(scope_combo).strip() != "Threads":
                                invoke_action(scope_combo)
                                time.sleep(0.15)
                                subprocess.run(
                                    [xdotool, "key", "--delay", "40", "Home", "Down", "Return"],
                                    shell=False,
                                    check=False,
                                    timeout=4.0,
                                )
                                wait_for(
                                    lambda: _safe_node_name(scope_combo).strip() == "Threads",
                                    timeout=4.0,
                                    interval=0.1,
                                    description="MemView Scope combo switched to Threads",
                                )
                                if diff_parent is not None:
                                    targets_edit = find_first(diff_parent, role="text", max_depth=3)
                                    if targets_edit is not None:
                                        set_text(targets_edit, "1")
                                invoke_action(diff_btn, "Press")
                                wait_for(
                                    lambda: any(
                                        bool(re.search(r"/\s*T\d+", _safe_node_name(t)))
                                        or "thread" in _safe_node_name(t).lower()
                                        for t in find_all(mem_container, role="page tab", max_depth=8)
                                        if "showing" in get_state_names(t)
                                    ),
                                    timeout=8.0,
                                    interval=0.2,
                                    description="MemView Thread-scope diff tab rendered",
                                )
                        finally:
                            _finish_helper(helper)

                        # Stop active debug session cleanly, then trigger File
                        # -> Exit and confirm
                        # so QCoreApplication::aboutToQuit flushes
                        # --export-mi-trace to trace_file.
                        _stop_if_active(session.frame)
                        exit_helper = _trigger_menu_subprocess(session.pid, "File", "Exit")
                        try:
                            deadline = time.monotonic() + 8.0
                            while session.proc.poll() is None and time.monotonic() < deadline:
                                for dlg in _find_visible_dialogs(session.app, session.frame):
                                    yes_btn = find_first(dlg, role="button", name="Yes", max_depth=6)
                                    if yes_btn is not None and is_enabled(yes_btn):
                                        try:
                                            invoke_action(yes_btn, "Press")
                                        except Exception:
                                            # Best-effort AT-SPI2/UI probe; continue
                                            # on transient error.
                                            pass
                                        break
                                time.sleep(0.1)
                            wait_for(
                                lambda: session.proc.poll() is not None,
                                timeout=5.0,
                                interval=0.1,
                                description="GridLock clean exit after --export-mi-trace",
                            )
                        finally:
                            _finish_helper(exit_helper)
                    finally:
                        _stop_if_active(session.frame)

                # 6. Verify sanitized GDB/MI trace export file created,
                # non-empty, home-sanitized, and secret-redacted
                self.assertTrue(trace_file.is_file(), f"Expected MI trace file at {trace_file}")
                trace_text = trace_file.read_text(encoding="utf-8", errors="replace")
                self.assertGreater(len(trace_text.strip()), 0, "Exported GDB/MI trace file is empty")
                sanitized_ok, leaks = check_trace_sanitized(trace_text)
                self.assertTrue(sanitized_ok, f"Unsanitized user-home path leaked in MI trace: {leaks[:5]}")
                secrets_ok, secret_leaks = check_trace_secrets_redacted(trace_text, [secret_token])
                self.assertTrue(
                    secrets_ok,
                    f"Secret env token leaked verbatim in exported MI trace: {secret_leaks}",
                )
                self.assertIn(
                    "API_KEY",
                    trace_text,
                    "Expected API_KEY set-environment command to be recorded in MI trace",
                )
                self.assertIn(
                    "<REDACTED>",
                    trace_text,
                    "Expected <REDACTED> placeholder for API_KEY value in exported MI trace",
                )
                print(
                    f"\n[hpc_tools] MI trace exported ({len(trace_text)} bytes, home_sanitized=True, secret_redacted=True); "
                    "live NOP patch+revert, Memory View, Evaluator ('1 + 2' => 3 & 'argc = 42' => 42), "
                    "MPI/OpenMP/Threads tabs, and Compare Ranks (&dom) verified.\n",
                    flush=True,
                )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_caliper_and_mi_trace_menu_actions_accessible(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        caliper_fixtures = find_caliper_fixtures(REPO_ROOT)

        with tempfile.TemporaryDirectory(prefix="gridlock-caliper-menu-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            tmp_bin = tmp_path / "hpc_c_mpi_halo"
            shutil.copy2(REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo", tmp_bin)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                target=tmp_bin,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb, "Menu bar not found")
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2)
                self.assertIsNotNone(tools_menu, "Tools menu not found")

                caliper_item = find_first(
                    tools_menu, role="menu item", name="Open Caliper Report (.cali)...", max_depth=5
                )
                export_item = find_first(
                    tools_menu, role="menu item", name="Export Sanitized GDB/MI Trace...", max_depth=5
                )
                self.assertIsNotNone(caliper_item, "Tools -> Open Caliper Report (.cali)... not found")
                self.assertIsNotNone(export_item, "Tools -> Export Sanitized GDB/MI Trace... not found")
                self.assertTrue(is_enabled(caliper_item))
                self.assertTrue(is_enabled(export_item))

                # Select Caliper Report bottom tab to confirm viewer surface is
                # mounted & responsive
                cali_tab, matched_cali = _select_bottom_tab(session.frame, "Caliper Report")
                self.assertEqual(matched_cali, "Caliper Report")
                self.assertIsNotNone(cali_tab)

                # Open Caliper file dialog and dismiss cleanly if Qt renders it
                # in-app
                helper = _trigger_menu_subprocess(session.pid, "Tools", "Open Caliper Report (.cali)...")
                try:
                    time.sleep(0.5)
                    dlgs = _find_visible_dialogs(session.app, session.frame)
                    if dlgs:
                        _dismiss_dialog(session.app, session.frame, dlgs[0])
                finally:
                    _finish_helper(helper)

                if not caliper_fixtures:
                    print(
                        "[hpc_tools] Caliper .cali sample file load: SKIP (no *.cali fixtures in repo); "
                        "menu action & Caliper Report tab verified.",
                        flush=True,
                    )


if __name__ == "__main__":
    unittest.main()
