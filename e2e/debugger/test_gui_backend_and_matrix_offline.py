"""Offline unit tests for e2e/test_gui_backend_and_matrix.py (no live display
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

from e2e.debugger.test_gui_backend_and_matrix import (  # noqa: E402
    assert_expected_debugger_backend,
    assert_pc_changed,
    build_parity_targets,
    count_live_threads_from_labels,
    detect_lldb_dap,
    discover_matrix_targets,
    extract_pc_from_register_cells,
    find_descendant_process_comms,
    format_matrix_parity_table,
    resolve_required_lldb_dap,
    should_require_lldb_dap,
    verify_cpp23_stl_inspection,
    write_backend_config,
)


def _touch_exec(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class TestGuiBackendAndMatrixOffline(unittest.TestCase):
    """Verifies matrix discovery, LLDB-DAP detection, and parity table formatting
    offline.
    """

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
            by_name = {s["name"]: s for s in specs}
            self.assertTrue(by_name["hpc_c_omp_parallel"]["check_threads"])
            self.assertEqual(by_name["hpc_c_omp_parallel"]["breakpoint"], "main._omp_fn.0")
            self.assertTrue(by_name["cpp23_demo"]["check_stl_vars"])
            self.assertEqual(by_name["cpp23_demo"]["breakpoint"], "GridField<double>::sum")

    def test_write_backend_config_emits_schema_v1_and_debugger_conf_without_init_lua(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-cfg-v1-") as tmp:
            cfg_dir = Path(tmp) / "cfg"
            ws_dir = Path(tmp) / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            paths = write_backend_config(
                cfg_dir,
                "lldb-dap",
                dap_adapter_path="/usr/bin/lldb-dap",
                default_ranks=1,
                workspace_dir=ws_dir,
            )
            self.assertFalse((cfg_dir / "init.lua").exists(), "Must not rely on init.lua")
            cfg_toml = paths["config_toml"].read_text(encoding="utf-8")
            self.assertIn("schema_version = 1", cfg_toml)
            self.assertIn("[debugger]", cfg_toml)
            self.assertIn('dap_adapter_path = "/usr/bin/lldb-dap"', cfg_toml)
            self.assertIn('engine = "lldb-dap"', cfg_toml)

            dbg_conf = paths["debugger_conf"].read_text(encoding="utf-8")
            self.assertIn("[debugger]", dbg_conf)
            self.assertIn("engine=lldb-dap", dbg_conf)

            ws_toml = paths["workspace_toml"].read_text(encoding="utf-8")
            self.assertIn("[debugger]", ws_toml)
            self.assertIn('engine = "lldb-dap"', ws_toml)

    def test_find_descendant_process_comms_and_assert_expected_debugger_backend(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-fake-proc-") as tmp:
            proc_root = Path(tmp)
            # Fake process tree: 100 (gridlock) -> 200 (lldb-dap) -> 201
            # (c17_demo), plus unrelated 999 (gdb)
            entries = [
                (100, "gridlock", "S", 1),
                (200, "lldb-dap", "S", 100),
                (201, "c17_demo", "t", 200),
                (202, "clangd.main", "S", 100),
                (203, "gdb", "Z", 100),  # zombie must be ignored
                (999, "gdb", "S", 1),  # unrelated parent must be ignored
            ]
            for pid, comm, state, ppid in entries:
                pdir = proc_root / str(pid)
                pdir.mkdir(parents=True, exist_ok=True)
                (pdir / "stat").write_text(f"{pid} ({comm}) {state} {ppid} 1 1 0 -1\n", encoding="utf-8")

            descs = find_descendant_process_comms(100, proc_root=proc_root)
            self.assertIn((200, "lldb-dap"), descs)
            self.assertIn((201, "c17_demo"), descs)
            self.assertNotIn((203, "gdb"), descs)
            self.assertNotIn((999, "gdb"), descs)

            matched = assert_expected_debugger_backend(descs, "lldb-dap")
            self.assertEqual(matched, [(200, "lldb-dap")])

            # Must fail loudly on silent fallback to gdb when lldb-dap was
            # requested
            with self.assertRaises(AssertionError):
                assert_expected_debugger_backend([(300, "gdb"), (301, "c17_demo")], "lldb-dap")
            with self.assertRaises(AssertionError):
                assert_expected_debugger_backend([(300, "clangd.main")], "lldb-dap")
            with self.assertRaises(AssertionError):
                assert_expected_debugger_backend([(200, "lldb-dap")], "gdb")

            # lldb-vscode alias is accepted for lldb-dap
            self.assertEqual(
                assert_expected_debugger_backend([(400, "lldb-vscode")], "lldb-dap"),
                [(400, "lldb-vscode")],
            )

    def test_extract_pc_and_assert_pc_changed(self) -> None:
        cells = ["rax", "0x0000000000000001", "rip", "0x0000000000400a69", "rsp", "0x7fffffff9ee0"]
        self.assertEqual(extract_pc_from_register_cells(cells), "0x0000000000400a69")

        before_int, after_int = assert_pc_changed("0x0000000000400a69", "0x0000000000400a6d", "c17_demo")
        self.assertNotEqual(before_int, after_int)
        with self.assertRaises(AssertionError):
            assert_pc_changed("0x400a69", "0x0000000000400a69", "unchanged")
        with self.assertRaises(AssertionError):
            assert_pc_changed(None, "0x400a6d", "missing-before")

    def test_count_live_threads_and_verify_cpp23_stl_inspection(self) -> None:
        labels = [
            "Thread #1 [hpc_c_omp_paral] (stopped)",
            "Thread #2 [hpc_c_omp_paral] (stopped)",
            "Thread #3 [hpc_c_omp_paral] (stopped)",
            "Thread #4 [hpc_c_omp_paral] (stopped)",
        ]
        self.assertEqual(count_live_threads_from_labels(labels), 4)
        self.assertEqual(count_live_threads_from_labels(["Thread #1 [idle]"]), 0)

        var_cells = ["this", "0x7fffffff9dd0", "const GridField<double> * const", "total", "0", "double"]
        watch_cells = ["-", "-", "16", "-", "16"]
        ok, detail = verify_cpp23_stl_inspection(var_cells, watch_cells)
        self.assertTrue(ok, detail)

        bad_ok, _ = verify_cpp23_stl_inspection(["argc", "1", "int"], ["-", "-"])
        self.assertFalse(bad_ok)

    def test_resolve_required_lldb_dap_fails_when_required_and_absent(self) -> None:
        none_which = lambda _name: None
        bin_path, err = resolve_required_lldb_dap(which_fn=none_which, env={"GRIDLOCK_REQUIRE_LLDB_DAP": "1"})
        self.assertIsNone(bin_path)
        self.assertIsNotNone(err)
        self.assertIn("GRIDLOCK_REQUIRE_LLDB_DAP", err or "")

        bin_path_opt, err_opt = resolve_required_lldb_dap(which_fn=none_which, env={})
        self.assertIsNone(bin_path_opt)
        self.assertIsNone(err_opt)

        found_which = lambda name: "/usr/bin/lldb-dap" if name == "lldb-dap" else None
        bin_path_ok, err_ok = resolve_required_lldb_dap(which_fn=found_which, env={"GRIDLOCK_REQUIRE_LLDB_DAP": "1"})
        self.assertEqual(bin_path_ok, "/usr/bin/lldb-dap")
        self.assertIsNone(err_ok)


if __name__ == "__main__":
    unittest.main()
