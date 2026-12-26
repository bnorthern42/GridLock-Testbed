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
    classify_docked_caliper_canvas,
    try_generate_live_caliper_capture,
    verify_caliper_compare_deltas,
    verify_caliper_tab_populated,
    verify_exported_caliper_csv,
    verify_exported_png,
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


if __name__ == "__main__":
    unittest.main()
