"""Live pyatspi GUI tests for Caliper Report (.cali): Table, Flamegraph/Icicle, Timeline, Run Comparison, and resilience."""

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
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)
from e2e.test_gui_resolutions_and_ocr import (  # noqa: E402
    _capture_window_screenshot,
    _find_x11_window_id,
    _resize_x11_window,
    _run_tesseract_ocr,
    check_ocr_anchors,
    detect_capture_and_ocr_tools,
)
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402

EXPECTED_CALIPER_REGIONS: tuple[str, ...] = ("mpi_halo_exchange", "compute_stencil")
DELTA_PCT_RE = re.compile(r"^[+-]\d+(?:\.\d+)?%$")


def _build_spot_caliper_text(main_s: float, halo_s: float, stencil_s: float) -> str:
    """Build a valid LLNL Caliper .cali capture with Spot inclusive duration, MPI rank, and time.offset."""
    return (
        "__rec=node,id=100,attr=9,data=string\n"
        "__rec=node,id=101,attr=10,data=20,parent=100\n"
        "__rec=node,id=102,attr=8,data=region,parent=101\n"
        "__rec=node,id=103,attr=9,data=double\n"
        "__rec=node,id=104,attr=10,data=1,parent=103\n"
        "__rec=node,id=105,attr=8,data=avg#inclusive#sum#time.duration,parent=104\n"
        "__rec=node,id=106,attr=9,data=int\n"
        "__rec=node,id=107,attr=10,data=1,parent=106\n"
        "__rec=node,id=108,attr=8,data=mpi.rank,parent=107\n"
        "__rec=node,id=109,attr=9,data=double\n"
        "__rec=node,id=110,attr=10,data=1,parent=109\n"
        "__rec=node,id=111,attr=8,data=time.offset,parent=110\n"
        "__rec=node,id=200,attr=102,data=main\n"
        "__rec=node,id=201,attr=102,data=mpi_halo_exchange,parent=200\n"
        "__rec=node,id=202,attr=102,data=compute_stencil,parent=200\n"
        "__rec=node,id=300,attr=108,data=0,parent=200\n"
        "__rec=node,id=301,attr=108,data=0,parent=201\n"
        "__rec=node,id=302,attr=108,data=0,parent=202\n"
        "__rec=node,id=303,attr=108,data=1,parent=200\n"
        "__rec=node,id=304,attr=108,data=1,parent=201\n"
        "__rec=node,id=305,attr=108,data=1,parent=202\n"
        "__rec=node,id=400,attr=111,data=0.000,parent=300\n"
        "__rec=node,id=401,attr=111,data=0.050,parent=301\n"
        f"__rec=node,id=402,attr=111,data={0.050 + halo_s:.3f},parent=302\n"
        "__rec=node,id=403,attr=111,data=0.000,parent=303\n"
        "__rec=node,id=404,attr=111,data=0.060,parent=304\n"
        f"__rec=node,id=405,attr=111,data={0.060 + halo_s:.3f},parent=305\n"
        f"__rec=node,id=500,attr=105,data={main_s:.3f},parent=400\n"
        f"__rec=node,id=501,attr=105,data={halo_s:.3f},parent=401\n"
        f"__rec=node,id=502,attr=105,data={stencil_s:.3f},parent=402\n"
        f"__rec=node,id=503,attr=105,data={main_s + 0.04:.3f},parent=403\n"
        f"__rec=node,id=504,attr=105,data={halo_s + 0.02:.3f},parent=404\n"
        f"__rec=node,id=505,attr=105,data={stencil_s + 0.02:.3f},parent=405\n"
        "__rec=ctx,ref=500\n"
        "__rec=ctx,ref=501\n"
        "__rec=ctx,ref=502\n"
        "__rec=ctx,ref=503\n"
        "__rec=ctx,ref=504\n"
        "__rec=ctx,ref=505\n"
    )


MALFORMED_CALIPER_FIXTURE = (
    "NOT_A_VALID_CALIPER_CAPTURE\n"
    "__rec=corrupt,id=abc,attr=not_an_id,parent=999999\n"
    "__rec=ctx,ref=invalid{{{broken\n"
)


def write_sample_caliper_file(
    tmp_dir: str | Path,
    *,
    valid: bool = True,
    variant: str = "baseline",
) -> Path:
    """Create a synthetic valid (baseline or regression compare) or malformed .cali file inside tmp_dir."""
    root = Path(tmp_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    if not valid:
        target = root / "malformed_sample.cali"
        target.write_text(MALFORMED_CALIPER_FIXTURE, encoding="utf-8")
        return target
    if variant == "compare":
        target = root / "regression_run.cali"
        target.write_text(_build_spot_caliper_text(3.100, 0.950, 2.150), encoding="utf-8")
        return target
    target = root / "baseline_run.cali"
    target.write_text(_build_spot_caliper_text(2.300, 0.425, 1.875), encoding="utf-8")
    return target


def verify_caliper_tab_populated(
    container: Any,
    expected_regions: Sequence[str],
) -> list[str]:
    """Assert that every expected region name appears in container's table/list cells."""
    if container is None:
        raise AssertionError("Caliper results container is None")
    nodes = find_all(container, role="table cell", max_depth=6)
    if not nodes:
        nodes = find_all(container, role="list item", max_depth=6)
    texts = [_safe_node_name(n).strip() for n in nodes if _safe_node_name(n).strip()]
    if not texts:
        raise AssertionError("Caliper Report container is empty (0 populated cells)")

    missing = [reg for reg in expected_regions if not any(reg.lower() in t.lower() for t in texts)]
    if missing:
        raise AssertionError(
            f"Caliper Report missing expected region(s): {missing} (sample cells: {texts[:12]})"
        )
    return texts


def verify_caliper_compare_deltas(
    container: Any,
    expected_regions: Sequence[str],
) -> dict[str, list[str]]:
    """Assert that a Caliper Compare table shows expected regions and computed +/- delta percentages."""
    cells = verify_caliper_tab_populated(container, expected_regions)
    deltas = [c for c in cells if DELTA_PCT_RE.match(c)]
    if not deltas:
        raise AssertionError(
            f"Caliper Compare table missing +/- delta percentage entries (sample cells: {cells[:16]})"
        )
    return {"cells": cells, "deltas": deltas}


def _complete_open_file_dialog(
    session: GridLockSession,
    file_path: Path,
    dlg: Any,
) -> None:
    edits = find_all(dlg, role="text", max_depth=8)
    if not edits:
        raise AssertionError("Open Caliper file dialog missing text input")
    fname_edit = next((e for e in edits if "focused" in get_state_names(e)), edits[0])
    set_text(fname_edit, str(file_path))
    open_btn = wait_for(
        lambda: (
            b
            if (b := find_first(dlg, role="button", name="Open", max_depth=8)) is not None and is_enabled(b)
            else None
        ),
        timeout=3.0,
        interval=0.05,
        description="Open button enabled in file dialog",
    )
    invoke_action(open_btn, "Press")
    wait_for(
        lambda: not any(
            find_first(d, role="button", name="Open", max_depth=8) is not None
            for d in _find_visible_dialogs(session.app, session.frame)
        ),
        timeout=5.0,
        interval=0.1,
        description="Open file dialog closed",
    )


def _load_caliper_file_via_menu(session: GridLockSession, cali_path: Path) -> None:
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Tools",
        "Open Caliper Report (.cali)...",
        title_contains="Caliper",
        timeout=6.0,
        retries=2,
    )
    try:
        _complete_open_file_dialog(session, cali_path, dlg)
    finally:
        _finish_helper(helper)


def _click_button_async(target_pid: int, button_name: str) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.pyatspi_harness import find_first, invoke_action",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "btn = None",
            "for i in range(app.childCount):",
            "    btn = find_first(app.getChildAtIndex(i), role='button', name=sys.argv[2], max_depth=14)",
            "    if btn is not None:",
            "        break",
            "if btn is None:",
            "    sys.exit(3)",
            "invoke_action(btn, 'Press')",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), button_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
    )


def _find_popout_caliper_root(app: Any) -> Any | None:
    try:
        count = app.childCount
    except Exception:
        return None
    for idx in range(count):
        try:
            child = app.getChildAtIndex(idx)
        except Exception:
            continue
        if "caliper" in _safe_node_name(child).lower():
            return child
    return None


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
class TestGuiCaliperReportsLive(unittest.TestCase):
    """Live AT-SPI2 tests for Caliper Table, Flamegraph/Icicle, Timeline, Run Comparison, OCR, and resilience."""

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

                    # 1. Load baseline timestamped Spot .cali capture via Tools -> Open Caliper Report (.cali)...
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

                        # 2. Open Timeline & Flamegraph sub-tab and pop out for unclipped canvas + Inspector verification
                        fg_tab = find_first(session.frame, role="page tab", name="Timeline & Flamegraph", max_depth=12)
                        self.assertIsNotNone(fg_tab, "Timeline & Flamegraph sub-tab not found")
                        invoke_action(fg_tab, "Press")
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
                            # Verify Run Metadata Inspector shows Timestamped Trace and non-zero Total Time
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

                            # 2b. Add Compare... second .cali capture (regression_run.cali)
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

                            # Wait for Color by Delta to become enabled once 2 runs are loaded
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

                            # 2c. Switch to Compare mode and verify delta comparison table & bar chart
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

                            # 2d. Switch to Flamegraph + Color by Delta + Icicle + Search regions + Fit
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
                            # Verify delta flamegraph bars actually rendered colored (red-dominant) pixels on canvas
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
                                    pass

                            icicle_btn = find_first(pop_root, role="check box", name="Icicle", max_depth=14)
                            if icicle_btn is not None and is_enabled(icicle_btn):
                                before_ic = is_checked(icicle_btn)
                                invoke_action(icicle_btn, "Press")
                                time.sleep(0.2)
                                if is_checked(icicle_btn) != before_ic:
                                    invoke_action(icicle_btn, "Press")
                                    time.sleep(0.15)

                            fit_btn = find_first(pop_root, role="button", name="Fit", max_depth=14)
                            if fit_btn is not None and is_enabled(fit_btn):
                                invoke_action(fit_btn, "Press")
                                time.sleep(0.1)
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

                    # 3. Malformed .cali resilience: load corrupted file and verify no crash/hang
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


if __name__ == "__main__":
    unittest.main()
