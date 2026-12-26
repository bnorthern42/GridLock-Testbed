"""Helper utilities for e2e/debugger/test_gui_catchpoints_and_timepoints.py."""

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
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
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
    """Verify a catchpoint or signal row matching token (case-insensitive) appears
    in container.
    """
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


def discover_timepoint_actions(
    command_names: Sequence[str],
) -> dict[str, list[str]]:
    """Classify discovered command/action names matching timepoint, tracepoint, or
    checkpoint.
    """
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


GDB_INT_RE = re.compile(r"\$\d+\s*=\s*(-?\d+)")


def parse_gdb_int_value(gdb_output: str) -> int | None:
    """Return the last integer value printed by GDB '$N = <int>' in gdb_output."""
    matches = GDB_INT_RE.findall(str(gdb_output or ""))
    return int(matches[-1]) if matches else None


def detect_catchpoint_stop_reason(
    text: str,
    expected_tokens: Sequence[str],
) -> bool:
    """Return True when any expected catchpoint/signal stop token appears
    case-insensitively.
    """
    low = str(text or "").lower()
    return any(str(tok).strip().lower() in low for tok in expected_tokens if str(tok).strip())


def parse_gdb_info_handle_flags(
    gdb_output: str,
    signal_name: str,
) -> dict[str, bool] | None:
    """Parse GDB `info handle <SIGNAL>` row into {'stop': bool, 'print': bool,
    'pass': bool}.
    """
    pat = re.compile(
        rf"^\s*{re.escape(signal_name)}\s+(Yes|No)\s+(Yes|No)\s+(Yes|No)\b",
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


def _toggle_table_cell_checkbox(cell: Any, desired: bool) -> None:
    """Toggle a Qt::ItemIsUserCheckable QTableWidgetItem cell via AT-SPI action or
    relative cell extents.
    """
    import pyatspi  # type: ignore[import-not-found]

    if ("checked" in get_state_names(cell)) == desired:
        return
    for act in ("Toggle", "Press", "Click", "Activate"):
        try:
            invoke_action(cell, act)
            if ("checked" in get_state_names(cell)) == desired:
                return
        except Exception:
            continue
    # Fallback: click the exact AT-SPI cell center relative to the cell's own
    # bounding box
    if shutil.which("xdotool"):
        ext = cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        if ext.width > 0 and ext.height > 0:
            # Qt draws the check indicator near the left/center of the compact
            # column cell
            cx = int(ext.x + max(8, min(14, ext.width // 2)))
            cy = int(ext.y + ext.height // 2)
            subprocess.run(["xdotool", "mousemove", str(cx), str(cy), "click", "1"], check=False)
            time.sleep(0.15)
            if ("checked" in get_state_names(cell)) == desired:
                return
            cx_mid = int(ext.x + ext.width // 2)
            subprocess.run(["xdotool", "mousemove", str(cx_mid), str(cy), "click", "1"], check=False)
            time.sleep(0.15)
    wait_for(
        lambda: ("checked" in get_state_names(cell)) == desired,
        timeout=2.5,
        interval=0.05,
        description=f"table cell checked state == {desired}",
    )


def _set_signal_disposition_via_ui(
    session: GridLockSession,
    sig_name: str,
    *,
    stop: bool,
    print_sig: bool,
    pass_to_app: bool,
) -> None:
    """Open Signals & Catchpoints -> Signal Disposition Matrix, filter sig_name,
    and toggle Stop/Print/Pass.
    """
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
        mat_tab = find_first(sig_dlg, role="page tab", name="Signal Disposition Matrix", max_depth=12)
        if mat_tab is None:
            raise AssertionError("Signal Disposition Matrix tab missing in Signals & Catchpoints dialog")
        invoke_action(mat_tab, "Press")
        time.sleep(0.15)

        filt_edit = wait_for(
            lambda: find_first(sig_dlg, role="text", max_depth=12),
            timeout=4.0,
            interval=0.08,
            description="Signal Disposition filter input",
        )
        set_text(filt_edit, sig_name)
        time.sleep(0.2)

        sig_tbl = wait_for(
            lambda: next(
                (
                    t
                    for t in find_all(sig_dlg, role="table", max_depth=12)
                    if "showing" in get_state_names(t)
                ),
                None,
            ),
            timeout=4.0,
            interval=0.08,
            description="Signal Disposition Matrix table",
        )
        ti = sig_tbl.queryTable()
        target_row = -1
        for r in range(int(ti.nRows)):
            c0 = ti.getAccessibleAt(r, 0)
            if c0 is not None and _safe_node_name(c0).strip().upper() == sig_name.upper():
                target_row = r
                break
        if target_row < 0:
            raise AssertionError(f"Signal {sig_name!r} row not found in Signal Disposition Matrix table")

        for col_idx, desired in ((1, stop), (2, print_sig), (3, pass_to_app)):
            cell = ti.getAccessibleAt(target_row, col_idx)
            if cell is None:
                raise AssertionError(f"Signal {sig_name!r} row {target_row} col {col_idx} cell missing")
            _toggle_table_cell_checkbox(cell, desired)
        time.sleep(0.25)
        _dismiss_dialogs(session.app, session.frame)
    finally:
        _finish_helper(sig_h)


def format_catchpoint_timepoint_report(rows: Sequence[dict[str, Any]]) -> str:
    """Render an aligned summary table: feature | controls_found | action_verified
    | status.
    """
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
