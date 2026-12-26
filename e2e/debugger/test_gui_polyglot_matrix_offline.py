"""Offline unit tests for e2e/test_gui_polyglot_matrix.py (no live display
required).
"""

from __future__ import annotations

import stat
import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.debugger.test_gui_polyglot_matrix import (  # noqa: E402
    classify_target_args,
    discover_polyglot_targets,
    format_polyglot_report,
)


def _touch_exe(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class TestGuiPolyglotMatrixOffline(unittest.TestCase):
    """Validates polyglot binary discovery, MPI arg classification, and report
    formatting offline.
    """

    def test_discover_polyglot_targets_default_selects_one_per_language_and_skips_missing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-poly-default-") as tmp:
            root = Path(tmp)
            for name in (
                "c99_demo",
                "c17_demo",
                "cpp17_demo",
                "cpp23_demo",
                "fortran_demo",
                "asm_host_demo",
                "odin_demo",
                "zig_demo",
            ):
                _touch_exe(root / "build" / "bin" / name)
            _touch_exe(root / "rust" / "target" / "debug" / "rust_demo")

            targets = discover_polyglot_targets(root, full_matrix=False)
            langs = [t["language"] for t in targets]
            self.assertEqual(langs, ["c", "cpp", "fortran", "asm", "odin", "zig", "rust"])
            self.assertEqual(len(targets), 7)

            # Missing some languages must skip cleanly without crashing
            (root / "build" / "bin" / "odin_demo").unlink()
            (root / "build" / "bin" / "zig_demo").unlink()
            partial = discover_polyglot_targets(root, full_matrix=False)
            self.assertEqual([t["language"] for t in partial], ["c", "cpp", "fortran", "asm", "rust"])

    def test_discover_polyglot_targets_full_matrix_includes_all_binaries(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-poly-full-") as tmp:
            root = Path(tmp)
            names = [
                "c99_demo",
                "c17_demo",
                "cpp23_demo",
                "fortran_demo",
                "asm_host_demo",
                "hpc_c_mpi_halo",
                "hpc_cpp_omp_parallel",
                "rust_demo",
            ]
            for name in names:
                _touch_exe(root / "build" / "bin" / name)
            # Duplicate rust_demo in rust/target/debug should not be
            # double-counted
            _touch_exe(root / "rust" / "target" / "debug" / "rust_demo")

            full = discover_polyglot_targets(root, full_matrix=True)
            found_names = {Path(t["target"]).name for t in full}
            self.assertEqual(found_names, set(names))
            self.assertEqual(len(full), len(names))

    def test_classify_target_args_returns_mpi_ranks_for_mpi_and_hybrid_targets(self) -> None:
        self.assertEqual(classify_target_args("build/bin/hpc_c_mpi_halo"), ["--ranks", "2"])
        self.assertEqual(classify_target_args("build/bin/hpc_fortran_hybrid_stencil"), ["--ranks", "2"])
        self.assertEqual(classify_target_args("build/bin/hpc_rust_mpi_halo"), ["--ranks", "2"])
        self.assertEqual(classify_target_args("build/bin/c17_demo"), [])
        self.assertEqual(classify_target_args("build/bin/fortran_demo"), [])
        self.assertEqual(classify_target_args("build/bin/zig_demo"), [])

    def test_format_polyglot_report_formats_summary_table(self) -> None:
        rows = [
            {
                "language": "c",
                "target": "build/bin/c17_demo",
                "stopped": True,
                "disasm": "0x400503",
                "registers": 604,
                "status": "PASS",
            },
            {
                "language": "rust",
                "target": "build/bin/rust_demo",
                "stopped": True,
                "disasm": "0x7350",
                "registers": 604,
                "status": "PASS",
            },
        ]
        table = format_polyglot_report(rows)
        for col in ("language", "target", "stopped", "disasm", "registers", "status"):
            self.assertIn(col, table)
        self.assertIn("build/bin/c17_demo", table)
        self.assertIn("build/bin/rust_demo", table)


if __name__ == "__main__":
    unittest.main()
