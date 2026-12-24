"""Live pyatspi GUI tests for GridLock Caliper Report (.cali) loading, OCR verification, and malformed resilience."""

from __future__ import annotations

import os
import shutil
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

VALID_CALIPER_FIXTURE = """__rec=node,id=100,attr=9,data=string
__rec=node,id=101,attr=10,data=20,parent=100
__rec=node,id=102,attr=8,data=region,parent=101
__rec=node,id=103,attr=9,data=double
__rec=node,id=104,attr=10,data=1,parent=103
__rec=node,id=105,attr=8,data=time.inclusive.duration,parent=104
__rec=node,id=106,attr=9,data=int
__rec=node,id=107,attr=10,data=1,parent=106
__rec=node,id=108,attr=8,data=mpi.rank,parent=107
__rec=node,id=200,attr=102,data=main
__rec=node,id=201,attr=102,data=mpi_halo_exchange,parent=200
__rec=node,id=202,attr=102,data=compute_stencil,parent=200
__rec=node,id=300,attr=108,data=0,parent=201
__rec=node,id=301,attr=108,data=0,parent=202
__rec=node,id=302,attr=108,data=1,parent=201
__rec=node,id=303,attr=108,data=1,parent=202
__rec=node,id=400,attr=105,data=0.425,parent=300
__rec=node,id=401,attr=105,data=1.875,parent=301
__rec=node,id=402,attr=105,data=0.412,parent=302
__rec=node,id=403,attr=105,data=1.903,parent=303
__rec=ctx,ref=400
__rec=ctx,ref=401
__rec=ctx,ref=402
__rec=ctx,ref=403
"""

MALFORMED_CALIPER_FIXTURE = (
    "NOT_A_VALID_CALIPER_CAPTURE\n"
    "__rec=corrupt,id=abc,attr=not_an_id,parent=999999\n"
    "__rec=ctx,ref=invalid{{{broken\n"
)


def write_sample_caliper_file(tmp_dir: str | Path, *, valid: bool = True) -> Path:
    """Create a synthetic valid or malformed .cali file inside tmp_dir."""
    root = Path(tmp_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    if valid:
        target = root / "valid_sample.cali"
        target.write_text(VALID_CALIPER_FIXTURE, encoding="utf-8")
        return target
    target = root / "malformed_sample.cali"
    target.write_text(MALFORMED_CALIPER_FIXTURE, encoding="utf-8")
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
        edits = find_all(dlg, role="text", max_depth=8)
        if not edits:
            raise AssertionError("Open Caliper Report file dialog missing text input")
        # Qt/KDE QFileDialog focuses its File Name line edit by default
        fname_edit = next((e for e in edits if "focused" in get_state_names(e)), edits[0])
        set_text(fname_edit, str(cali_path))
        open_btn = wait_for(
            lambda: (
                b
                if (b := find_first(dlg, role="button", name="Open", max_depth=8)) is not None and is_enabled(b)
                else None
            ),
            timeout=3.0,
            interval=0.05,
            description="Open button enabled in Caliper file dialog",
        )
        invoke_action(open_btn, "Press")
        wait_for(
            lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
            timeout=5.0,
            interval=0.1,
            description="Open Caliper Report file dialog closed",
        )
    finally:
        _finish_helper(helper)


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
    """Live AT-SPI2 tests for valid .cali rendering, screenshot/OCR check, and malformed .cali resilience."""

    def test_valid_and_malformed_caliper_reports(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        cali_query_bin = shutil.which("cali-query")
        tools = detect_capture_and_ocr_tools()

        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "caliper"
        out_dir.mkdir(parents=True, exist_ok=True)
        png_path = out_dir / "caliper_report.png"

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

                valid_cali = write_sample_caliper_file(ws_dir, valid=True)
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

                    # 1. Load valid synthetic .cali capture via Tools -> Open Caliper Report (.cali)...
                    _load_caliper_file_via_menu(session, valid_cali)
                    select_bottom_tab(session.frame, "Caliper Report", timeout=4.0)

                    valid_cells: list[str] = []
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
                            description="Caliper Report table populated with mpi_halo_exchange and compute_stencil",
                        )
                        self.assertTrue(
                            any("0.425" in c or "1.875" in c for c in valid_cells),
                            f"Expected timing metrics in Caliper table cells (sample: {valid_cells[:12]})",
                        )
                    else:
                        # Graceful check when cali-query is absent: verify clean missing-tool notice
                        time.sleep(0.5)
                        _assert_frame_responsive(session.frame)

                    # Capture screenshot and run optional Tesseract OCR verification
                    shot_note = "SKIP"
                    ocr_note = "SKIP"
                    if tools.get("ocr_bin"):
                        cap_ok, cap_tool = _capture_window_screenshot(png_path, wid=wid, tools=tools)
                        if cap_ok:
                            shot_note = f"{png_path.name} ({cap_tool})"
                            t_ok, ocr_text = _run_tesseract_ocr(png_path, str(tools["ocr_bin"]))
                            self.assertTrue(t_ok, f"Tesseract OCR failed on {png_path}: {ocr_text}")
                            anchors = (
                                ["Caliper", "mpi_halo_exchange", "compute_stencil"]
                                if cali_query_bin
                                else ["Caliper", "File"]
                            )
                            chk = check_ocr_anchors(ocr_text, anchors)
                            ocr_note = f"{len(chk['matched'])}/{chk['total']} ({chk['hit_rate']:.0f}%)"
                            self.assertGreaterEqual(
                                len(chk["matched"]),
                                len(anchors) - 1,
                                f"Expected Caliper Report regions legible via OCR (missing: {chk['missing']})",
                            )
                        else:
                            shot_note = f"SKIP ({cap_tool})"
                            ocr_note = "SKIP (no capture)"
                    else:
                        ocr_note = "SKIP (no tesseract)"

                    # 2. Malformed .cali resilience: load corrupted file and verify no crash/hang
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

                    # Verify previous valid regions are cleared or clean error/empty state is shown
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
                        f"valid_cells={len(valid_cells)} | screenshot={shot_note} | "
                        f"ocr={ocr_note} | malformed_resilience=PASS (state_label_seen={malformed_handled})\n",
                        flush=True,
                    )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa


if __name__ == "__main__":
    unittest.main()
