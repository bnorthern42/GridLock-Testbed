"""SVG export E2E mixin for Caliper Profiler, Timing Plotter, and Pointer Graph."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from e2e.chrome.test_gui_tabs_and_views import select_bottom_tab
from e2e.common.pyatspi_harness import (
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.profiler.caliper_reports_helpers import (
    EXPECTED_CALIPER_REGIONS,
    REPO_ROOT,
    _click_button_async,
    _complete_save_file_dialog,
    _load_caliper_file_via_menu,
    binary_has_qt_svg,
    try_generate_live_caliper_capture,
    verify_caliper_tab_populated,
    verify_exported_svg,
    write_sample_caliper_file,
)
from e2e.pyatspi_smoke import _safe_node_name, resolve_gridlock_bin


def _save_svg_from_open_dialog(
    session: GridLockSession,
    dest_svg: Path,
    helper: subprocess.Popen[str],
    label: str,
) -> None:
    """Wait for a Save File dialog, save ``dest_svg``, and assert valid SVG markup."""
    try:
        sdlg = wait_for(
            lambda: next(
                (
                    d
                    for d in _find_visible_dialogs(session.app, session.frame)
                    if find_first(d, role="button", name="Save", max_depth=8) is not None
                ),
                None,
            ),
            timeout=6.0,
            interval=0.1,
            description=f"{label} Save SVG file dialog",
        )
        _complete_save_file_dialog(session, dest_svg, sdlg)
    finally:
        _finish_helper(helper)

    wait_for(
        lambda: verify_exported_svg(dest_svg)[0],
        timeout=5.0,
        interval=0.1,
        description=f"Valid exported SVG for {label} at {dest_svg}",
    )


def _close_dialog(app: Any, frame: Any, dlg: Any) -> None:
    for btn_label in ("Close", "Cancel", "OK"):
        btn = find_first(dlg, role="button", name=btn_label, max_depth=8) or find_first(
            dlg, role="push button", name=btn_label, max_depth=8
        )
        if btn is not None and is_enabled(btn):
            invoke_action(btn)
            time.sleep(0.15)
            return
    _dismiss_dialogs(app, frame)


class _CaliperSvgExportCasesMixin:
    """Live Caliper ingestion and SVG export assertions across 3 dialogs."""

    def test_02_live_caliper_capture_ingestion_or_explicit_skip(self) -> None:
        """Ingest a live CALI_CONFIG-generated .cali from hpc_c_caliper_matmul, or
        record explicit SKIP.
        """
        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None
        if not shutil.which("cali-query"):
            self.skipTest(
                "cali-query not installed on PATH; skipping live .cali ingestion"
            )

        matmul_bin = REPO_ROOT / "build" / "bin" / "hpc_c_caliper_matmul"
        with tempfile.TemporaryDirectory(prefix="gridlock-caliper-live-") as tmp:
            tmp_path = Path(tmp)
            live_cali = tmp_path / "live_matmul.cali"
            gen = try_generate_live_caliper_capture(matmul_bin, live_cali)
            if not gen["ok"]:
                self.skipTest(f"Live CALI_CONFIG capture skipped: {gen['reason']}")

            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                _load_caliper_file_via_menu(session, live_cali)
                select_bottom_tab(session.frame, "Caliper Report", timeout=4.0)

                def _find_live_regions() -> list[str] | None:
                    for tbl in find_all(session.frame, role="table", max_depth=12):
                        if "showing" not in get_state_names(tbl):
                            continue
                        try:
                            return verify_caliper_tab_populated(
                                tbl, ("matmul_ijk", "matmul_ikj")
                            )
                        except AssertionError:
                            continue
                    return None

                cells = wait_for(
                    _find_live_regions,
                    timeout=8.0,
                    interval=0.15,
                    description=(
                        "live hpc_c_caliper_matmul regions (matmul_ijk, matmul_ikj)"
                        " in Caliper table"
                    ),
                )
                self.assertGreater(len(cells), 0)

    def test_03_svg_export_caliper_timing_plotter_and_pointer_graph(self) -> None:
        """Verify GRIDLOCK_HAS_QT_SVG=1 writes valid <svg> output in all 3 dialogs."""
        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None
        if not binary_has_qt_svg(gridlock_bin):
            self.skipTest(
                f"GRIDLOCK_HAS_QT_SVG=0 in {Path(gridlock_bin).name} (libQt6Svg not linked)"
            )
        if not shutil.which("cali-query"):
            self.skipTest("cali-query not installed on PATH; skipping Caliper/Plotter SVG export")

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-svg-export-e2e-") as tmp:
                tmp_path = Path(tmp).resolve()
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                baseline_cali = write_sample_caliper_file(
                    ws_dir, valid=True, variant="baseline"
                )

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    _load_caliper_file_via_menu(session, baseline_cali)
                    select_bottom_tab(session.frame, "Caliper Report", timeout=5.0)

                    def _populated() -> list[str] | None:
                        for tbl in find_all(session.frame, role="table", max_depth=12):
                            if "showing" not in get_state_names(tbl):
                                continue
                            try:
                                return verify_caliper_tab_populated(
                                    tbl, EXPECTED_CALIPER_REGIONS
                                )
                            except AssertionError:
                                continue
                        return None

                    wait_for(
                        _populated,
                        timeout=8.0,
                        interval=0.15,
                        description="Caliper Report table populated for SVG export",
                    )

                    # 1. Caliper Profiler SVG export (Timeline & Flamegraph -> SVG)
                    fg_tab = find_first(
                        session.frame,
                        role="page tab",
                        name="Timeline & Flamegraph",
                        max_depth=12,
                    )
                    self.assertIsNotNone(fg_tab, "Timeline & Flamegraph sub-tab missing")
                    invoke_action(fg_tab, "Press")
                    time.sleep(0.25)

                    caliper_svg = tmp_path / "caliper_profiler.svg"
                    caliper_svg_btn = wait_for(
                        lambda: (
                            b
                            if (
                                b := find_first(
                                    session.frame,
                                    role="button",
                                    name="SVG",
                                    max_depth=14,
                                )
                            )
                            is not None
                            and is_enabled(b)
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="CaliperProfilerView SVG button enabled",
                    )
                    self.assertIsNotNone(caliper_svg_btn)
                    _save_svg_from_open_dialog(
                        session,
                        caliper_svg,
                        _click_button_async(session.pid, "SVG"),
                        "CaliperProfilerView",
                    )

                    # 2. Timing Plotter SVG export (Plot Report... -> Export SVG...)
                    plot_btn = find_first(
                        session.frame,
                        role="button",
                        name="Plot Report...",
                        max_depth=12,
                    )
                    self.assertIsNotNone(plot_btn, "Plot Report... button missing")
                    self.assertTrue(is_enabled(plot_btn))
                    invoke_action(plot_btn, "Press")

                    plotter_dlg = wait_for(
                        lambda: next(
                            (
                                d
                                for d in _find_visible_dialogs(
                                    session.app, session.frame
                                )
                                if find_first(
                                    d,
                                    role="button",
                                    name="Export SVG...",
                                    max_depth=8,
                                )
                                is not None
                            ),
                            None,
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="TimingPlotterDialog opened from Plot Report...",
                    )
                    try:
                        plotter_svg = tmp_path / "timing_plotter.svg"
                        _save_svg_from_open_dialog(
                            session,
                            plotter_svg,
                            _click_button_async(session.pid, "Export SVG..."),
                            "TimingPlotterDialog",
                        )
                    finally:
                        _close_dialog(session.app, session.frame, plotter_dlg)

                    # 3. Pointer & Struct Graph Visualizer SVG export
                    pg_dlg, pg_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Tools",
                        "Pointer & Struct Graph Visualizer...",
                        title_contains="Pointer",
                        timeout=6.0,
                        retries=2,
                    )
                    try:
                        pointer_svg = tmp_path / "pointer_graph.svg"
                        _save_svg_from_open_dialog(
                            session,
                            pointer_svg,
                            _click_button_async(session.pid, "Export SVG..."),
                            "PointerGraphDialog",
                        )
                    finally:
                        _close_dialog(session.app, session.frame, pg_dlg)
                        _finish_helper(pg_helper)

                    print(
                        f"\n[caliper_svg] caliper={caliper_svg.stat().st_size}B | "
                        f"plotter={plotter_svg.stat().st_size}B | "
                        f"pointer_graph={pointer_svg.stat().st_size}B\n",
                        flush=True,
                    )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa
