"""Offline unit tests for e2e/test_gui_resolutions_and_ocr.py (no live display required)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_resolutions_and_ocr import (  # noqa: E402
    audit_widget_geometry,
    check_ocr_anchors,
    detect_capture_and_ocr_tools,
    format_resolution_report,
    normalize_ocr_text,
    parse_resolutions,
)


class TestGuiResolutionsAndOcrOffline(unittest.TestCase):
    """Covers resolution parsing, widget geometry clipping audit, OCR matching, tool detection, and table rendering."""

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


if __name__ == "__main__":
    unittest.main()
