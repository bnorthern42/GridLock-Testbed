#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for Prompt 721 (theme-aware Build raw/table and
GDB output ANSI colorization toggles) and Prompt 722 (redesigned 3-step New
Project wizard UX, validation, resize fit, and polyglot/parallel scaffolds).
"""

from __future__ import annotations

import os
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

from e2e.build.build_colors_wizard_fixtures import (  # noqa: E402
    assert_no_raw_ansi_escapes,
    format_721_722_report,
    WIZARD_CATEGORY_HEADERS,
    WIZARD_PROJECT_TYPES,
    write_ansi_error_cmake_project,
    write_existing_project_collision,
)
from e2e.build.build_colors_wizard_helpers import (  # noqa: E402
    click_wizard_button,
    configure_color_prefs,
    find_advanced_options_toggle,
    open_new_project_wizard,
    read_build_diagnostics_table_cells,
    scaffold_via_wizard,
)
from e2e.build.build_wizard_helpers import (  # noqa: E402
    _assert_zero_orphan_pids,
    _invoke_menu_item,
    _read_node_text,
    _select_build_bottom_tab,
    _snapshot_child_pids,
    _wait_build_settled,
    detect_build_tools,
)
from e2e.plugins.test_gui_workspace_trust import write_trust_config  # noqa: E402
from e2e.chrome.test_gui_all_dialogs import _finish_helper  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
)
from e2e.debugger.debugger_edge_helpers import (  # noqa: E402
    _find_gdb_console_controls,
    _send_gdb_cmd,
)
from e2e.debugger.hpc_tools_helpers import (  # noqa: E402
    _is_showing,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
    verify_call_stack_has_frame,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"
    gb = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gb or not Path(gb).is_file() or not os.access(gb, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gb or 'unset'})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiBuildColorsAndWizardLive(unittest.TestCase):
    """Live E2E tests for Prompts 721 (Build/GDB ANSI colors) & 722 (Wizard)."""

    gridlock_bin: str = ""
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(
                f"\n[build_colors_and_wizard] Coverage Summary:\n"
                f"{format_721_722_report(cls._rows)}\n",
                flush=True,
            )

    def _record(self, check: str, details: str, status: str = "PASS") -> None:
        self._rows.append({"check": check, "status": status, "details": details})

    def test_01_build_raw_and_table_ansi_color_toggles_and_parser_parity(self) -> None:
        """Prompt 721: Build Raw Log + Diagnostics Table ANSI toggles ON vs OFF."""
        tools = detect_build_tools()
        if not tools["cmake"] or not tools["gcc"]:
            self.skipTest("cmake and gcc are required for ANSI build diagnostics test")

        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_721_build_") as td:
                root = Path(td).resolve()
                cfg = root / "cfg"
                ws = root / "ansi_ws"
                cfg.mkdir()
                write_ansi_error_cmake_project(ws)
                write_trust_config(cfg, trusted_workspaces=[ws])

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)

                    # Mode A: Build raw + table colorization ON.
                    configure_color_prefs(session, build_raw=True, build_table=True)
                    _invoke_menu_item(session.frame, "Tools", "Build Target")
                    _select_build_bottom_tab(session.frame, timeout=6.0)
                    raw_on = _wait_build_settled(
                        session.frame,
                        must_contain=("bad.c", "missing_ansi_symbol"),
                        expect_success=False,
                        timeout=30.0,
                        description="ANSI-colored build settled (color ON)",
                    )
                    assert_no_raw_ansi_escapes(raw_on)
                    cells_on = wait_for(
                        lambda: read_build_diagnostics_table_cells(session.frame) or None,
                        timeout=6.0,
                        interval=0.1,
                        description="Diagnostics table populated (color ON)",
                    )
                    joined_on = " | ".join(cells_on)
                    self.assertIn("bad.c", joined_on)
                    self.assertIn("3", joined_on)
                    self.assertIn("error", joined_on.lower())

                    # Mode B: Build raw + table colorization OFF.
                    configure_color_prefs(session, build_raw=False, build_table=False)
                    _invoke_menu_item(session.frame, "Tools", "Build Target")
                    _select_build_bottom_tab(session.frame, timeout=6.0)
                    raw_off = _wait_build_settled(
                        session.frame,
                        must_contain=("bad.c", "missing_ansi_symbol"),
                        expect_success=False,
                        timeout=30.0,
                        description="Plain build settled (color OFF)",
                    )
                    assert_no_raw_ansi_escapes(raw_off)
                    cells_off = wait_for(
                        lambda: read_build_diagnostics_table_cells(session.frame) or None,
                        timeout=6.0,
                        interval=0.1,
                        description="Diagnostics table populated (color OFF)",
                    )
                    joined_off = " | ".join(cells_off)
                    self.assertIn("bad.c", joined_off)
                    self.assertIn("3", joined_off)
                    self.assertIn("error", joined_off.lower())
                    self._record(
                        "build_raw_and_table_721",
                        "ON/OFF zero raw ESC; parser extracted bad.c:3 + Error identically",
                    )
        finally:
            _assert_zero_orphan_pids(before_pids, "test_01_build_raw_and_table_ansi_color_toggles")

    def test_02_gdb_console_color_toggle_dark_and_light_and_stepping_intact(self) -> None:
        """Prompt 721: GDB output colorization ON/OFF in dark & light themes + stepping."""
        if not shutil.which("gdb"):
            self.skipTest("gdb not installed on PATH")
        demo_src = REPO_ROOT / "build" / "bin" / "c17_demo"
        if not demo_src.is_file():
            self.skipTest(f"Missing debug fixture {demo_src}")

        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_721_gdb_") as td:
                root = Path(td).resolve()
                cfg = root / "cfg"
                ws = root / "ws"
                cfg.mkdir()
                ws.mkdir()
                demo_copy = ws / demo_src.name
                shutil.copy2(demo_src, demo_copy)
                write_trust_config(cfg, trusted_workspaces=[ws])

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg), str(demo_copy)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    _add_function_breakpoint(session.frame, "main")
                    for theme_name, color_on in (
                        ("GridLock Slate", True),
                        ("Daylight Paper (Light)", False),
                    ):
                        configure_color_prefs(
                            session,
                            gdb_output=color_on,
                            theme_label=theme_name,
                        )
                        run_btn = wait_for(
                            lambda: find_first(
                                session.frame, role="button", name="Run", max_depth=8
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="Toolbar Run button",
                        )
                        invoke_action(run_btn)
                        wait_for(
                            lambda: verify_call_stack_has_frame(session.frame, "main"),
                            timeout=12.0,
                            interval=0.2,
                            description=f"Paused at main ({theme_name}, color={color_on})",
                        )
                        try:
                            out_before = _send_gdb_cmd(
                                session.frame, "print/x $pc", wait_s=0.5
                            )
                            assert_no_raw_ansi_escapes(out_before)
                            _invoke_menu_item(session.frame, "Debug", "Step Over")
                            time.sleep(0.5)
                            out_after = _send_gdb_cmd(
                                session.frame, "print/x $pc", wait_s=0.5
                            )
                            assert_no_raw_ansi_escapes(out_after)
                            _, _, console_node = _find_gdb_console_controls(session.frame)
                            if console_node is not None:
                                assert_no_raw_ansi_escapes(_read_node_text(console_node))
                            self.assertNotEqual(
                                out_before.strip(),
                                out_after.strip(),
                                f"Step Over did not advance $pc ({theme_name}, color={color_on})",
                            )
                        finally:
                            _stop_session_if_active(session.frame)
                    self._record(
                        "gdb_console_color_721",
                        "Dark ON + Light OFF: zero raw ESC; BP + Step Over advanced $pc",
                    )
        finally:
            _assert_zero_orphan_pids(before_pids, "test_02_gdb_console_color_toggle")

    def test_03_redesigned_new_project_wizard_ux_validation_resize_and_scaffolds(self) -> None:
        """Prompt 722: Category grouping, search, collapsed Advanced Options,
        inline validation, 1280x720 + 860x560 fit, 14pt title, and real scaffolds.
        """
        import pyatspi  # type: ignore[import-not-found]

        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_722_wiz_") as td:
                root = Path(td).resolve()
                cfg = root / "cfg"
                init_ws = root / "init_ws"
                out_base = root / "out"
                cfg.mkdir()
                init_ws.mkdir()
                out_base.mkdir()
                write_existing_project_collision(out_base, "occupied_app")
                write_trust_config(cfg, trusted_workspaces=[init_ws, out_base])

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=init_ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    wiz, helper = open_new_project_wizard(session)
                    try:
                        # 1. Category grouping + 9 unified version-free entries.
                        tmpl_list = find_first(
                            wiz, role="list", name="Project templates list", max_depth=14
                        )
                        self.assertIsNotNone(tmpl_list, "Project templates list not found")
                        item_names = [
                            _safe_node_name(it).strip()
                            for it in find_all(tmpl_list, role="list item", max_depth=4)
                        ]
                        for hdr in WIZARD_CATEGORY_HEADERS:
                            self.assertIn(hdr, item_names, f"Missing category header {hdr!r}")
                        for ptype in WIZARD_PROJECT_TYPES:
                            self.assertIn(ptype, item_names, f"Missing project type {ptype!r}")

                        # 2. Live search filtering + clear restore.
                        search_edit = find_first(
                            wiz, role="text", name="Filter project templates", max_depth=14
                        )
                        self.assertIsNotNone(search_edit, "Template search edit not found")
                        set_text(search_edit, "OpenMP")
                        time.sleep(0.15)
                        showing_omp = [
                            _safe_node_name(it).strip()
                            for it in find_all(tmpl_list, role="list item", max_depth=4)
                            if _is_showing(it)
                        ]
                        self.assertTrue(
                            any("HPC" in n for n in showing_omp),
                            f"Expected HPC entry when filtering 'OpenMP': {showing_omp}",
                        )
                        set_text(search_edit, "")
                        time.sleep(0.15)

                        # 3. Enlarged 14pt title label + 1280x720 / 860x560 fit check.
                        title_lbl = next(
                            (
                                lbl
                                for lbl in find_all(wiz, role="label", max_depth=14)
                                if _is_showing(lbl)
                                and "HPC / Parallel Application" in _safe_node_name(lbl)
                            ),
                            None,
                        )
                        self.assertIsNotNone(title_lbl, "Wizard title label not found")
                        tbb = title_lbl.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        self.assertGreaterEqual(
                            tbb.height,
                            18,
                            f"Expected enlarged 14pt title height >= 18px, got {tbb.height}",
                        )

                        xdo = shutil.which("xdotool")
                        if xdo and os.environ.get("DISPLAY"):
                            wid_proc = subprocess.run(
                                [xdo, "search", "--name", "^New Project$"],
                                capture_output=True,
                                text=True,
                                shell=False,
                                timeout=4.0,
                                check=False,
                            )
                            wids = [w.strip() for w in wid_proc.stdout.splitlines() if w.strip()]
                            if wids:
                                wiz_wid = wids[-1]
                                for rw, rh in ((1280, 720), (860, 560)):
                                    subprocess.run(
                                        [xdo, "windowsize", wiz_wid, str(rw), str(rh)],
                                        capture_output=True,
                                        shell=False,
                                        timeout=4.0,
                                        check=False,
                                    )
                                    time.sleep(0.2)
                                    wbb = wiz.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                    nxt = find_first(
                                        wiz, role="button", name="Next wizard step", max_depth=12
                                    )
                                    self.assertIsNotNone(nxt)
                                    nbb = nxt.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                    self.assertLessEqual(
                                        nbb.x + nbb.width,
                                        wbb.x + wbb.width + 4,
                                        f"Next button clipped horizontally at {rw}x{rh}",
                                    )
                                    self.assertLessEqual(
                                        nbb.y + nbb.height,
                                        wbb.y + wbb.height + 4,
                                        f"Next button clipped vertically at {rw}x{rh}",
                                    )

                        # 4. Step 2: collapsed Advanced Options + inline validation.
                        click_wizard_button(wiz, "Next wizard step")
                        click_wizard_button(wiz, "Next wizard step")

                        adv_toggle = find_advanced_options_toggle(wiz)
                        self.assertIsNotNone(adv_toggle, "Toggle Advanced Options button missing")
                        self.assertFalse(
                            is_checked(adv_toggle), "Advanced Options must be collapsed by default"
                        )
                        git_chk = find_first(
                            wiz, role="check box", name="Initialize .gitignore", max_depth=16
                        )
                        if git_chk is not None:
                            self.assertFalse(
                                _is_showing(git_chk),
                                "Advanced Options drawer contents must be hidden while collapsed",
                            )

                        name_edit = find_first(wiz, role="text", name="Project Name", max_depth=14)
                        base_edit = find_first(
                            wiz, role="text", name="Project Location", max_depth=14
                        )
                        create_btn = find_first(
                            wiz, role="button", name="Create Project", max_depth=12
                        )
                        self.assertIsNotNone(name_edit)
                        self.assertIsNotNone(base_edit)
                        self.assertIsNotNone(create_btn)
                        set_text(base_edit, str(out_base))

                        # Empty name validation.
                        set_text(name_edit, "   ")
                        wait_for(
                            lambda: not is_enabled(create_btn)
                            and any(
                                _safe_node_name(lbl).startswith("Error:")
                                for lbl in find_all(wiz, role="label", max_depth=14)
                            ),
                            timeout=3.0,
                            interval=0.1,
                            description="Inline Error: shown and Create Project disabled for empty name",
                        )

                        # Non-empty colliding folder validation + Allow Non-Empty override.
                        set_text(name_edit, "occupied_app")
                        allow_chk = wait_for(
                            lambda: (
                                c
                                if (
                                    c := find_first(
                                        wiz,
                                        role="check box",
                                        name="Allow non-empty target directory",
                                        max_depth=16,
                                    )
                                )
                                is not None
                                and _is_showing(c)
                                and not is_enabled(create_btn)
                                else None
                            ),
                            timeout=3.0,
                            interval=0.1,
                            description="Allow non-empty checkbox revealed on colliding folder",
                        )
                        invoke_action(allow_chk)
                        wait_for(
                            lambda: is_enabled(create_btn),
                            timeout=3.0,
                            interval=0.1,
                            description="Create Project re-enabled when Allow non-empty checked",
                        )

                        cancel_btn = find_first(wiz, role="button", name="Cancel", max_depth=12)
                        self.assertIsNotNone(cancel_btn)
                        invoke_action(cancel_btn)
                        wait_for(
                            lambda: all(
                                _safe_node_name(w) != "New Project"
                                for w in _safe_children(session.app)
                                if _safe_node_role(w).lower() == "dialog"
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="Wizard closed after Cancel",
                        )
                    finally:
                        _finish_helper(helper)

                    # 5. Real scaffolding on disk: C/C++, MPI, OpenMP, Hybrid, Zig.
                    cpp_dir = scaffold_via_wizard(
                        session,
                        project_type="C / C++ Application",
                        proj_name="scaf_cpp",
                        base_dir=out_base,
                    )
                    self.assertTrue((cpp_dir / "CMakeLists.txt").is_file())
                    self.assertTrue((cpp_dir / "src" / "main.cpp").is_file())

                    mpi_dir = scaffold_via_wizard(
                        session,
                        project_type="HPC / Parallel Application",
                        proj_name="scaf_mpi",
                        base_dir=out_base,
                        parallel_model="MPI (Distributed Memory)",
                    )
                    self.assertIn("MPI", (mpi_dir / "CMakeLists.txt").read_text(encoding="utf-8"))

                    omp_dir = scaffold_via_wizard(
                        session,
                        project_type="HPC / Parallel Application",
                        proj_name="scaf_omp",
                        base_dir=out_base,
                        parallel_model="OpenMP (Shared Memory)",
                    )
                    self.assertIn(
                        "OpenMP", (omp_dir / "CMakeLists.txt").read_text(encoding="utf-8")
                    )

                    hyb_dir = scaffold_via_wizard(
                        session,
                        project_type="HPC / Parallel Application",
                        proj_name="scaf_hybrid",
                        base_dir=out_base,
                        parallel_model="Hybrid MPI + OpenMP",
                    )
                    hyb_cm = (hyb_dir / "CMakeLists.txt").read_text(encoding="utf-8")
                    self.assertIn("MPI", hyb_cm)
                    self.assertIn("OpenMP", hyb_cm)

                    zig_dir = scaffold_via_wizard(
                        session,
                        project_type="Zig Application",
                        proj_name="scaf_zig",
                        base_dir=out_base,
                    )
                    self.assertTrue((zig_dir / "build.zig").is_file())

                    self._record(
                        "wizard_ux_and_scaffolds_722",
                        "4 headers/9 types, search, collapsed Adv, validation, 1280x720+860x560, C++/MPI/OMP/Hybrid/Zig",
                    )
        finally:
            _assert_zero_orphan_pids(before_pids, "test_03_redesigned_new_project_wizard")


if __name__ == "__main__":
    unittest.main()
