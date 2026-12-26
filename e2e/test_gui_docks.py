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

                    # 1. Symbols tab: PIE-safe lookup of a defined non-zero symbol != initial_pc,
                    # filter by its symbol name, then select & activate the row to verify PC/SEEK jump.
                    invoke_action(sym_mode_btn, "Press")
                    wait_for(lambda: is_checked(sym_mode_btn), timeout=3.0, interval=0.05, description="Symbols mode")
                    if sym_filter is not None:
                        set_text(sym_filter, "")
                        time.sleep(0.2)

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

                    def _find_pie_safe_symbol_name() -> str | None:
                        rows = extract_table_rows(sym_tbl, columns=3)
                        preferred: str | None = None
                        fallback: str | None = None
                        for name_txt, addr_txt, _sz in rows:
                            clean_name = name_txt.strip()
                            clean_addr = addr_txt.strip()
                            if not clean_name or not HEX_ADDR_RE.match(clean_addr):
                                continue
                            addr_val = int(clean_addr, 16)
                            if addr_val == 0 or addr_val == initial_pc:
                                continue
                            if clean_name in ("hash_double_array", "main"):
                                preferred = clean_name
                                break
                            if fallback is None and not clean_name.startswith("_"):
                                fallback = clean_name
                        return preferred or fallback

                    chosen_sym = wait_for(
                        _find_pie_safe_symbol_name,
                        timeout=4.0,
                        interval=0.1,
                        description="non-zero PIE-safe symbol row distinct from initial PC",
                    )
                    if sym_filter is not None:
                        set_text(sym_filter, chosen_sym)
                        time.sleep(0.25)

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

    def test_10_registers_simd_lanes_and_fp_traps(self) -> None:
        """Expand AVX/SSE SIMD vector lanes, switch lane format, and exercise SIGFPE FP trap checkboxes."""
        c17_src_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
        if not c17_src_bin.is_file():
            self.skipTest("build/bin/c17_demo not built")

        from e2e.test_gui_chrome_and_menus import _find_x11_window_id
        from e2e.test_gui_debugger_edge_cases import _send_gdb_cmd, _wait_for_stopped
        from e2e.test_gui_hpc_execution import _add_function_breakpoint, _stop_session_if_active

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gl_docks_simd_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir()
                cfg.mkdir()
                tmp_bin = root / "c17_demo"
                shutil.copy2(c17_src_bin, tmp_bin)

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws,
                    target=tmp_bin,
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

                        # Advance past sine initialization to main.c:64 so FP/SIMD registers are live
                        _send_gdb_cmd(s.frame, "break main.c:64", wait_s=0.35)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        self.assertIsNotNone(cont_btn)
                        wait_for(lambda: is_enabled(cont_btn), timeout=4.0, interval=0.05, description="Continue enabled")
                        invoke_action(cont_btn, "Press")
                        _wait_for_stopped(s.frame, timeout=12.0)

                        # Activate BINARY perspective so autoSurfaceAssemblyInspectionDocks() materializes
                        # and raises RegisterView (Grouped & SIMD tree + FP Traps bar)
                        bin_btn = find_first(tb, role="check box", name="BINARY", max_depth=2)
                        self.assertIsNotNone(bin_btn, "BINARY perspective button missing")
                        if not is_checked(bin_btn):
                            invoke_action(bin_btn, "Press")
                            wait_for(
                                lambda: is_checked(bin_btn),
                                timeout=4.0,
                                interval=0.05,
                                description="BINARY perspective checked for Registers dock",
                            )

                        reg_tab = find_first(s.frame, role="page tab", name="Registers", max_depth=6)
                        if reg_tab is not None and "selected" not in get_state_names(reg_tab):
                            invoke_action(reg_tab, "Press")
                            time.sleep(0.2)
                        reg_panel = _require_panel(s.frame, "Registers")

                        grouped_tab = wait_for(
                            lambda: find_first(reg_panel, role="page tab", name_regex=r"Grouped.*SIMD", max_depth=8),
                            timeout=5.0,
                            interval=0.1,
                            description="Registers dock 'Grouped & SIMD' tab materialized",
                        )
                        if "selected" not in get_state_names(grouped_tab):
                            invoke_action(grouped_tab, "Press")
                            time.sleep(0.2)

                        reg_tree = wait_for(
                            lambda: find_first(reg_panel, role="tree", max_depth=8),
                            timeout=4.0,
                            interval=0.1,
                            description="RegisterViewSimdTree widget",
                        )
                        _require_columns(reg_tree, "RegisterViewSimdTree", ["REGISTER / LANE", "VALUE / DECODED"])

                        arch_lbl = find_first(reg_panel, role="label", name_regex=r"^ARCH:", max_depth=8)
                        self.assertIsNotNone(arch_lbl, "RegisterView missing ARCH badge label")
                        arch_text = _safe_node_name(arch_lbl)
                        self.assertRegex(arch_text, r"ARCH:\s*\S+", f"Unexpected ARCH badge: {arch_text!r}")

                        # Find SIMD lane format combo (f32 / f64 / i8 / i16 / i32 / i64 / hex)
                        simd_combo = None
                        for cb in find_all(reg_panel, role="combo box", max_depth=8):
                            items = [_safe_node_name(it).strip() for it in find_all(cb, role="list item", max_depth=4)]
                            if "f32" in items and "f64" in items and "hex" in items:
                                simd_combo = cb
                                break
                        self.assertIsNotNone(simd_combo, "Registers dock missing SIMD lane format combo box")

                        # Filter tree to a vector register (xmm0 on x86_64, v0/q0 on aarch64)
                        reg_filter = find_first(reg_panel, role="text", max_depth=6)
                        self.assertIsNotNone(reg_filter, "Registers dock missing filter line edit")

                        def _find_vec_reg_cell() -> Any | None:
                            for cell in find_all(reg_tree, role="table cell", max_depth=4):
                                nm = _safe_node_name(cell).strip().lower()
                                if re.match(r"^(xmm|ymm|zmm|v|q)\d+$", nm):
                                    return cell
                            return None

                        vec_prefix = "xmm0" if "x86" in arch_text.lower() else "v0"
                        set_text(reg_filter, vec_prefix)
                        time.sleep(0.25)
                        vec_cell = _find_vec_reg_cell()
                        if vec_cell is None:
                            set_text(reg_filter, "")
                            time.sleep(0.25)
                            vec_cell = wait_for(
                                _find_vec_reg_cell,
                                timeout=6.0,
                                interval=0.15,
                                description="SIMD vector register row (xmm*/ymm*/v*)",
                            )
                            vec_prefix = _safe_node_name(vec_cell).strip().lower()
                            set_text(reg_filter, vec_prefix)
                            time.sleep(0.2)
                            vec_cell = wait_for(
                                _find_vec_reg_cell,
                                timeout=4.0,
                                interval=0.1,
                                description=f"filtered vector register row {vec_prefix}",
                            )

                        wid = _find_x11_window_id(s.pid or 0) if shutil.which("xdotool") else None

                        def _expand_vector_reg() -> None:
                            cell = wait_for(
                                _find_vec_reg_cell,
                                timeout=4.0,
                                interval=0.1,
                                description=f"vector register cell {vec_prefix}",
                            )
                            if "expanded" in get_state_names(cell):
                                return
                            # Keyboard-only expansion avoids XWayland/HiDPI QTreeWidget cell extent offsets:
                            # when filtered to vec_prefix, row 0 is the SIMD group and row 1 is vec_prefix.
                            if shutil.which("xdotool"):
                                if wid:
                                    subprocess.run(
                                        ["xdotool", "windowactivate", "--sync", wid],
                                        shell=False,
                                        check=False,
                                        timeout=4.0,
                                    )
                                reg_tree.queryComponent().grabFocus()
                                time.sleep(0.15)
                                subprocess.run(
                                    ["xdotool", "key", "--delay", "60", "Home", "Down", "Right"],
                                    shell=False,
                                    check=False,
                                    timeout=4.0,
                                )
                                time.sleep(0.25)

                        def _lane_cells_for_format(fmt_tag: str) -> list[str]:
                            pat = re.compile(rf"^\[\d+\]\s*\({re.escape(fmt_tag)}\)$")
                            out: list[str] = []
                            for cell in find_all(reg_tree, role="table cell", max_depth=4):
                                nm = _safe_node_name(cell).strip()
                                if pat.match(nm):
                                    out.append(nm)
                            return out

                        _expand_vector_reg()
                        f32_lanes = wait_for(
                            lambda: _lane_cells_for_format("f32") or None,
                            timeout=5.0,
                            interval=0.15,
                            description="expanded SIMD f32 vector lanes",
                        )
                        self.assertGreaterEqual(
                            len(f32_lanes),
                            4,
                            f"Expected >= 4 decoded f32 lanes for {vec_prefix}, got {f32_lanes}",
                        )

                        # Switch SIMD lane format combo: f32 -> f64 -> hex and assert lanes decode in new format
                        def _select_simd_format(target_fmt: str) -> None:
                            items = find_all(simd_combo, role="list item", max_depth=4)
                            target_idx = next(
                                (i for i, it in enumerate(items) if _safe_node_name(it).strip() == target_fmt),
                                None,
                            )
                            self.assertIsNotNone(target_idx, f"SIMD combo missing format '{target_fmt}'")
                            assert target_idx is not None
                            try:
                                lst = find_first(simd_combo, role="list", max_depth=3)
                                if lst is not None:
                                    lst.querySelection().selectChild(target_idx)
                                    time.sleep(0.15)
                            except Exception:
                                pass
                            if _safe_node_name(simd_combo).strip() != target_fmt and shutil.which("xdotool"):
                                invoke_action(simd_combo)
                                time.sleep(0.15)
                                keys = ["Home"] + ["Down"] * target_idx + ["Return"]
                                subprocess.run(
                                    ["xdotool", "key", "--delay", "40", *keys],
                                    shell=False,
                                    check=False,
                                    timeout=4.0,
                                )
                            wait_for(
                                lambda: _safe_node_name(simd_combo).strip() == target_fmt,
                                timeout=4.0,
                                interval=0.1,
                                description=f"SIMD lane format switched to {target_fmt}",
                            )

                        _select_simd_format("f64")
                        _expand_vector_reg()
                        f64_lanes = wait_for(
                            lambda: _lane_cells_for_format("f64") or None,
                            timeout=5.0,
                            interval=0.15,
                            description="expanded SIMD f64 vector lanes",
                        )
                        self.assertGreaterEqual(
                            len(f64_lanes),
                            2,
                            f"Expected >= 2 decoded f64 lanes for {vec_prefix}, got {f64_lanes}",
                        )

                        _select_simd_format("hex")
                        _expand_vector_reg()
                        hex_lanes = wait_for(
                            lambda: _lane_cells_for_format("hex") or None,
                            timeout=5.0,
                            interval=0.15,
                            description="expanded SIMD hex vector lanes",
                        )
                        self.assertGreaterEqual(len(hex_lanes), 2)

                        # Clear filter back to empty
                        set_text(reg_filter, "")
                        time.sleep(0.15)

                        # Exercise SIGFPE hardware FP trap checkboxes (INV / DIV0 / OVF / UNF)
                        trap_cbs: dict[str, Any] = {}
                        for trap_name in ("INV", "DIV0", "OVF", "UNF"):
                            cb = find_first(reg_panel, role="check box", name=trap_name, max_depth=8)
                            self.assertIsNotNone(cb, f"Registers dock missing FP Traps checkbox '{trap_name}'")
                            self.assertTrue(is_enabled(cb), f"FP Traps checkbox '{trap_name}' should be enabled")
                            trap_cbs[trap_name] = cb

                        orig_mxcsr: int | None = None
                        if "x86" in arch_text.lower():
                            mx_out = _send_gdb_cmd(s.frame, "print/x $mxcsr", wait_s=0.35)
                            mx_m = re.findall(r"=\s*(0x[0-9a-fA-F]+)", mx_out)
                            if mx_m:
                                orig_mxcsr = int(mx_m[-1], 16)

                        # Toggle INV and DIV0 traps ON and verify live GDB side effect (SIGFPE Stop + MXCSR mask bits)
                        for trap_name in ("INV", "DIV0"):
                            if not is_checked(trap_cbs[trap_name]):
                                invoke_action(trap_cbs[trap_name], "Press")
                                wait_for(
                                    lambda n=trap_name: is_checked(trap_cbs[n]),
                                    timeout=3.0,
                                    interval=0.05,
                                    description=f"FP trap checkbox '{trap_name}' checked",
                                )

                        time.sleep(0.45)
                        sigfpe_out = _send_gdb_cmd(s.frame, "info handle SIGFPE", wait_s=0.4)
                        self.assertRegex(
                            sigfpe_out,
                            r"SIGFPE\s+Yes\s+Yes",
                            f"Expected SIGFPE Stop=Yes Print=Yes after enabling FP traps, got:\n{sigfpe_out}",
                        )
                        if orig_mxcsr is not None:
                            new_mx_out = _send_gdb_cmd(s.frame, "print/x $mxcsr", wait_s=0.35)
                            new_mx_m = re.findall(r"=\s*(0x[0-9a-fA-F]+)", new_mx_out)
                            self.assertTrue(new_mx_m, f"Failed to read $mxcsr after FP trap toggle: {new_mx_out!r}")
                            new_mxcsr = int(new_mx_m[-1], 16)
                            # On x86_64 MXCSR, bit 7 (0x80)=IM (Invalid mask) and bit 9 (0x200)=ZM (DivZero mask);
                            # unmasking INV + DIV0 clears both mask bits to 0.
                            self.assertEqual(
                                new_mxcsr & 0x0280,
                                0,
                                f"Expected MXCSR IM/ZM mask bits cleared after enabling INV+DIV0 "
                                f"(before={hex(orig_mxcsr)}, after={hex(new_mxcsr)})",
                            )

                        # Restore INV and DIV0 traps OFF cleanly
                        for trap_name in ("INV", "DIV0"):
                            if is_checked(trap_cbs[trap_name]):
                                invoke_action(trap_cbs[trap_name], "Press")
                                wait_for(
                                    lambda n=trap_name: not is_checked(trap_cbs[n]),
                                    timeout=3.0,
                                    interval=0.05,
                                    description=f"FP trap checkbox '{trap_name}' unchecked",
                                )
                    finally:
                        _stop_session_if_active(s.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa


if __name__ == "__main__":
    unittest.main()
