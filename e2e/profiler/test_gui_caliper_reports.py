"""Live pyatspi GUI tests for Caliper Report (.cali): Table, Flamegraph/Icicle,
Timeline, Run Comparison, and resilience.
"""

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
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _capture_window_screenshot,
    _find_x11_window_id,
    _resize_x11_window,
    _run_tesseract_ocr,
    check_ocr_anchors,
    detect_capture_and_ocr_tools,
)
from e2e.chrome.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.profiler.caliper_reports_helpers import (  # noqa: E402, F401
    _build_spot_caliper_text,
    _click_button_async,
    _complete_open_file_dialog,
    _complete_save_file_dialog,
    _find_caliper_profiler_root_and_canvas,
    _find_popout_caliper_root,
    _live_prereqs,
    _load_caliper_file_via_menu,
    classify_docked_caliper_canvas,
    DELTA_PCT_RE,
    DOCKED_CANVAS_MIN_HEIGHT,
    DOCKED_CANVAS_MIN_WIDTH,
    EXPECTED_CALIPER_REGIONS,
    MALFORMED_CALIPER_FIXTURE,
    PNG_MAGIC,
    try_generate_live_caliper_capture,
    verify_caliper_compare_deltas,
    verify_caliper_tab_populated,
    verify_exported_caliper_csv,
    verify_exported_png,
    write_sample_caliper_file,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiCaliperReportsLive(unittest.TestCase):
    """Live AT-SPI2 tests for Caliper Table, Flamegraph/Icicle, Timeline, Run
    Comparison, OCR, and resilience.
    """

    def test_valid_flamegraph_timeline_compare_and_malformed_caliper_reports(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        cali_query_bin = shutil.which("cali-query")
        tools = detect_capture_and_ocr_tools()

        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "caliper"
        out_dir.mkdir(parents=True, exist_ok=True)
        table_png = out_dir / "caliper_report.png"
        timeline_png = out_dir / "caliper_timeline.png"
        compare_png = out_dir / "caliper_compare.png"
        delta_fg_png = out_dir / "caliper_flamegraph_delta.png"

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-caliper-e2e-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                baseline_cali = write_sample_caliper_file(ws_dir, valid=True, variant="baseline")
                compare_cali = write_sample_caliper_file(ws_dir, valid=True, variant="compare")
                malformed_cali = write_sample_caliper_file(ws_dir, valid=False)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    wid = _find_x11_window_id(session.pid) if use_xcb else None
                    if wid:
                        _resize_x11_window(wid, 1920, 1080)
                        time.sleep(0.3)

                    # 1. Load baseline timestamped Spot .cali capture via Tools
                    # -> Open Caliper Report (.cali)...
                    _load_caliper_file_via_menu(session, baseline_cali)
                    select_bottom_tab(session.frame, "Caliper Report", timeout=4.0)

                    valid_cells: list[str] = []
                    compare_deltas: list[str] = []
                    ocr_summary: list[str] = []

                    def _capture_and_check_ocr(
                        png_dest: Path,
                        target_wid: str | None,
                        anchors: Sequence[str | Sequence[str]],
                        label: str,
                    ) -> None:
                        if not tools.get("ocr_bin"):
                            ocr_summary.append(f"{label}=SKIP(no tesseract)")
                            return
                        cap_ok, cap_tool = _capture_window_screenshot(png_dest, wid=target_wid, tools=tools)
                        if not cap_ok:
                            ocr_summary.append(f"{label}=SKIP({cap_tool})")
                            return
                        t_ok, ocr_text = _run_tesseract_ocr(png_dest, str(tools["ocr_bin"]))
                        self.assertTrue(t_ok, f"Tesseract OCR failed on {png_dest}: {ocr_text}")
                        chk = check_ocr_anchors(ocr_text, anchors)
                        ocr_summary.append(f"{label}={len(chk['matched'])}/{chk['total']}")
                        self.assertGreaterEqual(
                            len(chk["matched"]),
                            max(1, len(anchors) - 1),
                            f"Expected {label} anchors legible via OCR in {png_dest} (missing: {chk['missing']})",
                        )

                    if cali_query_bin:
                        def _find_populated_caliper_cells() -> list[str] | None:
                            showing_tables = [
                                t
                                for t in find_all(session.frame, role="table", max_depth=12)
                                if "showing" in get_state_names(t)
                            ]
                            for tbl in showing_tables:
                                try:
                                    return verify_caliper_tab_populated(tbl, EXPECTED_CALIPER_REGIONS)
                                except AssertionError:
                                    continue
                            return None

                        valid_cells = wait_for(
                            _find_populated_caliper_cells,
                            timeout=8.0,
                            interval=0.15,
                            description="Caliper Table populated with mpi_halo_exchange and compute_stencil",
                        )
                        self.assertTrue(
                            any("0.425" in c or "1.875" in c or "2.300" in c for c in valid_cells),
                            f"Expected timing metrics in Caliper table cells (sample: {valid_cells[:12]})",
                        )
                        _capture_and_check_ocr(
                            table_png, wid, ["Caliper", "mpi_halo_exchange", "compute_stencil"], "table"
                        )

                        # 2. Open Timeline & Flamegraph sub-tab; measure DOCKED
                        # canvas usability at 1920x1080 & 1280x720
                        import pyatspi  # type: ignore[import-not-found]

                        fg_tab = find_first(session.frame, role="page tab", name="Timeline & Flamegraph", max_depth=12)
                        self.assertIsNotNone(fg_tab, "Timeline & Flamegraph sub-tab not found")
                        invoke_action(fg_tab, "Press")
                        time.sleep(0.3)

                        docked_metrics: dict[str, dict[str, Any]] = {}
                        for res_w, res_h in ((1920, 1080), (1280, 720)):
                            res_key = f"{res_w}x{res_h}"
                            if wid:
                                _resize_x11_window(wid, res_w, res_h)
                                time.sleep(0.35)
                            _, docked_canvas = _find_caliper_profiler_root_and_canvas(session.frame, pyatspi)
                            self.assertIsNotNone(
                                docked_canvas,
                                f"Docked Caliper canvas node not found at {res_key}",
                            )
                            dext = docked_canvas.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                            docked_metrics[res_key] = classify_docked_caliper_canvas(
                                int(dext.width), int(dext.height)
                            )
                            docked_png = out_dir / f"caliper_docked_{res_key}.png"
                            if tools.get("ocr_bin"):
                                _capture_window_screenshot(docked_png, wid=wid, tools=tools)

                        print(
                            f"\n[caliper_docked] 1920x1080={docked_metrics['1920x1080']} | "
                            f"1280x720={docked_metrics['1280x720']}",
                            flush=True,
                        )
                        for res_key, m in docked_metrics.items():
                            self.assertTrue(
                                m["usable"],
                                f"Docked Caliper canvas unusable at {res_key}: {m}",
                            )
                        if wid:
                            _resize_x11_window(wid, 1920, 1080)
                            time.sleep(0.25)

                        pop_btn = find_first(session.frame, role="button", name="Pop Out Caliper Report", max_depth=12)
                        pop_root = session.frame
                        pop_wid = wid
                        popped_out = False
                        if pop_btn is not None and is_enabled(pop_btn):
                            invoke_action(pop_btn, "Press")
                            found_pop = wait_for(
                                lambda: _find_popout_caliper_root(session.app),
                                timeout=4.0,
                                interval=0.1,
                                description="Popped-out Caliper Report window",
                            )
                            pop_root = found_pop
                            popped_out = True
                            if use_xcb:
                                xdo = shutil.which("xdotool")
                                if xdo:
                                    wproc = subprocess.run(
                                        [xdo, "search", "--pid", str(session.pid)],
                                        capture_output=True,
                                        text=True,
                                        shell=False,
                                        timeout=5,
                                        check=False,
                                    )
                                    wids = [w.strip() for w in (wproc.stdout or "").splitlines() if w.strip()]
                                    if len(wids) >= 2:
                                        pop_wid = wids[-1]
                                        _resize_x11_window(pop_wid, 1400, 720)
                                        time.sleep(0.35)

                        try:
                            # Verify Run Metadata Inspector shows Timestamped
                            # Trace and non-zero Total Time
                            meta_cells = [
                                _safe_node_name(c).strip()
                                for c in find_all(pop_root, role="table cell", max_depth=14)
                                if _safe_node_name(c).strip()
                            ]
                            self.assertTrue(
                                any("2380" in c or "2300" in c for c in meta_cells),
                                f"Expected non-zero Total Time in Inspector metadata (cells: {meta_cells[:20]})",
                            )

                            # 2a. Swimlane Timeline mode (Rank 0 & Rank 1)
                            tl_btn = find_first(pop_root, role="check box", name="Timeline", max_depth=14)
                            self.assertIsNotNone(tl_btn, "Timeline toggle button missing")
                            invoke_action(tl_btn, "Press")
                            time.sleep(0.35)
                            _capture_and_check_ocr(
                                timeline_png,
                                pop_wid,
                                ["Process / Lane", ("Rank 0", "Rank 1"), ("2380", "2300")],
                                "timeline",
                            )

                            # 2b. Add Compare... second .cali capture
                            # (regression_run.cali)
                            cmp_helper = _click_button_async(session.pid, "Add Compare...")
                            try:
                                fdlg = wait_for(
                                    lambda: next(
                                        (
                                            d
                                            for d in _find_visible_dialogs(session.app, session.frame)
                                            if find_first(d, role="button", name="Open", max_depth=8) is not None
                                        ),
                                        None,
                                    ),
                                    timeout=5.0,
                                    interval=0.1,
                                    description="Add Compare file dialog",
                                )
                                _complete_open_file_dialog(session, compare_cali, fdlg)
                            finally:
                                _finish_helper(cmp_helper)

                            # Wait for Color by Delta to become enabled once 2
                            # runs are loaded
                            delta_btn = wait_for(
                                lambda: (
                                    b
                                    if (b := find_first(pop_root, role="check box", name="Color by Delta", max_depth=14))
                                    is not None
                                    and is_enabled(b)
                                    else None
                                ),
                                timeout=6.0,
                                interval=0.15,
                                description="Color by Delta enabled after loading comparison .cali",
                            )

                            # 2c. Switch to Compare mode and verify delta
                            # comparison table & bar chart
                            cmp_btn = find_first(pop_root, role="check box", name="Compare", max_depth=14)
                            self.assertIsNotNone(cmp_btn, "Compare mode button missing")
                            invoke_action(cmp_btn, "Press")

                            def _find_compare_delta_result() -> dict[str, list[str]] | None:
                                for tbl in find_all(pop_root, role="table", max_depth=14):
                                    if "showing" not in get_state_names(tbl):
                                        continue
                                    try:
                                        return verify_caliper_compare_deltas(tbl, EXPECTED_CALIPER_REGIONS)
                                    except AssertionError:
                                        continue
                                return None

                            cmp_res = wait_for(
                                _find_compare_delta_result,
                                timeout=6.0,
                                interval=0.15,
                                description="Caliper Compare table populated with region deltas",
                            )
                            compare_deltas = cmp_res["deltas"]
                            _capture_and_check_ocr(
                                compare_png,
                                pop_wid,
                                ["Comparison", "Delta", "mpi_halo_exchange"],
                                "compare",
                            )

                            # 2d. Switch to Flamegraph + Color by Delta +
                            # Icicle + Search regions + Fit
                            fg_btn = find_first(pop_root, role="check box", name="Flamegraph", max_depth=14)
                            self.assertIsNotNone(fg_btn, "Flamegraph mode button missing")
                            invoke_action(fg_btn, "Press")
                            time.sleep(0.25)

                            if not is_checked(delta_btn):
                                invoke_action(delta_btn, "Press")
                                time.sleep(0.25)
                            _capture_and_check_ocr(
                                delta_fg_png,
                                pop_wid,
                                ["Loaded Runs", ("2380", "2300"), "Timestamped"],
                                "flamegraph_delta",
                            )
                            # Verify delta flamegraph bars actually rendered
                            # colored (red-dominant) pixels on canvas
                            if delta_fg_png.is_file():
                                try:
                                    from PIL import Image  # type: ignore[import-not-found]

                                    with Image.open(delta_fg_png).convert("RGB") as im:
                                        w_px, h_px = im.size
                                        # Crop bottom-left flamegraph canvas area
                                        crop = im.crop((0, int(h_px * 0.6), int(w_px * 0.7), h_px))
                                        pixels = (
                                            crop.get_flattened_data()
                                            if hasattr(crop, "get_flattened_data")
                                            else crop.getdata()
                                        )
                                        red_pixels = sum(
                                            1 for r, g, b in pixels if r >= 120 and r > g + 40 and r > b + 40
                                        )
                                        self.assertGreater(
                                            red_pixels,
                                            500,
                                            f"Expected visible red delta flamegraph bars in {delta_fg_png}, found {red_pixels} red px",
                                        )
                                except ImportError:
                                    # Optional dependency absent; skip optional
                                    # assertion path.
                                    pass

                            # 2e. Explicitly toggle Icicle ON and back to
                            # Flamegraph (OFF)
                            icicle_btn = find_first(pop_root, role="check box", name="Icicle", max_depth=14)
                            self.assertIsNotNone(icicle_btn, "Icicle toggle button missing")
                            self.assertTrue(is_enabled(icicle_btn), "Icicle toggle button disabled")
                            before_ic = is_checked(icicle_btn)
                            invoke_action(icicle_btn, "Press")
                            wait_for(
                                lambda: is_checked(icicle_btn) != before_ic,
                                timeout=3.0,
                                interval=0.05,
                                description="Icicle toggle flipped state",
                            )
                            # Toggle back to Flamegraph (original state)
                            invoke_action(icicle_btn, "Press")
                            wait_for(
                                lambda: is_checked(icicle_btn) == before_ic,
                                timeout=3.0,
                                interval=0.05,
                                description="Icicle toggled back to Flamegraph",
                            )

                            # 2f. Search / filter regions and verify match
                            # percentage readout
                            prof_root_pop, canvas_pop = _find_caliper_profiler_root_and_canvas(pop_root, pyatspi)
                            search_root = prof_root_pop or pop_root
                            search_edits = [
                                e
                                for e in find_all(search_root, role="text", max_depth=8)
                                if "showing" in get_state_names(e) and is_enabled(e)
                            ]
                            self.assertGreater(
                                len(search_edits),
                                0,
                                "Expected Search regions... input in CaliperProfilerView toolbar",
                            )
                            set_text(search_edits[0], "mpi_halo_exchange")
                            matched_lbl = wait_for(
                                lambda: next(
                                    (
                                        _safe_node_name(lbl).strip()
                                        for lbl in find_all(search_root, role="label", max_depth=8)
                                        if "showing" in get_state_names(lbl)
                                        and "matched:" in _safe_node_name(lbl).lower()
                                        and "%" in _safe_node_name(lbl)
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.1,
                                description="Matched: XX.X% readout after searching mpi_halo_exchange",
                            )
                            self.assertIn("%", matched_lbl)
                            set_text(search_edits[0], "")
                            time.sleep(0.15)

                            # 2g. Hover tooltip/inspector update +
                            # click-to-zoom + Fit reset
                            if use_xcb and pop_wid and canvas_pop is not None:
                                pext = pop_root.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                cext = canvas_pop.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                if cext.width > 60 and cext.height > 40:
                                    # Hover over a flamegraph bar near the
                                    # bottom of the Flamegraph canvas
                                    hover_x = int((cext.x - pext.x) + int(cext.width * 0.25))
                                    hover_y = int((cext.y - pext.y) + max(16, cext.height - 32))
                                    subprocess.run(
                                        ["xdotool", "windowactivate", "--sync", pop_wid],
                                        capture_output=True,
                                        timeout=4.0,
                                        shell=False,
                                        check=False,
                                    )
                                    subprocess.run(
                                        ["xdotool", "mousemove", "--window", pop_wid, str(max(8, hover_x)), str(max(8, hover_y))],
                                        capture_output=True,
                                        timeout=4.0,
                                        shell=False,
                                        check=False,
                                    )
                                    time.sleep(0.25)
                                    # Verify hover populated the Selected
                                    # Region Inspector (wired to frameHovered)
                                    wait_for(
                                        lambda: any(
                                            tok in _safe_node_name(c).lower()
                                            for c in find_all(pop_root, role="table cell", max_depth=14)
                                            for tok in ("inclusive", "% of total", "mpi_halo_exchange", "compute_stencil", "main")
                                        ),
                                        timeout=4.0,
                                        interval=0.1,
                                        description="Selected Region Inspector updated on Flamegraph hover",
                                    )
                                    # Click the hovered flame bar to zoom in
                                    # and verify breadcrumb appears
                                    subprocess.run(
                                        ["xdotool", "click", "1"],
                                        capture_output=True,
                                        timeout=4.0,
                                        shell=False,
                                        check=False,
                                    )
                                    wait_for(
                                        lambda: find_first(search_root, role="button", name="All", max_depth=8),
                                        timeout=4.0,
                                        interval=0.1,
                                        description="Zoom breadcrumb 'All' button visible after clicking Flamegraph frame",
                                    )

                            fit_btn = find_first(pop_root, role="button", name="Fit", max_depth=14)
                            self.assertIsNotNone(fit_btn, "Fit button missing in CaliperProfilerView")
                            self.assertTrue(is_enabled(fit_btn))
                            invoke_action(fit_btn, "Press")
                            if use_xcb and pop_wid and canvas_pop is not None:
                                wait_for(
                                    lambda: (
                                        (b := find_first(search_root, role="button", name="All", max_depth=8)) is None
                                        or "showing" not in get_state_names(b)
                                    ),
                                    timeout=4.0,
                                    interval=0.1,
                                    description="Zoom reset (breadcrumb cleared) after clicking Fit",
                                )

                            # 2h. Export CSV and PNG via toolbar buttons and
                            # assert valid non-empty files
                            export_csv_path = tmp_path / "exported_caliper.csv"
                            csv_helper = _click_button_async(session.pid, "CSV")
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
                                    timeout=5.0,
                                    interval=0.1,
                                    description="Export CSV save file dialog",
                                )
                                _complete_save_file_dialog(session, export_csv_path, sdlg)
                            finally:
                                _finish_helper(csv_helper)
                            wait_for(
                                lambda: verify_exported_caliper_csv(export_csv_path, EXPECTED_CALIPER_REGIONS)[0],
                                timeout=5.0,
                                interval=0.1,
                                description=f"Valid exported Caliper CSV at {export_csv_path}",
                            )

                            export_png_path = tmp_path / "exported_caliper.png"
                            png_helper = _click_button_async(session.pid, "PNG")
                            try:
                                pdlg = wait_for(
                                    lambda: next(
                                        (
                                            d
                                            for d in _find_visible_dialogs(session.app, session.frame)
                                            if find_first(d, role="button", name="Save", max_depth=8) is not None
                                        ),
                                        None,
                                    ),
                                    timeout=5.0,
                                    interval=0.1,
                                    description="Export PNG save file dialog",
                                )
                                _complete_save_file_dialog(session, export_png_path, pdlg)
                            finally:
                                _finish_helper(png_helper)
                            wait_for(
                                lambda: verify_exported_png(export_png_path)[0],
                                timeout=5.0,
                                interval=0.1,
                                description=f"Valid exported Caliper PNG at {export_png_path}",
                            )
                        finally:
                            if popped_out:
                                redock = find_first(pop_root, role="button", name_regex=r"Redock|Dock", max_depth=8)
                                if redock is not None and is_enabled(redock):
                                    invoke_action(redock, "Press")
                                    time.sleep(0.2)
                    else:
                        time.sleep(0.5)
                        _assert_frame_responsive(session.frame)
                        _capture_and_check_ocr(table_png, wid, ["Caliper", "File"], "table")

                    # 3. Malformed .cali resilience: load corrupted file and
                    # verify no crash/hang
                    _load_caliper_file_via_menu(session, malformed_cali)
                    time.sleep(0.6)
                    self.assertIsNone(
                        session.proc.poll(),
                        "GridLock crashed after loading malformed .cali file",
                    )
                    self.assertEqual(
                        len(_find_visible_dialogs(session.app, session.frame)),
                        0,
                        "Unexpected modal hang after loading malformed .cali file",
                    )
                    _assert_frame_responsive(session.frame)

                    showing_labels = [
                        _safe_node_name(lbl).strip()
                        for lbl in find_all(session.frame, role="label", max_depth=12)
                        if "showing" in get_state_names(lbl) and _safe_node_name(lbl).strip()
                    ]
                    malformed_handled = any(
                        "cali-query" in txt.lower()
                        or "no data" in txt.lower()
                        or "empty" in txt.lower()
                        or "malformed" in txt.lower()
                        or "error" in txt.lower()
                        or "exit" in txt.lower()
                        or "open a .cali" in txt.lower()
                        for txt in showing_labels
                    )

                    print(
                        f"\n[caliper] cali-query={cali_query_bin or 'SKIP (absent)'} | "
                        f"valid_cells={len(valid_cells)} | compare_deltas={compare_deltas} | "
                        f"ocr=[{', '.join(ocr_summary)}] | malformed_resilience=PASS (state_label_seen={malformed_handled})\n",
                        flush=True,
                    )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

    def test_02_live_caliper_capture_ingestion_or_explicit_skip(self) -> None:
        """Ingest a live CALI_CONFIG-generated .cali from hpc_c_caliper_matmul, or
        record explicit SKIP.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        if not shutil.which("cali-query"):
            self.skipTest("cali-query not installed on PATH; skipping live .cali ingestion")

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
                            return verify_caliper_tab_populated(tbl, ("matmul_ijk", "matmul_ikj"))
                        except AssertionError:
                            continue
                    return None

                cells = wait_for(
                    _find_live_regions,
                    timeout=8.0,
                    interval=0.15,
                    description="live hpc_c_caliper_matmul regions (matmul_ijk, matmul_ikj) in Caliper table",
                )
                self.assertGreater(len(cells), 0)


if __name__ == "__main__":
    unittest.main()
