"""Offline unit tests for e2e/test_gui_caliper_reports.py (no live display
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

from e2e.profiler.test_gui_caliper_reports import (  # noqa: E402
    binary_has_qt_svg,
    classify_docked_caliper_canvas,
    find_caliper_inspector_span_cells,
    try_generate_live_caliper_capture,
    verify_caliper_compare_deltas,
    verify_caliper_tab_populated,
    verify_exported_caliper_csv,
    verify_exported_png,
    verify_exported_svg,
    verify_inspector_hover_cells,
    write_sample_caliper_file,
)


class _MockNode:
    def __init__(
        self,
        name: str,
        role: str,
        children: list[_MockNode] | None = None,
    ) -> None:
        self.name = name
        self._role = role
        self._children = children or []

    def getRoleName(self) -> str:
        return self._role

    @property
    def childCount(self) -> int:
        return len(self._children)

    def __len__(self) -> int:
        return len(self._children)

    def __getitem__(self, idx: int) -> _MockNode:
        return self._children[idx]


class TestGuiCaliperReportsOffline(unittest.TestCase):
    """Covers synthetic .cali fixture generation (valid + malformed) and Caliper
    tab table verification.
    """

    def test_write_sample_caliper_file_valid_and_malformed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-cali-offline-") as tmp:
            tmp_path = Path(tmp)
            valid_path = write_sample_caliper_file(tmp_path, valid=True)
            self.assertTrue(valid_path.is_file())
            self.assertEqual(valid_path.suffix, ".cali")
            valid_text = valid_path.read_text(encoding="utf-8")
            self.assertIn("mpi_halo_exchange", valid_text)
            self.assertIn("compute_stencil", valid_text)
            self.assertIn("avg#inclusive#sum#time.duration", valid_text)
            self.assertIn("time.offset", valid_text)
            self.assertIn("__rec=ctx", valid_text)

            cmp_path = write_sample_caliper_file(tmp_path, valid=True, variant="compare")
            self.assertTrue(cmp_path.is_file())
            self.assertNotEqual(valid_path, cmp_path)
            cmp_text = cmp_path.read_text(encoding="utf-8")
            self.assertIn("mpi_halo_exchange", cmp_text)
            self.assertIn("0.950", cmp_text)

            bad_path = write_sample_caliper_file(tmp_path, valid=False)
            self.assertTrue(bad_path.is_file())
            self.assertEqual(bad_path.suffix, ".cali")
            self.assertNotEqual(valid_path, bad_path)
            bad_text = bad_path.read_text(encoding="utf-8")
            self.assertNotIn("mpi_halo_exchange", bad_text)
            self.assertTrue(len(bad_text.strip()) > 0)

    def test_verify_caliper_tab_populated_passes_with_regions_and_fails_when_empty(self) -> None:
        populated = _MockNode(
            "",
            "table",
            [
                _MockNode("main/mpi_halo_exchange", "table cell"),
                _MockNode("0", "table cell"),
                _MockNode("0.425000", "table cell"),
                _MockNode("main/compute_stencil", "table cell"),
                _MockNode("0", "table cell"),
                _MockNode("1.875000", "table cell"),
            ],
        )
        matched = verify_caliper_tab_populated(populated, ["mpi_halo_exchange", "compute_stencil"])
        self.assertGreaterEqual(len(matched), 2)
        self.assertTrue(any("mpi_halo_exchange" in m for m in matched))
        self.assertTrue(any("compute_stencil" in m for m in matched))

        empty = _MockNode("", "table", [])
        with self.assertRaises(AssertionError):
            verify_caliper_tab_populated(empty, ["mpi_halo_exchange", "compute_stencil"])

        partial = _MockNode("", "table", [_MockNode("main/mpi_halo_exchange", "table cell")])
        with self.assertRaises(AssertionError):
            verify_caliper_tab_populated(partial, ["mpi_halo_exchange", "compute_stencil"])

    def test_verify_caliper_compare_deltas_checks_regions_and_delta_percentages(self) -> None:
        cmp_table = _MockNode(
            "",
            "table",
            [
                _MockNode("main/mpi_halo_exchange", "table cell"),
                _MockNode("870.000", "table cell"),
                _MockNode("1920.000", "table cell"),
                _MockNode("+1050.000", "table cell"),
                _MockNode("+120.7%", "table cell"),
                _MockNode("main/compute_stencil", "table cell"),
                _MockNode("3770.000", "table cell"),
                _MockNode("4320.000", "table cell"),
                _MockNode("+550.000", "table cell"),
                _MockNode("+14.6%", "table cell"),
            ],
        )
        res = verify_caliper_compare_deltas(cmp_table, ["mpi_halo_exchange", "compute_stencil"])
        self.assertGreaterEqual(len(res["deltas"]), 2)
        self.assertIn("+120.7%", res["deltas"])

        no_deltas = _MockNode(
            "",
            "table",
            [_MockNode("main/mpi_halo_exchange", "table cell"), _MockNode("main/compute_stencil", "table cell")],
        )
        with self.assertRaises(AssertionError):
            verify_caliper_compare_deltas(no_deltas, ["mpi_halo_exchange", "compute_stencil"])

    def test_classify_docked_caliper_canvas_checks_usable_dimensions(self) -> None:
        ok = classify_docked_caliper_canvas(820, 180, min_width=240, min_height=80)
        self.assertEqual(ok["status"], "OK")
        self.assertTrue(ok["usable"])

        crushed = classify_docked_caliper_canvas(820, 42, min_width=240, min_height=80)
        self.assertEqual(crushed["status"], "CRUSHED")
        self.assertFalse(crushed["usable"])

        hidden = classify_docked_caliper_canvas(0, 0, min_width=240, min_height=80)
        self.assertEqual(hidden["status"], "HIDDEN")
        self.assertFalse(hidden["usable"])

    def test_verify_exported_caliper_csv_and_png_validate_outputs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-cali-exp-") as tmp:
            root = Path(tmp)
            csv_path = root / "export.csv"
            csv_path.write_text(
                "Region,Baseline (ms),Compare (ms)\n"
                "main/mpi_halo_exchange,425.0,950.0\n"
                "main/compute_stencil,1875.0,2150.0\n",
                encoding="utf-8",
            )
            ok_csv, msg_csv = verify_exported_caliper_csv(csv_path, ["mpi_halo_exchange", "compute_stencil"])
            self.assertTrue(ok_csv, msg_csv)

            bad_csv = root / "empty.csv"
            bad_csv.write_text("Region,Baseline (ms)\n", encoding="utf-8")
            ok_bad, _ = verify_exported_caliper_csv(bad_csv, ["mpi_halo_exchange"])
            self.assertFalse(ok_bad)

            png_path = root / "export.png"
            png_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
            ok_png, msg_png = verify_exported_png(png_path)
            self.assertTrue(ok_png, msg_png)

            bad_png = root / "not_a_png.png"
            bad_png.write_text("not png bytes", encoding="utf-8")
            ok_bad_png, _ = verify_exported_png(bad_png)
            self.assertFalse(ok_bad_png)

    def test_try_generate_live_caliper_capture_handles_missing_binary_gracefully(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-cali-live-") as tmp:
            res = try_generate_live_caliper_capture(
                Path(tmp) / "missing_matmul_bin",
                Path(tmp) / "out.cali",
            )
            self.assertFalse(res["ok"])
            self.assertIsNone(res["path"])
            self.assertIn("not found", res["reason"].lower())

    def test_verify_exported_svg_validates_vector_markup(self) -> None:
        """Accepts valid <svg>...</svg> files and rejects non-SVG or empty files."""
        with tempfile.TemporaryDirectory(prefix="gridlock-svg-offline-") as tmp:
            root = Path(tmp)
            good_svg = root / "chart.svg"
            good_svg.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400">'
                '<rect width="100" height="50"/></svg>\n',
                encoding="utf-8",
            )
            ok, msg = verify_exported_svg(good_svg)
            self.assertTrue(ok, msg)

            bad_svg = root / "not_svg.svg"
            bad_svg.write_text("<html><body>not svg</body></html>\n", encoding="utf-8")
            ok_bad, _ = verify_exported_svg(bad_svg)
            self.assertFalse(ok_bad)

            missing_ok, _ = verify_exported_svg(root / "missing.svg")
            self.assertFalse(missing_ok)

    def test_binary_has_qt_svg_parses_ldd_output(self) -> None:
        """Detects libQt6Svg linkage while ignoring unresolved entries."""
        self.assertTrue(
            binary_has_qt_svg(
                "/nonexistent/gridlock",
                ldd_output="\tlibQt6Svg.so.6 => /lib64/libQt6Svg.so.6 (0x001)\n",
            )
        )
        self.assertFalse(
            binary_has_qt_svg(
                "/nonexistent/gridlock",
                ldd_output="\tlibQt6Svg.so.6 => not found\n",
            )
        )
        self.assertFalse(
            binary_has_qt_svg(
                "/nonexistent/gridlock",
                ldd_output="\tlibQt6Widgets.so.6 => /lib64/libQt6Widgets.so.6 (0x001)\n",
            )
        )

    def test_find_caliper_inspector_span_cells_ignores_unrelated_tables(self) -> None:
        """Scopes Inspector hover lookup strictly to the right-pane span table."""
        unrelated_compare_table = _MockNode(
            "",
            "table",
            [
                _MockNode("main/mpi_halo_exchange", "table cell"),
                _MockNode("Inclusive", "table cell"),
                _MockNode("+12.0%", "table cell"),
            ],
        )
        metadata_table = _MockNode(
            "",
            "table",
            [
                _MockNode("Total Time", "table cell"),
                _MockNode("2380.0 ms", "table cell"),
            ],
        )
        empty_span_table = _MockNode("", "table", [])
        populated_span_table = _MockNode(
            "",
            "table",
            [
                _MockNode("Region", "table cell"),
                _MockNode("main/mpi_halo_exchange", "table cell"),
                _MockNode("Inclusive", "table cell"),
                _MockNode("425.00 ms", "table cell"),
                _MockNode("% of Total", "table cell"),
                _MockNode("18.5%", "table cell"),
            ],
        )

        # Build a mock CaliperProfilerView with Fit button + split pane:
        # left pane holds unrelated_compare_table, right pane holds metadata + span tables.
        def _build_mock_root(span_tbl: _MockNode) -> _MockNode:
            inspector_panel = _MockNode(
                "caliperProfInspectorPanel",
                "panel",
                [
                    _MockNode("Run Metadata", "label"),
                    metadata_table,
                    _MockNode("Selected Region", "label"),
                    span_tbl,
                ],
            )
            splitter = _MockNode(
                "",
                "split pane",
                [
                    _MockNode("viewStack", "panel", [unrelated_compare_table]),
                    inspector_panel,
                ],
            )
            toolbar = _MockNode("", "panel", [_MockNode("Fit", "push button")])
            prof_root = _MockNode("CaliperProfilerView", "panel", [toolbar, splitter])
            # Wire parent pointers like pyatspi nodes so _find_caliper_inspector works
            toolbar.parent = prof_root
            toolbar[0].parent = toolbar
            splitter.parent = prof_root
            return prof_root

        root_empty = _build_mock_root(empty_span_table)
        empty_cells = find_caliper_inspector_span_cells(root_empty)
        self.assertEqual(empty_cells, [])
        self.assertFalse(verify_inspector_hover_cells(empty_cells, ("mpi_halo_exchange", "compute_stencil")))

        root_pop = _build_mock_root(populated_span_table)
        pop_cells = find_caliper_inspector_span_cells(root_pop)
        self.assertIn("Inclusive", pop_cells)
        self.assertTrue(verify_inspector_hover_cells(pop_cells, ("mpi_halo_exchange", "compute_stencil")))


if __name__ == "__main__":
    unittest.main()
