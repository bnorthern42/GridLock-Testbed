"""Additional live test case mixin for
e2e/debugger/test_gui_hpc_tools_and_patching.py.
"""

from __future__ import annotations

import os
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
    _click_dialog_button_async,
    _complete_save_dialog_to_path,
    _dismiss_dialog,
    _find_visible_dialogs,
    _finish_helper,
    _read_node_text,
    _safe_role_name,
    _stop_if_active,
    _trigger_menu_subprocess,
    parse_array_plot_stats,
    parse_struct_layout_summary,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


class HpcToolsVisualizerCasesMixin:
    """Additional live test cases mixed into TestGuiHpcToolsAndPatchingLive."""

    def test_live_visualizers_plotter_pointer_graph_struct_layout_and_xref(self) -> None:
        """Exercise Array Plotter (plot+CSV), Pointer Graph, Struct Layout
        padding/cache-lines, and Xref Inspector live.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        src_c17_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
        if not src_c17_bin.is_file() or not os.access(src_c17_bin, os.X_OK):
            self.skipTest("build/bin/c17_demo is not built")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.chrome.test_gui_chrome_and_menus import _find_x11_window_id
        from e2e.debugger.test_gui_debugger_edge_cases import _send_gdb_cmd

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-visualizers-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                tmp_c17_bin = tmp_path / "c17_demo"
                shutil.copy2(src_c17_bin, tmp_c17_bin)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=tmp_c17_bin,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb, "Main Toolbar not found")
                        rank_spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                        if rank_spin is not None:
                            set_spin_value(rank_spin, 1)

                        # Break on main, run, then advance to main.c:65 where
                        # wave_curr[64] and state (WatchTarget) are populated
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
                            description="c17_demo stopped at main",
                        )

                        _send_gdb_cmd(session.frame, "break main.c:64", wait_s=0.35)
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.35)
                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=14.0,
                            interval=0.15,
                            description="c17_demo stopped at main.c:64 (after wave step 1)",
                        )

                        def _open_tools_dialog(
                            menu_item: str,
                            title_substr: str,
                        ) -> tuple[Any, subprocess.Popen[str]]:
                            helper = _trigger_menu_subprocess(session.pid or 0, "Tools", menu_item)
                            dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if title_substr.lower() in _safe_node_name(d).lower()
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description=f"Dialog '{title_substr}' opened via Tools -> {menu_item}",
                            )
                            return dlg, helper

                        # --- 1. Array & Field Plotter: plot wave_curr (64 doubles), assert canvas + stats + CSV export ---
                        plot_dlg, plot_helper = _open_tools_dialog("Array & Field Plotter...", "Array")
                        try:
                            plot_edits = [
                                e
                                for e in find_all(plot_dlg, role="text", max_depth=8)
                                if "showing" in get_state_names(e) and is_enabled(e)
                            ]
                            self.assertGreater(len(plot_edits), 0, "ArrayPlotDialog missing Expr input")
                            set_text(plot_edits[0], "wave_curr")
                            plot_btn = find_first(plot_dlg, role="button", name="Plot / Refresh", max_depth=8)
                            self.assertIsNotNone(plot_btn, "ArrayPlotDialog missing 'Plot / Refresh' button")
                            invoke_action(plot_btn, "Press")

                            def _nonzero_plot_stats() -> dict[str, float] | None:
                                for lbl in find_all(plot_dlg, role="label", max_depth=8):
                                    st = parse_array_plot_stats(_safe_node_name(lbl))
                                    if st is not None and st["l2"] > 0.5 and st["max"] > 0.1 and st["min"] < -0.1:
                                        return st
                                return None

                            plot_stats = wait_for(
                                _nonzero_plot_stats,
                                timeout=8.0,
                                interval=0.2,
                                description="ArrayPlotDialog non-zero sine-wave stats for wave_curr",
                            )
                            self.assertGreater(plot_stats["l2"], 0.5)

                            # Assert non-empty canvas geometry inside
                            # ArrayPlotDialog
                            canvas_area = 0
                            for cand in find_all(plot_dlg, max_depth=6):
                                if _safe_role_name(cand) in ("panel", "filler", "layered pane") and "showing" in get_state_names(cand):
                                    try:
                                        ext = cand.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                        if int(ext.width) >= 200 and int(ext.height) >= 120:
                                            canvas_area = max(canvas_area, int(ext.width) * int(ext.height))
                                    except Exception:
                                        continue
                            self.assertGreater(canvas_area, 0, "ArrayPlotDialog canvas has zero/collapsed geometry")

                            # Toggle Tensor Table briefly to verify decoded
                            # cell values, then back to Chart
                            tbl_btn = find_first(plot_dlg, name="Tensor Table", max_depth=8)
                            chart_btn = find_first(plot_dlg, name="Chart", max_depth=8)
                            if tbl_btn is not None and chart_btn is not None:
                                invoke_action(tbl_btn, "Press")
                                time.sleep(0.25)
                                tensor_tbl = find_first(plot_dlg, role="table", max_depth=8)
                                if tensor_tbl is not None:
                                    tcells = [
                                        _safe_node_name(c).strip()
                                        for c in find_all(tensor_tbl, role="table cell", max_depth=4)
                                        if _safe_node_name(c).strip()
                                    ]
                                    self.assertGreater(len(tcells), 0, "ArrayPlotDialog Tensor Table rendered 0 cells")
                                invoke_action(chart_btn, "Press")
                                time.sleep(0.15)

                            # Verify Actions / Export menu button exists and
                            # trigger Export CSV into tmp_path
                            actions_menu_btn = find_first(
                                plot_dlg, role="push button menu", name="Actions / Export", max_depth=8
                            )
                            self.assertIsNotNone(actions_menu_btn, "ArrayPlotDialog missing 'Actions / Export' menu button")
                            self.assertTrue(is_enabled(actions_menu_btn))

                            plot_csv = tmp_path / "wave_curr.csv"
                            act_h = _click_dialog_button_async(session.pid or 0, "Array", "Export CSV")
                            try:
                                save_dlg = wait_for(
                                    lambda: next(
                                        (
                                            d
                                            for d in _find_visible_dialogs(session.app, session.frame)
                                            if d != plot_dlg
                                            and find_first(d, role="button", name="Save", max_depth=8) is not None
                                            and bool(find_all(d, role="text", max_depth=8))
                                        ),
                                        None,
                                    ),
                                    timeout=6.0,
                                    interval=0.1,
                                    description="Export Array CSV save file dialog",
                                )
                                _complete_save_dialog_to_path(session, plot_csv, save_dlg)
                            finally:
                                _finish_helper(act_h)

                            wait_for(
                                lambda: plot_csv.is_file() and plot_csv.stat().st_size > 0,
                                timeout=5.0,
                                interval=0.1,
                                description="exported wave_curr.csv on disk",
                            )
                            csv_lines = [
                                ln.strip()
                                for ln in plot_csv.read_text(encoding="utf-8", errors="replace").splitlines()
                                if ln.strip()
                            ]
                            self.assertGreaterEqual(len(csv_lines), 65, f"Expected header + 64 rows in CSV, got {len(csv_lines)}")
                            self.assertTrue(
                                csv_lines[0].startswith("index,value"),
                                f"Unexpected ArrayPlot CSV header: {csv_lines[0]!r}",
                            )
                            vals = [float(ln.split(",")[1]) for ln in csv_lines[1:65]]
                            self.assertGreater(max(vals), 0.1)
                            self.assertLess(min(vals), -0.1)
                            _dismiss_dialog(session.app, session.frame, plot_dlg)
                        finally:
                            _finish_helper(plot_helper)

                        # --- 2. Pointer & Struct Graph Visualizer: graph '&state' pointer struct, export PNG, Clear/Undo ---
                        pg_dlg, pg_helper = _open_tools_dialog("Pointer & Struct Graph Visualizer...", "Pointer")
                        try:
                            pg_edit = find_first(pg_dlg, role="text", max_depth=8)
                            pg_graph_btn = find_first(pg_dlg, role="button", name="Graph Expression", max_depth=8)
                            self.assertIsNotNone(pg_edit, "PointerGraphDialog missing root expression input")
                            self.assertIsNotNone(pg_graph_btn, "PointerGraphDialog missing 'Graph Expression' button")
                            set_text(pg_edit, "&state")
                            invoke_action(pg_graph_btn, "Press")
                            time.sleep(0.5)

                            for aux_btn_name in ("Expand 1 Hop", "Re-Layout DAG", "Fit"):
                                aux_b = find_first(pg_dlg, role="button", name=aux_btn_name, max_depth=8)
                                if aux_b is not None and is_enabled(aux_b):
                                    invoke_action(aux_b, "Press")
                                    time.sleep(0.2)

                            # Verify Export menu button exists and trigger
                            # Export PNG... to verify rendered graph
                            pg_export_menu_btn = find_first(
                                pg_dlg, role="push button menu", name="Export", max_depth=8
                            )
                            self.assertIsNotNone(pg_export_menu_btn, "PointerGraphDialog missing 'Export' menu button")
                            self.assertTrue(is_enabled(pg_export_menu_btn))

                            pg_png = tmp_path / "pointer_graph.png"
                            pg_act_h = _click_dialog_button_async(session.pid or 0, "Pointer", "Export PNG...")
                            try:
                                pg_save_dlg = wait_for(
                                    lambda: next(
                                        (
                                            d
                                            for d in _find_visible_dialogs(session.app, session.frame)
                                            if d != pg_dlg
                                            and find_first(d, role="button", name="Save", max_depth=8) is not None
                                            and bool(find_all(d, role="text", max_depth=8))
                                        ),
                                        None,
                                    ),
                                    timeout=6.0,
                                    interval=0.1,
                                    description="Export Pointer Graph PNG save file dialog",
                                )
                                _complete_save_dialog_to_path(session, pg_png, pg_save_dlg)
                            finally:
                                _finish_helper(pg_act_h)

                            wait_for(
                                lambda: pg_png.is_file() and pg_png.stat().st_size > 200,
                                timeout=5.0,
                                interval=0.1,
                                description="exported pointer_graph.png on disk",
                            )
                            self.assertTrue(
                                pg_png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"),
                                "Exported pointer_graph.png missing PNG magic header",
                            )
                            try:
                                from PIL import Image  # type: ignore[import-not-found]

                                with Image.open(pg_png) as im:
                                    colors = im.convert("RGB").getcolors(maxcolors=4096)
                                    distinct_colors = len(colors) if colors is not None else 4096
                                    self.assertGreater(
                                        distinct_colors,
                                        4,
                                        f"Expected rendered pointer graph node card in PNG, got flat image ({distinct_colors} colors)",
                                    )
                            except ImportError:
                                # Optional dependency absent; skip optional
                                # assertion path.
                                pass

                            # Verify Clear enables Undo Clear (proving
                            # non-empty node graph) and Undo Clear restores it
                            clear_btn = find_first(pg_dlg, role="button", name="Clear", max_depth=8)
                            undo_btn = find_first(pg_dlg, role="button", name="Undo Clear", max_depth=8)
                            self.assertIsNotNone(clear_btn)
                            self.assertIsNotNone(undo_btn)
                            self.assertFalse(is_enabled(undo_btn), "Undo Clear should start disabled")
                            invoke_action(clear_btn, "Press")
                            wait_for(
                                lambda: is_enabled(undo_btn),
                                timeout=4.0,
                                interval=0.1,
                                description="Undo Clear enabled after clearing non-empty pointer graph",
                            )
                            invoke_action(undo_btn, "Press")
                            wait_for(
                                lambda: not is_enabled(undo_btn),
                                timeout=4.0,
                                interval=0.1,
                                description="Undo Clear restored graph cleanly",
                            )
                            _dismiss_dialog(session.app, session.frame, pg_dlg)
                        finally:
                            _finish_helper(pg_helper)

                        # --- 3. Struct Layout & Cache-Line Inspector: inspect WatchTarget padded struct ---
                        sl_dlg, sl_helper = _open_tools_dialog("Struct Layout & Cache-Line Inspector...", "Struct")
                        try:
                            sl_edit = find_first(sl_dlg, role="text", max_depth=8)
                            sl_btn = find_first(sl_dlg, role="button", name="Inspect", max_depth=8)
                            self.assertIsNotNone(sl_edit, "StructLayoutDialog missing struct name input")
                            self.assertIsNotNone(sl_btn, "StructLayoutDialog missing Inspect button")
                            set_text(sl_edit, "WatchTarget")
                            wait_for(
                                lambda: is_enabled(sl_btn),
                                timeout=3.0,
                                interval=0.05,
                                description="StructLayoutDialog Inspect button enabled",
                            )
                            invoke_action(sl_btn, "Press")

                            def _parsed_watch_target() -> dict[str, Any] | None:
                                for lbl in find_all(sl_dlg, role="label", max_depth=8):
                                    parsed = parse_struct_layout_summary(_safe_node_name(lbl))
                                    if parsed is not None and parsed["struct_name"] == "WatchTarget":
                                        return parsed
                                return None

                            sl_metrics = wait_for(
                                _parsed_watch_target,
                                timeout=8.0,
                                interval=0.15,
                                description="StructLayoutDialog WatchTarget summary metrics",
                            )
                            self.assertEqual(sl_metrics["sizeof"], 24)
                            self.assertEqual(sl_metrics["padding"], 8)
                            self.assertGreaterEqual(sl_metrics["cache_lines"], 1)
                            self.assertEqual(sl_metrics["packed"], 16)

                            sl_table = find_first(sl_dlg, role="table", max_depth=8)
                            self.assertIsNotNone(sl_table, "StructLayoutDialog layout table missing")
                            sl_cells = [
                                _safe_node_name(c).strip()
                                for c in find_all(sl_table, role="table cell", max_depth=4)
                                if _safe_node_name(c).strip()
                            ]
                            sl_joined = " | ".join(sl_cells)
                            self.assertIn(
                                "Cache Line 0",
                                sl_joined,
                                f"Expected 64B cache-line annotation in StructLayoutDialog table: {sl_joined[:300]!r}",
                            )
                            self.assertIn(
                                "padding",
                                sl_joined.lower(),
                                f"Expected padding hole row in StructLayoutDialog table: {sl_joined[:300]!r}",
                            )
                            for fld in ("iteration", "energy", "checksum"):
                                self.assertIn(fld, sl_joined, f"Expected field '{fld}' in StructLayoutDialog table")

                            packed_edits = [
                                t for t in find_all(sl_dlg, role="text", max_depth=8) if t != sl_edit
                            ]
                            self.assertTrue(
                                any("WatchTarget" in _read_node_text(t) for t in packed_edits),
                                "Expected populated Greedy Optimal Packed Layout Preview for WatchTarget",
                            )
                            _dismiss_dialog(session.app, session.frame, sl_dlg)
                        finally:
                            _finish_helper(sl_helper)

                        # --- 4. XrefInspectorDialog: open via 'X' in DisassemblyView on live main symbol ---
                        bin_btn = find_first(tb, role="check box", name="BINARY", max_depth=2)
                        self.assertIsNotNone(bin_btn, "BINARY perspective toggle missing")
                        invoke_action(bin_btn, "Press")
                        wait_for(lambda: is_checked(bin_btn), timeout=3.0, interval=0.05, description="BINARY active")

                        revert_btn = wait_for(
                            lambda: find_first(session.frame, role="button", name="Revert All Patches", max_depth=8),
                            timeout=5.0,
                            interval=0.1,
                            description="DisassemblyView toolbar ready",
                        )
                        disasm_box = revert_btn.parent if revert_btn.parent is not None else session.frame
                        lin_chk = find_first(disasm_box, role="check box", name="Linear (Space)", max_depth=5)
                        if lin_chk is not None and is_enabled(lin_chk):
                            invoke_action(lin_chk, "Press")
                            time.sleep(0.2)
                        lin_edit = wait_for(
                            lambda: next(
                                (
                                    t
                                    for t in find_all(disasm_box, role="text", max_depth=8)
                                    if "showing" in get_state_names(t)
                                ),
                                None,
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="Showing linear disassembly view for XrefInspectorDialog",
                        )
                        wid = _find_x11_window_id(session.pid or 0) if shutil.which("xdotool") else None
                        if wid:
                            subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False, timeout=4.0)
                            time.sleep(0.15)
                        lin_edit.queryComponent().grabFocus()
                        time.sleep(0.15)
                        if shutil.which("xdotool"):
                            subprocess.run(["xdotool", "key", "x"], check=False, timeout=4.0)
                        else:
                            self.skipTest("xdotool required to trigger XrefInspectorDialog shortcut 'X'")

                        xref_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if "cross references" in _safe_node_name(d).lower()
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="XrefInspectorDialog ('Cross References & Call Graph') opened via X",
                        )
                        xref_title = next(
                            (
                                _safe_node_name(lbl)
                                for lbl in find_all(xref_dlg, role="label", max_depth=8)
                                if "XREFS & CALL GRAPH:" in _safe_node_name(lbl)
                            ),
                            "",
                        )
                        self.assertRegex(
                            xref_title,
                            r"XREFS & CALL GRAPH:\s*0x[0-9a-fA-F]+",
                            f"Unexpected XrefInspectorDialog title label: {xref_title!r}",
                        )
                        self.assertNotIn("0x00000000", xref_title, f"Expected live non-zero xref address: {xref_title!r}")

                        xref_tables = find_all(xref_dlg, role="table", max_depth=8)
                        self.assertGreaterEqual(len(xref_tables), 2, "Expected incoming and outgoing xref tables")
                        xref_texts = find_all(xref_dlg, role="text", max_depth=8)
                        self.assertGreaterEqual(len(xref_texts), 2, "Expected xref filter input and context preview")
                        xref_filter = xref_texts[0]
                        xref_preview = xref_texts[-1]
                        self.assertGreater(
                            len(_read_node_text(xref_preview).strip()),
                            0,
                            "Expected non-empty disassembly context preview in XrefInspectorDialog",
                        )
                        set_text(xref_filter, "call")
                        time.sleep(0.15)
                        set_text(xref_filter, "")
                        time.sleep(0.15)
                        _dismiss_dialog(session.app, session.frame, xref_dlg)
                    finally:
                        _stop_if_active(session.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa
