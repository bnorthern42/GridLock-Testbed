"""Live pyatspi deep walkthrough of GridLock's Execution Control Center (idle sections/tabs + paused 2-rank MPI)."""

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
from e2e.test_gui_debugger_edge_cases import (  # noqa: E402
    _find_gdb_console_controls,
    _read_text_tail,
    _send_gdb_cmd,
    find_child_debugger_pids,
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
    """Parse 'info signals <SIG>' output (optional [Rank N] prefix) into {'stop', 'print', 'pass'} booleans."""
    sig = str(signal_name or "").strip()
    if not sig:
        return None
    pat = re.compile(
        rf"^\s*(?:\[Rank\s+\d+\]\s*)?{re.escape(sig)}\s+(Yes|No)\s+(Yes|No)\s+(Yes|No)\b",
        re.IGNORECASE | re.MULTILINE,
    )
    matches = list(pat.finditer(str(gdb_output or "")))
    if not matches:
        return None
    m = matches[-1]
    return {
        "stop": m.group(1).lower() == "yes",
        "print": m.group(2).lower() == "yes",
        "pass": m.group(3).lower() == "yes",
    }


def parse_gdb_breakpoint_enabled(gdb_output: str, symbol: str = "main") -> bool | None:
    """Parse GDB 'info breakpoints' output to determine if the latest breakpoint matching symbol is enabled (y/n)."""
    sym = str(symbol or "").strip()
    if not sym:
        return None
    result: bool | None = None
    for line in str(gdb_output or "").splitlines():
        if sym in line:
            m = re.search(r"\bbreakpoint\s+\S+\s+(y|n)\b", line, re.IGNORECASE)
            if m:
                result = m.group(1).lower() == "y"
    return result


def parse_timepoint_elapsed_metrics(
    summary_text: str,
    table_cells: Sequence[str] = (),
) -> dict[str, Any] | None:
    """Parse Timepoint Timing Metrics summary banner and/or duration cells into structured elapsed metrics."""
    duration_re = re.compile(r"\b([0-9]+(?:\.[0-9]+)?)\s*(ns|us|\u00b5s|\u03bcs|ms|s)\b", re.IGNORECASE)
    cell_durations_ms: list[float] = []
    for raw_cell in table_cells:
        for m in duration_re.finditer(str(raw_cell or "")):
            val = float(m.group(1))
            unit = m.group(2).lower()
            if unit == "ns":
                cell_durations_ms.append(val / 1_000_000.0)
            elif unit in ("us", "\u00b5s", "\u03bcs"):
                cell_durations_ms.append(val / 1_000.0)
            elif unit == "ms":
                cell_durations_ms.append(val)
            elif unit == "s":
                cell_durations_ms.append(val * 1_000.0)

    text = str(summary_text or "")
    sum_re = re.compile(
        r"Samples:\s*(\d+)\D+Avg:\s*([0-9]+(?:\.[0-9]+)?)\s*ms\D+"
        r"Min:\s*([0-9]+(?:\.[0-9]+)?)\s*ms\D+Max:\s*([0-9]+(?:\.[0-9]+)?)\s*ms"
        r"(?:\D+Skew:\s*([0-9]+(?:\.[0-9]+)?)\s*%)?",
        re.IGNORECASE,
    )
    sm = sum_re.search(text)
    if sm:
        samples = int(sm.group(1))
        if samples > 0:
            return {
                "samples": samples,
                "avg_ms": float(sm.group(2)),
                "min_ms": float(sm.group(3)),
                "max_ms": float(sm.group(4)),
                "skew_pct": float(sm.group(5)) if sm.group(5) is not None else None,
                "cell_durations_ms": cell_durations_ms,
            }

    if cell_durations_ms:
        return {
            "samples": len(cell_durations_ms),
            "avg_ms": sum(cell_durations_ms) / len(cell_durations_ms),
            "min_ms": min(cell_durations_ms),
            "max_ms": max(cell_durations_ms),
            "skew_pct": None,
            "cell_durations_ms": cell_durations_ms,
        }
    return None


def parse_per_rank_pc(gdb_output: str) -> dict[int, str]:
    """Parse multi-rank GDB Console 'p/x $pc' output and return the latest hex PC per MPI rank."""
    pcs: dict[int, str] = {}
    pat = re.compile(r"\[Rank\s+(\d+)\]\s+\$\d+\s*=\s*(0x[0-9a-fA-F]+)")
    for m in pat.finditer(str(gdb_output or "")):
        pcs[int(m.group(1))] = m.group(2)
    return pcs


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


def _gdb_console_cmd_delta(frame: Any, cmd: str, wait_s: float = 0.5) -> str:
    """Send cmd to the live GDB Console and return only the newly appended output."""
    _, _, out_view = _find_gdb_console_controls(frame)
    before = _read_text_tail(out_view, max_chars=32000)
    after = _send_gdb_cmd(frame, cmd, wait_s=wait_s)
    if after.startswith(before):
        return after[len(before) :]
    return after[-2400:]


def _select_combo_item_by_text(combo: Any, needle: str) -> str:
    """Select an option matching needle (case-insensitive) inside a Qt6 QComboBox and verify currentText() changes."""
    low = needle.lower()
    items = find_all(combo, role="list item", max_depth=4)
    if not items:
        items = find_all(combo, role="menu item", max_depth=4)
    target_idx = -1
    target_text = ""
    for idx, item in enumerate(items):
        txt = _safe_node_name(item).strip()
        if low in txt.lower():
            target_idx = idx
            target_text = txt
            break
    if target_idx < 0:
        seen = [_safe_node_name(it).strip() for it in items]
        raise AssertionError(f"Combo box {_safe_node_name(combo)!r} missing item matching {needle!r} (seen: {seen})")

    if low in _safe_node_name(combo).strip().lower():
        return target_text

    # Try pure AT-SPI2 selection interface first
    lst = find_first(combo, role="list", max_depth=2)
    if lst is not None:
        try:
            lst.querySelection().selectChild(target_idx)
            time.sleep(0.15)
            if low in _safe_node_name(combo).strip().lower():
                return target_text
        except Exception:
            pass

    # Fallback: open QComboBox popup via AT-SPI2 Press and navigate deterministically via Home + Down*idx + Return
    xdo = shutil.which("xdotool")
    if not xdo:
        raise AssertionError(f"xdotool required to change QComboBox to {target_text!r}")
    invoke_action(combo)
    time.sleep(0.2)
    keys = ["Home"] + (["Down"] * target_idx) + ["Return"]
    subprocess.run([xdo, "key", "--delay", "45", *keys], shell=False, check=False, timeout=5.0)
    wait_for(
        lambda: low in _safe_node_name(combo).strip().lower(),
        timeout=4.0,
        interval=0.08,
        description=f"QComboBox switched to {target_text!r}",
    )
    time.sleep(0.15)
    return target_text


def _find_ecc_sidebar_button(ecc_dlg: Any, label_substring: str) -> Any:
    """Find an ECC sidebar navigation button matching label_substring."""
    low = label_substring.lower()
    btn = next(
        (
            b
            for b in find_all(ecc_dlg, role="button", max_depth=10)
            if "showing" in get_state_names(b) and low in _safe_node_name(b).lower()
        ),
        None,
    )
    if btn is None:
        raise AssertionError(f"ECC sidebar button matching {label_substring!r} not found")
    return btn


def _find_signal_row_cells(ecc_dlg: Any, signal_name: str) -> tuple[Any, Any, Any]:
    """Return the (Stop, Print, Pass) table cell nodes on signal_name's row in execSignalDispositionTable."""
    tbl = next(
        (
            t
            for t in find_all(ecc_dlg, role="table", max_depth=10)
            if "showing" in get_state_names(t)
        ),
        None,
    )
    if tbl is None:
        raise AssertionError("Visible Signal Disposition table not found in ECC")

    ti = tbl.queryTable()
    target_row = -1
    for r in range(int(ti.nRows)):
        c0 = ti.getAccessibleAt(r, 0)
        if c0 is not None and _safe_node_name(c0).strip().upper() == signal_name.upper():
            target_row = r
            break
    if target_row < 0:
        raise AssertionError(f"Signal row {signal_name!r} not found in ECC Signal Disposition table")

    cells = [ti.getAccessibleAt(target_row, col) for col in (1, 2, 3)]
    if any(c is None for c in cells):
        raise AssertionError(f"Signal row {signal_name!r} missing Stop/Print/Pass cells")
    return cells[0], cells[1], cells[2]


def _click_ecc_table_cell(pid: int, cell: Any) -> None:
    """Activate the floating ECC window and click the left-side checkbox area of an ECC table cell."""
    import pyatspi  # type: ignore[import-not-found]

    ecc_wid = _find_ecc_x11_window_id(pid)
    if ecc_wid:
        subprocess.run(["xdotool", "windowactivate", "--sync", ecc_wid], shell=False, check=False)
        time.sleep(0.08)
    ext = cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    if ext.x <= 0 or ext.y <= 0 or ext.width <= 0 or ext.height <= 0:
        raise AssertionError(f"Invalid ECC table cell extents: ({ext.x},{ext.y},{ext.width}x{ext.height})")
    cx = int(ext.x) + min(16, max(4, int(ext.width) // 2))
    cy = int(ext.y) + max(4, int(ext.height) // 2)
    subprocess.run(["xdotool", "mousemove", "--sync", str(cx), str(cy), "click", "1"], shell=False, check=False)
    time.sleep(0.18)


def _find_ecc_x11_window_id(pid: int) -> str | None:
    """Return the X11 window ID of the floating Execution Control Center window owned by pid, if found."""
    proc = subprocess.run(
        ["xdotool", "search", "--pid", str(pid)],
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )
    for wid in reversed(proc.stdout.split()):
        np = subprocess.run(
            ["xdotool", "getwindowname", wid],
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        )
        if "execution control" in np.stdout.lower():
            return wid
    return None


def _open_create_event_point_from_ecc(session: GridLockSession, ecc_dlg: Any) -> Any:
    """Raise ECC and click '+ New Event Point' via bounded XTEST click so modal exec() never blocks pyatspi."""
    import pyatspi  # type: ignore[import-not-found]

    new_btn = wait_for(
        lambda: next(
            (
                b
                for b in find_all(ecc_dlg, role="button", name="+ New Event Point", max_depth=10)
                if "showing" in get_state_names(b) and is_enabled(b)
            ),
            None,
        ),
        timeout=4.0,
        interval=0.08,
        description="showing '+ New Event Point' button in ECC",
    )
    ecc_wid = _find_ecc_x11_window_id(session.pid)
    for attempt in range(2):
        if ecc_wid:
            subprocess.run(["xdotool", "windowactivate", "--sync", ecc_wid], shell=False, check=False)
            time.sleep(0.12)
        ext = new_btn.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        if ext.x <= 0 or ext.y <= 0 or ext.width <= 0 or ext.height <= 0:
            raise AssertionError(
                f"Invalid '+ New Event Point' button extents: ({ext.x},{ext.y},{ext.width}x{ext.height})"
            )
        cx = int(ext.x + ext.width // 2)
        cy = int(ext.y + ext.height // 2)
        subprocess.run(["xdotool", "mousemove", "--sync", str(cx), str(cy), "click", "1"], shell=False, check=False)
        try:
            return wait_for(
                lambda: find_visible_dialog(session.app, session.frame, title_contains="Create Event Point"),
                timeout=3.0,
                interval=0.08,
                description=f"'Create Event Point' modal dialog (attempt {attempt + 1})",
            )
        except TimeoutError:
            if attempt == 1:
                raise
            time.sleep(0.2)
    raise AssertionError("Failed to open 'Create Event Point' modal dialog")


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
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        self.addCleanup(
            lambda: os.environ.pop("QT_QPA_PLATFORM", None)
            if saved_qpa is None
            else os.environ.__setitem__("QT_QPA_PLATFORM", saved_qpa)
        )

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

                        # Exercise Caliper Profiler ECC preset selection (Off -> runtime-report -> openmp-report -> Off)
                        cal_btn = _find_ecc_sidebar_button(ecc_dlg, "Caliper Profiler")
                        invoke_action(cal_btn, "Press")
                        time.sleep(0.15)
                        preset_combo = wait_for(
                            lambda: next(
                                (
                                    c
                                    for c in find_all(ecc_dlg, role="combo box", max_depth=10)
                                    if "showing" in get_state_names(c) and is_enabled(c)
                                ),
                                None,
                            ),
                            timeout=4.0,
                            interval=0.08,
                            description="Caliper Profiler Preset combo box",
                        )

                        def _caliper_page_text() -> str:
                            parts: list[str] = []
                            for n in find_all(ecc_dlg, max_depth=12):
                                if "showing" not in get_state_names(n):
                                    continue
                                r = _safe_role(n)
                                if r == "label":
                                    nm = _safe_node_name(n).strip()
                                    if nm:
                                        parts.append(nm)
                                elif r == "text":
                                    txt = _read_text_safe(n).strip()
                                    if txt:
                                        parts.append(txt)
                            return "\n".join(parts)

                        _select_combo_item_by_text(preset_combo, "runtime-report")
                        cal_rt_txt = wait_for(
                            lambda: (
                                txt
                                if "CALI_CONFIG=runtime-report" in (txt := _caliper_page_text())
                                else None
                            ),
                            timeout=3.0,
                            interval=0.08,
                            description="Caliper env summary showing CALI_CONFIG=runtime-report",
                        )
                        self.assertIn("CALI_CONFIG=runtime-report", cal_rt_txt)
                        self.assertIn("on", _safe_node_name(cal_btn).lower() + "\n" + cal_rt_txt.lower())

                        _select_combo_item_by_text(preset_combo, "openmp-report")
                        cal_omp_txt = wait_for(
                            lambda: (
                                txt
                                if "CALI_CONFIG=openmp-report" in (txt := _caliper_page_text())
                                else None
                            ),
                            timeout=3.0,
                            interval=0.08,
                            description="Caliper env summary showing CALI_CONFIG=openmp-report",
                        )
                        self.assertIn("CALI_CONFIG=openmp-report", cal_omp_txt)
                        self.assertIn("CALI_USE_OMPT=1", cal_omp_txt)

                        _select_combo_item_by_text(preset_combo, "Off")
                        cal_off_txt = wait_for(
                            lambda: (
                                txt
                                if "(disabled)" in (txt := _caliper_page_text()).lower()
                                or "profiling disabled" in txt.lower()
                                else None
                            ),
                            timeout=3.0,
                            interval=0.08,
                            description="Caliper Profiler restored to Off",
                        )
                        self.assertNotIn("CALI_CONFIG=", cal_off_txt)
                        rows.append(
                            {
                                "section": "Caliper Profiler Presets",
                                "controls_found": 3,
                                "exercised": 3,
                                "skipped": 0,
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

                        # Verify initial live GDB Console breakpoint enabled state via parse_gdb_breakpoint_enabled
                        bp_gdb_init = _gdb_console_cmd_delta(session.frame, "info breakpoints", wait_s=0.5)
                        self.assertIs(
                            parse_gdb_breakpoint_enabled(bp_gdb_init, "main"),
                            True,
                            f"Expected live GDB 'main' breakpoint initially enabled (y), got:\n{bp_gdb_init}",
                        )

                        # Disable breakpoint via ECC and confirm BOTH Breakpoints dock AND live GDB Console reflect 'n'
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
                        bp_gdb_disabled = wait_for(
                            lambda: (
                                out
                                if parse_gdb_breakpoint_enabled(
                                    (out := _gdb_console_cmd_delta(session.frame, "info breakpoints", wait_s=0.45)),
                                    "main",
                                )
                                is False
                                else None
                            ),
                            timeout=4.5,
                            interval=0.25,
                            description="Live GDB Console 'info breakpoints' reflecting main disabled (n)",
                        )
                        self.assertIs(parse_gdb_breakpoint_enabled(bp_gdb_disabled, "main"), False)

                        # Re-enable breakpoint via ECC and confirm BOTH Breakpoints dock AND live GDB Console reflect 'y'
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
                        bp_gdb_reenabled = wait_for(
                            lambda: (
                                out
                                if parse_gdb_breakpoint_enabled(
                                    (out := _gdb_console_cmd_delta(session.frame, "info breakpoints", wait_s=0.45)),
                                    "main",
                                )
                                is True
                                else None
                            ),
                            timeout=4.5,
                            interval=0.25,
                            description="Live GDB Console 'info breakpoints' reflecting main re-enabled (y)",
                        )
                        self.assertIs(parse_gdb_breakpoint_enabled(bp_gdb_reenabled, "main"), True)

                        # Mutate ECC Signal Disposition for SIGUSR1 and assert live GDB Console sync via parse_gdb_signal_disposition
                        sig_sec = _find_ecc_sidebar_button(paused_dlg, "Signal Disposition")
                        invoke_action(sig_sec, "Press")
                        time.sleep(0.2)
                        stop_cell, _print_cell, pass_cell = _find_signal_row_cells(paused_dlg, "SIGUSR1")

                        def _wait_gdb_sig_state(expected: dict[str, bool], desc: str) -> dict[str, bool]:
                            out = wait_for(
                                lambda: (
                                    raw
                                    if parse_gdb_signal_disposition(
                                        (raw := _gdb_console_cmd_delta(session.frame, "info signals SIGUSR1", wait_s=0.45)),
                                        "SIGUSR1",
                                    )
                                    == expected
                                    else None
                                ),
                                timeout=5.0,
                                interval=0.25,
                                description=desc,
                            )
                            parsed = parse_gdb_signal_disposition(out, "SIGUSR1")
                            assert parsed is not None
                            return parsed

                        # ECC SIGUSR1 starts as Stop=False, Print=True, Pass=True; toggle Stop -> True, Pass -> False, then restore
                        _click_ecc_table_cell(session.pid, stop_cell)
                        self.assertEqual(
                            _wait_gdb_sig_state(
                                {"stop": True, "print": True, "pass": True},
                                "Live GDB Console 'info signals SIGUSR1' synced to Stop=Yes, Print=Yes, Pass=Yes",
                            ),
                            {"stop": True, "print": True, "pass": True},
                        )

                        _click_ecc_table_cell(session.pid, pass_cell)
                        self.assertEqual(
                            _wait_gdb_sig_state(
                                {"stop": True, "print": True, "pass": False},
                                "Live GDB Console 'info signals SIGUSR1' synced to Stop=Yes, Print=Yes, Pass=No",
                            ),
                            {"stop": True, "print": True, "pass": False},
                        )

                        _click_ecc_table_cell(session.pid, stop_cell)
                        self.assertEqual(
                            _wait_gdb_sig_state(
                                {"stop": False, "print": True, "pass": False},
                                "Live GDB Console 'info signals SIGUSR1' synced to Stop=No, Print=Yes, Pass=No",
                            ),
                            {"stop": False, "print": True, "pass": False},
                        )

                        _click_ecc_table_cell(session.pid, pass_cell)
                        self.assertEqual(
                            _wait_gdb_sig_state(
                                {"stop": False, "print": True, "pass": True},
                                "Live GDB Console 'info signals SIGUSR1' restored to Stop=No, Print=Yes, Pass=Yes",
                            ),
                            {"stop": False, "print": True, "pass": True},
                        )

                        rows.append(
                            {
                                "section": "Live GDB Sync (BP + Signals)",
                                "controls_found": paused_audit["total"],
                                "exercised": 8 + len(scope_combos),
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

    def test_02_focused_rank_scope_paired_timepoint_hit_history_and_snapshots(self) -> None:
        """Verify Focused Rank stepping isolation, paired Timepoint metrics, and Hit History/Snapshots population."""
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to click '+ New Event Point' inside Execution Control Center")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        mpi_src = (REPO_ROOT / "hpc" / "c" / "mpi_halo.c").resolve()
        self.assertTrue(mpi_src.is_file(), f"Missing MPI source fixture: {mpi_src}")

        before_pids = _snapshot_child_pids()
        rows: list[dict[str, Any]] = []
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ecc-deep-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                (cfg_dir / "config.toml").write_text(
                    "schema_version = 1\n\n[debugger]\nauto_focus_stopped_rank = false\n",
                    encoding="utf-8",
                )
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
                        _add_function_breakpoint(session.frame, "main")
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb, "Main Toolbar not found")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(cont_btn)
                        self.assertIsNotNone(step_over)

                        invoke_action(run_btn, "Press")
                        wait_for(
                            lambda: is_enabled(step_over) and verify_call_stack_has_frame(session.frame, "main"),
                            timeout=20.0,
                            interval=0.25,
                            description="2-rank MPI paused at main",
                        )

                        # Advance both ranks past MPI_Init/MPI_Comm_rank to pure local code at mpi_halo.c:49 (dom.rank = rank;)
                        _gdb_console_cmd_delta(session.frame, f"break {mpi_src}:49", wait_s=0.45)
                        wait_for(
                            lambda: is_enabled(cont_btn),
                            timeout=5.0,
                            interval=0.1,
                            description="Continue enabled before advancing to mpi_halo.c:49",
                        )
                        time.sleep(0.5)
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.7)
                        wait_for(
                            lambda: is_enabled(step_over),
                            timeout=15.0,
                            interval=0.2,
                            description="2-rank MPI paused at mpi_halo.c:49",
                        )

                        # Query per-rank $pc before switching to Focused Rank scope
                        def _query_both_rank_pcs() -> dict[int, str] | None:
                            out = _gdb_console_cmd_delta(session.frame, "p/x $pc", wait_s=0.5)
                            pcs = parse_per_rank_pc(out)
                            if 0 in pcs and 1 in pcs:
                                return pcs
                            return None

                        pcs_before = wait_for(
                            _query_both_rank_pcs,
                            timeout=6.0,
                            interval=0.25,
                            description="per-rank $pc for Rank 0 and Rank 1 before Focused Rank step",
                        )

                        # 1. Switch Execution Scope -> Focused rank only, step Rank 0, assert ONLY Rank 0 PC changes
                        ecc_dlg, ecc_h = _open_menu_dialog(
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
                            scope_btn = _find_ecc_sidebar_button(ecc_dlg, "Execution Scope")
                            invoke_action(scope_btn, "Press")
                            time.sleep(0.15)
                            scope_combo = wait_for(
                                lambda: next(
                                    (
                                        c
                                        for c in find_all(ecc_dlg, role="combo box", max_depth=10)
                                        if "showing" in get_state_names(c)
                                        and is_enabled(c)
                                        and any(
                                            "focused rank" in _safe_node_name(it).lower()
                                            for it in find_all(c, role="list item", max_depth=4)
                                        )
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.08,
                                description="Execution Scope 'Default MPI stepping scope' combo",
                            )
                            _select_combo_item_by_text(scope_combo, "Focused rank only")
                            time.sleep(0.2)
                            _close_ecc_dialog(session.app, session.frame, ecc_dlg)
                        finally:
                            _finish_helper(ecc_h)

                        # Step Over twice on Rank 0 in Focused Rank mode
                        for _ in range(2):
                            invoke_action(step_over, "Press")
                            time.sleep(0.45)
                            wait_for(
                                lambda: is_enabled(step_over),
                                timeout=10.0,
                                interval=0.15,
                                description="Step Over completed on Focused Rank 0",
                            )

                        pcs_after = wait_for(
                            _query_both_rank_pcs,
                            timeout=6.0,
                            interval=0.25,
                            description="per-rank $pc for Rank 0 and Rank 1 after Focused Rank step",
                        )
                        self.assertNotEqual(
                            int(pcs_after[0], 16),
                            int(pcs_before[0], 16),
                            f"Expected Rank 0 PC to advance under Focused Rank scope ({pcs_before} -> {pcs_after})",
                        )
                        self.assertEqual(
                            int(pcs_after[1], 16),
                            int(pcs_before[1], 16),
                            f"Expected Rank 1 PC to remain unchanged under Focused Rank scope ({pcs_before} -> {pcs_after})",
                        )
                        rows.append(
                            {
                                "section": "Focused Rank Scope",
                                "controls_found": 2,
                                "exercised": 2,
                                "skipped": 0,
                                "status": "PASS",
                            }
                        )

                        # 2. Restore All MPI ranks (lockstep), create paired Timepoint (56 -> 70) + stopping BP (110) via ECC
                        ecc_dlg2, ecc_h2 = _open_menu_dialog(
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
                            scope_btn = _find_ecc_sidebar_button(ecc_dlg2, "Execution Scope")
                            invoke_action(scope_btn, "Press")
                            time.sleep(0.15)
                            scope_combo = wait_for(
                                lambda: next(
                                    (
                                        c
                                        for c in find_all(ecc_dlg2, role="combo box", max_depth=10)
                                        if "showing" in get_state_names(c)
                                        and is_enabled(c)
                                        and any(
                                            "lockstep" in _safe_node_name(it).lower()
                                            for it in find_all(c, role="list item", max_depth=4)
                                        )
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.08,
                                description="Execution Scope combo to restore All MPI ranks (lockstep)",
                            )
                            _select_combo_item_by_text(scope_combo, "All MPI ranks")
                            time.sleep(0.15)

                            # Create Paired Timepoint (mpi_halo.c:56 -> mpi_halo.c:70) via ECC Timepoints -> + New Event Point
                            tp_btn = _find_ecc_sidebar_button(ecc_dlg2, "Timepoints")
                            invoke_action(tp_btn, "Press")
                            time.sleep(0.15)
                            ep_dlg = _open_create_event_point_from_ecc(session, ecc_dlg2)
                            type_combo = find_first(ep_dlg, role="combo box", max_depth=10)
                            if type_combo is not None and "timepoint" not in _safe_node_name(type_combo).lower():
                                _select_combo_item_by_text(type_combo, "Timepoint")
                                time.sleep(0.15)
                            tp_edits = [
                                e
                                for e in find_all(ep_dlg, role="text", max_depth=12)
                                if "showing" in get_state_names(e) and is_enabled(e)
                            ]
                            self.assertGreaterEqual(
                                len(tp_edits),
                                2,
                                f"Expected Start and End text inputs in Timepoint dialog, found {len(tp_edits)}",
                            )
                            set_text(tp_edits[0], f"{mpi_src}:56")
                            set_text(tp_edits[1], f"{mpi_src}:70")
                            create_btn = find_first(ep_dlg, role="button", name="Create Event Point", max_depth=10)
                            self.assertIsNotNone(create_btn, "Create Event Point button missing")
                            invoke_action(create_btn, "Press")
                            wait_for(
                                lambda: find_visible_dialog(session.app, session.frame, title_contains="Create Event Point")
                                is None,
                                timeout=4.0,
                                interval=0.08,
                                description="Timepoint Create Event Point dialog closed",
                            )
                            time.sleep(0.25)

                            # Also create a stopping Source Breakpoint at mpi_halo.c:110 via ECC so both Hit History and
                            # Snapshots capture a live event-point hit after T0 -> T1 completes
                            bp_btn = _find_ecc_sidebar_button(ecc_dlg2, "Breakpoints")
                            invoke_action(bp_btn, "Press")
                            time.sleep(0.15)
                            ep_bp_dlg = _open_create_event_point_from_ecc(session, ecc_dlg2)
                            bp_edits = [
                                e
                                for e in find_all(ep_bp_dlg, role="text", max_depth=12)
                                if "showing" in get_state_names(e) and is_enabled(e)
                            ]
                            self.assertTrue(bp_edits, "Expected File and line input in Source Breakpoint dialog")
                            set_text(bp_edits[0], f"{mpi_src}:110")
                            # Enable Capture stack action checkbox if visible so Snapshots records captured frames too
                            for cb in find_all(ep_bp_dlg, role="check box", max_depth=12):
                                if "showing" in get_state_names(cb) and is_enabled(cb) and "stack" in _safe_node_name(cb).lower():
                                    if not is_checked(cb):
                                        invoke_action(cb, "Press")
                                        time.sleep(0.08)
                                    break
                            create_bp_btn = find_first(ep_bp_dlg, role="button", name="Create Event Point", max_depth=10)
                            self.assertIsNotNone(create_bp_btn)
                            invoke_action(create_bp_btn, "Press")
                            wait_for(
                                lambda: find_visible_dialog(session.app, session.frame, title_contains="Create Event Point")
                                is None,
                                timeout=4.0,
                                interval=0.08,
                                description="Source Breakpoint Create Event Point dialog closed",
                            )
                            time.sleep(0.25)
                            _close_ecc_dialog(session.app, session.frame, ecc_dlg2)
                        finally:
                            _finish_helper(ecc_h2)

                        # Continue both ranks through T0 (line 56) -> T1 (line 70) -> stopping BP (line 110)
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.8)
                        wait_for(
                            lambda: is_enabled(step_over),
                            timeout=20.0,
                            interval=0.25,
                            description="2-rank MPI stopped at mpi_halo.c:110 after paired Timepoint T0 -> T1",
                        )
                        time.sleep(0.5)

                        # 3. Reopen ECC and assert Timing Metrics, Hit History (+ filter), and Snapshots populated
                        ecc_dlg3, ecc_h3 = _open_menu_dialog(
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
                            # Verify Paired Timepoint Timing Metrics tab populated
                            tp_btn3 = _find_ecc_sidebar_button(ecc_dlg3, "Timepoints")
                            invoke_action(tp_btn3, "Press")
                            time.sleep(0.2)
                            # Select first Timepoint table row (TM-001) so detail card displays Timing Metrics tab
                            tp_cell = wait_for(
                                lambda: next(
                                    (
                                        c
                                        for c in find_all(ecc_dlg3, role="table cell", max_depth=10)
                                        if "showing" in get_state_names(c)
                                        and ("tm-" in _safe_node_name(c).lower() or "mpi_halo.c" in _safe_node_name(c).lower())
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.1,
                                description="Paired Timepoint row in ECC Timepoints table",
                            )
                            if find_first(ecc_dlg3, role="page tab", name="Timing Metrics", max_depth=10) is None or "showing" not in get_state_names(
                                find_first(ecc_dlg3, role="page tab", name="Timing Metrics", max_depth=10)
                            ):
                                import pyatspi  # type: ignore[import-not-found]

                                ecc_wid3 = _find_ecc_x11_window_id(session.pid)
                                if ecc_wid3:
                                    subprocess.run(["xdotool", "windowactivate", "--sync", ecc_wid3], shell=False, check=False)
                                    time.sleep(0.1)
                                tcext = tp_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                if tcext.x > 0 and tcext.y > 0 and tcext.width > 0 and tcext.height > 0:
                                    subprocess.run(
                                        [
                                            "xdotool",
                                            "mousemove",
                                            "--sync",
                                            str(int(tcext.x + tcext.width // 2)),
                                            str(int(tcext.y + tcext.height // 2)),
                                            "click",
                                            "1",
                                        ],
                                        shell=False,
                                        check=False,
                                    )
                            time.sleep(0.2)
                            tm_tab = wait_for(
                                lambda: next(
                                    (
                                        t
                                        for t in find_all(ecc_dlg3, role="page tab", name="Timing Metrics", max_depth=10)
                                        if "showing" in get_state_names(t)
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.1,
                                description="'Timing Metrics' tab visible for selected Timepoint",
                            )
                            invoke_action(tm_tab, "Press")
                            time.sleep(0.2)

                            def _read_timing_metrics() -> dict[str, Any] | None:
                                labels = [
                                    _safe_node_name(lbl).strip()
                                    for lbl in find_all(ecc_dlg3, role="label", max_depth=12)
                                    if "showing" in get_state_names(lbl) and _safe_node_name(lbl).strip()
                                ]
                                cells = [
                                    _safe_node_name(c).strip()
                                    for c in find_all(ecc_dlg3, role="table cell", max_depth=12)
                                    if "showing" in get_state_names(c) and _safe_node_name(c).strip()
                                ]
                                return parse_timepoint_elapsed_metrics("\n".join(labels), cells)

                            tm_metrics = wait_for(
                                _read_timing_metrics,
                                timeout=6.0,
                                interval=0.2,
                                description="Populated elapsed Timing Metrics for paired Timepoint T0 -> T1",
                            )
                            self.assertGreaterEqual(tm_metrics["samples"], 1)
                            self.assertGreaterEqual(tm_metrics["avg_ms"], 0.0)
                            rows.append(
                                {
                                    "section": "Paired Timepoint Metrics",
                                    "controls_found": 3,
                                    "exercised": 3,
                                    "skipped": 0,
                                    "status": "PASS",
                                }
                            )

                            # Verify Hit History table populated and filter works cleanly
                            hh_btn = _find_ecc_sidebar_button(ecc_dlg3, "Hit History")
                            invoke_action(hh_btn, "Press")
                            time.sleep(0.2)

                            def _visible_table_nonempty_cells(root: Any) -> list[str]:
                                tbl = next(
                                    (
                                        t
                                        for t in find_all(root, role="table", max_depth=10)
                                        if "showing" in get_state_names(t)
                                    ),
                                    None,
                                )
                                if tbl is None:
                                    return []
                                return [
                                    _safe_node_name(c).strip()
                                    for c in find_all(tbl, role="table cell", max_depth=4)
                                    if _safe_node_name(c).strip()
                                ]

                            hh_cells = wait_for(
                                lambda: (c if (c := _visible_table_nonempty_cells(ecc_dlg3)) else None),
                                timeout=5.0,
                                interval=0.15,
                                description="Populated ECC Hit History table cells",
                            )
                            self.assertTrue(
                                any(re.search(r"\b(?:BP|TM)-\d+\b", c) for c in hh_cells),
                                f"Expected event-point code (BP-/TM-) in Hit History table, got: {hh_cells[:15]}",
                            )

                            hh_filter = wait_for(
                                lambda: next(
                                    (
                                        e
                                        for e in find_all(ecc_dlg3, role="text", max_depth=10)
                                        if "showing" in get_state_names(e) and "editable" in get_state_names(e)
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.08,
                                description="Hit History filter input",
                            )
                            # Filter to non-matching token -> table empties cleanly
                            set_text(hh_filter, "ZZZ_NO_MATCH_9999")
                            wait_for(
                                lambda: len(_visible_table_nonempty_cells(ecc_dlg3)) == 0,
                                timeout=3.0,
                                interval=0.1,
                                description="Hit History filtered down to 0 rows for unmatched query",
                            )
                            # Filter to first observed event code -> matching rows appear
                            first_code = next(c for c in hh_cells if re.search(r"\b(?:BP|TM)-\d+\b", c))
                            set_text(hh_filter, first_code)
                            filtered_cells = wait_for(
                                lambda: (c if (c := _visible_table_nonempty_cells(ecc_dlg3)) else None),
                                timeout=3.0,
                                interval=0.1,
                                description=f"Hit History filtered cleanly for {first_code}",
                            )
                            self.assertTrue(any(first_code in c for c in filtered_cells))
                            # Clear filter -> full history restored
                            set_text(hh_filter, "")
                            restored_cells = wait_for(
                                lambda: (
                                    c
                                    if len((c := _visible_table_nonempty_cells(ecc_dlg3))) >= len(hh_cells)
                                    else None
                                ),
                                timeout=3.0,
                                interval=0.1,
                                description="Hit History restored after clearing filter",
                            )
                            self.assertGreaterEqual(len(restored_cells), len(hh_cells))
                            rows.append(
                                {
                                    "section": "Hit History & Filter",
                                    "controls_found": 2,
                                    "exercised": 4,
                                    "skipped": 0,
                                    "status": "PASS",
                                }
                            )

                            # Verify Snapshots table populated
                            snap_btn = _find_ecc_sidebar_button(ecc_dlg3, "Snapshots")
                            invoke_action(snap_btn, "Press")
                            time.sleep(0.2)
                            snap_cells = wait_for(
                                lambda: (c if (c := _visible_table_nonempty_cells(ecc_dlg3)) else None),
                                timeout=5.0,
                                interval=0.15,
                                description="Populated ECC Snapshots table cells",
                            )
                            self.assertTrue(
                                any(re.search(r"\b(?:BP|TM)-\d+\b", c) for c in snap_cells),
                                f"Expected event-point code in Snapshots table, got: {snap_cells[:12]}",
                            )
                            rows.append(
                                {
                                    "section": "Snapshots Table",
                                    "controls_found": 1,
                                    "exercised": 1,
                                    "skipped": 0,
                                    "status": "PASS",
                                }
                            )

                            _close_ecc_dialog(session.app, session.frame, ecc_dlg3)
                        finally:
                            _finish_helper(ecc_h3)
                    finally:
                        _stop_session_if_active(session.frame)

                self.assertEqual(find_child_debugger_pids(session.pid, direct_only=False), [])
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        print(f"\n[ecc] Deep ECC Verification Summary:\n{format_ecc_coverage_report(rows)}", flush=True)
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")


if __name__ == "__main__":
    unittest.main()
