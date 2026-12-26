"""Phase helpers for live MPI inspection, patching, and rank-diff tests."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import Any, Callable

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.debugger.hpc_tools_helpers import (  # noqa: E402
    _call_stack_non_empty,
    _click_sibling_button_async,
    _complete_save_dialog_to_path,
    _dismiss_dialog,
    _find_disasm_hex,
    _find_visible_dialogs,
    _finish_helper,
    _read_node_text,
    _select_bottom_tab,
    _trigger_menu_subprocess,
    HEX_ADDR_RE,
    parse_gdb_hex_bytes,
    parse_gdb_x16_bytes_at,
    parse_mem_diff_has_divergence,
    parse_memview_hex_bytes,
)
from e2e.pyatspi_smoke import _safe_node_name  # noqa: E402


def run_binary_patch_and_revert_phase(
    test_case: unittest.TestCase,
    session: Any,
    tb: Any,
    *,
    find_x11_window_id: Callable[[int], str | None],
    send_gdb_cmd: Callable[..., str],
) -> str:
    """Run BINARY perspective patch safety plus live NOP patch and revert.

    Args:
        test_case: Active unittest case for assertions.
        session: Live GridLockSession paused at main.
        tb: Main Toolbar AT-SPI2 node.
        find_x11_window_id: Helper resolving the X11 window ID for a PID.
        send_gdb_cmd: Helper issuing a command to the GDB Console.

    Returns:
        Hex address string reported in the DISASM pane.
    """
    bin_btn = find_first(tb, role="check box", name="BINARY", max_depth=2)
    test_case.assertIsNotNone(bin_btn, "BINARY perspective button not found")
    invoke_action(bin_btn, "Press")
    wait_for(
        lambda: is_checked(bin_btn),
        timeout=3.0,
        interval=0.05,
        description="BINARY active",
    )

    disasm_addr = wait_for(
        lambda: _find_disasm_hex(session.frame),
        timeout=6.0,
        interval=0.15,
        description="DISASM hex address",
    )
    revert_btn = find_first(
        session.frame,
        role="button",
        name="Revert All Patches",
        max_depth=8,
    )
    test_case.assertIsNotNone(revert_btn, "Revert All Patches button not found")
    test_case.assertFalse(
        is_enabled(revert_btn),
        "Revert All Patches should be disabled when zero patches exist",
    )

    if not shutil.which("xdotool"):
        return disasm_addr

    def _read_latest_bytes_by_rank(addr_hex: str) -> dict[str, list[str]]:
        full = send_gdb_cmd(session.frame, f"x/4xb {addr_hex}", wait_s=0.5)
        by_rank: dict[str, list[str]] = {}
        for ln in full.splitlines():
            b = parse_gdb_hex_bytes(ln)
            if not b:
                continue
            m_rk = re.search(r"\[(Rank\s+\d+)\]", ln)
            rk_key = m_rk.group(1) if m_rk else "Rank 0"
            by_rank[rk_key] = b
        return by_rank

    wid = find_x11_window_id(session.pid or 0)
    if wid:
        subprocess.run(
            ["xdotool", "windowactivate", "--sync", wid],
            check=False,
        )
        time.sleep(0.15)
    disasm_box = (
        revert_btn.parent if revert_btn.parent is not None else session.frame
    )
    split_chk = find_first(
        disasm_box, role="check box", name="Split", max_depth=5
    )
    if split_chk is not None and is_checked(split_chk):
        invoke_action(split_chk, "Press")
        time.sleep(0.15)
    lin_chk = find_first(
        disasm_box, role="check box", name="Linear (Space)", max_depth=5
    )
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
    patch_addr = disasm_addr
    for lbl in find_all(patch_dlg, role="label", max_depth=6):
        m_addr = HEX_ADDR_RE.search(_safe_node_name(lbl))
        if m_addr:
            patch_addr = m_addr.group(0)
            break
    ok_btn = find_first(patch_dlg, role="button", name="OK", max_depth=6)
    test_case.assertIsNotNone(
        ok_btn, "OK button missing in Patch Instruction dialog"
    )
    invoke_action(ok_btn, "Press")
    wait_for(
        lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
        timeout=4.0,
        interval=0.1,
        description="Patch Instruction dialog closed",
    )

    wait_for(
        lambda: is_enabled(revert_btn),
        timeout=4.0,
        interval=0.1,
        description="Revert All Patches enabled after patch",
    )
    test_case.assertIn(
        "[PATCHED]",
        _read_node_text(lin_edit),
        "Expected [PATCHED] marker in linear disassembly view after NOP patch",
    )
    patched_by_rank = _read_latest_bytes_by_rank(patch_addr)
    patched_rank = next(
        (rk for rk, bs in patched_by_rank.items() if "0x90" in bs),
        None,
    )
    test_case.assertIsNotNone(
        patched_rank,
        f"Expected NOP byte 0x90 in patched memory at {patch_addr} on active rank: {patched_by_rank}",
    )
    assert patched_rank is not None
    patched_bytes = patched_by_rank[patched_rank]

    invoke_action(revert_btn, "Press")
    wait_for(
        lambda: not is_enabled(revert_btn),
        timeout=4.0,
        interval=0.1,
        description="Revert All Patches disabled after revert",
    )
    reverted_by_rank = _read_latest_bytes_by_rank(patch_addr)
    test_case.assertIn(
        patched_rank,
        reverted_by_rank,
        f"Missing {patched_rank} bytes after revert at {patch_addr}: {reverted_by_rank}",
    )
    reverted_bytes = reverted_by_rank[patched_rank]
    test_case.assertNotEqual(
        reverted_bytes,
        patched_bytes,
        f"Expected original bytes restored after revert on {patched_rank} at {patch_addr} (still {reverted_bytes})",
    )
    test_case.assertNotIn(
        "0x90",
        reverted_bytes,
        f"Expected 0x90 NOP bytes cleared after revert on {patched_rank}: {reverted_bytes}",
    )
    return disasm_addr


def run_memory_view_and_smaps_phase(
    test_case: unittest.TestCase,
    session: Any,
    tmp_path: Path,
    disasm_addr: str,
    *,
    send_gdb_cmd: Callable[..., str],
) -> None:
    """Verify Memory View hex dump, CSV/BIN exports, and /proc/smaps table.

    Args:
        test_case: Active unittest case for assertions.
        session: Live GridLockSession paused at main.
        tmp_path: Disposable temporary directory for exported dumps.
        disasm_addr: Hex address string to read and verify against GDB.
        send_gdb_cmd: Helper issuing a command to the GDB Console.
    """
    disasm_addr_int = int(disasm_addr, 16)
    gdb_x16_out = send_gdb_cmd(
        session.frame, f"x/16xb {disasm_addr}", wait_s=0.6
    )
    gdb_16_bytes = parse_gdb_x16_bytes_at(
        gdb_x16_out, disasm_addr_int, rank_tag="Rank 0"
    )
    test_case.assertEqual(
        len(gdb_16_bytes),
        16,
        f"Expected 16 bytes from GDB 'x/16xb {disasm_addr}', got {gdb_16_bytes} from:\n{gdb_x16_out}",
    )

    _select_bottom_tab(session.frame, "Memory View")
    read_btn = wait_for(
        lambda: find_first(
            session.frame, role="button", name="Read", max_depth=10
        ),
        timeout=4.0,
        interval=0.1,
        description="Memory View Read button",
    )
    test_case.assertTrue(is_enabled(read_btn))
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
    mem_edit = (
        find_first(mem_parent, role="text", max_depth=3)
        if mem_parent is not None
        else None
    )
    test_case.assertIsNotNone(mem_edit, "Memory View address input missing")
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
    test_case.assertEqual(rendered_16_bytes, gdb_16_bytes)
    test_case.assertTrue(is_enabled(read_btn))

    for export_name in ("mem_dump.csv", "mem_dump.bin"):
        out_file = tmp_path / export_name
        exp_helper = _click_sibling_button_async(
            session.pid or 0, "Read", "Export"
        )
        try:
            save_dlg = wait_for(
                lambda: next(
                    (
                        d
                        for d in _find_visible_dialogs(
                            session.app, session.frame
                        )
                        if find_first(
                            d, role="button", name="Save", max_depth=8
                        )
                        is not None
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

        done_dlg = wait_for(
            lambda: next(
                (
                    d
                    for d in _find_visible_dialogs(session.app, session.frame)
                    if "export complete" in _safe_node_name(d).lower()
                    or find_first(d, role="button", name="OK", max_depth=6)
                    is not None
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

    csv_body = (
        (tmp_path / "mem_dump.csv")
        .read_text(encoding="utf-8", errors="replace")
        .strip()
    )
    test_case.assertGreater(len(csv_body), 0, "Exported mem_dump.csv is empty")
    test_case.assertRegex(
        csv_body,
        r"[-+]?\d+",
        f"Expected numeric values in mem_dump.csv, got: {csv_body[:200]!r}",
    )
    bin_bytes = (tmp_path / "mem_dump.bin").read_bytes()
    test_case.assertGreaterEqual(
        len(bin_bytes), 16, "Exported mem_dump.bin has fewer than 16 bytes"
    )
    bin_16 = [f"0x{b:02x}" for b in bin_bytes[:16]]
    test_case.assertEqual(
        bin_16,
        gdb_16_bytes,
        f"Exported mem_dump.bin prefix mismatch vs GDB x/16xb at {disasm_addr}",
    )

    map_mode_btn = find_first(
        mem_view_root, name="LIBRARY MEMORY MAP", max_depth=6
    )
    hex_mode_btn = find_first(mem_view_root, name="HEX DUMP", max_depth=6)
    test_case.assertIsNotNone(
        map_mode_btn, "MemView 'LIBRARY MEMORY MAP' mode button missing"
    )
    test_case.assertIsNotNone(
        hex_mode_btn, "MemView 'HEX DUMP' mode button missing"
    )
    invoke_action(map_mode_btn, "Press")

    refresh_map_btn = wait_for(
        lambda: (
            b
            if (
                b := find_first(
                    mem_view_root,
                    role="button",
                    name="Refresh Now",
                    max_depth=8,
                )
            )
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
            m_tot = re.search(
                r"TOTAL:\s*([0-9]+(?:\.[0-9]+)?)\s*MB",
                _safe_node_name(lbl),
            )
            if m_tot and float(m_tot.group(1)) > 0.0:
                return float(m_tot.group(1))
        return None

    total_mb = wait_for(
        _smaps_total_mb,
        timeout=8.0,
        interval=0.2,
        description="MemoryProfilerWidget /proc/smaps TOTAL > 0 MB",
    )
    test_case.assertGreater(total_mb, 0.0)

    smaps_table = wait_for(
        lambda: next(
            (
                t
                for t in find_all(mem_view_root, role="table", max_depth=8)
                if "showing" in get_state_names(t)
                and any(
                    "library / region" in _safe_node_name(h).lower()
                    for h in find_all(
                        t, role="table column header", max_depth=3
                    )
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
    test_case.assertGreater(
        len(smaps_cells), 0, "Expected populated /proc/smaps breakdown rows"
    )
    test_case.assertTrue(
        any(
            tok in cell.lower()
            for cell in smaps_cells
            for tok in ("hpc_c_mpi_halo", "libc", "[stack]", "[heap]", ".so")
        ),
        f"Expected real /proc/smaps regions in breakdown table, got sample: {smaps_cells[:12]!r}",
    )
    map_search = next(
        (
            e
            for e in find_all(mem_view_root, role="text", max_depth=8)
            if "showing" in get_state_names(e)
            and is_enabled(e)
            and e != mem_edit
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


def run_compare_ranks_and_thread_diff_phase(
    test_case: unittest.TestCase,
    session: Any,
    tb: Any,
    step_over: Any,
    *,
    send_gdb_cmd: Callable[..., str],
) -> None:
    """Advance to mpi_halo.c:70 and verify Rank and Thread memory diffs.

    Args:
        test_case: Active unittest case for assertions.
        session: Live 2-rank GridLockSession.
        tb: Main Toolbar AT-SPI2 node.
        step_over: Step Over toolbar button node.
        send_gdb_cmd: Helper issuing a command to the GDB Console.
    """
    send_gdb_cmd(session.frame, "break mpi_halo.c:70", wait_s=0.35)
    cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
    test_case.assertIsNotNone(cont_btn, "Continue button missing")
    invoke_action(cont_btn, "Press")
    time.sleep(0.4)
    wait_for(
        lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
        timeout=12.0,
        interval=0.2,
        description="2-rank MPI session stopped at mpi_halo.c:70",
    )

    helper = _trigger_menu_subprocess(
        session.pid, "Tools", "Compare Ranks in Memory..."
    )
    try:
        time.sleep(0.6)
        dlgs = _find_visible_dialogs(session.app, session.frame)
        if dlgs:
            dlg = dlgs[0]
            controls = find_all(dlg, role="button", max_depth=8)
            test_case.assertGreater(len(controls), 0)
            _dismiss_dialog(session.app, session.frame, dlg)
        diff_btn = wait_for(
            lambda: find_first(
                session.frame, role="button", name="Diff Ranks", max_depth=10
            ),
            timeout=4.0,
            interval=0.1,
            description="Memory View Diff Ranks control",
        )
        test_case.assertTrue(is_enabled(diff_btn))

        mem_read_btn = find_first(
            session.frame, role="button", name="Read", max_depth=10
        )
        if mem_read_btn is not None and mem_read_btn.parent is not None:
            addr_edit = find_first(
                mem_read_btn.parent, role="text", max_depth=3
            )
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

        target_diff_tab = wait_for(
            lambda: next(
                (
                    t
                    for t in find_all(
                        mem_container, role="page tab", max_depth=8
                    )
                    if "showing" in get_state_names(t)
                    and not _safe_node_name(t).strip().startswith("Baseline:")
                    and parse_mem_diff_has_divergence(
                        _safe_node_name(t).strip()
                    )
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
        test_case.assertTrue(
            parse_mem_diff_has_divergence(diff_txt),
            f"Expected strict byte/value divergence in Compare Ranks diff for &dom, got: {diff_txt[:300]!r}",
        )

        scope_combo = next(
            (
                c
                for c in find_all(mem_container, role="combo box", max_depth=8)
                if "showing" in get_state_names(c)
                and "Threads"
                in [
                    _safe_node_name(it).strip()
                    for it in find_all(c, role="list item", max_depth=4)
                ]
            ),
            None,
        )
        test_case.assertIsNotNone(
            scope_combo, "MemView Scope combo box (Ranks / Threads) not found"
        )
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
                targets_edit = find_first(
                    diff_parent, role="text", max_depth=3
                )
                if targets_edit is not None:
                    set_text(targets_edit, "1")
            invoke_action(diff_btn, "Press")
            wait_for(
                lambda: any(
                    bool(re.search(r"/\s*T\d+", _safe_node_name(t)))
                    or "thread" in _safe_node_name(t).lower()
                    for t in find_all(
                        mem_container, role="page tab", max_depth=8
                    )
                    if "showing" in get_state_names(t)
                ),
                timeout=8.0,
                interval=0.2,
                description="MemView Thread-scope diff tab rendered",
            )
    finally:
        _finish_helper(helper)
