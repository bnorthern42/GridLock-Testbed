"""Live pyatspi GUI tests for GridLock left and side docks."""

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
from typing import Any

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


HEX_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]+$")


def extract_table_rows(table_node: Any, *, columns: int = 3) -> list[tuple[str, ...]]:
    """Group AT-SPI2 table cell names into fixed-width row tuples."""
    if columns <= 0:
        return []
    cells = find_all(table_node, role="table cell", max_depth=3)
    names = [_safe_node_name(c) for c in cells]
    rows: list[tuple[str, ...]] = []
    for idx in range(0, len(names) - (columns - 1), columns):
        rows.append(tuple(names[idx : idx + columns]))
    return rows


def check_floating_dock_window(app: Any, main_frame: Any, dock_name: str) -> Any | None:
    """Return a top-level floating window under app matching dock_name (excluding main_frame)."""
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


def _invoke_view_menu_action(frame: Any, action_name: str) -> None:
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    view_menu = find_first(mb, role="menu item", name="View", max_depth=2)
    if view_menu is None:
        raise AssertionError("View menu not found")
    act = find_first(view_menu, role="menu item", name=action_name, max_depth=4)
    if act is None:
        raise AssertionError(f"View -> {action_name} menu item not found")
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


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiDocksLive(unittest.TestCase):
    """Live AT-SPI2 tests exercising GridLock left and side docks."""

    session: GridLockSession
    _cfg_tmp: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls._cfg_tmp = tempfile.TemporaryDirectory(prefix="gridlock-docks-cfg-")
        cls.session = GridLockSession(
            gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
            workspace=REPO_ROOT,
            extra_args=["--config-dir", cls._cfg_tmp.name],
            timeout=15.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        )
        try:
            cls.session.__enter__()
        except Exception:
            cls._cfg_tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            if hasattr(cls, "session"):
                cls.session.__exit__(None, None, None)
        finally:
            if hasattr(cls, "_cfg_tmp"):
                cls._cfg_tmp.cleanup()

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

    def test_07_dock_pop_out_close_and_redock_side_effects(self) -> None:
        """Actually Pop Out, Redock, and Close each of the 9 docks and verify real AT-SPI2 window/state transitions."""
        with tempfile.TemporaryDirectory(prefix="gl_docks_popout_") as td:
            cfg = Path(td).resolve() / "cfg"
            cfg.mkdir()
            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=REPO_ROOT,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as s:
                for panel_name, _header_label, pop_out_name, close_name in EXPECTED_DOCK_HEADERS:
                    panel = _require_panel(s.frame, panel_name)
                    pop_btn = find_first(panel, role="button", name=pop_out_name, max_depth=4)
                    self.assertIsNotNone(pop_btn, f"Missing '{pop_out_name}' button")

                    # 1. Pop Out -> verify real floating top-level window appears under app
                    invoke_action(pop_btn, "Press")
                    floating = wait_for(
                        lambda pn=panel_name: check_floating_dock_window(s.app, s.frame, pn),
                        timeout=4.0,
                        interval=0.05,
                        description=f"floating window for '{panel_name}'",
                    )
                    self.assertIsNotNone(floating)

                    # 2. Redock -> verify floating window disappears cleanly
                    _invoke_view_menu_action(s.frame, "Redock All Floating Panels")
                    wait_for(
                        lambda pn=panel_name: check_floating_dock_window(s.app, s.frame, pn) is None
                        and len(list(s.app)) == 1,
                        timeout=4.0,
                        interval=0.05,
                        description=f"redock '{panel_name}'",
                    )

                    # 3. Close -> verify dock panel hides (no longer visible/showing)
                    panel = _require_panel(s.frame, panel_name)
                    close_btn = find_first(panel, role="button", name=close_name, max_depth=4)
                    self.assertIsNotNone(close_btn, f"Missing '{close_name}' button")
                    invoke_action(close_btn, "Press")
                    wait_for(
                        lambda p=panel: "visible" not in get_state_names(p),
                        timeout=3.0,
                        interval=0.05,
                        description=f"dock '{panel_name}' closed/hidden",
                    )

                # Restore layout cleanly and verify zero orphan floating windows remain
                _invoke_view_menu_action(s.frame, "Reset Default Window Layout")
                wait_for(
                    lambda: "visible" in get_state_names(_require_panel(s.frame, "Project / Files"))
                    and len(list(s.app)) == 1,
                    timeout=4.0,
                    interval=0.05,
                    description="default dock layout restored",
                )

    def test_08_symbols_and_strings_row_activation_jumps_address(self) -> None:
        """Activate a real Symbols row and a real Strings row on c17_demo and assert PC/SEEK jumps."""
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to double-click Symbols/Strings table rows")
        c17_src = (REPO_ROOT / "build" / "bin" / "c17_demo").resolve()
        if not c17_src.is_file():
            self.skipTest("build/bin/c17_demo not built")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.test_gui_chrome_and_menus import _find_x11_window_id, _read_pc_seek

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_docks_syms_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir()
                cfg.mkdir()
                target_bin = ws / "c17_demo"
                shutil.copy2(c17_src, target_bin)

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws,
                    target=target_bin,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    tb = find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    bin_chk = find_first(tb, role="check box", name="BINARY", max_depth=2)
                    self.assertIsNotNone(bin_chk, "BINARY toggle missing")
                    invoke_action(bin_chk, "Press")
                    wait_for(lambda: is_checked(bin_chk), timeout=3.0, interval=0.05, description="BINARY active")

                    wid = _find_x11_window_id(s.pid or 0)
                    if wid:
                        subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
                        time.sleep(0.15)

                    # Bring Symbols dock to front by clicking its right-sidebar page tab
                    sym_tab = find_first(s.frame, role="page tab", name="Symbols", max_depth=5)
                    if sym_tab is not None:
                        invoke_action(sym_tab, "Press")
                        time.sleep(0.2)

                    sym_panel = _require_panel(s.frame, "Symbols")
                    # If still tab-obscured, pop out briefly so table rows have real screen coordinates
                    popped_symbols = False
                    if "showing" not in get_state_names(sym_panel):
                        pop_btn = find_first(sym_panel, role="button", name="Pop Out Symbols / Strings", max_depth=4)
                        if pop_btn is not None:
                            invoke_action(pop_btn, "Press")
                            sym_panel = wait_for(
                                lambda: check_floating_dock_window(s.app, s.frame, "Symbols"),
                                timeout=4.0,
                                interval=0.05,
                                description="floating Symbols dock",
                            )
                            popped_symbols = True
                            time.sleep(0.2)

                    sym_mode_btn = find_first(sym_panel, role="check box", name="Symbols", max_depth=5)
                    str_mode_btn = find_first(sym_panel, role="check box", name="Strings", max_depth=5)
                    sym_filter = find_first(sym_panel, role="text", max_depth=5)
                    self.assertIsNotNone(sym_mode_btn, "Symbols dock mode button missing")
                    self.assertIsNotNone(str_mode_btn, "Strings dock mode button missing")

                    def _pick_and_activate_row(
                        table_node: Any,
                        *,
                        addr_col: int,
                        avoid_addr: int | None,
                    ) -> int:
                        tbb = table_node.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        # Click well below the table header (header ~24px) to select a real visible row
                        click_x = int(tbb.x + min(60, max(12, tbb.width // 3)))
                        click_y = int(tbb.y + min(70, max(36, tbb.height // 3)))
                        subprocess.run(
                            ["xdotool", "mousemove", str(click_x), str(click_y), "click", "1"],
                            check=False,
                        )
                        time.sleep(0.15)

                        def _selected_row_addr() -> int | None:
                            cells = find_all(table_node, role="table cell", max_depth=3)
                            for idx in range(0, len(cells) - 2, 3):
                                if any("selected" in get_state_names(cells[idx + c]) for c in range(3)):
                                    addr_txt = _safe_node_name(cells[idx + addr_col]).strip()
                                    if HEX_ADDR_RE.match(addr_txt):
                                        val = int(addr_txt, 16)
                                        if val != 0:
                                            return val
                            return None

                        target_addr = _selected_row_addr()
                        for _ in range(5):
                            if target_addr is not None and target_addr != avoid_addr:
                                break
                            subprocess.run(["xdotool", "key", "Down"], check=False)
                            time.sleep(0.1)
                            target_addr = _selected_row_addr()

                        self.assertIsNotNone(target_addr, "No non-zero selected row found in table")
                        assert target_addr is not None
                        self.assertNotEqual(
                            target_addr,
                            avoid_addr,
                            f"Selected row address {hex(target_addr)} equals current PC/SEEK",
                        )
                        subprocess.run(["xdotool", "key", "Return"], check=False)
                        return target_addr

                    # 1. Symbols tab: filter to non-zero 0x0040... addresses, select & activate a visible row
                    invoke_action(sym_mode_btn, "Press")
                    wait_for(lambda: is_checked(sym_mode_btn), timeout=3.0, interval=0.05, description="Symbols mode")
                    if sym_filter is not None:
                        set_text(sym_filter, "0x0040")
                        time.sleep(0.25)

                    def _showing_table() -> Any | None:
                        for tbl in find_all(sym_panel, role="table", max_depth=6):
                            if "showing" in get_state_names(tbl):
                                return tbl
                        return None

                    sym_tbl = wait_for(
                        _showing_table,
                        timeout=3.0,
                        interval=0.05,
                        description="showing Symbols table",
                    )
                    initial_pc = _read_pc_seek(s.frame)
                    sym_addr = _pick_and_activate_row(sym_tbl, addr_col=1, avoid_addr=initial_pc)
                    wait_for(
                        lambda want=sym_addr: _read_pc_seek(s.frame) == want,
                        timeout=4.0,
                        interval=0.05,
                        description=f"PC/SEEK jump to symbol address {hex(sym_addr)}",
                    )

                    # 2. Strings tab: clear filter, select & activate a visible string row and verify PC/SEEK jumps
                    invoke_action(str_mode_btn, "Press")
                    wait_for(lambda: is_checked(str_mode_btn), timeout=3.0, interval=0.05, description="Strings mode")
                    if sym_filter is not None:
                        set_text(sym_filter, "")
                    time.sleep(0.25)

                    str_tbl = wait_for(
                        lambda: (t if (t := _showing_table()) is not None and t != sym_tbl else None),
                        timeout=3.0,
                        interval=0.05,
                        description="showing Strings table",
                    )
                    after_sym_pc = _read_pc_seek(s.frame)
                    str_addr = _pick_and_activate_row(str_tbl, addr_col=0, avoid_addr=after_sym_pc)
                    wait_for(
                        lambda want=str_addr: _read_pc_seek(s.frame) == want,
                        timeout=4.0,
                        interval=0.05,
                        description=f"PC/SEEK jump to string address {hex(str_addr)}",
                    )
                    if popped_symbols:
                        _invoke_view_menu_action(s.frame, "Redock All Floating Panels")
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_09_real_watchpoint_hit_from_watch_dock(self) -> None:
        """Arm a hardware write watchpoint from the Watch dock and assert execution pauses on mutation."""
        cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
        if not cc:
            self.skipTest("No C compiler available to build disposable watchpoint target")

        from e2e.test_gui_debugger_edge_cases import _send_gdb_cmd, _wait_for_stopped
        from e2e.test_gui_hpc_execution import _add_function_breakpoint, _stop_session_if_active

        with tempfile.TemporaryDirectory(prefix="gl_docks_wp_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir()
            cfg.mkdir()
            src = ws / "wp_demo.c"
            src.write_text(
                "volatile int dock_wp_val = 10;\n"
                "int main(void) {\n"
                "  int step = 1;\n"
                "  dock_wp_val = 77;\n"
                "  step += dock_wp_val;\n"
                "  return step - 78;\n"
                "}\n",
                encoding="utf-8",
            )
            wp_bin = ws / "wp_demo"
            comp = subprocess.run([cc, "-g", "-O0", str(src), "-o", str(wp_bin)], capture_output=True, text=True)
            self.assertEqual(comp.returncode, 0, f"Compile failed: {comp.stderr}")

            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=ws,
                target=wp_bin,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as s:
                tb = find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, "Main Toolbar missing")
                try:
                    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                    if spin is not None:
                        set_spin_value(spin, 1)
                    _add_function_breakpoint(s.frame, "main")
                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    self.assertIsNotNone(run_btn)
                    invoke_action(run_btn, "Press")
                    _wait_for_stopped(s.frame, timeout=12.0)

                    # Arm write watchpoint via Watch dock
                    watch_controls = check_watch_dock(s.frame)
                    expr_edit = watch_controls["Watch expression"]
                    wp_btn = watch_controls["+ Watchpoint"]
                    wait_for(lambda: is_enabled(wp_btn), timeout=3.0, interval=0.05, description="+ Watchpoint enabled")
                    set_text(expr_edit, "dock_wp_val")
                    invoke_action(wp_btn, "Press")
                    time.sleep(0.4)

                    # Continue and wait for hardware watchpoint hit
                    cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                    self.assertIsNotNone(cont_btn)
                    wait_for(lambda: is_enabled(cont_btn), timeout=3.0, interval=0.05, description="Continue enabled")
                    invoke_action(cont_btn, "Press")
                    _wait_for_stopped(s.frame, timeout=10.0)

                    # Confirm mutation took effect at the watchpoint stop
                    gdb_out = _send_gdb_cmd(s.frame, "print dock_wp_val", wait_s=0.5)
                    self.assertIn(
                        "77",
                        gdb_out,
                        f"Expected hardware watchpoint hit with dock_wp_val == 77, GDB output:\n{gdb_out}",
                    )
                finally:
                    _stop_session_if_active(s.frame)


if __name__ == "__main__":
    unittest.main()
