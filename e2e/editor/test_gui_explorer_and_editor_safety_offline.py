"""Offline unit tests for e2e/test_gui_explorer_and_editor_safety.py (no display
or GridLock binary required).
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from e2e.editor.test_gui_explorer_and_editor_safety import (
    find_descendant_process_names,
    find_recovery_snapshot_containing,
    format_safety_report,
    generate_large_csv_file,
    generate_large_text_file,
    is_dirty_tab_label,
    parse_build_file_has_source,
    parse_csv_preview_banner,
    parse_highlighted_files_json,
    verify_crud_state,
)


class TestGuiExplorerAndEditorSafetyOffline(unittest.TestCase):
    """Verify large-file generation, disk CRUD checker, dirty-tab label detection,
    and summary report.
    """

    def test_generate_large_text_file_produces_deterministic_multi_mb_file_with_sentinels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = generate_large_text_file(Path(tmp), line_count=100000)
            self.assertTrue(out_path.is_file())
            size_bytes = out_path.stat().st_size
            self.assertGreaterEqual(size_bytes, 4 * 1024 * 1024, f"Expected >= 4 MB, got {size_bytes} bytes")
            lines = out_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 100000)
            self.assertIn("LINE_000001_SENTINEL", lines[0])
            self.assertIn("LINE_100000_SENTINEL", lines[-1])

    def test_verify_crud_state_checks_exact_present_and_absent_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "renamed_dir").mkdir()
            (ws / "renamed_file.cpp").write_text("// ok\n", encoding="utf-8")

            ok_res = verify_crud_state(
                ws,
                expected_present=["renamed_dir", "renamed_file.cpp"],
                expected_absent=["old_dir", "old_file.cpp"],
            )
            self.assertTrue(ok_res["ok"])
            self.assertEqual(ok_res["missing"], [])
            self.assertEqual(ok_res["unexpected"], [])

            bad_res = verify_crud_state(
                ws,
                expected_present=["renamed_dir", "missing.cpp"],
                expected_absent=["renamed_file.cpp"],
            )
            self.assertFalse(bad_res["ok"])
            self.assertEqual(bad_res["missing"], ["missing.cpp"])
            self.assertEqual(bad_res["unexpected"], ["renamed_file.cpp"])

    def test_is_dirty_tab_label_detects_unsaved_indicators(self) -> None:
        self.assertTrue(is_dirty_tab_label("main.c *"))
        self.assertTrue(is_dirty_tab_label("*main.c"))
        self.assertTrue(is_dirty_tab_label("main.c*"))
        self.assertTrue(is_dirty_tab_label("notes.txt (modified)"))
        self.assertTrue(is_dirty_tab_label("● notes.txt"))
        self.assertFalse(is_dirty_tab_label("main.c"))
        self.assertFalse(is_dirty_tab_label("README.md"))
        self.assertFalse(is_dirty_tab_label(""))

    def test_format_safety_report_renders_table(self) -> None:
        table = format_safety_report(
            [
                {"area": "Explorer CRUD", "details": "create/rename/delete verified", "status": "PASS"},
                {"area": "Dirty-Tab Safety", "details": "Cancel/Discard/Save verified", "status": "PASS"},
            ]
        )
        self.assertIn("Explorer CRUD", table)
        self.assertIn("Dirty-Tab Safety", table)
        self.assertIn("PASS", table)

    def test_large_csv_generator_banner_parser_and_recovery_snapshot_finder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            csv_path, rows, cols = generate_large_csv_file(root, min_bytes=280 * 1024)
            self.assertTrue(csv_path.is_file())
            self.assertGreaterEqual(csv_path.stat().st_size, 256 * 1024)
            self.assertGreater(rows, 1000)
            self.assertEqual(cols, 6)

            parsed = parse_csv_preview_banner("Virtualized CSV Preview  |  285.4 KB  |  4,512 rows  |  6 columns")
            self.assertEqual(parsed, ("CSV", 4512, 6))
            self.assertIsNone(parse_csv_preview_banner("plain text editor"))

            rec_dir = root / "xdg_data" / "GridLock" / "recovery"
            rec_dir.mkdir(parents=True, exist_ok=True)
            snap = rec_dir / "abc123.json"
            snap.write_text(json.dumps({"utf8Content": "// CRASH_SENTINEL\n"}), encoding="utf-8")
            os.chmod(snap, 0o600)
            found = find_recovery_snapshot_containing(root / "xdg_data", "CRASH_SENTINEL")
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found[0], snap)
            self.assertEqual(found[1], 0o600)
            self.assertIsNone(find_recovery_snapshot_containing(root / "xdg_data", "ABSENT"))

            # /proc descendant scanner handles current process cleanly
            self.assertIsInstance(find_descendant_process_names(os.getpid()), list)

    def test_highlight_colors_json_and_build_file_source_parsers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hl = root / "highlighted_files.json"
            self.assertEqual(parse_highlighted_files_json(hl), {})
            hl.write_text(
                json.dumps({"colors": {"visible_main.c": "#3B82F6"}}),
                encoding="utf-8",
            )
            self.assertEqual(
                parse_highlighted_files_json(hl), {"visible_main.c": "#3b82f6"}
            )
            hl.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(parse_highlighted_files_json(hl), {})

        self.assertTrue(
            parse_build_file_has_source("add_executable(app main.c\n  new_kernel.c\n)\n", "new_kernel.c")
        )
        self.assertFalse(
            parse_build_file_has_source("executable('app', 'main.c')\n", "new_kernel.c")
        )


if __name__ == "__main__":
    unittest.main()
