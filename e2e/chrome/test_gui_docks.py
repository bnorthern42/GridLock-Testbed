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

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.docks_extra_cases import DocksExtraCasesMixin  # noqa: E402
from e2e.chrome.docks_helpers import (  # noqa: E402, F401
    _invoke_view_menu_action,
    _live_prereqs,
    _require_columns,
    _require_controls,
    _require_panel,
    check_breakpoints_dock,
    check_call_stack_dock,
    check_dock_headers,
    check_floating_dock_window,
    check_project_files_dock,
    check_variables_dock,
    check_watch_dock,
    EXPECTED_DOCK_HEADERS,
    extract_table_rows,
    HEX_ADDR_RE,
)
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
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiDocksLive(DocksExtraCasesMixin, unittest.TestCase):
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

        # Switch Files -> Symbols -> Strings -> Files via Press (fires
        # QPushButton::clicked)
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
        """Actually Pop Out, Redock, and Close each of the 9 docks and verify real
        AT-SPI2 window/state transitions.
        """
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

                    # 1. Pop Out -> verify real floating top-level window
                    # appears under app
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

                    # 3. Close -> verify dock panel hides (no longer
                    # visible/showing)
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

                # Restore layout cleanly and verify zero orphan floating
                # windows remain
                _invoke_view_menu_action(s.frame, "Reset Default Window Layout")
                wait_for(
                    lambda: "visible" in get_state_names(_require_panel(s.frame, "Project / Files"))
                    and len(list(s.app)) == 1,
                    timeout=4.0,
                    interval=0.05,
                    description="default dock layout restored",
                )

    def test_08_symbols_and_strings_row_activation_jumps_address(self) -> None:
        """Activate a real Symbols row and a real Strings row on c17_demo and
        assert PC/SEEK jumps.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to double-click Symbols/Strings table rows")
        c17_src = (REPO_ROOT / "build" / "bin" / "c17_demo").resolve()
        if not c17_src.is_file():
            self.skipTest("build/bin/c17_demo not built")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.chrome.test_gui_chrome_and_menus import _find_x11_window_id, _read_pc_seek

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

                    # Bring Symbols dock to front by clicking its right-sidebar
                    # page tab
                    sym_tab = find_first(s.frame, role="page tab", name="Symbols", max_depth=5)
                    if sym_tab is not None:
                        invoke_action(sym_tab, "Press")
                        time.sleep(0.2)

                    sym_panel = _require_panel(s.frame, "Symbols")
                    # If still tab-obscured, pop out briefly so table rows have
                    # real screen coordinates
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
                        # Click well below the table header (header ~24px) to
                        # select a real visible row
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

                    # 1. Symbols tab: PIE-safe lookup of a defined non-zero
                    # symbol != initial_pc,
                    # filter by its symbol name, then select & activate the row
                    # to verify PC/SEEK jump.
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

                    # 2. Strings tab: clear filter, select & activate a visible
                    # string row and verify PC/SEEK jumps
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


if __name__ == "__main__":
    unittest.main()
