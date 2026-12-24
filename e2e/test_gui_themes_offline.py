"""Offline unit tests for e2e/test_gui_themes.py (no live display required)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_themes import (  # noqa: E402
    THEME_OCR_ANCHORS,
    check_contrast_stats,
    evaluate_theme_ocr,
    format_theme_report,
    resolve_theme_id,
    slugify_theme_name,
)


class TestGuiThemesOffline(unittest.TestCase):
    """Covers theme slugification, theme ID resolution, OCR evaluation, contrast gating, and report formatting."""

    def test_slugify_theme_name_produces_safe_unique_lowercase_filenames(self) -> None:
        names = [
            "GridLock Slate",
            "Obsidian Teal",
            "Daylight Paper (Light)",
            "High Contrast Light (Light)",
            "Catppuccin Latte (Light)",
            "Custom / My: Theme! #1",
        ]
        slugs = [slugify_theme_name(n) for n in names]
        self.assertEqual(len(slugs), len(set(slugs)))
        for slug in slugs:
            self.assertRegex(slug, r"^[a-z0-9_]+$")
            self.assertNotIn(" ", slug)
            self.assertNotIn("/", slug)
            self.assertNotIn("\\", slug)
        self.assertEqual(slugify_theme_name("GridLock Slate"), "gridlock_slate")
        self.assertEqual(slugify_theme_name("Daylight Paper (Light)"), "daylight_paper_light")

    def test_resolve_theme_id_maps_known_display_names_and_fallbacks(self) -> None:
        self.assertEqual(resolve_theme_id("GridLock Slate"), "gridlock_slate")
        self.assertEqual(resolve_theme_id("Obsidian Teal"), "dark_teal")
        self.assertEqual(resolve_theme_id("Gruvbox Industrial"), "gruvbox_dark")
        self.assertEqual(resolve_theme_id("Nord"), "nord_dark")
        self.assertEqual(resolve_theme_id("Dracula"), "dracula_dark")
        self.assertEqual(resolve_theme_id("Daylight Paper (Light)"), "daylight_light")
        self.assertEqual(resolve_theme_id("Solarized Warm (Light)"), "solarized_light")
        self.assertEqual(resolve_theme_id("Catppuccin Latte (Light)"), "catppuccin_latte")
        self.assertEqual(resolve_theme_id("High Contrast Light (Light)"), "high_contrast_light")
        self.assertEqual(resolve_theme_id("Future Custom (Light)"), "future_custom")

    def test_evaluate_theme_ocr_returns_counts_and_missing_tokens(self) -> None:
        good_ocr = "File Edit Refactor View Debug VCS Tools Window Help\nARCH: x86_64 | MPI RANK: 0 | STATUS: IDLE\n"
        res = evaluate_theme_ocr(good_ocr, THEME_OCR_ANCHORS)
        self.assertEqual(res["total"], len(THEME_OCR_ANCHORS))
        self.assertEqual(res["matched_count"], len(THEME_OCR_ANCHORS))
        self.assertEqual(res["missing"], [])
        self.assertEqual(res["hit_rate"], 100.0)
        self.assertTrue(res["ok"])

        partial_ocr = "File Edit\nNothing else visible"
        partial = evaluate_theme_ocr(partial_ocr, ["File", "Edit", "View", "Debug", ("ARCH:", "GIT:")])
        self.assertEqual(partial["matched_count"], 2)
        self.assertEqual(partial["missing"], ["View", "Debug", "ARCH:/GIT:"])
        self.assertAlmostEqual(partial["hit_rate"], 40.0, places=1)
        self.assertFalse(partial["ok"])

    def test_check_contrast_stats_flags_blank_or_single_color_images(self) -> None:
        self.assertTrue(check_contrast_stats({"mean": 42.5, "stddev": 28.4})["ok"])
        self.assertTrue(check_contrast_stats({"mean": 244.0, "stddev": 21.1})["ok"])
        blank_dark = check_contrast_stats({"mean": 0.0, "stddev": 0.0})
        self.assertFalse(blank_dark["ok"])
        self.assertIn("blank", blank_dark["reason"].lower())
        flat_light = check_contrast_stats({"mean": 254.8, "stddev": 1.2})
        self.assertFalse(flat_light["ok"])
        skipped = check_contrast_stats(None)
        self.assertTrue(skipped["ok"])
        self.assertEqual(skipped["reason"], "pixel-stats skipped")

    def test_format_theme_report_renders_aligned_table(self) -> None:
        rows = [
            {
                "theme": "GridLock Slate",
                "applied": "yes (gridlock_slate)",
                "screenshot": "theme_gridlock_slate.png",
                "ocr_hits": "5/5 (100%)",
                "status": "PASS",
            },
            {
                "theme": "Daylight Paper (Light)",
                "applied": "yes (daylight_light)",
                "screenshot": "theme_daylight_paper_light.png",
                "ocr_hits": "5/5 (100%)",
                "status": "PASS",
            },
            {
                "theme": "Broken Theme",
                "applied": "yes (broken_theme)",
                "screenshot": "theme_broken_theme.png",
                "ocr_hits": "1/5 (20%)",
                "status": "FAIL (OCR)",
            },
        ]
        table = format_theme_report(rows)
        for col in ("theme", "applied", "screenshot", "ocr_hits", "status"):
            self.assertIn(col, table)
        self.assertIn("GridLock Slate", table)
        self.assertIn("theme_daylight_paper_light.png", table)
        self.assertIn("FAIL (OCR)", table)
        self.assertEqual(len(table.splitlines()), 5)


if __name__ == "__main__":
    unittest.main()
