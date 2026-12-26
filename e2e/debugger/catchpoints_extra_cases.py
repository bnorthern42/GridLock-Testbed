"""Additional live test case mixin for
e2e/debugger/test_gui_catchpoints_and_timepoints.py.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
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
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.debugger.catchpoints_helpers import (  # noqa: E402
    _set_signal_disposition_via_ui,
    detect_catchpoint_stop_reason,
    parse_gdb_info_handle_flags,
    parse_gdb_int_value,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


class CatchpointsExtraCasesMixin:
    """Additional live test cases mixed into TestGuiCatchpointsAndTimepointsLive."""

    def test_02_live_sigusr1_cpp_throw_and_mmap_catchpoints(self) -> None:
        """Against a disposable C++ helper, actually hit mmap catchpoint, raise
        SIGUSR1, and catch C++ throw.
        """
        cxx = shutil.which("g++") or shutil.which("c++") or shutil.which("clang++")
        if not cxx:
            self.skipTest("No C++ compiler available to build disposable catchpoint helper")

        from e2e.debugger.test_gui_debugger_edge_cases import _send_gdb_cmd, _wait_for_stopped

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        helper_cpp = """#include <csignal>
#include <stdexcept>
#include <sys/mman.h>

volatile int cp_state = 111;
volatile sig_atomic_t got_usr1 = 0;

static void on_usr1(int) { got_usr1 = 1; }

__attribute__((noinline)) void stage_mmap() {
    void* p = mmap(nullptr, 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p && p != MAP_FAILED) {
        munmap(p, 4096);
    }
}

__attribute__((noinline)) void stage_sigusr1() {
    std::signal(SIGUSR1, on_usr1);
    std::raise(SIGUSR1);
}

__attribute__((noinline)) void stage_throw() {
    try {
        throw std::runtime_error("e2e_catch_exc");
    } catch (const std::runtime_error&) {
        cp_state += 1;
    }
}

int main() {
    stage_mmap();
    stage_sigusr1();
    stage_throw();
    return (got_usr1 && cp_state >= 112) ? 0 : 1;
}
"""
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-catch-live-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir()
                cfg.mkdir()
                src = ws / "catch_helper.cpp"
                src.write_text(helper_cpp, encoding="utf-8")
                bin_path = ws / "catch_helper"
                comp = subprocess.run([cxx, "-g", "-O0", str(src), "-o", str(bin_path)], capture_output=True, text=True)
                self.assertEqual(comp.returncode, 0, f"Compile failed: {comp.stderr}")

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    target=bin_path,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb)
                        spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                        if spin is not None:
                            set_spin_value(spin, 1)

                        _add_function_breakpoint(session.frame, "main")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(cont_btn)
                        invoke_action(run_btn)
                        _wait_for_stopped(session.frame, timeout=15.0)

                        # 1. Arm mmap syscall catchpoint via Signals &
                        # Catchpoints dialog
                        sig_dlg, sig_h = _open_menu_dialog(
                            session.app,
                            session.frame,
                            session.pid,
                            "Debug",
                            "Signals & Catchpoints...",
                            title_contains="Signal",
                            timeout=6.0,
                            retries=2,
                        )
                        try:
                            cp_tab = find_first(sig_dlg, role="page tab", name="Catchpoints", max_depth=12)
                            self.assertIsNotNone(cp_tab)
                            invoke_action(cp_tab, "Press")
                            mmap_chk = wait_for(
                                lambda: find_first(sig_dlg, role="check box", name="mmap", max_depth=12),
                                timeout=4.0,
                                interval=0.1,
                                description="mmap catchpoint checkbox",
                            )
                            if not is_checked(mmap_chk):
                                invoke_action(mmap_chk, "Press")
                                wait_for(lambda: is_checked(mmap_chk), timeout=2.0, interval=0.05, description="mmap checked")
                            add_sys = find_first(sig_dlg, role="button", name="Add Syscall Catchpoint", max_depth=12)
                            self.assertIsNotNone(add_sys, "Add Syscall Catchpoint button missing")
                            invoke_action(add_sys, "Press")
                            time.sleep(0.25)
                            _dismiss_dialogs(session.app, session.frame)
                        finally:
                            _finish_helper(sig_h)

                        # 2. Continue -> hit real mmap syscall catchpoint
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.4)
                        _wait_for_stopped(session.frame, timeout=12.0)
                        mmap_out = _send_gdb_cmd(session.frame, "bt 4", wait_s=0.35)
                        self.assertTrue(
                            detect_catchpoint_stop_reason(mmap_out, ("mmap", "stage_mmap", "syscall")),
                            f"Expected live mmap catchpoint stop, got: {mmap_out[-400:]!r}",
                        )

                        # Clear mmap catchpoint, then toggle SIGUSR1
                        # Stop/Print/Pass directly in Signal Disposition UI
                        _send_gdb_cmd(session.frame, "delete 2", wait_s=0.25)

                        _set_signal_disposition_via_ui(
                            session, "SIGUSR1", stop=True, print_sig=True, pass_to_app=False
                        )
                        h_nopass = parse_gdb_info_handle_flags(
                            _send_gdb_cmd(session.frame, "info handle SIGUSR1", wait_s=0.35), "SIGUSR1"
                        )
                        self.assertEqual(
                            h_nopass,
                            {"stop": True, "print": True, "pass": False},
                            f"Expected SIGUSR1 Stop=Yes/Print=Yes/Pass=No after UI toggle, got {h_nopass!r}",
                        )

                        _set_signal_disposition_via_ui(
                            session, "SIGUSR1", stop=True, print_sig=True, pass_to_app=True
                        )
                        h_pass = parse_gdb_info_handle_flags(
                            _send_gdb_cmd(session.frame, "info handle SIGUSR1", wait_s=0.35), "SIGUSR1"
                        )
                        self.assertEqual(
                            h_pass,
                            {"stop": True, "print": True, "pass": True},
                            f"Expected SIGUSR1 Stop=Yes/Print=Yes/Pass=Yes after UI toggle, got {h_pass!r}",
                        )

                        # 3. Continue -> hit real SIGUSR1 signal stop
                        # configured via UI matrix
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.4)
                        _wait_for_stopped(session.frame, timeout=12.0)
                        sig_out = _send_gdb_cmd(session.frame, "bt 4", wait_s=0.35)
                        self.assertTrue(
                            detect_catchpoint_stop_reason(sig_out, ("sigusr1", "raise", "stage_sigusr1")),
                            f"Expected live SIGUSR1 stop, got: {sig_out[-400:]!r}",
                        )

                        # 4. Arm C++ throw catchpoint via Signals & Catchpoints
                        # dialog and Continue -> hit __cxa_throw
                        sig_dlg2, sig_h2 = _open_menu_dialog(
                            session.app,
                            session.frame,
                            session.pid,
                            "Debug",
                            "Signals & Catchpoints...",
                            title_contains="Signal",
                            timeout=6.0,
                            retries=2,
                        )
                        try:
                            cp_tab2 = find_first(sig_dlg2, role="page tab", name="Catchpoints", max_depth=12)
                            self.assertIsNotNone(cp_tab2)
                            invoke_action(cp_tab2, "Press")
                            add_cpp = wait_for(
                                lambda: find_first(sig_dlg2, role="button", name="Add C++ Catchpoint", max_depth=12),
                                timeout=4.0,
                                interval=0.1,
                                description="Add C++ Catchpoint button",
                            )
                            invoke_action(add_cpp, "Press")
                            time.sleep(0.25)
                            _dismiss_dialogs(session.app, session.frame)
                        finally:
                            _finish_helper(sig_h2)

                        invoke_action(cont_btn, "Press")
                        time.sleep(0.4)
                        _wait_for_stopped(session.frame, timeout=12.0)
                        throw_out = _send_gdb_cmd(session.frame, "bt 4", wait_s=0.35)
                        self.assertTrue(
                            detect_catchpoint_stop_reason(throw_out, ("__cxa_throw", "throw", "stage_throw")),
                            f"Expected live C++ throw catchpoint stop, got: {throw_out[-400:]!r}",
                        )
                    finally:
                        _stop_session_if_active(session.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")

    def test_03_live_cow_checkpoint_create_restore_and_delete(self) -> None:
        """Create a live CoW checkpoint, mutate memory, Restore (roll back)
        proving state reverts, then Delete.
        """
        cxx = shutil.which("g++") or shutil.which("c++") or shutil.which("clang++")
        if not cxx:
            self.skipTest("No C++ compiler available to build disposable checkpoint helper")
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to click Checkpoint table Restore/Delete buttons")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.debugger.test_gui_debugger_edge_cases import _send_gdb_cmd, _wait_for_stopped
        from e2e.config.test_gui_sessions_and_resilience import _find_visible_dialogs

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        helper_cpp = """volatile int cp_state = 111;

__attribute__((noinline)) void stage_mutate() {
    cp_state = 999;
}

__attribute__((noinline)) void stage_after_mutate() {
    cp_state += 1;
}

int main() {
    stage_mutate();
    stage_after_mutate();
    return (cp_state == 1000) ? 0 : 1;
}
"""
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-cow-live-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir()
                cfg.mkdir()
                src = ws / "cow_helper.cpp"
                src.write_text(helper_cpp, encoding="utf-8")
                bin_path = ws / "cow_helper"
                comp = subprocess.run([cxx, "-g", "-O0", str(src), "-o", str(bin_path)], capture_output=True, text=True)
                self.assertEqual(comp.returncode, 0, f"Compile failed: {comp.stderr}")

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    target=bin_path,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb)
                        spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                        if spin is not None:
                            set_spin_value(spin, 1)

                        _add_function_breakpoint(session.frame, "main")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(cont_btn)
                        invoke_action(run_btn)
                        _wait_for_stopped(session.frame, timeout=15.0)

                        val_init = parse_gdb_int_value(_send_gdb_cmd(session.frame, "print cp_state", wait_s=0.35))
                        self.assertEqual(val_init, 111, f"Expected initial cp_state == 111 at main, got {val_init}")

                        # 1. Create a live CoW checkpoint at main (cp_state ==
                        # 111)
                        chk_dlg, chk_h = _open_menu_dialog(
                            session.app,
                            session.frame,
                            session.pid,
                            "Debug",
                            "Process Checkpoints...",
                            title_contains="Checkpoint",
                            timeout=6.0,
                            retries=2,
                        )
                        try:
                            create_btn = find_first(
                                chk_dlg, role="button", name="Create CoW Checkpoint (Ctrl+Shift+K)", max_depth=12
                            )
                            self.assertIsNotNone(create_btn)
                            # Invoke asynchronously via AT-SPI2 so modal Safety
                            # Confirmation does not block
                            create_thr = threading.Thread(
                                target=lambda: invoke_action(create_btn, "Press"), daemon=True
                            )
                            create_thr.start()

                            def _cp_created_or_confirm() -> bool:
                                for d in _find_visible_dialogs(session.app, session.frame):
                                    if "safety" in _safe_node_name(d).lower():
                                        yb = find_first(d, role="button", name="Yes", max_depth=6)
                                        if yb is not None and is_enabled(yb):
                                            invoke_action(yb, "Press")
                                            return False
                                tbl = find_first(chk_dlg, role="table", max_depth=10)
                                return tbl is not None and len(find_all(tbl, role="table cell", max_depth=3)) >= 6

                            wait_for(
                                _cp_created_or_confirm,
                                timeout=6.0,
                                interval=0.15,
                                description="CoW checkpoint row populated in CheckpointDialog table",
                            )
                            create_thr.join(timeout=2.0)
                            _dismiss_dialogs(session.app, session.frame)
                        finally:
                            _finish_helper(chk_h)

                        # 2. Advance past stage_mutate() -> cp_state becomes 999
                        _add_function_breakpoint(session.frame, "stage_after_mutate")
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.35)
                        _wait_for_stopped(session.frame, timeout=12.0)
                        val_mut = parse_gdb_int_value(_send_gdb_cmd(session.frame, "print cp_state", wait_s=0.35))
                        self.assertEqual(val_mut, 999, f"Expected mutated cp_state == 999, got {val_mut}")

                        def _click_cp_table_action(
                            dlg_node: Any,
                            col_header: str,
                            confirm_title: str,
                        ) -> None:
                            tbl = find_first(dlg_node, role="table", max_depth=10)
                            self.assertIsNotNone(tbl, "Checkpoint table not found")

                            # Identify the saved CoW snapshot row (checkpoint
                            # ID > 0; row 0 is active checkpoint #0)
                            ti = tbl.queryTable()
                            target_row = -1
                            for r in range(int(ti.nRows)):
                                id_cell = ti.getAccessibleAt(r, 0)
                                id_txt = _safe_node_name(id_cell).strip() if id_cell is not None else ""
                                if id_txt.isdigit() and int(id_txt) > 0:
                                    target_row = r
                                    break
                            if target_row < 0:
                                target_row = max(0, int(ti.nRows) - 1)

                            # Prefer direct AT-SPI button widget on target_row
                            # (zero screen offsets)
                            action_thr: threading.Thread | None = None
                            col_btns = find_all(tbl, role="button", name=col_header, max_depth=6)
                            cell_btn = col_btns[target_row] if target_row < len(col_btns) else None
                            if cell_btn is not None and is_enabled(cell_btn):
                                action_thr = threading.Thread(
                                    target=lambda b=cell_btn: invoke_action(b, "Press"), daemon=True
                                )
                                action_thr.start()
                            else:
                                # Fallback: resolve the exact target_row cell
                                # via AT-SPI Table interface and use its own
                                # extents
                                col_idx = -1
                                for c in range(int(ti.nColumns)):
                                    if col_header.lower() in str(ti.getColumnDescription(c) or "").lower():
                                        col_idx = c
                                        break
                                if col_idx < 0:
                                    hdrs = find_all(tbl, role="table column header", max_depth=4)
                                    for idx, hdr in enumerate(hdrs):
                                        if _safe_node_name(hdr).strip().lower() == col_header.lower():
                                            col_idx = idx
                                            break
                                self.assertGreaterEqual(
                                    col_idx, 0, f"Checkpoint column '{col_header}' not found in table"
                                )
                                cell = ti.getAccessibleAt(target_row, col_idx)
                                self.assertIsNotNone(
                                    cell,
                                    f"Checkpoint table row {target_row} col {col_idx} ('{col_header}') cell missing",
                                )
                                cbb = cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                self.assertGreater(cbb.width, 0, f"Cell '{col_header}' has zero width")
                                self.assertGreater(cbb.height, 0, f"Cell '{col_header}' has zero height")
                                cx = int(cbb.x + cbb.width // 2)
                                cy = int(cbb.y + cbb.height // 2)
                                subprocess.run(["xdotool", "mousemove", str(cx), str(cy), "click", "1"], check=False)

                            confirm = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if confirm_title.lower() in _safe_node_name(d).lower()
                                    ),
                                    None,
                                ),
                                timeout=5.0,
                                interval=0.1,
                                description=f"'{confirm_title}' confirmation dialog",
                            )
                            yes_btn = find_first(confirm, role="button", name="Yes", max_depth=6)
                            self.assertIsNotNone(yes_btn, f"Yes button missing in '{confirm_title}'")
                            invoke_action(yes_btn, "Press")
                            wait_for(
                                lambda: all(
                                    confirm_title.lower() not in _safe_node_name(d).lower()
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                ),
                                timeout=5.0,
                                interval=0.1,
                                description=f"'{confirm_title}' dismissed",
                            )
                            if action_thr is not None:
                                action_thr.join(timeout=2.0)

                        # 3. Restore (roll back) the CoW checkpoint and verify
                        # cp_state reverts 999 -> 111
                        chk_dlg2, chk_h2 = _open_menu_dialog(
                            session.app,
                            session.frame,
                            session.pid,
                            "Debug",
                            "Process Checkpoints...",
                            title_contains="Checkpoint",
                            timeout=6.0,
                            retries=2,
                        )
                        try:
                            _click_cp_table_action(chk_dlg2, "Restore", "Restore Process Checkpoint")
                            time.sleep(0.5)
                            _dismiss_dialogs(session.app, session.frame)
                        finally:
                            _finish_helper(chk_h2)

                        val_reverted = wait_for(
                            lambda: (
                                v
                                if (v := parse_gdb_int_value(_send_gdb_cmd(session.frame, "print cp_state", wait_s=0.35))) == 111
                                else None
                            ),
                            timeout=6.0,
                            interval=0.25,
                            description="cp_state reverted to 111 after CoW checkpoint restore",
                        )
                        self.assertEqual(val_reverted, 111)

                        # 4. Delete the saved CoW checkpoint (id > 0) and
                        # confirm its row is removed from the table
                        chk_dlg3, chk_h3 = _open_menu_dialog(
                            session.app,
                            session.frame,
                            session.pid,
                            "Debug",
                            "Process Checkpoints...",
                            title_contains="Checkpoint",
                            timeout=6.0,
                            retries=2,
                        )
                        try:
                            tbl3 = find_first(chk_dlg3, role="table", max_depth=10)
                            self.assertIsNotNone(tbl3, "Checkpoint table not found before Delete")

                            def _cp_id_list(t_node: Any) -> list[str]:
                                ti_cur = t_node.queryTable()
                                ids: list[str] = []
                                for rr in range(int(ti_cur.nRows)):
                                    c0 = ti_cur.getAccessibleAt(rr, 0)
                                    ids.append(_safe_node_name(c0).strip() if c0 is not None else "")
                                return ids

                            ids_before_del = _cp_id_list(tbl3)
                            deleted_ids = [cid for cid in ids_before_del if cid.isdigit() and int(cid) > 0]
                            self.assertTrue(
                                deleted_ids,
                                f"Expected a saved checkpoint (id > 0) before Delete, saw IDs={ids_before_del!r}",
                            )
                            target_del_id = deleted_ids[0]
                            _click_cp_table_action(chk_dlg3, "Delete", "Delete Process Checkpoint")
                            wait_for(
                                lambda: (
                                    (t_now := find_first(chk_dlg3, role="table", max_depth=10)) is not None
                                    and target_del_id not in (cur_ids := _cp_id_list(t_now))
                                    and len(cur_ids) < len(ids_before_del)
                                ),
                                timeout=5.0,
                                interval=0.15,
                                description=f"CoW checkpoint #{target_del_id} row removed after Delete",
                            )
                            _dismiss_dialogs(session.app, session.frame)
                        finally:
                            _finish_helper(chk_h3)
                    finally:
                        _stop_session_if_active(session.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")
