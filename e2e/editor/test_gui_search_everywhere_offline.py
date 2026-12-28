"""Offline unit tests for e2e/test_gui_search_everywhere.py (no display or
GridLock binary required).
"""

from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path

from e2e.editor.search_palette_helpers import (
    is_focused_rank_hit,
    parse_cursor_line_from_status,
)
from e2e.editor.test_gui_search_everywhere import (
    classify_search_everywhere_hit,
    format_search_everywhere_report,
    verify_popup_size_variant,
    write_search_popup_config,
)


class TestGuiSearchEverywhereOffline(unittest.TestCase):
    """Verify hit classification, popup size scaling/bounds validation, config
    writer, and report table.
    """

    def test_classify_search_everywhere_hit_matches_file_symbol_and_action(self) -> None:
        self.assertTrue(classify_search_everywhere_hit("src/target_probe.c", "file"))
        self.assertTrue(classify_search_everywhere_hit("target_probe.c", "file", needle="target_probe"))
        self.assertFalse(classify_search_everywhere_hit("View: Breakpoints", "file", needle="target_probe"))

        self.assertTrue(classify_search_everywhere_hit("compute_halo_checksum", "symbol", needle="compute_halo"))
        self.assertFalse(classify_search_everywhere_hit("other_fn", "symbol", needle="compute_halo"))

        self.assertTrue(classify_search_everywhere_hit("View: Breakpoints", "action", needle="Breakpoints"))
        self.assertTrue(classify_search_everywhere_hit("Editor: Fold All", "action", needle="Fold All"))
        self.assertFalse(classify_search_everywhere_hit("src/main.c", "action", needle="Fold All"))

    def test_verify_popup_size_variant_checks_scaling_and_in_frame_bounds(self) -> None:
        frame = {"x": 0, "y": 0, "width": 1440, "height": 900}
        small = {"x": 380, "y": 80, "width": 680, "height": 420}
        large = {"x": 180, "y": 60, "width": 1080, "height": 680}
        ok_res = verify_popup_size_variant(small, large, frame_bounds=frame)
        self.assertTrue(ok_res["ok"])
        self.assertTrue(ok_res["scaled_up"])
        self.assertTrue(ok_res["small_in_frame"])
        self.assertTrue(ok_res["large_in_frame"])

        # Same size should fail scaling check
        flat_res = verify_popup_size_variant(small, small, frame_bounds=frame)
        self.assertFalse(flat_res["ok"])
        self.assertFalse(flat_res["scaled_up"])

        # Overflowing frame bounds should fail in-frame check
        overflow = {"x": 200, "y": 60, "width": 1500, "height": 680}
        ov_res = verify_popup_size_variant(small, overflow, frame_bounds=frame)
        self.assertFalse(ov_res["ok"])
        self.assertFalse(ov_res["large_in_frame"])

    def test_write_search_popup_config_emits_valid_toml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = write_search_popup_config(Path(tmp), "small")
            parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["ui"]["search_popup_size"], "small")

            cfg_xl = write_search_popup_config(Path(tmp), "xlarge")
            parsed_xl = tomllib.loads(cfg_xl.read_text(encoding="utf-8"))
            self.assertEqual(parsed_xl["ui"]["search_popup_size"], "xlarge")

    def test_format_search_everywhere_report_renders_table(self) -> None:
        table = format_search_everywhere_report(
            [
                {"scope": "Files", "query": "target_probe.c", "result": "opened tab", "status": "PASS"},
                {"scope": "Popup Size", "query": "compact vs large", "result": "680x420 -> 1080x680", "status": "PASS"},
            ]
        )
        self.assertIn("Files", table)
        self.assertIn("Popup Size", table)
        self.assertIn("PASS", table)

    def test_cursor_line_parser_and_focused_rank_matcher(self) -> None:
        self.assertEqual(
            parse_cursor_line_from_status(["ARCH: x86_64", "Ln 12, Col 1", "UTF-8"]),
            12,
        )
        self.assertIsNone(parse_cursor_line_from_status(["IDLE", "UTF-8"]))
        self.assertTrue(
            is_focused_rank_hit("Rank 1  Focus MPI Rank 1 (STOPPED)  STOPPED [FOCUSED]", 1)
        )
        self.assertFalse(
            is_focused_rank_hit("Rank 0  Focus MPI Rank 0 (STOPPED)  STOPPED [FOCUSED]", 1)
        )
        self.assertFalse(
            is_focused_rank_hit("Rank 1  Focus MPI Rank 1 (STOPPED)  STOPPED", 1)
        )


if __name__ == "__main__":
    unittest.main()
