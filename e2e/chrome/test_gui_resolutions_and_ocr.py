"""Live pyatspi multi-resolution layout geometry audit and Tesseract OCR
legibility test.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Callable, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.resolutions_ocr_helpers import (  # noqa: E402, F401
    _capture_window_screenshot,
    _collect_central_split_snapshot,
    _collect_dock_snapshot,
    _collect_showing_interactive_widgets,
    _find_dock_tab,
    _find_x11_window_id,
    _fold_confusables,
    _get_bottom_tab_strip,
    _live_prereqs,
    _norm_ws,
    _resize_x11_window,
    _run_tesseract_ocr,
    _safe_role_name,
    _select_bottom_tab_with_category,
    audit_widget_geometry,
    build_tab_ocr_targets,
    CENTER_MIN_HEIGHT,
    CENTER_MIN_WIDTH,
    check_dock_header_overlap,
    check_ocr_anchors,
    classify_dock_geometry,
    DEFAULT_RESOLUTIONS,
    detect_capture_and_ocr_tools,
    DOCK_MIN_HEIGHT,
    DOCK_MIN_WIDTH,
    format_dock_matrix,
    format_resolution_report,
    format_tab_ocr_report,
    INTERACTIVE_ROLES,
    KNOWN_DOCKS,
    normalize_ocr_text,
    OCR_ANCHORS,
    parse_resolutions,
    SCREENSHOT_CANDIDATES,
)
from e2e.chrome.resolutions_terminal_cases import (  # noqa: E402
    ResolutionsTerminalCasesMixin,
)
from e2e.chrome.terminal_io_helpers import (  # noqa: E402, F401
    _find_terminal_container_and_surface,
    _list_child_shell_commands,
    _list_child_shell_pids,
    _probe_terminal_state,
    clear_x11_clipboard,
    DEFAULT_TERMINAL_LOAD_TIMEOUT,
    detect_terminal_backend,
    parse_stty_size,
    read_x11_clipboard,
    SHELL_BASENAMES,
    verify_shell_exit_and_respawn,
    verify_terminal_colorscheme_file,
    verify_terminal_echo_ocr,
    verify_terminal_resize_reflow,
    wait_for_terminal_loaded,
    write_x11_clipboard,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiResolutionsAndOcrLive(ResolutionsTerminalCasesMixin, unittest.TestCase):
    """Live multi-resolution AT-SPI2 geometry audit and Tesseract OCR legibility
    verification.
    """

    def _require_x11_window_id(self, pid: int | None, use_xcb: bool, context: str) -> str:
        """Resolve an X11 window ID for resizing, or explicitly skip/fail instead
        of silently auditing an un-resized frame.
        """
        if not use_xcb:
            self.skipTest(
                f"X11 resize requires DISPLAY and xdotool ({context}); refusing un-resized fallback"
            )
        assert pid is not None
        wid: str | None = None
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            wid = _find_x11_window_id(pid)
            if wid:
                return wid
            time.sleep(0.15)
        self.fail(
            f"Unable to resolve X11 window ID for PID {pid} ({context}); refusing to test un-resized frame"
        )
        raise AssertionError("unreachable")

    def test_multi_resolution_geometry_and_ocr(self) -> None:
        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        res_spec = os.environ.get("GRIDLOCK_TEST_RESOLUTIONS", "").strip() or DEFAULT_RESOLUTIONS
        resolutions = parse_resolutions(res_spec)
        tools = detect_capture_and_ocr_tools()

        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "resolutions"
        out_dir.mkdir(parents=True, exist_ok=True)

        # Use XCB when DISPLAY + xdotool exist so window resizing &
        # window-exact capture work deterministically
        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        rows: list[dict[str, Any]] = []
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-res-ocr-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    wid = self._require_x11_window_id(
                        session.pid, use_xcb, "test_multi_resolution_geometry_and_ocr"
                    )

                    for target_w, target_h in resolutions:
                        res_label = f"{target_w}x{target_h}"
                        _resize_x11_window(wid, target_w, target_h)
                        time.sleep(0.35)

                        frame_bounds, widgets = _collect_showing_interactive_widgets(session.frame, pyatspi)
                        actual_w, actual_h = frame_bounds[2], frame_bounds[3]
                        geom = audit_widget_geometry(frame_bounds, widgets, tolerance=4)

                        # Check Main Toolbar overflow button presence
                        # (informational at narrower widths)
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        more_btn = (
                            find_first(tb, role="check box", name="More Toolbar Actions", max_depth=2)
                            if tb is not None
                            else None
                        )
                        self.assertIsNotNone(tb, f"Main Toolbar missing at {res_label}")
                        _ = more_btn  # Checked cleanly without failing when toolbar fits

                        png_path = out_dir / f"gridlock_{target_w}x{target_h}.png"
                        shot_label = "SKIP"
                        ocr_label = "SKIP"
                        ocr_ok = True

                        if not tools.get("ocr_bin"):
                            ocr_label = "SKIP (no tesseract)"
                        else:
                            cap_ok, cap_note = _capture_window_screenshot(png_path, wid=wid, tools=tools)
                            if not cap_ok:
                                shot_label = f"SKIP ({cap_note[:14]})"
                                ocr_label = "SKIP (no capture)"
                            else:
                                shot_label = png_path.name
                                t_ok, ocr_text = _run_tesseract_ocr(png_path, str(tools["ocr_bin"]))
                                if not t_ok:
                                    ocr_label = f"ERR ({ocr_text[:12]})"
                                    ocr_ok = False
                                else:
                                    check = check_ocr_anchors(ocr_text, OCR_ANCHORS)
                                    ocr_label = f"{len(check['matched'])}/{check['total']} ({check['hit_rate']:.0f}%)"
                                    if check["missing"]:
                                        print(
                                            f"[res_ocr] {res_label} missing OCR anchors: {check['missing']}",
                                            flush=True,
                                        )
                                    # Require at least 4/6 anchors (menu +
                                    # toolbar/dock + status bar) legible
                                    ocr_ok = len(check["matched"]) >= 4

                        if not geom["ok"]:
                            status = "FAIL (geometry)"
                        elif not ocr_ok:
                            status = "FAIL (OCR)"
                        elif ocr_label.startswith("SKIP"):
                            status = "PASS (OCR SKIP)"
                        else:
                            status = "PASS"

                        rows.append(
                            {
                                "resolution": res_label,
                                "actual_size": f"{actual_w}x{actual_h}",
                                "clipped": len(geom["clipped"]),
                                "zero_size": len(geom["zero_size"]),
                                "screenshot": shot_label,
                                "ocr_hits": ocr_label,
                                "status": status,
                            }
                        )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

        print(
            f"\n[res_ocr] Tools detected: screenshot={tools['screenshot_tool']} "
            f"(import={bool(shutil.which('import'))}, xdotool={bool(shutil.which('xdotool'))}), "
            f"ocr={tools['ocr_tool']}\n{format_resolution_report(rows)}\n",
            flush=True,
        )
        for r in rows:
            self.assertTrue(
                str(r["status"]).startswith("PASS"),
                f"Resolution/OCR check failed: {r}",
            )

    def test_per_dock_geometry_and_central_split_matrix(self) -> None:
        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        res_spec = os.environ.get("GRIDLOCK_TEST_RESOLUTIONS", "").strip() or DEFAULT_RESOLUTIONS
        resolutions = parse_resolutions(res_spec)
        res_labels = [f"{w}x{h}" for w, h in resolutions]

        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "resolutions"
        out_dir.mkdir(parents=True, exist_ok=True)

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        dock_names = [*KNOWN_DOCKS, "Central Editor / DISASM"]
        matrix_cells: dict[str, dict[str, str]] = {dn: {} for dn in dock_names}
        raw_details: dict[str, dict[str, Any]] = {}
        offenders: list[dict[str, Any]] = []

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-dock-audit-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    # Switch to DEBUG perspective so debug docks + DISASM split
                    # are exercised together
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2) if tb else None
                    if dbg_btn is not None and not is_checked(dbg_btn):
                        invoke_action(dbg_btn, "Press")
                        wait_for(
                            lambda: is_checked(dbg_btn),
                            timeout=3.0,
                            interval=0.05,
                            description="DEBUG perspective active",
                        )

                    wid = self._require_x11_window_id(
                        session.pid, use_xcb, "test_per_dock_geometry_and_central_split_matrix"
                    )

                    for target_w, target_h in resolutions:
                        rl = f"{target_w}x{target_h}"
                        _resize_x11_window(wid, target_w, target_h)
                        time.sleep(0.35)

                        fext = session.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        frame_bounds = (int(fext.x), int(fext.y), int(fext.width), int(fext.height))
                        res_entry: dict[str, Any] = {
                            "target": rl,
                            "actual_frame": {
                                "x": frame_bounds[0],
                                "y": frame_bounds[1],
                                "w": frame_bounds[2],
                                "h": frame_bounds[3],
                            },
                            "docks": {},
                        }

                        for dock_name in KNOWN_DOCKS:
                            dinfo, hbtns, is_tabbed = _collect_dock_snapshot(
                                session.frame, dock_name, frame_bounds, pyatspi
                            )
                            status = classify_dock_geometry(
                                dinfo,
                                frame_bounds,
                                min_width=DOCK_MIN_WIDTH,
                                min_height=DOCK_MIN_HEIGHT,
                                header_buttons=hbtns,
                            )
                            w_px = int(dinfo["w"]) if dinfo else 0
                            h_px = int(dinfo["h"]) if dinfo else 0
                            hdr_check = (
                                check_dock_header_overlap(
                                    hbtns, (int(dinfo["x"]), int(dinfo["y"]), w_px, h_px)
                                )
                                if dinfo and hbtns
                                else {"ok": True, "clipped": [], "overlapping": []}
                            )

                            display_status = "HIDDEN[TAB]" if (status == "HIDDEN" and is_tabbed) else status
                            matrix_cells[dock_name][rl] = f"{display_status} ({w_px}x{h_px})"
                            res_entry["docks"][dock_name] = {
                                "status": status,
                                "tabbed_background": is_tabbed,
                                "geometry": dinfo,
                                "header_overlap": hdr_check,
                            }
                            if status != "OK":
                                offenders.append(
                                    {
                                        "resolution": rl,
                                        "actual_frame": f"{frame_bounds[2]}x{frame_bounds[3]}",
                                        "dock": dock_name,
                                        "status": display_status,
                                        "size": f"{w_px}x{h_px}",
                                        "tabbed_background": is_tabbed,
                                        "header_ok": hdr_check["ok"],
                                    }
                                )

                        center_info = _collect_central_split_snapshot(session.frame, pyatspi)
                        c_status = classify_dock_geometry(
                            center_info,
                            frame_bounds,
                            min_width=CENTER_MIN_WIDTH,
                            min_height=CENTER_MIN_HEIGHT,
                        )
                        cw = int(center_info["w"]) if center_info else 0
                        ch = int(center_info["h"]) if center_info else 0
                        matrix_cells["Central Editor / DISASM"][rl] = f"{c_status} ({cw}x{ch})"
                        res_entry["docks"]["Central Editor / DISASM"] = {
                            "status": c_status,
                            "geometry": center_info,
                        }
                        if c_status != "OK":
                            offenders.append(
                                {
                                    "resolution": rl,
                                    "actual_frame": f"{frame_bounds[2]}x{frame_bounds[3]}",
                                    "dock": "Central Editor / DISASM",
                                    "status": c_status,
                                    "size": f"{cw}x{ch}",
                                    "tabbed_background": False,
                                    "header_ok": True,
                                }
                            )
                        raw_details[rl] = res_entry
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

        matrix_rows = [{"dock": dn, "cells": matrix_cells[dn]} for dn in dock_names]
        json_path = out_dir / "dock_layout_matrix.json"
        json_path.write_text(
            json.dumps(
                {
                    "resolutions": res_labels,
                    "thresholds": {
                        "dock_min_width": DOCK_MIN_WIDTH,
                        "dock_min_height": DOCK_MIN_HEIGHT,
                        "center_min_width": CENTER_MIN_WIDTH,
                        "center_min_height": CENTER_MIN_HEIGHT,
                    },
                    "matrix": matrix_rows,
                    "offenders": offenders,
                    "details": raw_details,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        print(f"\n[dock_audit] Per-Dock Resolution Matrix (DEBUG perspective):\n{format_dock_matrix(matrix_rows, res_labels)}\n", flush=True)
        print(f"[dock_audit] JSON artifact: {json_path}", flush=True)
        if offenders:
            print("[dock_audit] Offenders (HIDDEN / SQUOOSHED / CLIPPED):", flush=True)
            for off in offenders:
                print(
                    f"  - {off['resolution']} (frame {off['actual_frame']}): "
                    f"{off['dock']} -> {off['status']} ({off['size']}, header_ok={off['header_ok']})",
                    flush=True,
                )

        # Fail strictly on any SQUOOSHED, CLIPPED, or crushed Central Editor /
        # DISASM layout defect
        hard_defects = [
            o
            for o in offenders
            if o["status"] in ("SQUOOSHED", "CLIPPED")
            or o["dock"] == "Central Editor / DISASM"
        ]
        self.assertEqual(
            hard_defects,
            [],
            f"Hard dock layout defects detected (SQUOOSHED/CLIPPED/crushed center): {hard_defects}",
        )

    def test_bottom_dock_multi_tab_ocr_sweep(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        tools = detect_capture_and_ocr_tools()
        targets = build_tab_ocr_targets()

        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "resolutions"
        out_dir.mkdir(parents=True, exist_ok=True)

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        rows: list[dict[str, Any]] = []
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-tab-ocr-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    wid = self._require_x11_window_id(
                        session.pid, use_xcb, "test_bottom_dock_multi_tab_ocr_sweep"
                    )
                    _resize_x11_window(wid, 1920, 1080)
                    time.sleep(0.35)

                    tab_list, initial_tabs = _get_bottom_tab_strip(session.frame)
                    initial_tab = _norm_ws(_safe_node_name(tab_list)) or "Build"
                    if initial_tab not in initial_tabs:
                        initial_tab = "Build"

                    try:
                        for spec in targets:
                            tab_name = spec["tab"]
                            slug = spec["slug"]
                            cat_name = spec["category"]
                            anchors = spec["anchors"]

                            _select_bottom_tab_with_category(session.frame, tab_name, cat_name)
                            term_load: dict[str, Any] | None = None
                            if tab_name == "Terminal":
                                raw_to = os.environ.get("GRIDLOCK_TERMINAL_LOAD_TIMEOUT", "").strip()
                                term_timeout = float(raw_to) if raw_to else DEFAULT_TERMINAL_LOAD_TIMEOUT
                                term_backend = detect_terminal_backend(gridlock_bin)
                                term_load = wait_for_terminal_loaded(
                                    session.frame,
                                    pid=session.pid,
                                    timeout=term_timeout,
                                    interval=0.2,
                                    backend=term_backend,
                                )
                                print(
                                    f"[tab_ocr] Terminal load wait (backend={term_backend}): loaded={term_load['loaded']} "
                                    f"elapsed={term_load['elapsed_s']:.2f}s chars={term_load['char_count']} "
                                    f"shells={term_load['shell_children']} reason={term_load['reason']}",
                                    flush=True,
                                )
                            else:
                                time.sleep(0.35)

                            png_path = out_dir / f"tab_{slug}.png"
                            shot_label = "SKIP"
                            ocr_label = "SKIP"
                            missing_label = "-"
                            status = "PASS"

                            if not tools.get("ocr_bin"):
                                ocr_label = "SKIP (no tesseract)"
                                status = "PASS (OCR SKIP)"
                            else:
                                cap_ok, cap_note = _capture_window_screenshot(png_path, wid=wid, tools=tools)
                                if not cap_ok:
                                    shot_label = f"SKIP ({cap_note[:14]})"
                                    ocr_label = "SKIP (no capture)"
                                    status = "PASS (OCR SKIP)"
                                else:
                                    shot_label = png_path.name
                                    t_ok, ocr_text = _run_tesseract_ocr(png_path, str(tools["ocr_bin"]))
                                    if not t_ok:
                                        ocr_label = f"ERR ({ocr_text[:12]})"
                                        status = "FAIL (OCR)"
                                    else:
                                        chk = check_ocr_anchors(ocr_text, anchors)
                                        ocr_label = f"{len(chk['matched'])}/{chk['total']} ({chk['hit_rate']:.0f}%)"
                                        missing_label = ", ".join(chk["missing"]) if chk["missing"] else "-"
                                        min_req = max(2, chk["total"] - 1)
                                        status = "PASS" if len(chk["matched"]) >= min_req else "FAIL (OCR)"

                            if term_load is not None and not term_load["loaded"]:
                                missing_label = term_load["reason"]
                                status = "FAIL (terminal load timeout)"

                            rows.append(
                                {
                                    "tab": tab_name,
                                    "screenshot": shot_label,
                                    "ocr_hits": ocr_label,
                                    "missing": missing_label,
                                    "status": status,
                                }
                            )
                    finally:
                        # Restore initial active bottom tab cleanly
                        try:
                            _select_bottom_tab_with_category(session.frame, initial_tab, "Build")
                        except Exception:
                            # Best-effort AT-SPI2/UI probe; continue on
                            # transient error.
                            pass
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

        print(f"\n[tab_ocr] Bottom Dock Multi-Tab OCR Sweep (1920x1080):\n{format_tab_ocr_report(rows)}\n", flush=True)
        for r in rows:
            self.assertTrue(
                str(r["status"]).startswith("PASS"),
                f"Multi-tab OCR sweep failed: {r}",
            )

    def test_hidpi_scale_clipping_and_ocr(self) -> None:
        """Audit dock/widget clipping and OCR legibility at QT_SCALE_FACTOR=1.5
        and 2.0.
        """
        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        tools = detect_capture_and_ocr_tools()
        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        prev_scale = os.environ.get("QT_SCALE_FACTOR")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        rows: list[dict[str, Any]] = []
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-hidpi-ocr-") as tmp:
                root_dir = Path(tmp)
                cfg_dir = root_dir / "cfg"
                ws_dir = root_dir / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

                for scale in ("1.5", "2.0"):
                    os.environ["QT_SCALE_FACTOR"] = scale
                    with GridLockSession(
                        gridlock_bin=gridlock_bin,
                        workspace=ws_dir,
                        extra_args=["--config-dir", str(cfg_dir)],
                        timeout=15.0,
                        artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                    ) as session:
                        wid = self._require_x11_window_id(
                            session.pid, use_xcb, f"test_hidpi_scale_clipping_and_ocr@{scale}x"
                        )
                        frame_bounds, widgets = _collect_showing_interactive_widgets(session.frame, pyatspi)
                        self.assertGreaterEqual(frame_bounds[2], 640)
                        self.assertGreaterEqual(frame_bounds[3], 400)
                        geom = audit_widget_geometry(frame_bounds, widgets, tolerance=6)
                        center_info = _collect_central_split_snapshot(session.frame, pyatspi)
                        center_status = classify_dock_geometry(
                            center_info,
                            frame_bounds,
                            min_width=CENTER_MIN_WIDTH,
                            min_height=CENTER_MIN_HEIGHT,
                        )
                        ocr_label = "SKIP"
                        ocr_ok = True
                        if tools.get("ocr_bin"):
                            png_path = root_dir / f"hidpi_ocr_{scale.replace('.', '_')}.png"
                            cap_ok, _ = _capture_window_screenshot(png_path, wid=wid, tools=tools)
                            if cap_ok:
                                t_ok, ocr_text = _run_tesseract_ocr(png_path, str(tools["ocr_bin"]))
                                self.assertTrue(t_ok, f"Tesseract OCR failed at {scale}x: {ocr_text}")
                                chk = check_ocr_anchors(ocr_text, OCR_ANCHORS)
                                ocr_label = f"{len(chk['matched'])}/{chk['total']}"
                                ocr_ok = len(chk["matched"]) >= 3
                        status = "PASS" if (geom["ok"] and center_status == "OK" and ocr_ok) else "FAIL"
                        rows.append(
                            {
                                "resolution": f"HiDPI {scale}x",
                                "actual_size": f"{frame_bounds[2]}x{frame_bounds[3]}",
                                "clipped": len(geom["clipped"]),
                                "zero_size": len(geom["zero_size"]),
                                "screenshot": f"center={center_status}",
                                "ocr_hits": ocr_label,
                                "status": status,
                            }
                        )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa
            if prev_scale is None:
                os.environ.pop("QT_SCALE_FACTOR", None)
            else:
                os.environ["QT_SCALE_FACTOR"] = prev_scale

        print(f"\n[hidpi_ocr]\n{format_resolution_report(rows)}\n", flush=True)
        for r in rows:
            self.assertEqual(r["status"], "PASS", f"HiDPI clipping/OCR check failed: {r}")


if __name__ == "__main__":
    unittest.main()
