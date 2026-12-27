"""Helper utilities for e2e/chrome/test_gui_docks.py."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


EXPECTED_DOCK_HEADERS: list[tuple[str, str, str, str]] = [
    ("Project / Files", "PROJECT / FILES", "Pop Out Project / Files", "Close PROJECT / FILES"),
    ("Registers", "REGISTERS", "Pop Out Registers", "Close REGISTERS"),
    ("Watch", "WATCH", "Pop Out Watch", "Close WATCH"),
    ("Symbols", "SYMBOLS / STRINGS", "Pop Out Symbols / Strings", "Close SYMBOLS / STRINGS"),
    ("Server Rack", "SERVER RACK", "Pop Out Server Rack", "Close SERVER RACK"),
    ("Variables", "VARIABLES", "Pop Out Variables", "Close VARIABLES"),
    ("Breakpoints", "BREAKPOINTS", "Pop Out Breakpoints", "Close BREAKPOINTS"),
    ("Call Stack", "CALL STACK", "Pop Out Call Stack", "Close CALL STACK"),
]


def _require_panel(frame: Any, panel_name: str) -> Any:
    panel = find_first(frame, role="panel", name=panel_name, max_depth=3)
    if panel is None:
        raise AssertionError(f"Dock panel '{panel_name}' (role='panel') not found")
    return panel


def _require_controls(
    panel: Any,
    dock_label: str,
    specs: list[tuple[str, str]],
    max_depth: int = 6,
) -> dict[str, Any]:
    found: dict[str, Any] = {}
    missing: list[str] = []
    for role, name in specs:
        node = find_first(panel, role=role, name=name, max_depth=max_depth)
        if node is None:
            missing.append(f"{name} ({role})")
        else:
            found[name] = node
    if missing:
        raise AssertionError(f"{dock_label} dock missing controls: {', '.join(missing)}")
    return found


def _require_columns(
    view_node: Any,
    view_label: str,
    expected_cols: list[str],
) -> None:
    headers = {_safe_node_name(h) for h in find_all(view_node, role="table column header", max_depth=3)}
    missing = [col for col in expected_cols if col not in headers]
    if missing:
        raise AssertionError(f"{view_label} missing column headers: {', '.join(missing)} (seen: {sorted(headers)})")


def check_project_files_dock(frame: Any) -> dict[str, Any]:
    """Verify Project / Files dock mode toggles, filter input, file tree, and
    binary tables.
    """
    panel = _require_panel(frame, "Project / Files")
    return _require_controls(
        panel,
        "Project / Files",
        [
            ("check box", "Files"),
            ("check box", "Symbols"),
            ("check box", "Strings"),
            ("text", "Filter project files"),
            ("tree", "Project file tree"),
            ("table", "Binary symbols"),
            ("table", "Binary strings"),
        ],
    )


def check_variables_dock(frame: Any) -> dict[str, Any]:
    """Verify Variables dock scope selector, filter input, and Local variables
    tree columns.
    """
    panel = _require_panel(frame, "Variables")
    found = _require_controls(
        panel,
        "Variables",
        [
            ("label", "Scope:"),
            ("combo box", "Rank 0 (Master)"),
            ("text", "Filter variables"),
            ("tree", "Local variables"),
        ],
    )
    _require_columns(found["Local variables"], "Local variables tree", ["Name", "Value", "Type"])
    return found


def check_watch_dock(frame: Any) -> dict[str, Any]:
    """Verify Watch dock expression input, action buttons, combo boxes, and Watch
    expressions table.
    """
    panel = _require_panel(frame, "Watch")
    found = _require_controls(
        panel,
        "Watch",
        [
            ("text", "Watch expression"),
            ("button", "+ Watch"),
            ("button", "+ Watchpoint"),
            ("table", "Watch expressions"),
        ],
    )
    combos = find_all(panel, role="combo box", max_depth=6)
    if len(combos) < 2:
        raise AssertionError(f"Watch dock expected at least 2 combo boxes, found {len(combos)}")
    found["combos"] = combos
    return found


def check_breakpoints_dock(frame: Any) -> dict[str, Any]:
    """Verify Breakpoints dock symbol input, + Add button, and Breakpoints list
    tree columns.
    """
    panel = _require_panel(frame, "Breakpoints")
    found = _require_controls(
        panel,
        "Breakpoints",
        [
            ("text", "Function breakpoint symbol"),
            ("button", "+ Add"),
            ("tree", "Breakpoints list"),
        ],
    )
    _require_columns(found["Breakpoints list"], "Breakpoints list tree", ["Breakpoint", "Scope"])
    return found


def check_call_stack_dock(frame: Any) -> dict[str, Any]:
    """Verify Call Stack dock thread selector, mode toggles, frames table, and
    merged tree.
    """
    panel = _require_panel(frame, "Call Stack")
    found = _require_controls(
        panel,
        "Call Stack",
        [
            ("label", "Thread:"),
            ("check box", "Single-rank call stack mode"),
            ("check box", "Merged parallel call stack mode"),
            ("check box", "Group merged stack frames by symbol only"),
            ("check box", "Hide internal OpenMP runtime frames"),
            ("table", "Call stack frames"),
            ("tree", "Merged parallel call stack tree"),
        ],
    )
    thread_combo = find_first(panel, role="combo box", name_regex=r"^Thread", max_depth=6)
    if thread_combo is None:
        raise AssertionError("Call Stack dock missing Thread combo box")
    found["thread_combo"] = thread_combo
    return found


def check_dock_headers(frame: Any) -> dict[str, dict[str, Any]]:
    """Verify Pop Out and Close buttons exist and are enabled on all 9 dock
    headers.
    """
    found: dict[str, dict[str, Any]] = {}
    problems: list[str] = []

    for panel_name, header_label, pop_out_name, close_name in EXPECTED_DOCK_HEADERS:
        panel = find_first(frame, role="panel", name=panel_name, max_depth=3)
        if panel is None:
            problems.append(f"missing panel '{panel_name}'")
            continue
        lbl = find_first(panel, role="label", name=header_label, max_depth=4)
        pop_btn = find_first(panel, role="button", name=pop_out_name, max_depth=4)
        close_btn = find_first(panel, role="button", name=close_name, max_depth=4)
        if lbl is None:
            problems.append(f"{panel_name}: missing label '{header_label}'")
        if pop_btn is None:
            problems.append(f"{panel_name}: missing button '{pop_out_name}'")
        elif not is_enabled(pop_btn):
            problems.append(f"{panel_name}: disabled button '{pop_out_name}'")
        if close_btn is None:
            problems.append(f"{panel_name}: missing button '{close_name}'")
        elif not is_enabled(close_btn):
            problems.append(f"{panel_name}: disabled button '{close_name}'")
        found[header_label] = {"label": lbl, "pop_out": pop_btn, "close": close_btn}

    if problems:
        raise AssertionError(f"Dock header check failed: {'; '.join(problems)}")
    return found


HEX_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]+$")


def extract_table_rows(
    table_node: Any,
    *,
    columns: int = 3,
) -> list[tuple[str, ...]]:
    """Group AT-SPI2 table cell names into fixed-width row tuples."""
    if columns <= 0:
        return []
    cells = find_all(table_node, role="table cell", max_depth=3)
    names = [_safe_node_name(c) for c in cells]
    rows: list[tuple[str, ...]] = []
    for idx in range(0, len(names) - (columns - 1), columns):
        rows.append(tuple(names[idx : idx + columns]))
    return rows


def check_floating_dock_window(
    app: Any,
    main_frame: Any,
    dock_name: str,
) -> Any | None:
    """Return a top-level floating window under app matching dock_name (excluding
    main_frame).
    """
    needle = dock_name.strip().lower()
    main_name = _safe_node_name(main_frame)
    for child in app:
        if child is main_frame:
            continue
        cname = _safe_node_name(child)
        crole = _safe_node_role(child).lower()
        if crole in ("frame", "window", "dialog") and cname != main_name:
            if needle in cname.lower():
                return child
    return None


def _invoke_window_menu_action(frame: Any, action_name: str) -> None:
    """Open the lazily populated Window menu and trigger ``action_name``."""
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    win_menu = find_first(mb, role="menu item", name="Window", max_depth=2)
    if win_menu is None:
        raise AssertionError("Window menu not found")
    invoke_action(win_menu)
    act = wait_for(
        lambda: find_first(win_menu, role="menu item", name=action_name, max_depth=5),
        timeout=3.0,
        interval=0.05,
        description=f"Window -> {action_name} menu item",
    )
    invoke_action(act)


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""
