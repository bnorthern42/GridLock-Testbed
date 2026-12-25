"""Offline unit tests for e2e/test_gui_backend_and_matrix.py (no live display required)."""

from __future__ import annotations

import stat
import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_backend_and_matrix import (  # noqa: E402
    build_parity_targets,
    detect_lldb_dap,
    discover_matrix_targets,
    format_matrix_parity_table,
    should_require_lldb_dap,
)


def _touch_exec(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class TestGuiBackendAndMatrixOffline(unittest.TestCase):
    """Verifies matrix discovery, LLDB-DAP detection, and parity table formatting offline."""

    def test_discover_matrix_targets_missing_and_populated(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-matrix-disc-") as tmp:
            root = Path(tmp)
            self.assertEqual(discover_matrix_targets(root), [])

            # Populate executables alongside non-executable logs
            _touch_exec(root / "build" / "matrix" / "ompi5-pmix" / "mpi_halo")
            (root / "build" / "matrix" / "ompi5-pmix" / "build.log").write_text("ok\n", encoding="utf-8")
            _touch_exec(root / "build" / "matrix" / "omp-libgomp" / "omp_parallel")
            (root / "build" / "matrix" / "omp-libgomp" / "run.log").write_text("ok\n", encoding="utf-8")
            _touch_exec(root / "build" / "matrix" / "ompi-ucx-local" / "mpi_halo")

            found = discover_matrix_targets(root)
            by_profile = {item["profile"]: item for item in found}
            self.assertEqual(
                set(by_profile.keys()),
                {"ompi5-pmix", "omp-libgomp", "ompi-ucx-local"},
            )
            self.assertEqual(by_profile["ompi5-pmix"]["target"], "build/matrix/ompi5-pmix/mpi_halo")
            self.assertEqual(by_profile["ompi5-pmix"]["extra_args"], ["--ranks", "2"])
            self.assertTrue(by_profile["ompi5-pmix"]["is_mpi"])

            self.assertEqual(by_profile["omp-libgomp"]["target"], "build/matrix/omp-libgomp/omp_parallel")
            self.assertEqual(by_profile["omp-libgomp"]["extra_args"], [])
            self.assertFalse(by_profile["omp-libgomp"]["is_mpi"])

    def test_detect_lldb_dap_prefers_lldb_dap_then_lldb_vscode_then_none(self) -> None:
        both = lambda name: f"/usr/bin/{name}" if name in ("lldb-dap", "lldb-vscode") else None
        self.assertEqual(detect_lldb_dap(both), "/usr/bin/lldb-dap")

        vscode_only = lambda name: "/usr/bin/lldb-vscode" if name == "lldb-vscode" else None
        self.assertEqual(detect_lldb_dap(vscode_only), "/usr/bin/lldb-vscode")

        none_avail = lambda _name: None
        self.assertIsNone(detect_lldb_dap(none_avail))

    def test_format_matrix_parity_table_renders_clean_summary(self) -> None:
        rows = [
            {
                "kind": "matrix",
                "name": "ompi5-pmix/mpi_halo",
                "backend": "gdb",
                "stopped": True,
                "disasm": "0x401200",
                "registers": 18,
                "orphans": 0,
                "status": "PASS",
            },
            {
                "kind": "matrix",
                "name": "mpich-hydra",
                "backend": "-",
                "stopped": False,
                "disasm": "-",
                "registers": 0,
                "orphans": 0,
                "status": "SKIP (not built)",
            },
            {
                "kind": "parity",
                "name": "build/bin/c17_demo",
                "backend": "lldb-dap",
                "stopped": True,
                "disasm": "0x401150",
                "registers": 16,
                "orphans": 0,
                "status": "PASS",
            },
        ]
        table = format_matrix_parity_table(rows)
        self.assertIn("kind", table)
        self.assertIn("backend", table)
        self.assertIn("ompi5-pmix/mpi_halo", table)
        self.assertIn("0x401200", table)
        self.assertIn("SKIP (not built)", table)
        self.assertIn("lldb-dap", table)
        self.assertEqual(len(table.splitlines()), 5)

    def test_should_require_lldb_dap_and_build_parity_targets(self) -> None:
        self.assertFalse(should_require_lldb_dap({}))
        self.assertFalse(should_require_lldb_dap({"GRIDLOCK_REQUIRE_LLDB_DAP": "0"}))
        self.assertTrue(should_require_lldb_dap({"GRIDLOCK_REQUIRE_LLDB_DAP": "1"}))
        self.assertTrue(should_require_lldb_dap({"GRIDLOCK_REQUIRE_LLDB_DAP": "true"}))

        with tempfile.TemporaryDirectory(prefix="gridlock-parity-targets-") as tmp:
            root = Path(tmp)
            _touch_exec(root / "build" / "bin" / "c17_demo")
            _touch_exec(root / "build" / "bin" / "cpp23_demo")
            _touch_exec(root / "build" / "bin" / "hpc_c_omp_parallel")
            specs = build_parity_targets(root)
            names = [s["name"] for s in specs]
            self.assertIn("c17_demo", names)
            self.assertIn("cpp23_demo", names)
            self.assertIn("hpc_c_omp_parallel", names)


if __name__ == "__main__":
    unittest.main()
