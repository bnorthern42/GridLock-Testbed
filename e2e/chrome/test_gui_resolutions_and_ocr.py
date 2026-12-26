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
from e2e.chrome.terminal_io_helpers import (  # noqa: E402, F401
    _find_terminal_container_and_surface,
    _list_child_shell_commands,
    _list_child_shell_pids,
    _probe_terminal_state,
    DEFAULT_TERMINAL_LOAD_TIMEOUT,
    detect_terminal_backend,
    parse_stty_size,
    SHELL_BASENAMES,
    verify_shell_exit_and_respawn,
    verify_terminal_resize_reflow,
    wait_for_terminal_loaded,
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
class TestGuiResolutionsAndOcrLive(unittest.TestCase):
    """Live multi-resolution AT-SPI2 geometry audit and Tesseract OCR legibility
    verification.
    """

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
                    wid = _find_x11_window_id(session.pid) if use_xcb else None

                    for target_w, target_h in resolutions:
                        res_label = f"{target_w}x{target_h}"
                        if wid:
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

                    wid = _find_x11_window_id(session.pid) if use_xcb else None

                    for target_w, target_h in resolutions:
                        rl = f"{target_w}x{target_h}"
                        if wid:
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
                    wid = _find_x11_window_id(session.pid) if use_xcb else None
                    if wid:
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

    def test_terminal_interactive_io_sigwinch_and_respawn(self) -> None:
        """Verify live Terminal echo I/O, Ctrl+C interrupt, resize/SIGWINCH
        reflow, and shell exit/respawn.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool not installed; required for interactive Terminal keyboard input")

        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        backend = detect_terminal_backend(gridlock_bin)
        tools = detect_capture_and_ocr_tools()

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-term-io-") as tmp:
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
                    assert session.pid is not None
                    wid = wait_for(
                        lambda: _find_x11_window_id(session.pid),
                        timeout=6.0,
                        interval=0.1,
                        description="X11 window ID for Terminal interactive test",
                    )
                    _resize_x11_window(wid, 1280, 720)
                    time.sleep(0.25)

                    _select_bottom_tab_with_category(session.frame, "Terminal", "Terminal")
                    term_load = wait_for_terminal_loaded(
                        session.frame,
                        pid=session.pid,
                        timeout=DEFAULT_TERMINAL_LOAD_TIMEOUT,
                        interval=0.2,
                        backend=backend,
                    )
                    self.assertTrue(
                        term_load["loaded"],
                        f"Terminal failed to load (backend={backend}): {term_load['reason']}",
                    )

                    def _focus_terminal_surface() -> Any:
                        _, surf = _find_terminal_container_and_surface(session.frame, backend=backend)
                        self.assertIsNotNone(surf, f"Terminal surface node missing (backend={backend})")
                        fext = session.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        sext = surf.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        rx = int((sext.x - fext.x) + max(16, sext.width // 2))
                        ry = int((sext.y - fext.y) + max(16, sext.height // 2))
                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", wid],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.08)
                        subprocess.run(
                            ["xdotool", "mousemove", "--window", wid, str(max(8, rx)), str(max(8, ry))],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.05)
                        subprocess.run(
                            ["xdotool", "click", "1"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        if backend == "fallback":
                            subprocess.run(
                                ["xdotool", "key", "ctrl+End"],
                                capture_output=True,
                                timeout=4.0,
                                shell=False,
                                check=False,
                            )
                        time.sleep(0.12)
                        return surf

                    def _send_line(cmd_text: str) -> None:
                        subprocess.run(
                            ["xdotool", "type", "--clearmodifiers", "--delay", "10", cmd_text],
                            capture_output=True,
                            timeout=8.0,
                            shell=False,
                            check=False,
                        )
                        subprocess.run(
                            ["xdotool", "key", "Return"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )

                    surf = _focus_terminal_surface()

                    # 1. Echo command I/O verification
                    echo_file = ws_dir / "echo_ok.txt"
                    _send_line(f"echo GRIDLOCK_TERM_OK | tee {echo_file}")
                    wait_for(
                        lambda: echo_file.is_file() and "GRIDLOCK_TERM_OK" in echo_file.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.1,
                        description="GRIDLOCK_TERM_OK echoed by embedded Terminal",
                    )
                    if backend == "fallback":
                        wait_for(
                            lambda: "GRIDLOCK_TERM_OK" in _probe_terminal_state(session.frame, backend=backend)["text"],
                            timeout=4.0,
                            interval=0.1,
                            description="GRIDLOCK_TERM_OK visible in fallback Terminal view",
                        )
                    elif tools.get("ocr_bin"):
                        term_png = REPO_ROOT / "qa_results" / "artifacts" / "resolutions" / "terminal_echo_qterm.png"
                        cap_ok, _ = _capture_window_screenshot(term_png, wid=wid, tools=tools)
                        if cap_ok:
                            t_ok, ocr_out = _run_tesseract_ocr(term_png, str(tools["ocr_bin"]))
                            if t_ok:
                                self.assertIn(
                                    "gridlock",
                                    ocr_out.lower(),
                                    f"Expected GRIDLOCK_TERM_OK rendered in QTermWidget6 OCR: {ocr_out[:300]!r}",
                                )

                    # 2. Ctrl+C signal handling verification
                    after_int_file = ws_dir / "after_ctrlc.txt"
                    if backend == "qtermwidget6":
                        _send_line("sleep 30")
                        time.sleep(0.3)
                        subprocess.run(
                            ["xdotool", "key", "ctrl+c"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.35)
                        _send_line(f"echo AFTER_CTRLC_OK > {after_int_file}")
                        wait_for(
                            lambda: after_int_file.is_file()
                            and "AFTER_CTRLC_OK" in after_int_file.read_text(encoding="utf-8"),
                            timeout=6.0,
                            interval=0.1,
                            description="QTermWidget6 shell responsive after Ctrl+C interrupted sleep 30",
                        )
                    else:
                        sigint_file = ws_dir / "sigint_hit.txt"
                        _send_line(f"trap 'echo SIGINT_HIT > {sigint_file}' INT")
                        time.sleep(0.25)
                        subprocess.run(
                            ["xdotool", "key", "ctrl+c"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.35)
                        _send_line(f"echo AFTER_CTRLC_OK > {after_int_file}")
                        wait_for(
                            lambda: sigint_file.is_file()
                            and "SIGINT_HIT" in sigint_file.read_text(encoding="utf-8")
                            and after_int_file.is_file()
                            and "AFTER_CTRLC_OK" in after_int_file.read_text(encoding="utf-8"),
                            timeout=6.0,
                            interval=0.1,
                            description="fallback Terminal SIGINT trap delivery and post-Ctrl+C command",
                        )

                    # 3. Window resize & SIGWINCH reflow verification
                    stty_before_file = ws_dir / "stty_before.txt"
                    stty_after_file = ws_dir / "stty_after.txt"
                    ext_before_raw = surf.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    extents_before = (int(ext_before_raw.width), int(ext_before_raw.height))
                    _send_line(f"stty size > {stty_before_file} 2>&1 || true")
                    wait_for(
                        lambda: stty_before_file.is_file() and stty_before_file.stat().st_size > 0,
                        timeout=5.0,
                        interval=0.1,
                        description="stty size recorded before resize",
                    )

                    _resize_x11_window(wid, 1800, 960)
                    time.sleep(0.4)
                    ext_after_raw = surf.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    extents_after = (int(ext_after_raw.width), int(ext_after_raw.height))
                    _send_line(f"stty size > {stty_after_file} 2>&1 || true")
                    wait_for(
                        lambda: stty_after_file.is_file() and stty_after_file.stat().st_size > 0,
                        timeout=5.0,
                        interval=0.1,
                        description="stty size recorded after resize",
                    )
                    size_before = parse_stty_size(stty_before_file.read_text(encoding="utf-8"))
                    size_after = parse_stty_size(stty_after_file.read_text(encoding="utf-8"))
                    reflow_ok, reflow_msg = verify_terminal_resize_reflow(
                        backend=backend,
                        size_before=size_before,
                        size_after=size_after,
                        extents_before=extents_before,
                        extents_after=extents_after,
                    )
                    self.assertTrue(reflow_ok, reflow_msg)

                    # 4. Shell exit and respawn verification
                    pids_before = [p for p, _ in _list_child_shell_pids(session.pid)]
                    self.assertTrue(pids_before, f"Expected active child shell under PID {session.pid}")
                    _send_line("exit")
                    wait_for(
                        lambda: not (set(pids_before) & {p for p, _ in _list_child_shell_pids(session.pid)}),
                        timeout=6.0,
                        interval=0.1,
                        description="original Terminal child shell exited",
                    )
                    pids_after_exit = [p for p, _ in _list_child_shell_pids(session.pid)]

                    # Trigger respawn: Enter respawns fallback shell;
                    # QTermWidget6 spawns fresh shell on '+' tab
                    subprocess.run(
                        ["xdotool", "key", "Return"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.6)
                    pids_after_respawn = [p for p, _ in _list_child_shell_pids(session.pid)]
                    if not (set(pids_after_respawn) - set(pids_before)):
                        new_tab_btn = find_first(session.frame, role="button", name="New Terminal Tab", max_depth=12)
                        if new_tab_btn is not None:
                            invoke_action(new_tab_btn, "Press")
                            wait_for(
                                lambda: bool({p for p, _ in _list_child_shell_pids(session.pid)} - set(pids_before)),
                                timeout=6.0,
                                interval=0.1,
                                description="new Terminal shell spawned via New Terminal Tab",
                            )
                            pids_after_respawn = [p for p, _ in _list_child_shell_pids(session.pid)]

                    respawn_ok, respawn_msg = verify_shell_exit_and_respawn(
                        pids_before, pids_after_exit, pids_after_respawn
                    )
                    self.assertTrue(respawn_ok, respawn_msg)

                    # Confirm the respawned shell accepts live commands cleanly
                    _focus_terminal_surface()
                    respawn_file = ws_dir / "respawn_ok.txt"
                    _send_line(f"echo GRIDLOCK_RESPAWN_OK > {respawn_file}")
                    wait_for(
                        lambda: respawn_file.is_file()
                        and "GRIDLOCK_RESPAWN_OK" in respawn_file.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.1,
                        description="respawned Terminal shell executed echo command",
                    )

                    print(
                        f"\n[term_io] backend={backend} echo=OK ctrl_c=OK "
                        f"resize={extents_before}->{extents_after} stty={size_before}->{size_after} "
                        f"shell_pids={pids_before}->exit->{pids_after_respawn}\n",
                        flush=True,
                    )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa


if __name__ == "__main__":
    unittest.main()
