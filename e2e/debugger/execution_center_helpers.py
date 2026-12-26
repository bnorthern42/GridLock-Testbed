"""Helper utilities for e2e/debugger/test_gui_execution_center.py."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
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
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _dismiss_dialogs,
    find_visible_dialog,
)
from e2e.debugger.test_gui_debugger_edge_cases import (  # noqa: E402
    _find_gdb_console_controls,
    _read_text_tail,
    _send_gdb_cmd,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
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
    """Classify an Execution Control Center control as safe vs.
    destructive/modal/chrome.
    """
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
    """Catalog and group interactive controls inside the Execution Control Center
    window.
    """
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


def parse_gdb_signal_disposition(
    gdb_output: str,
    signal_name: str,
) -> dict[str, bool] | None:
    """Parse 'info signals <SIG>' output (optional [Rank N] prefix) into {'stop',
    'print', 'pass'} booleans.
    """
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


def parse_gdb_breakpoint_enabled(
    gdb_output: str,
    symbol: str = "main",
) -> bool | None:
    """Parse GDB 'info breakpoints' output to determine if the latest breakpoint
    matching symbol is enabled (y/n).
    """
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
    """Parse Timepoint Timing Metrics summary banner and/or duration cells into
    structured elapsed metrics.
    """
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
    """Parse multi-rank GDB Console 'p/x $pc' output and return the latest hex PC
    per MPI rank.
    """
    pcs: dict[int, str] = {}
    pat = re.compile(r"\[Rank\s+(\d+)\]\s+\$\d+\s*=\s*(0x[0-9a-fA-F]+)")
    for m in pat.finditer(str(gdb_output or "")):
        pcs[int(m.group(1))] = m.group(2)
    return pcs


def format_ecc_coverage_report(rows: Sequence[dict[str, Any]]) -> str:
    """Render an aligned coverage table: section | controls_found | exercised |
    skipped | status.
    """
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


def _exercise_showing_controls(
    ecc_dlg: Any,
) -> tuple[int, int, list[tuple[str, str]]]:
    """Safely exercise showing editable text, spin button, and checkbox controls;
    restore defaults.
    """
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
                        # Best-effort AT-SPI2/UI probe; continue on transient
                        # error.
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
                    # Best-effort AT-SPI2/UI probe; continue on transient error.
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
                            # Best-effort AT-SPI2/UI probe; continue on
                            # transient error.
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
    """Select an option matching needle (case-insensitive) inside a Qt6 QComboBox
    and verify currentText() changes.
    """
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
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass

    # Fallback: open QComboBox popup via AT-SPI2 Press and navigate
    # deterministically via Home + Down*idx + Return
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


def _find_signal_row_cells(
    ecc_dlg: Any,
    signal_name: str,
) -> tuple[Any, Any, Any]:
    """Return the (Stop, Print, Pass) table cell nodes on signal_name's row in
    execSignalDispositionTable.
    """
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
    """Activate the floating ECC window and click the left-side checkbox area of
    an ECC table cell.
    """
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
    """Return the X11 window ID of the floating Execution Control Center window
    owned by pid, if found.
    """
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


def _open_create_event_point_from_ecc(
    session: GridLockSession,
    ecc_dlg: Any,
) -> Any:
    """Raise ECC and click '+ New Event Point' via bounded XTEST click so modal
    exec() never blocks pyatspi.
    """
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
