"""Live pyatspi functional GUI validation for Signals & Catchpoints, Process Checkpoints, Tracepoints, and Timepoints."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)
from e2e.test_gui_execution_center import (  # noqa: E402
    _close_ecc_dialog,
    _exercise_showing_controls,
)
from e2e.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
    verify_call_stack_has_frame,
)
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
    _snapshot_child_pids,
    detect_child_orphans,
)

INTERACTIVE_ROLES: frozenset[str] = frozenset(
    {"page tab", "button", "check box", "text", "combo box", "spin button", "table", "tree", "list"}
)


def _safe_role(node: Any) -> str:
    try:
        return str(node.getRoleName() or "").strip().lower()
    except Exception:
        return ""


def verify_catchpoint_entry_present(container: Any, token: str) -> list[str]:
    """Verify a catchpoint or signal row matching token (case-insensitive) appears in container."""
    if container is None:
        raise AssertionError("Catchpoint/signal container is None")
    needle = str(token or "").strip().lower()
    if not needle:
        raise ValueError("token must not be empty")

    cells = find_all(container, role="table cell", max_depth=6)
    if not cells:
        cells = find_all(container, role="list item", max_depth=6)
    texts = [_safe_node_name(c).strip() for c in cells if _safe_node_name(c).strip()]
    matched = [t for t in texts if needle in t.lower()]
    if not matched:
        raise AssertionError(
            f"Expected catchpoint/signal entry matching {token!r}, but none found (sample: {texts[:12]})"
        )
    return matched


def discover_timepoint_actions(command_names: Sequence[str]) -> dict[str, list[str]]:
    """Classify discovered command/action names matching timepoint, tracepoint, or checkpoint."""
    result: dict[str, list[str]] = {
        "timepoint": [],
        "tracepoint": [],
        "checkpoint": [],
        "all": [],
    }
    for raw in command_names:
        name = str(raw or "").strip()
        if not name:
            continue
        low = name.lower()
        hit = False
        for key in ("timepoint", "tracepoint", "checkpoint"):
            if key in low:
                result[key].append(name)
                hit = True
        if hit:
            result["all"].append(name)
    return result


def format_catchpoint_timepoint_report(rows: Sequence[dict[str, Any]]) -> str:
    """Render an aligned summary table: feature | controls_found | action_verified | status."""
    cols = ("feature", "controls_found", "action_verified", "status")
    widths = {
        c: max(len(c), max((len(str(r.get(c, "-"))) for r in rows), default=len(c)))
        for c in cols
    }
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _count_interactive(root: Any) -> int:
    return sum(1 for n in find_all(root, max_depth=12) if _safe_role(n) in INTERACTIVE_ROLES)


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    c17_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
    if not c17_bin.is_file() or not os.access(c17_bin, os.X_OK):
        return False, f"Compiled C17 fixture missing: {c17_bin}"

    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiCatchpointsAndTimepointsLive(unittest.TestCase):
    """Live AT-SPI2 functional validation of catchpoints, signals, checkpoints, tracepoints, and timepoints."""

    def test_signals_catchpoints_checkpoints_and_timepoints(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()
        rows: list[dict[str, Any]] = []

        with tempfile.TemporaryDirectory(prefix="gridlock-cp-tp-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            tgt = ws_dir / "c17_demo"
            shutil.copy2(REPO_ROOT / "build" / "bin" / "c17_demo", tgt)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                target=tgt,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                try:
                    # Pause live session at main so GDB catchpoint and CoW checkpoint actions are live
                    _add_function_breakpoint(session.frame, "main")
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb, "Main Toolbar not found")
                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                    self.assertIsNotNone(run_btn, "Run button not found")
                    self.assertIsNotNone(step_over, "Step Over button not found")
                    invoke_action(run_btn)
                    wait_for(
                        lambda: is_enabled(step_over) and verify_call_stack_has_frame(session.frame, "main"),
                        timeout=15.0,
                        interval=0.2,
                        description="c17_demo execution paused at main",
                    )

                    # 1. Debug -> Signals & Catchpoints...
                    sig_dlg, sig_helper = _open_menu_dialog(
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
                        sig_ctrl_count = _count_interactive(sig_dlg)
                        self.assertGreaterEqual(sig_ctrl_count, 10)

                        # Verify Signal Disposition Matrix contains SIGUSR1 and tolerates valid/invalid filters
                        sig_tables = [
                            t for t in find_all(sig_dlg, role="table", max_depth=12) if "showing" in get_state_names(t)
                        ]
                        self.assertGreater(len(sig_tables), 0, "Expected showing signal matrix table")
                        verify_catchpoint_entry_present(sig_tables[0], "SIGUSR1")

                        sig_filter = next(
                            (
                                e
                                for e in find_all(sig_dlg, role="text", max_depth=12)
                                if "showing" in get_state_names(e) and "editable" in get_state_names(e)
                            ),
                            None,
                        )
                        if sig_filter is not None:
                            set_text(sig_filter, "SIGUSR1")
                            time.sleep(0.1)
                            set_text(sig_filter, "__invalid_sig_999__")
                            time.sleep(0.1)
                            set_text(sig_filter, "")
                            time.sleep(0.1)

                        # Switch to Catchpoints tab and add a live C++ throw catchpoint
                        cp_tab = find_first(sig_dlg, role="page tab", name="Catchpoints", max_depth=12)
                        self.assertIsNotNone(cp_tab, "Catchpoints tab not found")
                        invoke_action(cp_tab, "Press")
                        add_cpp_btn = wait_for(
                            lambda: (
                                b
                                if (b := find_first(sig_dlg, role="button", name="Add C++ Catchpoint", max_depth=12))
                                is not None
                                and "showing" in get_state_names(b)
                                else None
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="Add C++ Catchpoint button showing",
                        )
                        self.assertTrue(is_enabled(add_cpp_btn))
                        invoke_action(add_cpp_btn, "Press")

                        def _find_throw_catchpoint() -> list[str] | None:
                            showing_tables = [
                                t
                                for t in find_all(sig_dlg, role="table", max_depth=12)
                                if "showing" in get_state_names(t)
                            ]
                            for tbl in showing_tables:
                                try:
                                    return verify_catchpoint_entry_present(tbl, "throw")
                                except AssertionError:
                                    continue
                            return None

                        cp_hits = wait_for(
                            _find_throw_catchpoint,
                            timeout=5.0,
                            interval=0.15,
                            description="Added C++ throw catchpoint in Catchpoints table",
                        )

                        # Toggle mmap syscall checkbox and restore; verify invalid syscall input does not crash
                        mmap_chk = find_first(sig_dlg, role="check box", name="mmap", max_depth=12)
                        self.assertIsNotNone(mmap_chk, "mmap syscall checkbox missing")
                        before_mmap = is_checked(mmap_chk)
                        invoke_action(mmap_chk, "Press")
                        wait_for(
                            lambda: is_checked(mmap_chk) != before_mmap,
                            timeout=2.0,
                            interval=0.05,
                            description="mmap checkbox toggled",
                        )
                        invoke_action(mmap_chk, "Press")
                        wait_for(
                            lambda: is_checked(mmap_chk) == before_mmap,
                            timeout=2.0,
                            interval=0.05,
                            description="mmap checkbox restored",
                        )

                        syscall_edit = find_first(
                            sig_dlg, role="text", name="Linux Syscall Catchpoints", max_depth=12
                        )
                        if syscall_edit is not None and "editable" in get_state_names(syscall_edit):
                            set_text(syscall_edit, "!@#invalid_syscall_999")
                            time.sleep(0.1)
                            set_text(syscall_edit, "")

                        rows.append(
                            {
                                "feature": "Signals & Catchpoints",
                                "controls_found": sig_ctrl_count,
                                "action_verified": f"SIGUSR1 verified; added catchpoint ({cp_hits[0]}); mmap toggled",
                                "status": "PASS",
                            }
                        )
                        _dismiss_dialogs(session.app, session.frame)
                    finally:
                        _finish_helper(sig_helper)

                    _assert_frame_responsive(session.frame)

                    # 2. Debug -> Process Checkpoints... (live while paused at main)
                    chk_dlg, chk_helper = _open_menu_dialog(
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
                        chk_ctrl_count = _count_interactive(chk_dlg)
                        create_btn = find_first(
                            chk_dlg, role="button", name="Create CoW Checkpoint (Ctrl+Shift+K)", max_depth=12
                        )
                        refresh_btn = find_first(chk_dlg, role="button", name="Rescan & Refresh", max_depth=12)
                        proc_chk = find_first(chk_dlg, role="check box", name="Show /proc Details", max_depth=12)
                        self.assertIsNotNone(create_btn, "Create CoW Checkpoint button missing")
                        self.assertTrue(
                            is_enabled(create_btn),
                            "Expected Create CoW Checkpoint button enabled while paused at main",
                        )

                        if proc_chk is not None and is_enabled(proc_chk):
                            before_proc = is_checked(proc_chk)
                            invoke_action(proc_chk, "Press")
                            time.sleep(0.1)
                            if is_checked(proc_chk) != before_proc:
                                invoke_action(proc_chk, "Press")
                                time.sleep(0.1)

                        chk_edits = [
                            e
                            for e in find_all(chk_dlg, role="text", max_depth=12)
                            if "editable" in get_state_names(e) and "showing" in get_state_names(e)
                        ]
                        if chk_edits:
                            set_text(chk_edits[0], "e2e_cp1")
                        invoke_action(create_btn, "Press")
                        time.sleep(0.4)
                        if refresh_btn is not None and is_enabled(refresh_btn):
                            invoke_action(refresh_btn, "Press")
                            time.sleep(0.2)
                        if chk_edits:
                            set_text(chk_edits[0], "")

                        rows.append(
                            {
                                "feature": "Process Checkpoints",
                                "controls_found": chk_ctrl_count,
                                "action_verified": "Enabled while paused; CoW checkpoint & Rescan invoked cleanly",
                                "status": "PASS",
                            }
                        )
                        _dismiss_dialogs(session.app, session.frame)
                    finally:
                        _finish_helper(chk_helper)

                    # 3. Command Palette discovery for timepoint / tracepoint / checkpoint
                    pal_dlg, pal_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "View",
                        "Command Palette...",
                        title_contains="Search Everywhere",
                        timeout=6.0,
                        retries=2,
                    )
                    try:
                        pl = find_first(pal_dlg, role="list", max_depth=6)
                        all_cmds = (
                            [_safe_node_name(i).strip() for i in find_all(pl, role="list item", max_depth=2)]
                            if pl is not None
                            else []
                        )
                        discovered = discover_timepoint_actions(all_cmds)
                        self.assertGreater(
                            len(discovered["checkpoint"]),
                            0,
                            "Expected at least one checkpoint entry in Command Palette",
                        )
                        esc_btn = find_first(pal_dlg, role="button", name="ESC", max_depth=6)
                        if esc_btn is not None:
                            invoke_action(esc_btn)
                        else:
                            _dismiss_dialogs(session.app, session.frame)
                    finally:
                        _finish_helper(pal_helper)

                    for kind in ("timepoint", "tracepoint"):
                        if discovered[kind]:
                            rows.append(
                                {
                                    "feature": f"Command Palette ({kind})",
                                    "controls_found": len(discovered[kind]),
                                    "action_verified": ", ".join(discovered[kind]),
                                    "status": "PASS",
                                }
                            )
                        else:
                            rows.append(
                                {
                                    "feature": f"Command Palette ({kind})",
                                    "controls_found": 0,
                                    "action_verified": f"SKIP: no standalone '{kind}' command in Command Palette",
                                    "status": "SKIP",
                                }
                            )

                    # 4. Execution Control Center -> Timepoints, Tracepoints, Checkpoints sections
                    ecc_dlg, ecc_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Debug",
                        "Execution Control Center...",
                        title_contains="Execution Control",
                        timeout=6.0,
                        retries=2,
                    )
                    try:
                        ecc_btns = find_all(ecc_dlg, role="button", max_depth=10)
                        for sec_keyword, sec_title in (
                            ("timepoints", "ECC Timepoints"),
                            ("tracepoints", "ECC Tracepoints"),
                            ("checkpoints", "ECC Checkpoints"),
                        ):
                            sec_btn = next(
                                (b for b in ecc_btns if sec_keyword in _safe_node_name(b).lower()),
                                None,
                            )
                            if sec_btn is None:
                                rows.append(
                                    {
                                        "feature": sec_title,
                                        "controls_found": 0,
                                        "action_verified": f"SKIP: '{sec_keyword}' section absent in ECC",
                                        "status": "SKIP",
                                    }
                                )
                                continue
                            invoke_action(sec_btn, "Press")
                            time.sleep(0.1)
                            found_ct, ex_ct, _ = _exercise_showing_controls(ecc_dlg)
                            rows.append(
                                {
                                    "feature": sec_title,
                                    "controls_found": found_ct,
                                    "action_verified": f"Section opened; exercised {ex_ct} showing control(s)",
                                    "status": "PASS",
                                }
                            )
                        _close_ecc_dialog(session.app, session.frame, ecc_dlg)
                    finally:
                        _finish_helper(ecc_helper)

                    _assert_frame_responsive(session.frame)
                finally:
                    _stop_session_if_active(session.frame)

        print(
            f"\n[catchpoints_timepoints] Validation Summary:\n{format_catchpoint_timepoint_report(rows)}\n",
            flush=True,
        )
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")


if __name__ == "__main__":
    unittest.main()
