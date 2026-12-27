#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_attach_core_and_remote.py.

Verifies ptrace_scope parsing, broken-C fixture generation, compiler diagnostic
parsing, and .gridlock/settings.toml launch-config verification without display.
"""

from __future__ import annotations

import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.debugger.attach_core_remote_launch_cases import (  # noqa: E402
    discover_intel_mpi_target,
    find_hydra_pmi_proxy_pids,
    find_stale_psm3_shm_entries,
)
from e2e.debugger.test_gui_attach_core_and_remote import (  # noqa: E402
    allocate_ephemeral_loopback_port,
    BROKEN_C_ERROR_LINE,
    check_gdbserver_available,
    check_ptrace_allowed,
    parse_build_error_line,
    parse_proc_tracer_pid,
    validate_remote_toml_roundtrip,
    verify_launch_config_toml,
    write_attach_helper_c,
    write_broken_c_fixture,
    write_workspace_source_map_toml,
)


class AttachCoreAndRemoteOfflineTests(unittest.TestCase):
    def test_check_ptrace_allowed_parses_yama_scopes(self) -> None:
        ok0, reason0 = check_ptrace_allowed("0\n")
        self.assertTrue(ok0)
        self.assertIn("0", reason0)

        ok1, reason1 = check_ptrace_allowed("1\n")
        self.assertFalse(ok1)
        self.assertIn("ptrace_scope=1", reason1)

        ok2, reason2 = check_ptrace_allowed("2")
        self.assertFalse(ok2)
        self.assertIn("ptrace_scope=2", reason2)

        ok3, reason3 = check_ptrace_allowed("3\n")
        self.assertFalse(ok3)
        self.assertIn("ptrace_scope=3", reason3)

        ok_missing, reason_missing = check_ptrace_allowed(None)
        self.assertTrue(ok_missing)
        self.assertIn("absent", reason_missing.lower())

        ok_bad, reason_bad = check_ptrace_allowed("not_an_int")
        self.assertFalse(ok_bad)
        self.assertIn("unrecognized", reason_bad.lower())

    def test_write_broken_c_fixture_emits_deterministic_error_line(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_broken_c_") as td:
            c_path, err_line = write_broken_c_fixture(td)
            self.assertTrue(c_path.is_file())
            self.assertEqual(c_path.name, "broken_demo.c")
            lines = c_path.read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(lines), err_line)
            self.assertIn("undeclared_gridlock_symbol", lines[err_line - 1])

    def test_parse_build_error_line_extracts_file_and_line(self) -> None:
        gcc_out = (
            "[ 50%] Building C object CMakeFiles/broken_demo.dir/broken_demo.c.o\n"
            "/tmp/ws/broken_demo.c: In function 'main':\n"
            "/tmp/ws/broken_demo.c:7:12: error: 'undeclared_gridlock_symbol' undeclared (first use in this function)\n"
            "    7 |     return undeclared_gridlock_symbol;\n"
            "      |            ^~~~~~~~~~~~~~~~~~~~~~~~~~\n"
        )
        parsed = parse_build_error_line(gcc_out, "broken_demo.c")
        self.assertEqual(parsed, ("broken_demo.c", 7))

        clang_out = "broken_demo.c:12:5: error: use of undeclared identifier 'foo'\n"
        self.assertEqual(parse_build_error_line(clang_out, "broken_demo.c"), ("broken_demo.c", 12))

        self.assertIsNone(parse_build_error_line("Build succeeded with 0 errors\n", "broken_demo.c"))

    def test_write_workspace_source_map_toml_targets_workspace_toml(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_srcmap_") as td:
            root = Path(td).resolve()
            ws_dir = root / "ws"
            sidecar_dir = root / "sidecar_src"
            ws_dir.mkdir(parents=True)
            sidecar_dir.mkdir(parents=True)

            out = write_workspace_source_map_toml(ws_dir, "/opt/external_build", sidecar_dir)
            self.assertEqual(out, ws_dir / ".gridlock" / "workspace.toml")
            self.assertTrue(out.is_file())
            self.assertFalse((ws_dir / "config.toml").exists())

            parsed = tomllib.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(parsed.get("schema_version"), 1)
            self.assertEqual(
                parsed.get("debugger", {}).get("source_map", {}).get("/opt/external_build"),
                str(sidecar_dir.resolve()),
            )

    def test_verify_launch_config_toml_validates_camelcase_keys_and_env(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_launch_toml_") as td:
            settings = Path(td) / "settings.toml"
            settings.write_text(
                '[[launch_config]]\n'
                'name = "E2E Remote Profile"\n'
                'programArgs = "--mesh fine.msh"\n'
                'mpiRanks = 2\n'
                'enablePmpiQueueSidecar = true\n'
                '\n'
                '[launch_config.env]\n'
                'E2E_ENV_VAR = "hello_world"\n',
                encoding="utf-8",
            )
            self.assertEqual(BROKEN_C_ERROR_LINE, 8)
            self.assertTrue(
                verify_launch_config_toml(
                    settings,
                    "E2E Remote Profile",
                    expected_args="--mesh fine.msh",
                    expected_mpi_ranks=2,
                    expected_env={"E2E_ENV_VAR": "hello_world"},
                )
            )
            self.assertFalse(
                verify_launch_config_toml(settings, "E2E Remote Profile", expected_args="--wrong")
            )
            self.assertFalse(
                verify_launch_config_toml(settings, "E2E Remote Profile", expected_mpi_ranks=4)
            )
            self.assertFalse(
                verify_launch_config_toml(
                    settings, "E2E Remote Profile", expected_env={"E2E_ENV_VAR": "wrong"}
                )
            )
            self.assertFalse(verify_launch_config_toml(settings, "Missing Profile"))
            self.assertFalse(verify_launch_config_toml(Path(td) / "missing.toml", "E2E Remote Profile"))

            # Stale snake_case args/mpi_ranks keys must not pass canonical
            # camelCase validation
            legacy_settings = Path(td) / "legacy_settings.toml"
            legacy_settings.write_text(
                '[[launch_config]]\n'
                'name = "Legacy Profile"\n'
                'args = "--mesh fine.msh"\n'
                'mpi_ranks = 2\n',
                encoding="utf-8",
            )
            self.assertFalse(
                verify_launch_config_toml(
                    legacy_settings, "Legacy Profile", expected_args="--mesh fine.msh"
                )
            )
            self.assertFalse(
                verify_launch_config_toml(
                    legacy_settings, "Legacy Profile", expected_mpi_ranks=2
                )
            )

    def test_allocate_ephemeral_loopback_port_is_valid_unprivileged_port(self) -> None:
        port = allocate_ephemeral_loopback_port()
        self.assertIsInstance(port, int)
        self.assertGreaterEqual(port, 1024)
        self.assertLessEqual(port, 65535)

    def test_validate_remote_toml_roundtrip_and_reject_invalid(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_remote_toml_") as td:
            rtoml = Path(td) / "remote.toml"
            rtoml.write_text(
                'version = 1\n\n'
                '[target]\n'
                'endpoints = "127.0.0.1:43210"\n'
                'symbol_binary = "/tmp/demo_bin"\n'
                'gdb_binary = "gdb"\n'
                'protocol_mode = "remote"\n'
                'auto_connect = false\n',
                encoding="utf-8",
            )
            ok, msg = validate_remote_toml_roundtrip(
                rtoml,
                expected_endpoint="127.0.0.1:43210",
                expected_symbol_binary="/tmp/demo_bin",
            )
            self.assertTrue(ok, msg)

            bad_ep, _ = validate_remote_toml_roundtrip(rtoml, expected_endpoint="127.0.0.1:9999")
            self.assertFalse(bad_ep)

            bad_ver = Path(td) / "bad_ver.toml"
            bad_ver.write_text('version = 2\n[target]\nendpoints = "127.0.0.1:43210"\n', encoding="utf-8")
            ok_bad_ver, _ = validate_remote_toml_roundtrip(bad_ver, expected_endpoint="127.0.0.1:43210")
            self.assertFalse(ok_bad_ver)

            missing_ok, _ = validate_remote_toml_roundtrip(Path(td) / "missing.toml", expected_endpoint="127.0.0.1:43210")
            self.assertFalse(missing_ok)

    def test_check_gdbserver_available_and_parse_proc_tracer_pid(self) -> None:
        ok_found, info_found = check_gdbserver_available(which_fn=lambda name: "/usr/bin/gdbserver" if name == "gdbserver" else None)
        self.assertTrue(ok_found)
        self.assertEqual(info_found, "/usr/bin/gdbserver")

        ok_missing, info_missing = check_gdbserver_available(which_fn=lambda _name: None)
        self.assertFalse(ok_missing)
        self.assertIn("gdbserver", info_missing.lower())

        self.assertEqual(parse_proc_tracer_pid("Name:\tfoo\nTracerPid:\t0\nUid:\t1000\n"), 0)
        self.assertEqual(parse_proc_tracer_pid("Name:\tfoo\nTracerPid:\t42424\nUid:\t1000\n"), 42424)
        self.assertIsNone(parse_proc_tracer_pid("Name:\tfoo\n"))
        self.assertIsNone(parse_proc_tracer_pid(None))

    def test_write_attach_helper_c_contains_wait_loop(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_attach_c_") as td:
            src = write_attach_helper_c(Path(td))
            self.assertTrue(src.is_file())
            txt = src.read_text(encoding="utf-8")
            self.assertIn("attach_helper_wait_loop", txt)
            self.assertIn("sleep(", txt)

    def test_discover_intel_mpi_target_detects_missing_and_present(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_impi_disc_") as td:
            root = Path(td)
            # Missing build/matrix/intel-mpi
            bin_p, launcher, reason = discover_intel_mpi_target(
                root, env={}, which_fn=lambda _n: None
            )
            self.assertIsNone(bin_p)
            self.assertIsNone(launcher)
            self.assertIn("intel-mpi", reason.lower())

            # Present binary, missing launcher/toolchain
            impi_bin = root / "build" / "matrix" / "intel-mpi" / "mpi_halo"
            impi_bin.parent.mkdir(parents=True)
            impi_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            impi_bin.chmod(0o755)
            bin_p2, launcher2, reason2 = discover_intel_mpi_target(
                root, env={}, which_fn=lambda _n: None
            )
            self.assertEqual(bin_p2, impi_bin.resolve())
            self.assertIsNone(launcher2)
            self.assertIn("mpiexec.hydra", reason2.lower())

            # Both binary and launcher present
            fake_hydra = root / "mpiexec.hydra"
            fake_hydra.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_hydra.chmod(0o755)
            bin_p3, launcher3, reason3 = discover_intel_mpi_target(
                root,
                env={"INTEL_MPIRUN": str(fake_hydra)},
                which_fn=lambda _n: None,
            )
            self.assertEqual(bin_p3, impi_bin.resolve())
            self.assertEqual(launcher3, str(fake_hydra.resolve()))
            self.assertEqual(reason3, "")

    def test_find_hydra_pmi_proxy_pids_and_stale_psm3_shm_entries(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_impi_proc_") as td:
            root = Path(td)
            proc_dir = root / "proc"
            (proc_dir / "101").mkdir(parents=True)
            (proc_dir / "101" / "stat").write_text("101 (hydra_pmi_proxy) S 1 1 1 0\n", encoding="utf-8")
            (proc_dir / "102").mkdir(parents=True)
            (proc_dir / "102" / "stat").write_text("102 (hydra_pmi_proxy) Z 1 1 1 0\n", encoding="utf-8")
            (proc_dir / "103").mkdir(parents=True)
            (proc_dir / "103" / "stat").write_text("103 (sleep) S 1 1 1 0\n", encoding="utf-8")
            self.assertEqual(find_hydra_pmi_proxy_pids(proc_root=proc_dir), {101})

            shm_dir = root / "shm"
            shm_dir.mkdir(parents=True)
            (shm_dir / "psm3_shm.0001").write_bytes(b"\x00")
            (shm_dir / "psm3_shm.0002").write_bytes(b"\x00")
            (shm_dir / "unrelated_shm").write_bytes(b"\x00")
            self.assertEqual(
                find_stale_psm3_shm_entries(shm_dir=shm_dir),
                {"psm3_shm.0001", "psm3_shm.0002"},
            )


if __name__ == "__main__":
    unittest.main()
