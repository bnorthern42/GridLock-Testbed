"""Live pyatspi deep walkthrough of GridLock's Execution Control Center (idle sections/tabs + paused 2-rank MPI)."""

from __future__ import annotations

import os
import re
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
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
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
    find_visible_dialog,
)

ECC_INTERACTIVE_ROLES: tuple[str, ...] = (
    "page tab",
    "button",
    "check box",
    "text",
    "combo box",
    "spin button",
    "table",
    "tree",
)

ECC_DESTRUCTIVE_OR_MODAL_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bkill\b", "destructive process kill action"),
    (r"\bdelete\b", "destructive delete action"),
    (r"\breset\b", "destructive reset action"),
    (r"\bclear all\b", "destructive clear-all action"),
    (r"\babort\b", "destructive abort action"),
    (r"\bremove\b", "destructive remove action"),
    (r"\bbrowse\b", "opens native file chooser dialog"),
    (r"\+\s*new event point", "opens event creation modal/state mutation"),
    (r"\bopen signals\b", "opens nested Signals & Catchpoints dialog"),
    (r"\bopen process checkpoints\b", "opens nested Process Checkpoints dialog"),
    (r"\bopen full hit history\b", "opens nested hit history view"),
    (r"\bopen in caliper\b", "switches dock to Caliper Report"),
    (r"\bplot\b", "opens separate plot dialog"),
    (r"\bredock\b", "redocks floating ECC window"),
    (r"\bclose\b", "closes ECC window"),
    (r"\bscroll left\b", "tab bar scroll chrome"),
    (r"\bscroll right\b", "tab bar scroll chrome"),
)


def _safe_role(node: Any) -> str:
    try:
        return str(node.getRoleName() or "").strip().lower()
    except Exception:
        return ""


def _clean_section_label(raw: str) -> str:
    cleaned = re.sub(r"^[^\w]+", "", str(raw or "").strip()).strip()
    return cleaned or str(raw or "").strip()


def classify_ecc_control(role: str, name: str) -> tuple[bool, str]:
    """Classify an Execution Control Center control as safe vs. destructive/modal/chrome."""
    r = str(role or "").strip().lower()
    n = str(name or "").strip()
    n_low = n.lower()

    if r == "button":
        if not n_low:
            return False, "unnamed icon/inline button"
        for pattern, reason in ECC_DESTRUCTIVE_OR_MODAL_PATTERNS:
            if re.search(pattern, n_low):
                return False, reason
    return True, ""


def audit_ecc_dialog_controls(dialog_node: Any) -> dict[str, Any]:
    """Catalog and group interactive controls inside the Execution Control Center window."""
    by_role: dict[str, int] = {r: 0 for r in ECC_INTERACTIVE_ROLES}
    safe: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    tabs: list[str] = []
    sections: list[str] = []

    for node in find_all(dialog_node, max_depth=10):
        role = _safe_role(node)
        if role not in by_role:
            continue
        name = _safe_node_name(node).strip()
        by_role[role] += 1
        if role == "page tab" and name:
            tabs.append(name)

        is_safe, reason = classify_ecc_control(role, name)
        entry = {"role": role, "name": name, "node": node, "skip_reason": reason}
        if is_safe:
            safe.append(entry)
            if role == "button" and name:
                sections.append(name)
        else:
            skipped.append(entry)

    total = sum(by_role.values())
    return {
        "total": total,
        "by_role": by_role,
        "safe": safe,
        "skipped": skipped,
        "tabs": tabs,
        "sections": sections,
    }


def parse_gdb_signal_disposition(gdb_output: str, signal_name: str) -> dict[str, bool] | None:
    """Parse 'info signals <SIG>' output into {'stop', 'print', 'pass'} booleans."""
    sig = str(signal_name or "").strip()
    if not sig:
        return None
    pat = re.compile(rf"^\s*{re.escape(sig)}\s+(Yes|No)\s+(Yes|No)\s+(Yes|No)\b", re.IGNORECASE | re.MULTILINE)
    m = pat.search(str(gdb_output or ""))
    if not m:
        return None
    return {
        "stop": m.group(1).lower() == "yes",
        "print": m.group(2).lower() == "yes",
        "pass": m.group(3).lower() == "yes",
    }


def parse_gdb_breakpoint_enabled(gdb_output: str, symbol: str = "main") -> bool | None:
    """Parse GDB 'info breakpoints' output to determine if the breakpoint matching symbol is enabled (y/n)."""
    sym = str(symbol or "").strip()
    if not sym:
        return None
    for line in str(gdb_output or "").splitlines():
        if sym in line:
            m = re.search(r"\bbreakpoint\s+\S+\s+(y|n)\b", line, re.IGNORECASE)
            if m:
                return m.group(1).lower() == "y"
    return None


def format_ecc_coverage_report(rows: Sequence[dict[str, Any]]) -> str:
    """Render an aligned coverage table: section | controls_found | exercised | skipped | status."""
    cols = ("section", "controls_found", "exercised", "skipped", "status")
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


def _read_text_safe(node: Any) -> str:
    try:
        ti = node.queryText()
        count = int(getattr(ti, "characterCount", 0))
        if count <= 0:
            return ""
        return str(ti.getText(0, min(count, 2048)) or "")
    except Exception:
        return ""


def _exercise_showing_controls(ecc_dlg: Any) -> tuple[int, int, list[tuple[str, str]]]:
    """Safely exercise showing editable text, spin button, and checkbox controls; restore defaults."""
    found_showing = 0
    exercised = 0
    skipped_reasons: list[tuple[str, str]] = []

    for node in find_all(ecc_dlg, max_depth=10):
        role = _safe_role(node)
        if role not in ECC_INTERACTIVE_ROLES:
            continue
        states = get_state_names(node)
        if "showing" not in states:
            continue
        found_showing += 1
        name = _safe_node_name(node).strip()
        is_safe, reason = classify_ecc_control(role, name)
        if not is_safe:
            skipped_reasons.append((f"{role}:{name or '(unnamed)'}", reason))
            continue

        if role == "text":
            if "editable" in states and "enabled" in states and "read-only" not in states:
                orig = _read_text_safe(node)
                try:
                    set_text(node, "e2e_probe")
                    if _read_text_safe(node) == "e2e_probe":
                        exercised += 1
                finally:
                    try:
                        set_text(node, orig)
                    except Exception:
                        pass
        elif role == "spin button":
            if "enabled" in states:
                try:
                    val_iface = node.queryValue()
                    orig_val = float(val_iface.currentValue)
                    min_v = float(getattr(val_iface, "minimumValue", 0.0))
                    max_v = float(getattr(val_iface, "maximumValue", orig_val + 10.0))
                    target_val = orig_val + 1.0 if orig_val + 1.0 <= max_v else max(min_v, orig_val - 1.0)
                    if target_val != orig_val:
                        set_spin_value(node, target_val)
                        exercised += 1
                        set_spin_value(node, orig_val)
                except Exception:
                    pass
        elif role == "check box":
            if "enabled" in states:
                before = is_checked(node)
                try:
                    invoke_action(node, "Press")
                    time.sleep(0.05)
                    exercised += 1
                finally:
                    if is_checked(node) != before:
                        try:
                            invoke_action(node, "Press")
                            time.sleep(0.05)
                        except Exception:
                            pass

    return found_showing, exercised, skipped_reasons


def _close_ecc_dialog(app: Any, main_frame: Any, ecc_dlg: Any) -> None:
    close_btn = find_first(ecc_dlg, role="button", name="Close EXECUTION CONTROL CENTER", max_depth=6)
    if close_btn is not None and is_enabled(close_btn):
        invoke_action(close_btn, "Press")
    else:
        _dismiss_dialogs(app, main_frame)
    wait_for(
        lambda: find_visible_dialog(app, main_frame, title_contains="Execution Control") is None,
        timeout=5.0,
        interval=0.1,
        description="Execution Control Center closed",
    )


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    mpi_bin = REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo"
    if not mpi_bin.is_file() or not os.access(mpi_bin, os.X_OK):
        return False, f"MPI fixture binary missing: {mpi_bin}"

    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiExecutionCenterLive(unittest.TestCase):
    """Live AT-SPI2 functional walkthrough of GridLock's Execution Control Center."""

    def test_execution_control_center_full_walkthrough_and_paused_mpi(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()
        rows: list[dict[str, Any]] = []
        all_skips: dict[str, str] = {}

        with tempfile.TemporaryDirectory(prefix="gridlock-ecc-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            tgt = ws_dir / "hpc_c_mpi_halo"
            shutil.copy2(REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo", tgt)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                target=tgt,
                extra_args=["--ranks", "2", "--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                try:
                    # Phase 1: Open Execution Control Center and exercise every tab and sidebar section
                    ecc_dlg, helper = _open_menu_dialog(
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
                        audit = audit_ecc_dialog_controls(ecc_dlg)
                        self.assertGreaterEqual(
                            audit["total"],
                            20,
                            f"Expected >= 20 controls in Execution Control Center, found {audit['total']}",
                        )
                        for sk in audit["skipped"]:
                            all_skips[f"{sk['role']}:{sk['name'] or '(unnamed)'}"] = sk["skip_reason"]

                        # Exercise every page tab in the detail inspector
                        tab_nodes = find_all(ecc_dlg, role="page tab", max_depth=8)
                        tabs_exercised = 0
                        for tab in tab_nodes:
                            tname = _safe_node_name(tab).strip()
                            if not tname:
                                continue
                            if "showing" in get_state_names(tab):
                                invoke_action(tab, "Press")
                                time.sleep(0.06)
                                tabs_exercised += 1
                        rows.append(
                            {
                                "section": f"Inspector Tabs ({len(tab_nodes)})",
                                "controls_found": len(tab_nodes),
                                "exercised": tabs_exercised,
                                "skipped": len(tab_nodes) - tabs_exercised,
                                "status": "PASS",
                            }
                        )

                        # Exercise every safe sidebar section button
                        sidebar_buttons = [
                            entry["node"]
                            for entry in audit["safe"]
                            if entry["role"] == "button" and "showing" in get_state_names(entry["node"])
                        ]
                        self.assertGreaterEqual(
                            len(sidebar_buttons),
                            8,
                            f"Expected >= 8 sidebar sections in ECC, found {len(sidebar_buttons)}",
                        )
                        for btn in sidebar_buttons:
                            raw_label = _safe_node_name(btn).strip()
                            label = _clean_section_label(raw_label)
                            invoke_action(btn, "Press")
                            time.sleep(0.08)
                            found_ct, ex_ct, sk_list = _exercise_showing_controls(ecc_dlg)
                            for sk_key, sk_reason in sk_list:
                                all_skips[sk_key] = sk_reason
                            rows.append(
                                {
                                    "section": label,
                                    "controls_found": found_ct,
                                    "exercised": ex_ct + 1,  # +1 for section navigation press
                                    "skipped": len(sk_list),
                                    "status": "PASS",
                                }
                            )

                        _close_ecc_dialog(session.app, session.frame, ecc_dlg)
                    finally:
                        _finish_helper(helper)

                    _assert_frame_responsive(session.frame)

                    # Phase 2: Pause at main on 2-rank MPI session and verify live state inside ECC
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
                        timeout=20.0,
                        interval=0.25,
                        description="2-rank MPI execution paused at main",
                    )

                    paused_dlg, paused_helper = _open_menu_dialog(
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
                        paused_audit = audit_ecc_dialog_controls(paused_dlg)
                        # Verify Breakpoints section reflects the live 'main' breakpoint
                        bp_sec = next(
                            (
                                e["node"]
                                for e in paused_audit["safe"]
                                if e["role"] == "button" and "breakpoints" in e["name"].lower()
                            ),
                            None,
                        )
                        if bp_sec is not None:
                            invoke_action(bp_sec, "Press")
                            time.sleep(0.1)

                        cells = [
                            _safe_node_name(c).strip()
                            for c in find_all(paused_dlg, role="table cell", max_depth=10)
                            if _safe_node_name(c).strip()
                        ]
                        self.assertTrue(
                            any("main" in c for c in cells),
                            f"Expected paused ECC Breakpoints table to reflect 'main' (cells sample: {cells[:12]})",
                        )

                        # Verify Execution Scope section exposes live rank lockstep / thread controls
                        scope_sec = next(
                            (
                                e["node"]
                                for e in paused_audit["safe"]
                                if e["role"] == "button" and "execution scope" in e["name"].lower()
                            ),
                            None,
                        )
                        self.assertIsNotNone(scope_sec, "Execution Scope section button missing")
                        invoke_action(scope_sec, "Press")
                        time.sleep(0.1)
                        scope_combos = [
                            c
                            for c in find_all(paused_dlg, role="combo box", max_depth=10)
                            if "showing" in get_state_names(c) and is_enabled(c)
                        ]
                        self.assertGreater(
                            len(scope_combos),
                            0,
                            "Expected enabled Execution Scope combo box controls during paused MPI session",
                        )
                        # Verify mutating a real ECC setting (toggling breakpoint 'Enabled' checkbox)
                        # propagates directly to the main debugger Breakpoints dock ('[fn] main' checked -> unchecked -> checked)!
                        if bp_sec is not None:
                            invoke_action(bp_sec, "Press")
                            time.sleep(0.15)

                        def _find_main_bp_tree_item() -> Any | None:
                            bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                            if bp_panel is None:
                                return None
                            bp_tree = find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
                            if bp_tree is None:
                                return None
                            for cell in find_all(bp_tree, role="table cell", max_depth=4):
                                if "main" in _safe_node_name(cell):
                                    return cell
                            return None

                        main_bp_cell = wait_for(
                            _find_main_bp_tree_item,
                            timeout=4.0,
                            interval=0.1,
                            description="Breakpoints dock '[fn] main' tree item",
                        )
                        self.assertTrue(
                            is_checked(main_bp_cell),
                            "Expected '[fn] main' breakpoint initially checked in main Breakpoints dock",
                        )

                        enabled_cb = wait_for(
                            lambda: next(
                                (
                                    cb
                                    for cb in find_all(paused_dlg, role="check box", name="Enabled", max_depth=10)
                                    if "showing" in get_state_names(cb) and is_enabled(cb)
                                ),
                                None,
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="ECC Breakpoint detail 'Enabled' checkbox",
                        )
                        self.assertTrue(is_checked(enabled_cb), "Expected ECC 'Enabled' checkbox initially checked")

                        # Disable breakpoint via ECC and confirm main Breakpoints dock reflects unchecked state
                        invoke_action(enabled_cb, "Press")
                        wait_for(
                            lambda: not is_checked(enabled_cb),
                            timeout=3.0,
                            interval=0.05,
                            description="ECC 'Enabled' checkbox unchecked",
                        )
                        wait_for(
                            lambda: (c := _find_main_bp_tree_item()) is not None and not is_checked(c),
                            timeout=4.0,
                            interval=0.1,
                            description="Main Breakpoints dock '[fn] main' unchecked after ECC disable",
                        )

                        # Re-enable breakpoint via ECC and confirm main Breakpoints dock reflects checked state again
                        invoke_action(enabled_cb, "Press")
                        wait_for(
                            lambda: is_checked(enabled_cb),
                            timeout=3.0,
                            interval=0.05,
                            description="ECC 'Enabled' checkbox re-checked",
                        )
                        wait_for(
                            lambda: (c := _find_main_bp_tree_item()) is not None and is_checked(c),
                            timeout=4.0,
                            interval=0.1,
                            description="Main Breakpoints dock '[fn] main' re-checked after ECC enable",
                        )

                        rows.append(
                            {
                                "section": "Paused MPI (2 ranks)",
                                "controls_found": paused_audit["total"],
                                "exercised": 4 + len(scope_combos),
                                "skipped": len(paused_audit["skipped"]),
                                "status": "PASS",
                            }
                        )
                        _close_ecc_dialog(session.app, session.frame, paused_dlg)
                    finally:
                        _finish_helper(paused_helper)
                finally:
                    _stop_session_if_active(session.frame)

        print(
            f"\n[ecc] Execution Control Center Coverage Summary:\n{format_ecc_coverage_report(rows)}\n"
            f"[ecc] Skipped destructive/modal controls ({len(all_skips)}):",
            flush=True,
        )
        for k in sorted(all_skips):
            print(f"  - {k}: {all_skips[k]}", flush=True)

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")


if __name__ == "__main__":
    unittest.main()
