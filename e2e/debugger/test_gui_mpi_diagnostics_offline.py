#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_mpi_diagnostics.py helpers."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from e2e.debugger.test_gui_mpi_diagnostics import (
    detect_fp_nan_inf_marker,
    discover_pmpi_library,
    format_mpi_subview_checklist,
    MPI_DIAGNOSTICS_SUBVIEWS,
    write_pmpi_rich_mpi_fixture,
)


class TestGuiMpiDiagnosticsOffline(unittest.TestCase):
    """Verify PMPI library discovery, 6-subview checklist formatter, NaN/Inf
    parser, and fixture generator.
    """

    def test_discover_pmpi_library_env_and_build_dirs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_pmpi_disc_") as td:
            root = Path(td)
            self.assertIsNone(discover_pmpi_library(gridlock_root=root, env={}))

            meson_so = root / "build-meson" / "libgridlock_pmpi.so"
            meson_so.parent.mkdir(parents=True, exist_ok=True)
            meson_so.write_bytes(b"\x7fELFpmpi")
            found = discover_pmpi_library(gridlock_root=root, env={})
            self.assertEqual(found, meson_so.resolve())

            env_so = root / "custom" / "libgridlock_pmpi.so"
            env_so.parent.mkdir(parents=True, exist_ok=True)
            env_so.write_bytes(b"\x7fELFoverride")
            found_env = discover_pmpi_library(
                gridlock_root=root,
                env={"GRIDLOCK_PMPI_SO": str(env_so)},
            )
            self.assertEqual(found_env, env_so.resolve())

    def test_six_subview_checklist_formatter(self) -> None:
        self.assertEqual(len(MPI_DIAGNOSTICS_SUBVIEWS), 6)
        self.assertEqual(
            MPI_DIAGNOSTICS_SUBVIEWS,
            (
                "Deadlock",
                "Network Log",
                "Collectives",
                "Message Queues",
                "RMA & Requests",
                "Deterministic Replay",
            ),
        )
        results = {
            name: {"populated": True, "details": f"{name} ok", "status": "PASS"}
            for name in MPI_DIAGNOSTICS_SUBVIEWS
        }
        table = format_mpi_subview_checklist(results)
        for name in MPI_DIAGNOSTICS_SUBVIEWS:
            self.assertIn(name, table)
        self.assertIn("PASS", table)

    def test_detect_fp_nan_inf_marker(self) -> None:
        self.assertTrue(detect_fp_nan_inf_marker("nan"))
        self.assertTrue(detect_fp_nan_inf_marker("-nan(0x8000000000000)"))
        self.assertTrue(detect_fp_nan_inf_marker("inf"))
        self.assertTrue(detect_fp_nan_inf_marker("-inf"))
        self.assertTrue(detect_fp_nan_inf_marker("FP Diagnostic [NaN]: Non-finite value"))
        self.assertFalse(detect_fp_nan_inf_marker("3.14159"))
        self.assertFalse(detect_fp_nan_inf_marker("-"))
        self.assertFalse(detect_fp_nan_inf_marker("info_struct"))
        self.assertFalse(detect_fp_nan_inf_marker("finance_val = 12.0"))

    def test_write_pmpi_rich_mpi_fixture_contains_all_mpi_primitives(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_pmpi_src_") as td:
            src = write_pmpi_rich_mpi_fixture(td)
            self.assertTrue(src.is_file())
            txt = src.read_text(encoding="utf-8")
            for token in (
                "MPI_Cart_create",
                "MPI_Win_create",
                "MPI_Win_fence",
                "MPI_Put",
                "MPI_Send_init",
                "MPI_Isend",
                "MPI_Irecv",
                "MPI_ANY_SOURCE",
                "MPI_Barrier",
                "NAN",
                "INFINITY",
            ):
                self.assertIn(token, txt)


if __name__ == "__main__":
    unittest.main()
