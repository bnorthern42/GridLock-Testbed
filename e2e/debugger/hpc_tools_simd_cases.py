"""Live pyatspi E2E mixin for GridLock's decluttered SIMD Register View
(`RegisterViewSimdTree`) layout, host-arch lane expansion, live stepping
updates, and small-resolution (`1280x720`, `1024x768`) layout checks (`T-069`).

Mixed into `TestGuiHpcToolsAndPatchingLive` in
`e2e/debugger/test_gui_hpc_tools_and_patching.py`.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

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
from e2e.debugger.hpc_tools_helpers import (  # noqa: E402
    _call_stack_non_empty,
    _safe_role_name,
    _stop_if_active,
    check_decluttered_register_columns,
    check_widget_bounds_no_clip_or_overlap,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


class HpcToolsSimdCasesMixin:
    """Decluttered SIMD RegisterViewSimdTree and small-resolution layout tests (`T-069`)."""

    def test_live_simd_register_view_decluttered_and_small_resolutions(self) -> None:
        """T-069: Verify decluttered RegisterViewSimdTree columns, host-arch SIMD
        lane expansion, live Step Over register updates, and zero clipping/overlap
        at standard (`1440x900`) and small (`1280x720`, `1024x768`) resolutions.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        src_c17_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
        if not src_c17_bin.is_file() or not os.access(src_c17_bin, os.X_OK):
            self.skipTest("build/bin/c17_demo is not built")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.chrome.test_gui_resolutions_and_ocr import (
            _find_x11_window_id,
            _resize_x11_window,
        )
        from e2e.config.test_gui_sessions_and_resilience import (
            _assert_frame_responsive,
            _snapshot_child_pids,
            detect_child_orphans,
        )
        from e2e.debugger.test_gui_debugger_edge_cases import _send_gdb_cmd

        before_pids = _snapshot_child_pids()
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-simd-layout-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                tmp_c17 = tmp_path / "c17_demo"
                shutil.copy2(src_c17_bin, tmp_c17)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=tmp_c17,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        wid = _find_x11_window_id(session.pid or 0) if os.environ.get("DISPLAY") else None
                        if wid:
                            _resize_x11_window(wid, 1440, 900)
                            time.sleep(0.25)

                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb, "Main Toolbar not found")
                        rank_spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                        if rank_spin is not None:
                            set_spin_value(rank_spin, 1)

                        bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                        bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                        bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                        self.assertIsNotNone(bp_edit)
                        self.assertIsNotNone(bp_add)
                        set_text(bp_edit, "main")
                        invoke_action(bp_add, "Press")

                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(step_over)
                        self.assertIsNotNone(cont_btn)
                        invoke_action(run_btn)
                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=14.0,
                            interval=0.15,
                            description="c17_demo paused at main",
                        )

                        _send_gdb_cmd(session.frame, "break main.c:64", wait_s=0.35)
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.35)
                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=14.0,
                            interval=0.15,
                            description="c17_demo paused inside wave loop (main.c:64)",
                        )

                        # Open BINARY perspective and ensure Registers dock is visible.
                        bin_btn = find_first(tb, role="check box", name="BINARY", max_depth=2)
                        self.assertIsNotNone(bin_btn, "BINARY perspective button missing")
                        if not is_checked(bin_btn):
                            invoke_action(bin_btn, "Press")
                            wait_for(lambda: is_checked(bin_btn), timeout=4.0, interval=0.1, description="BINARY active")

                        reg_tab = find_first(session.frame, role="page tab", name="Registers", max_depth=6)
                        if reg_tab is not None and "selected" not in get_state_names(reg_tab):
                            invoke_action(reg_tab, "Press")
                            time.sleep(0.2)

                        reg_panel = wait_for(
                            lambda: find_first(session.frame, role="panel", name="Registers", max_depth=6),
                            timeout=6.0,
                            interval=0.1,
                            description="Registers dock panel",
                        )
                        grouped_tab = wait_for(
                            lambda: find_first(reg_panel, role="page tab", name_regex=r"Grouped.*SIMD", max_depth=8),
                            timeout=5.0,
                            interval=0.1,
                            description="Grouped & SIMD register tab",
                        )
                        if "selected" not in get_state_names(grouped_tab):
                            invoke_action(grouped_tab, "Press")
                            time.sleep(0.2)

                        reg_tree = wait_for(
                            lambda: find_first(reg_panel, role="tree", max_depth=8),
                            timeout=5.0,
                            interval=0.1,
                            description="RegisterViewSimdTree widget",
                        )

                        # 1. Decluttered 2-column header layout check.
                        col_headers = [
                            _safe_node_name(c).strip()
                            for c in find_all(reg_tree, role="table column header", max_depth=3)
                            if _safe_node_name(c).strip()
                        ]
                        check_decluttered_register_columns(col_headers)

                        def _rect_of(node: Any) -> tuple[int, int, int, int]:
                            bb = node.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                            return (int(bb.x), int(bb.y), int(bb.width), int(bb.height))

                        def _assert_registers_geometry_clean(tag: str) -> tuple[int, int, int, int]:
                            dock_rect = _rect_of(reg_panel)
                            tree_rect = _rect_of(reg_tree)
                            self.assertGreaterEqual(
                                tree_rect[2],
                                140,
                                f"[{tag}] RegisterViewSimdTree width crushed: {tree_rect}",
                            )
                            self.assertGreaterEqual(
                                tree_rect[3],
                                60,
                                f"[{tag}] RegisterViewSimdTree height crushed: {tree_rect}",
                            )
                            ctrl_roles = ("text", "combo box", "check box", "push button")
                            controls: list[tuple[str, tuple[int, int, int, int]]] = []
                            for role in ctrl_roles:
                                for node in find_all(reg_panel, role=role, max_depth=8):
                                    if "showing" not in get_state_names(node):
                                        continue
                                    parent_role = _safe_role_name(node.parent) if node.parent else ""
                                    if parent_role in ("combo box", "scroll bar", "table column header", "tree"):
                                        continue
                                    rect = _rect_of(node)
                                    if rect[2] <= 0 or rect[3] <= 0:
                                        continue
                                    controls.append((f"{role}:{_safe_node_name(node) or 'unnamed'}", rect))
                            self.assertGreater(len(controls), 0, f"[{tag}] No visible controls in Registers dock")
                            issues = check_widget_bounds_no_clip_or_overlap(
                                dock_rect,
                                controls,
                                tolerance=4,
                            )
                            self.assertEqual(
                                issues,
                                [],
                                f"[{tag}] Registers dock geometry issues (dock={dock_rect}): {issues}",
                            )
                            return tree_rect

                        std_tree_rect = _assert_registers_geometry_clean("1440x900")

                        # 2. Live Step Over update + Host-arch SIMD vector lane expansion.
                        reg_filter = find_first(reg_panel, role="text", max_depth=6)
                        self.assertIsNotNone(reg_filter, "Registers dock missing filter input")
                        is_arm = "aarch64" in platform.machine().lower() or "arm" in platform.machine().lower()
                        pc_name = "pc" if is_arm else "rip"
                        vec_prefix = "v0" if is_arm else "xmm0"

                        def _read_reg_value(reg_name: str) -> str | None:
                            cells = find_all(reg_tree, role="table cell", max_depth=4)
                            for idx, cell in enumerate(cells):
                                if _safe_node_name(cell).strip().lower() == reg_name:
                                    if idx + 1 < len(cells):
                                        val = _safe_node_name(cells[idx + 1]).strip()
                                        if val:
                                            return val
                            return None

                        set_text(reg_filter, pc_name)
                        pc_before = wait_for(
                            lambda: _read_reg_value(pc_name),
                            timeout=5.0,
                            interval=0.1,
                            description=f"Register {pc_name} visible before step",
                        )
                        self.assertRegex(pc_before, r"0x[0-9a-fA-F]+")

                        invoke_action(step_over, "Press")
                        time.sleep(0.25)
                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=10.0,
                            interval=0.15,
                            description="c17_demo re-stopped after Step Over",
                        )
                        pc_after = wait_for(
                            lambda: (
                                val
                                if (val := _read_reg_value(pc_name)) is not None and val != pc_before
                                else None
                            ),
                            timeout=6.0,
                            interval=0.15,
                            description=f"Register {pc_name} updated after Step Over (was {pc_before})",
                        )
                        self.assertRegex(pc_after, r"0x[0-9a-fA-F]+")

                        set_text(reg_filter, vec_prefix)
                        time.sleep(0.25)
                        vec_cell = wait_for(
                            lambda: next(
                                (
                                    c
                                    for c in find_all(reg_tree, role="table cell", max_depth=4)
                                    if re.match(r"^(xmm|ymm|zmm|v|q)\d+$", _safe_node_name(c).strip().lower())
                                ),
                                None,
                            ),
                            timeout=5.0,
                            interval=0.15,
                            description=f"SIMD vector register {vec_prefix} visible",
                        )
                        if "expanded" not in get_state_names(vec_cell) and shutil.which("xdotool"):
                            if wid:
                                subprocess.run(["xdotool", "windowactivate", "--sync", wid], shell=False, check=False, timeout=4.0)
                            reg_tree.queryComponent().grabFocus()
                            time.sleep(0.15)
                            subprocess.run(
                                ["xdotool", "key", "--delay", "60", "Home", "Down", "Right"],
                                shell=False,
                                check=False,
                                timeout=4.0,
                            )
                            time.sleep(0.25)

                        lane_pat = re.compile(r"^\[\d+\]\s*\(f32\)$")

                        def _poll_f32_lanes() -> list[str] | None:
                            got = [
                                _safe_node_name(c).strip()
                                for c in find_all(reg_tree, role="table cell", max_depth=4)
                                if lane_pat.match(_safe_node_name(c).strip())
                            ]
                            return got if len(got) >= 4 else None

                        f32_lanes = wait_for(
                            _poll_f32_lanes,
                            timeout=5.0,
                            interval=0.15,
                            description="Expanded >= 4 SIMD f32 lanes in RegisterViewSimdTree",
                        )
                        self.assertGreaterEqual(len(f32_lanes), 4)

                        set_text(reg_filter, "")
                        time.sleep(0.25)

                        # 3. Small-resolution layout & live scrolling verification (1280x720 and 1024x768).
                        small_summary: list[str] = []
                        if wid is None:
                            small_summary.append("resize=SKIP(no X11 wid)")
                        else:
                            for w, h in ((1280, 720), (1024, 768)):
                                _resize_x11_window(wid, w, h)
                                time.sleep(0.35)
                                _assert_frame_responsive(session.frame)
                                tr = _assert_registers_geometry_clean(f"{w}x{h}")
                                tree_cells = find_all(reg_tree, role="table cell", max_depth=4)
                                self.assertGreaterEqual(
                                    len(tree_cells),
                                    20,
                                    f"[{w}x{h}] Expected populated register rows in RegisterViewSimdTree",
                                )
                                scrolled = False
                                if shutil.which("xdotool"):
                                    subprocess.run(
                                        ["xdotool", "windowactivate", "--sync", wid],
                                        shell=False,
                                        check=False,
                                        timeout=4.0,
                                    )
                                    reg_tree.queryComponent().grabFocus()
                                    time.sleep(0.1)
                                    subprocess.run(
                                        ["xdotool", "key", "--delay", "50", "Home"],
                                        shell=False,
                                        check=False,
                                        timeout=4.0,
                                    )
                                    time.sleep(0.15)
                                    y_home = _rect_of(tree_cells[0])[1]
                                    subprocess.run(
                                        ["xdotool", "key", "--delay", "50", "End"],
                                        shell=False,
                                        check=False,
                                        timeout=4.0,
                                    )
                                    time.sleep(0.15)
                                    y_end = _rect_of(tree_cells[0])[1]
                                    scrolled = (y_end != y_home) or (
                                        "showing" in get_state_names(tree_cells[-1])
                                    )
                                    self.assertTrue(
                                        scrolled,
                                        f"[{w}x{h}] RegisterViewSimdTree failed to scroll (y_home={y_home}, y_end={y_end})",
                                    )
                                    subprocess.run(
                                        ["xdotool", "key", "--delay", "50", "Home"],
                                        shell=False,
                                        check=False,
                                        timeout=4.0,
                                    )
                                    time.sleep(0.1)
                                small_summary.append(
                                    f"{w}x{h}:tree={tr[2]}x{tr[3]},rows={len(tree_cells) // 2},scroll={scrolled}"
                                )

                            # Also confirm Flat Table tab remains visible and uncrushed at 1024x768.
                            flat_tab = find_first(reg_panel, role="page tab", name="Flat Table", max_depth=8)
                            if flat_tab is not None:
                                invoke_action(flat_tab, "Press")
                                time.sleep(0.2)
                                flat_tbl = wait_for(
                                    lambda: find_first(reg_panel, role="table", max_depth=8),
                                    timeout=4.0,
                                    interval=0.1,
                                    description="Flat Table widget at 1024x768",
                                )
                                ft_rect = _rect_of(flat_tbl)
                                self.assertGreaterEqual(ft_rect[2], 140, f"Flat Table width crushed: {ft_rect}")
                                self.assertGreaterEqual(ft_rect[3], 60, f"Flat Table height crushed: {ft_rect}")
                                invoke_action(grouped_tab, "Press")
                                time.sleep(0.15)

                        print(
                            f"\n[simd_register_view] cols={col_headers}; {pc_name}:{pc_before}->{pc_after}; "
                            f"{vec_prefix} lanes={len(f32_lanes)}; std={std_tree_rect[2]}x{std_tree_rect[3]}; "
                            f"{'; '.join(small_summary)}\n",
                            flush=True,
                        )
                    finally:
                        _stop_if_active(session.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa
            time.sleep(0.3)
            orphans = detect_child_orphans(before_pids, _snapshot_child_pids())
            self.assertEqual(orphans, [], f"Orphan debugger/target PIDs left after SIMD test: {orphans}")
