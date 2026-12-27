"""Offline unit tests for e2e/test_gui_resolutions_and_ocr.py (no live display
required).
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    audit_widget_geometry,
    build_tab_ocr_targets,
    check_dock_header_overlap,
    check_ocr_anchors,
    classify_dock_geometry,
    detect_capture_and_ocr_tools,
    detect_terminal_backend,
    format_dock_matrix,
    format_resolution_report,
    format_tab_ocr_report,
    normalize_ocr_text,
    parse_resolutions,
    parse_stty_size,
    verify_shell_exit_and_respawn,
    verify_terminal_colorscheme_file,
    verify_terminal_echo_ocr,
    verify_terminal_resize_reflow,
    wait_for_terminal_loaded,
)


class TestGuiResolutionsAndOcrOffline(unittest.TestCase):
    """Covers resolution parsing, widget geometry clipping audit, OCR matching,
    tool detection, and table rendering.
    """

    def test_parse_resolutions_valid_and_invalid(self) -> None:
        self.assertEqual(parse_resolutions("1280x720,1920x1080"), [(1280, 720), (1920, 1080)])
        self.assertEqual(parse_resolutions(" 1440X900 , 2560x1440 "), [(1440, 900), (2560, 1440)])
        for bad in ("", "1280", "0x720", "-100x500", "abcxdef", "1280x720,bad"):
            with self.assertRaises(ValueError):
                parse_resolutions(bad)

    def test_audit_widget_geometry_detects_zero_size_and_clipped_widgets(self) -> None:
        frame_bounds = (0, 0, 1280, 720)
        widgets = [
            {"name": "Run", "role": "button", "x": 10, "y": 10, "w": 60, "h": 28, "visible": True},
            {"name": "BorderEdgeOk", "role": "button", "x": 1220, "y": 10, "w": 61, "h": 28, "visible": True},
            {"name": "ZeroWidthBtn", "role": "button", "x": 100, "y": 50, "w": 0, "h": 24, "visible": True},
            {"name": "ClippedRightBtn", "role": "button", "x": 1250, "y": 50, "w": 80, "h": 24, "visible": True},
            {"name": "ClippedBottomBtn", "role": "button", "x": 100, "y": 710, "w": 80, "h": 30, "visible": True},
            {"name": "HiddenIgnored", "role": "button", "x": 5000, "y": 5000, "w": 0, "h": 0, "visible": False},
        ]
        res = audit_widget_geometry(frame_bounds, widgets, tolerance=2)
        self.assertEqual(res["total_checked"], 5)
        self.assertEqual([w["name"] for w in res["zero_size"]], ["ZeroWidthBtn"])
        self.assertEqual(
            sorted(w["name"] for w in res["clipped"]),
            ["ClippedBottomBtn", "ClippedRightBtn"],
        )
        self.assertFalse(res["ok"])

        clean = audit_widget_geometry(frame_bounds, widgets[:2], tolerance=2)
        self.assertTrue(clean["ok"])
        self.assertEqual(clean["zero_size"], [])
        self.assertEqual(clean["clipped"], [])

    def test_normalize_ocr_text_and_check_ocr_anchors_handles_noise(self) -> None:
        noisy = "Fi1e  Ed1t   V1ew   Debug\n  Var1ables   D1SASM   ARCH: x86_64 | G1T: main | 1DLE\n"
        norm = normalize_ocr_text(noisy)
        self.assertIn("file", norm)
        self.assertIn("debug", norm)

        anchors = ["File", "Edit", "View", "Debug", ("Run", "Variables", "DISASM"), ("ARCH:", "GIT:", "IDLE")]
        res = check_ocr_anchors(noisy, anchors)
        self.assertEqual(res["total"], 6)
        self.assertEqual(len(res["matched"]), 6)
        self.assertEqual(res["missing"], [])
        self.assertEqual(res["hit_rate"], 100.0)

        partial = check_ocr_anchors("File Edit", ["File", "Edit", "Debug"])
        self.assertEqual(partial["missing"], ["Debug"])
        self.assertAlmostEqual(partial["hit_rate"], 66.7, places=1)

    def test_detect_capture_and_ocr_tools_graceful_fallback(self) -> None:
        grim_and_tess = lambda n: f"/usr/bin/{n}" if n in ("grim", "tesseract") else None
        det = detect_capture_and_ocr_tools(grim_and_tess)
        self.assertEqual(det["screenshot_tool"], "grim")
        self.assertEqual(det["screenshot_bin"], "/usr/bin/grim")
        self.assertEqual(det["ocr_tool"], "tesseract")
        self.assertEqual(det["ocr_bin"], "/usr/bin/tesseract")

        none_avail = lambda _n: None
        det_none = detect_capture_and_ocr_tools(none_avail)
        self.assertIsNone(det_none["screenshot_tool"])
        self.assertIsNone(det_none["screenshot_bin"])
        self.assertIsNone(det_none["ocr_tool"])
        self.assertIsNone(det_none["ocr_bin"])

    def test_format_resolution_report_renders_table_columns(self) -> None:
        rows = [
            {
                "resolution": "1280x720",
                "actual_size": "1280x720",
                "clipped": 0,
                "zero_size": 0,
                "screenshot": "gridlock_1280x720.png",
                "ocr_hits": "6/6 (100%)",
                "status": "PASS",
            },
            {
                "resolution": "1920x1080",
                "actual_size": "1920x1080",
                "clipped": 0,
                "zero_size": 0,
                "screenshot": "SKIP",
                "ocr_hits": "SKIP (tesseract missing)",
                "status": "PASS (OCR SKIP)",
            },
        ]
        table = format_resolution_report(rows)
        for col in ("resolution", "actual_size", "clipped", "zero_size", "screenshot", "ocr_hits", "status"):
            self.assertIn(col, table)
        self.assertIn("1280x720", table)
        self.assertIn("gridlock_1280x720.png", table)
        self.assertIn("6/6 (100%)", table)
        self.assertEqual(len(table.splitlines()), 4)

    def test_classify_dock_geometry_returns_ok_squooshed_hidden_and_clipped(self) -> None:
        frame = (0, 0, 1280, 720)
        self.assertEqual(
            classify_dock_geometry(
                {"name": "Project / Files", "x": 0, "y": 60, "w": 260, "h": 410, "visible": True, "showing": True},
                frame,
                min_width=160,
                min_height=100,
            ),
            "OK",
        )
        self.assertEqual(
            classify_dock_geometry(
                {"name": "Watch", "x": 0, "y": 60, "w": 112, "h": 380, "visible": True, "showing": True},
                frame,
                min_width=160,
                min_height=100,
            ),
            "SQUOOSHED",
        )
        self.assertEqual(
            classify_dock_geometry(
                {"name": "Call Stack", "x": 0, "y": 60, "w": 240, "h": 72, "visible": True, "showing": True},
                frame,
                min_width=160,
                min_height=100,
            ),
            "SQUOOSHED",
        )
        self.assertEqual(
            classify_dock_geometry(
                {"name": "Registers", "x": 1100, "y": 60, "w": 260, "h": 400, "visible": True, "showing": True},
                frame,
                min_width=160,
                min_height=100,
            ),
            "CLIPPED",
        )
        self.assertEqual(
            classify_dock_geometry(
                {"name": "Server Rack", "x": 0, "y": 0, "w": 0, "h": 0, "visible": True, "showing": True},
                frame,
            ),
            "HIDDEN",
        )
        self.assertEqual(
            classify_dock_geometry(
                {"name": "Symbols", "x": 10, "y": 60, "w": 260, "h": 400, "visible": True, "showing": False},
                frame,
            ),
            "HIDDEN",
        )
        self.assertEqual(classify_dock_geometry(None, frame), "HIDDEN")

    def test_check_dock_header_overlap_flags_overlapping_and_clipped_buttons(self) -> None:
        dock_bounds = (10, 50, 200, 300)
        ok_btns = [
            {"name": "Pop Out", "x": 150, "y": 54, "w": 24, "h": 20},
            {"name": "Close", "x": 180, "y": 54, "w": 24, "h": 20},
        ]
        res_ok = check_dock_header_overlap(ok_btns, dock_bounds)
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["overlapping"], [])
        self.assertEqual(res_ok["clipped"], [])

        overlapping_btns = [
            {"name": "Pop Out", "x": 160, "y": 54, "w": 30, "h": 20},
            {"name": "Close", "x": 175, "y": 54, "w": 30, "h": 20},
        ]
        res_ov = check_dock_header_overlap(overlapping_btns, dock_bounds)
        self.assertFalse(res_ov["ok"])
        self.assertEqual(len(res_ov["overlapping"]), 1)

        clipped_btns = [
            {"name": "Pop Out", "x": 170, "y": 54, "w": 24, "h": 20},
            {"name": "Close", "x": 200, "y": 54, "w": 24, "h": 20},
        ]
        res_cl = check_dock_header_overlap(clipped_btns, dock_bounds)
        self.assertFalse(res_cl["ok"])
        self.assertEqual(len(res_cl["clipped"]), 1)

    def test_format_dock_matrix_renders_aligned_table(self) -> None:
        matrix_rows = [
            {
                "dock": "Project / Files",
                "cells": {"1280x720": "OK (260x410)", "1920x1080": "OK (300x620)"},
            },
            {
                "dock": "Watch",
                "cells": {"1280x720": "SQUOOSHED (112x380)", "1920x1080": "OK (240x320)"},
            },
            {
                "dock": "Server Rack",
                "cells": {"1280x720": "HIDDEN (0x0)", "1920x1080": "HIDDEN (0x0)"},
            },
        ]
        table = format_dock_matrix(matrix_rows, ["1280x720", "1920x1080"])
        self.assertIn("dock", table)
        self.assertIn("1280x720", table)
        self.assertIn("1920x1080", table)
        self.assertIn("OK (260x410)", table)
        self.assertIn("SQUOOSHED (112x380)", table)
        self.assertIn("HIDDEN (0x0)", table)
        self.assertEqual(len(table.splitlines()), 5)

    def test_build_tab_ocr_targets_covers_all_four_tabs_with_unique_slugs_and_anchors(self) -> None:
        targets = build_tab_ocr_targets()
        tab_names = [t["tab"] for t in targets]
        self.assertEqual(
            tab_names,
            ["GDB Console", "Memory View", "Find in Files", "Terminal"],
        )
        slugs = [t["slug"] for t in targets]
        self.assertEqual(len(slugs), len(set(slugs)))
        for t in targets:
            self.assertRegex(t["slug"], r"^[a-z0-9_]+$")
            self.assertGreaterEqual(len(t["anchors"]), 3)
            self.assertTrue(bool(t.get("category")))

    def test_format_tab_ocr_report_renders_aligned_table(self) -> None:
        rows = [
            {
                "tab": "GDB Console",
                "screenshot": "tab_gdb_console.png",
                "ocr_hits": "4/4 (100%)",
                "missing": "-",
                "status": "PASS",
            },
            {
                "tab": "Memory View",
                "screenshot": "tab_memory_view.png",
                "ocr_hits": "3/4 (75%)",
                "missing": "Read",
                "status": "PASS",
            },
            {
                "tab": "Terminal",
                "screenshot": "SKIP",
                "ocr_hits": "SKIP (no tesseract)",
                "missing": "-",
                "status": "PASS (OCR SKIP)",
            },
        ]
        table = format_tab_ocr_report(rows)
        for col in ("tab", "screenshot", "ocr_hits", "missing", "status"):
            self.assertIn(col, table)
        self.assertIn("GDB Console", table)
        self.assertIn("tab_memory_view.png", table)
        self.assertIn("PASS (OCR SKIP)", table)
        self.assertEqual(len(table.splitlines()), 5)

    def test_wait_for_terminal_loaded_succeeds_when_prompt_appears_before_timeout(self) -> None:
        polls = iter(["", "   ", "user@host:~/ws$ "])
        result = wait_for_terminal_loaded(
            frame=None,
            timeout=1.0,
            interval=0.01,
            probe_fn=lambda: {"widget_ready": True, "text": next(polls, "user@host:~/ws$ ")},
            shell_children_fn=lambda: ["/usr/bin/zsh"],
        )
        self.assertTrue(result["loaded"])
        self.assertFalse(result["timed_out"])
        self.assertTrue(result["widget_ready"])
        self.assertGreater(result["char_count"], 0)
        self.assertIn("user@host", result["text_preview"])
        self.assertEqual(result["shell_children"], ["/usr/bin/zsh"])

    def test_wait_for_terminal_loaded_times_out_on_blank_terminal_with_running_shell(self) -> None:
        result = wait_for_terminal_loaded(
            frame=None,
            timeout=0.08,
            interval=0.02,
            probe_fn=lambda: {"widget_ready": True, "text": ""},
            shell_children_fn=lambda: ["/usr/bin/zsh"],
        )
        self.assertFalse(result["loaded"])
        self.assertTrue(result["timed_out"])
        self.assertTrue(result["widget_ready"])
        self.assertEqual(result["char_count"], 0)
        self.assertEqual(result["shell_children"], ["/usr/bin/zsh"])
        self.assertIn("blank", result["reason"].lower())

    def test_wait_for_terminal_loaded_times_out_when_widget_missing(self) -> None:
        result = wait_for_terminal_loaded(
            frame=None,
            timeout=0.06,
            interval=0.02,
            probe_fn=lambda: {"widget_ready": False, "text": ""},
            shell_children_fn=lambda: [],
        )
        self.assertFalse(result["loaded"])
        self.assertTrue(result["timed_out"])
        self.assertFalse(result["widget_ready"])
        self.assertIn("widget", result["reason"].lower())

    def test_detect_terminal_backend_identifies_qtermwidget6_vs_fallback(self) -> None:
        self.assertEqual(
            detect_terminal_backend(
                "/tmp/gridlock",
                ldd_output="\tlibqtermwidget6.so.2 => /lib64/libqtermwidget6.so.2 (0x0)\n",
            ),
            "qtermwidget6",
        )
        self.assertEqual(
            detect_terminal_backend(
                "/tmp/gridlock",
                ldd_output="\tlibQt6Widgets.so.6 => /lib64/libQt6Widgets.so.6 (0x0)\n",
            ),
            "fallback",
        )

    def test_parse_stty_size_and_verify_terminal_resize_reflow(self) -> None:
        self.assertEqual(parse_stty_size("24 80\n"), (24, 80))
        self.assertEqual(parse_stty_size("  10 189  "), (10, 189))
        self.assertIsNone(parse_stty_size("stty: 'standard input': Inappropriate ioctl for device"))
        self.assertIsNone(parse_stty_size("0 80"))
        self.assertIsNone(parse_stty_size(""))

        ok_qt, msg_qt = verify_terminal_resize_reflow(
            backend="qtermwidget6",
            size_before=(6, 124),
            size_after=(10, 189),
            extents_before=(1000, 120),
            extents_after=(1500, 200),
        )
        self.assertTrue(ok_qt, msg_qt)

        bad_qt, msg_bad_qt = verify_terminal_resize_reflow(
            backend="qtermwidget6",
            size_before=(6, 124),
            size_after=(6, 124),
            extents_before=(1000, 120),
            extents_after=(1500, 200),
        )
        self.assertFalse(bad_qt)
        self.assertIn("sigwinch", msg_bad_qt.lower())

        ok_fb, msg_fb = verify_terminal_resize_reflow(
            backend="fallback",
            size_before=None,
            size_after=None,
            extents_before=(1000, 120),
            extents_after=(1320, 180),
        )
        self.assertTrue(ok_fb, msg_fb)

        bad_fb, msg_bad_fb = verify_terminal_resize_reflow(
            backend="fallback",
            size_before=None,
            size_after=None,
            extents_before=(1000, 120),
            extents_after=(1000, 120),
        )
        self.assertFalse(bad_fb)
        self.assertIn("viewport", msg_bad_fb.lower())

    def test_verify_shell_exit_and_respawn_requires_exit_and_fresh_pid(self) -> None:
        ok, msg = verify_shell_exit_and_respawn([1001], [], [2002])
        self.assertTrue(ok, msg)

        still_alive, msg_alive = verify_shell_exit_and_respawn([1001], [1001], [2002])
        self.assertFalse(still_alive)
        self.assertIn("exit", msg_alive.lower())

        no_respawn, msg_no_respawn = verify_shell_exit_and_respawn([1001], [], [])
        self.assertFalse(no_respawn)
        self.assertIn("respawn", msg_no_respawn.lower())

        same_pid, msg_same = verify_shell_exit_and_respawn([1001], [], [1001])
        self.assertFalse(same_pid)
        self.assertIn("new", msg_same.lower())

    def test_verify_terminal_echo_ocr_rejects_window_title_false_green(self) -> None:
        ok, msg = verify_terminal_echo_ocr("GridLock - ws\nFile Edit View\n", "PTYTOK9472")
        self.assertFalse(ok)
        self.assertIn("PTYTOK9472", msg)

        bad_tok_ok, _ = verify_terminal_echo_ocr("GridLock - ws", "gridlock")
        self.assertFalse(bad_tok_ok)

        hit_ok, hit_msg = verify_terminal_echo_ocr(
            "user@host$ echo PTYTOK9472\nPTYTOK9472\n", "PTYTOK9472"
        )
        self.assertTrue(hit_ok, hit_msg)

    def test_verify_terminal_colorscheme_file_validates_konsole_sections(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_term_cs_") as td:
            good = Path(td) / "GridLock_gridlock_slate_1234abcd.colorscheme"
            good.write_text(
                "[Background]\nBold=false\nColor=22,24,29\nTransparency=false\n\n"
                "[Color0]\nBold=false\nColor=18,20,24\nTransparency=false\n\n"
                "[Color7]\nBold=false\nColor=220,225,235\nTransparency=false\n\n"
                "[Foreground]\nBold=false\nColor=220,225,235\nTransparency=false\n\n"
                "[General]\nDescription=GridLock gridlock_slate\nOpacity=1\n",
                encoding="utf-8",
            )
            info = verify_terminal_colorscheme_file(good)
            self.assertEqual(info["name"], good.name)
            self.assertGreaterEqual(info["size"], 64)

            bad = Path(td) / "GridLock_broken.colorscheme"
            bad.write_text("[General]\nDescription=empty\n", encoding="utf-8")
            with self.assertRaises(AssertionError):
                verify_terminal_colorscheme_file(bad)


if __name__ == "__main__":
    unittest.main()
