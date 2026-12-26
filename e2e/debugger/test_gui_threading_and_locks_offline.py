#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_threading_and_locks.py helpers."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from e2e.debugger.test_gui_threading_and_locks import (
    discover_pthread_library,
    parse_openmp_inspector_state,
    parse_os_threads_lock_warning,
    parse_unpacked_omp_variables,
    write_pthread_abba_fixture,
)


class TestGuiThreadingAndLocksOffline(unittest.TestCase):
    def test_discover_pthread_library_env_and_build_dirs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_pthread_disc_") as td:
            root = Path(td)
            env_so = root / "custom_pthread.so"
            env_so.write_bytes(b"\x7fELF")
            self.assertEqual(
                discover_pthread_library(env={"GRIDLOCK_PTHREAD_SO": str(env_so)}, gridlock_root=root / "none"),
                env_so.resolve(),
            )

            build_so = root / "bazel-bin" / "libgridlock_pthread.so"
            build_so.parent.mkdir(parents=True, exist_ok=True)
            build_so.write_bytes(b"\x7fELF")
            self.assertEqual(
                discover_pthread_library(env={}, gridlock_root=root),
                build_so.resolve(),
            )

            empty_root = root / "empty"
            empty_root.mkdir()
            with mock.patch("e2e.debugger.test_gui_threading_and_locks.STANDARD_PTHREAD_SYSTEM_PATHS", ()):
                self.assertIsNone(discover_pthread_library(env={}, gridlock_root=empty_root))

    def test_write_pthread_abba_fixture_generates_compilable_abba_c_source(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_abba_src_") as td:
            ws = Path(td)
            src_path = write_pthread_abba_fixture(ws)
            self.assertTrue(src_path.is_file())
            code = src_path.read_text(encoding="utf-8")
            self.assertIn("pthread_mutex_lock(&g_mtx_a)", code)
            self.assertIn("pthread_mutex_lock(&g_mtx_b)", code)
            self.assertIn("worker_ab", code)
            self.assertIn("worker_ba", code)
            self.assertIn("worker_contend", code)
            self.assertIn("pthread_abba_checkpoint", code)
            # Ensure A->B order precedes B->A order without deadlocking forever
            self.assertIn("g_phase1_done", code)

            gcc = "/usr/bin/gcc"
            if os.access(gcc, os.X_OK):
                out_bin = ws / "pthread_abba_probe"
                res = subprocess.run(
                    [gcc, "-g", "-O0", "-pthread", str(src_path), "-o", str(out_bin)],
                    capture_output=True,
                    text=True,
                    shell=False,
                    check=False,
                    timeout=15.0,
                )
                self.assertEqual(res.returncode, 0, f"gcc failed: {res.stderr}")
                run_res = subprocess.run(
                    [str(out_bin)],
                    capture_output=True,
                    text=True,
                    shell=False,
                    check=False,
                    timeout=10.0,
                )
                self.assertEqual(run_res.returncode, 0, f"fixture exited non-zero: {run_res.stderr}")
                self.assertIn("pthread_abba_probe: ok", run_res.stdout)

    def test_parse_openmp_inspector_state_and_unpacked_variables(self) -> None:
        tree_texts = [
            "Parallel Region: main._omp_fn.0",
            "Team #1 (Level 1)",
            "4 threads",
            "OMP Thread #0 [master] - main._omp_fn.0",
            "OMP 0 / TID 12345 (GDB #1)",
            "OMP Thread #1 - main._omp_fn.0",
            "OMP 1 / TID 12346 (GDB #2)",
            "OMP Thread #2 - main._omp_fn.0",
            "OMP Thread #3 - main._omp_fn.0",
        ]
        affinity_texts = [
            "OMP #0",
            "12345",
            "CPU 2",
            "NUMA 0",
            "0-7",
            "Unbound / Migrated",
            "OMP #1",
            "12346",
            "CPU 3",
            "NUMA 0",
            "0-7",
            "Pinned (1 core)",
        ]
        parsed = parse_openmp_inspector_state(tree_texts, affinity_texts)
        self.assertTrue(parsed["has_active_region"])
        self.assertGreaterEqual(parsed["worker_thread_count"], 2)
        self.assertTrue(parsed["has_affinity_cpu_info"])

        empty_parsed = parse_openmp_inspector_state(
            ["OpenMP Inspector: No OpenMP runtime detected in target"],
            ["No single-host /proc affinity samples captured yet"],
        )
        self.assertFalse(empty_parsed["has_active_region"])
        self.assertEqual(empty_parsed["worker_thread_count"], 0)
        self.assertFalse(empty_parsed["has_affinity_cpu_info"])

        good_vars = parse_unpacked_omp_variables(
            ["tid", "int", "1", "reduction_sum [shared]", "double", "4160", "task_total", "int", "0", "n", "int", "64"],
            expected_names=("reduction_sum", "task_total", "n"),
        )
        self.assertTrue(good_vars["all_expected_found"])
        self.assertEqual(good_vars["missing"], [])
        self.assertFalse(good_vars["only_opaque_omp_data"])

        opaque_vars = parse_unpacked_omp_variables(
            [".omp_data_i", "struct .omp_data_s.0 *", "0x7fffffffd100"],
            expected_names=("reduction_sum", "task_total", "n"),
        )
        self.assertFalse(opaque_vars["all_expected_found"])
        self.assertTrue(opaque_vars["only_opaque_omp_data"])

    def test_parse_os_threads_lock_warning_detects_abba_and_rejects_clean_state(self) -> None:
        detected = parse_os_threads_lock_warning(
            summary_text="4 threads | 2 locks | 1 alert(s)",
            banner_texts=[
                "LOCK-ORDER INVERSION WARNING (1 pattern(s))",
                "Lock-order inversion (AB-BA) on rank 0: 0x404080 <-> 0x4040c0 (T1001 vs T1002)",
            ],
            thread_cells=["1000", "0x7f01", "main", "0", "Running", "1001", "0x7f02", "worker_ab", "0", "Exited"],
            lock_cells=["Mutex", "0x404080", "-", "3", "1", "18.42", "18.42", "0", "Mutex", "0x4040c0", "-", "2", "0"],
        )
        self.assertTrue(detected["has_threads"])
        self.assertTrue(detected["has_mutex_rows"])
        self.assertTrue(detected["has_abba_warning"])
        self.assertGreaterEqual(detected["thread_count"], 2)
        self.assertGreaterEqual(detected["lock_count"], 2)

        clean = parse_os_threads_lock_warning(
            summary_text="1 threads | 0 locks",
            banner_texts=[],
            thread_cells=["1000", "0x7f01", "main", "0", "Running"],
            lock_cells=[],
        )
        self.assertTrue(clean["has_threads"])
        self.assertFalse(clean["has_mutex_rows"])
        self.assertFalse(clean["has_abba_warning"])


if __name__ == "__main__":
    unittest.main()
