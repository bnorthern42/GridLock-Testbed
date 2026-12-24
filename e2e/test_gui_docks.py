"""Live pyatspi GUI tests for GridLock left and side docks."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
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

EXPECTED_DOCK_HEADERS: list[tuple[str, str, str, str]] = [
    ("Project / Files", "PROJECT / FILES", "Pop Out Project / Files", "Close PROJECT / FILES"),
    ("Registers", "REGISTERS", "Pop Out Registers", "Close REGISTERS"),
    ("Watch", "WATCH", "Pop Out Watch", "Close WATCH"),
    ("Symbols", "SYMBOLS / STRINGS", "Pop Out Symbols / Strings", "Close SYMBOLS / STRINGS"),
    ("Server Rack", "SERVER RACK", "Pop Out Server Rack", "Close SERVER RACK"),
    ("Plugin Reports", "PLUGIN REPORTS", "Pop Out Plugin Reports", "Close PLUGIN REPORTS"),
    ("Variables", "VARIABLES", "Pop Out Variables", "Close VARIABLES"),
    ("Breakpoints", "BREAKPOINTS", "Pop Out Breakpoints", "Close BREAKPOINTS"),
    ("Call Stack", "CALL STACK", "Pop Out Call Stack", "Close CALL STACK"),
]


def _require_panel(frame: Any, panel_name: str) -> Any:
    panel = find_first(frame, role="panel", name=panel_name, max_depth=3)
    if panel is None:
        raise AssertionError(f"Dock panel '{panel_name}' (role='panel') not found")
    return panel


def _require_controls(panel: Any, dock_label: str, specs: list[tuple[str, str]], max_depth: int = 6) -> dict[str, Any]:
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


def _require_columns(view_node: Any, view_label: str, expected_cols: list[str]) -> None:
    headers = {_safe_node_name(h) for h in find_all(view_node, role="table column header", max_depth=3)}
    missing = [col for col in expected_cols if col not in headers]
    if missing:
        raise AssertionError(f"{view_label} missing column headers: {', '.join(missing)} (seen: {sorted(headers)})")


def check_project_files_dock(frame: Any) -> dict[str, Any]:
    """Verify Project / Files dock mode toggles, filter input, file tree, and binary tables."""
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
    """Verify Variables dock scope selector, filter input, and Local variables tree columns."""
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
    """Verify Watch dock expression input, action buttons, combo boxes, and Watch expressions table."""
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
    """Verify Breakpoints dock symbol input, + Add button, and Breakpoints list tree columns."""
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
    """Verify Call Stack dock thread selector, mode toggles, frames table, and merged tree."""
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
    """Verify Pop Out and Close buttons exist and are enabled on all 9 dock headers."""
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


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiDocksLive(unittest.TestCase):
    """Live AT-SPI2 tests exercising GridLock left and side docks."""

    session: GridLockSession

    @classmethod
    def setUpClass(cls) -> None:
        cls.session = GridLockSession(
            gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
            workspace=REPO_ROOT,
            timeout=15.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        )
        cls.session.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "session"):
            cls.session.__exit__(None, None, None)

    def test_01_project_files_dock_tabs_and_filter(self) -> None:
        controls = check_project_files_dock(self.session.frame)
        files_btn = controls["Files"]
        symbols_btn = controls["Symbols"]
        strings_btn = controls["Strings"]

        # Switch Files -> Symbols -> Strings -> Files via Press (fires QPushButton::clicked)
        invoke_action(symbols_btn, "Press")
        wait_for(lambda: is_checked(symbols_btn), timeout=3.0, interval=0.05, description="Symbols tab active")

        invoke_action(strings_btn, "Press")
        wait_for(lambda: is_checked(strings_btn), timeout=3.0, interval=0.05, description="Strings tab active")

        invoke_action(files_btn, "Press")
        wait_for(lambda: is_checked(files_btn), timeout=3.0, interval=0.05, description="Files tab restored")

        filter_edit = controls["Filter project files"]
        set_text(filter_edit, "main")
        set_text(filter_edit, "")

    def test_02_variables_dock_and_filter(self) -> None:
        controls = check_variables_dock(self.session.frame)
        filter_edit = controls["Filter variables"]
        set_text(filter_edit, "rank")
        set_text(filter_edit, "")

    def test_03_watch_dock_and_expression_input(self) -> None:
        controls = check_watch_dock(self.session.frame)
        expr_edit = controls["Watch expression"]
        set_text(expr_edit, "x")
        set_text(expr_edit, "")

    def test_04_breakpoints_dock_and_symbol_input(self) -> None:
        controls = check_breakpoints_dock(self.session.frame)
        sym_edit = controls["Function breakpoint symbol"]
        set_text(sym_edit, "main")
        set_text(sym_edit, "")

    def test_05_call_stack_dock_and_mode_toggle(self) -> None:
        controls = check_call_stack_dock(self.session.frame)
        single_btn = controls["Single-rank call stack mode"]
        merged_btn = controls["Merged parallel call stack mode"]

        was_single = is_checked(single_btn)
        target_btn = merged_btn if was_single else single_btn
        restore_btn = single_btn if was_single else merged_btn

        invoke_action(target_btn, "Press")
        wait_for(lambda: is_checked(target_btn), timeout=3.0, interval=0.05, description="Call Stack mode toggled")

        invoke_action(restore_btn, "Press")
        wait_for(lambda: is_checked(restore_btn), timeout=3.0, interval=0.05, description="Call Stack mode restored")

    def test_06_dock_headers_pop_out_and_close_enabled(self) -> None:
        headers = check_dock_headers(self.session.frame)
        self.assertEqual(len(headers), len(EXPECTED_DOCK_HEADERS))


if __name__ == "__main__":
    unittest.main()
