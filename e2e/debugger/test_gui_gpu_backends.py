#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for CUDA and ROCm/HIP GPU backends (T-044).

Covers:
  1. Unconditional editor/syntax checks on disposable ``.cu`` and ``.hip``
     vector-add kernel fixtures (asserting clean load and zero bogus ``clangd``
     C++ errors when no GPU SDK headers are installed).
  2. Hardware-gated ROCm/HIP (``hipcc`` + ``rocgdb``) kernel debugging with
     dynamic ``--offload-arch=<gfx>`` detection (e.g., RX 7700 XT ``gfx1101``).
  3. Hardware-gated CUDA (``nvcc`` + ``cuda-gdb``) kernel debugging.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
)
from e2e.debugger.backend_matrix_helpers import (  # noqa: E402
    _call_stack_non_empty,
    _read_call_stack_thread_labels,
)
from e2e.debugger.gpu_backends_helpers import (  # noqa: E402
    GPU_ORPHAN_COMMS,
    build_hipcc_compile_cmd,
    build_nvcc_compile_cmd,
    decode_kfd_gfx_target_version,
    detect_gpu_toolchains,
    format_gpu_backends_report,
    parse_kfd_topology_gfx_targets,
    parse_rocminfo_gfx_targets,
    snapshot_gpu_debugger_pids,
    write_cuda_vector_add_fixture,
    write_hip_vector_add_fixture,
)
from e2e.debugger.test_gui_hpc_execution import _stop_session_if_active  # noqa: E402
from e2e.plugins.test_gui_workspace_trust import write_trust_config  # noqa: E402
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)

__all__ = [
    "GPU_ORPHAN_COMMS",
    "TestGuiGpuBackendsLive",
    "build_hipcc_compile_cmd",
    "build_nvcc_compile_cmd",
    "decode_kfd_gfx_target_version",
    "detect_gpu_toolchains",
    "format_gpu_backends_report",
    "parse_kfd_topology_gfx_targets",
    "parse_rocminfo_gfx_targets",
    "snapshot_gpu_debugger_pids",
    "write_cuda_vector_add_fixture",
    "write_hip_vector_add_fixture",
]


def _write_gpu_backend_config(cfg_dir: Path, ws_dir: Path, engine: str) -> None:
    cfg_dir.mkdir(parents=True, exist_ok=True)
    ws_str = str(ws_dir.resolve()).replace("\\", "\\\\").replace('"', '\\"')
    (cfg_dir / "config.toml").write_text(
        "schema_version = 1\n\n"
        "[appearance]\n"
        'theme = "dark_teal"\n\n'
        "[debugger]\n"
        f'engine = "{engine}"\n\n'
        "[security]\n"
        f'trusted_workspaces = ["{ws_str}"]\n',
        encoding="utf-8",
    )


def _session_env_overrides() -> dict[str, str]:
    return {"QT_QPA_PLATFORM": "xcb"} if os.environ.get("DISPLAY") else {}


class TestGuiGpuBackendsLive(unittest.TestCase):
    """Unconditional .cu/.hip editor checks and hardware-gated ROCm/CUDA debugging."""

    gridlock_bin: str = ""

    @classmethod
    def setUpClass(cls) -> None:
        if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
            raise unittest.SkipTest("Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1")
        try:
            import pyatspi  # noqa: F401
        except Exception as exc:
            raise unittest.SkipTest(f"python3-pyatspi unavailable: {exc}") from exc
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        if not resolved:
            raise unittest.SkipTest("GridLock binary not found (set GRIDLOCK_BIN or build ../Gridlock)")
        cls.gridlock_bin = str(resolved)

    def _run_gpu_debugger_smoke(
        self,
        *,
        backend_label: str,
        engine: str,
        target_label: str,
        ws_dir: Path,
        cfg_dir: Path,
        binary_path: Path,
    ) -> None:
        before_pids = snapshot_gpu_debugger_pids()
        _write_gpu_backend_config(cfg_dir, ws_dir, engine)

        with mock.patch.dict(os.environ, _session_env_overrides(), clear=False):
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                target=binary_path,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=18.0,
            ) as session:
                try:
                    _assert_frame_responsive(session.frame)
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb, f"Main Toolbar missing for {backend_label}")
                    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                    if spin is not None:
                        set_spin_value(spin, 1)

                    bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                    bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                    bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                    self.assertIsNotNone(bp_edit, "Breakpoints symbol input missing")
                    self.assertIsNotNone(bp_add, "Breakpoints + Add button missing")
                    set_text(bp_edit, "vec_add_kernel")
                    invoke_action(bp_add, "Press")

                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                    self.assertIsNotNone(run_btn)
                    self.assertIsNotNone(step_over)
                    invoke_action(run_btn)

                    wait_for(
                        lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                        timeout=20.0,
                        interval=0.25,
                        description=f"{backend_label} ({engine}) paused inside vec_add_kernel",
                    )
                    thread_labels = _read_call_stack_thread_labels(session.frame)
                    rows = [
                        {
                            "backend": backend_label,
                            "target": target_label,
                            "status": "PASS",
                            "details": f"paused in kernel; threads/waves={len(thread_labels)}",
                        }
                    ]
                    print("\n" + format_gpu_backends_report(rows))
                finally:
                    _stop_session_if_active(session.frame)

        deadline = time.monotonic() + 3.0
        leftover: list[tuple[int, str]] = []
        while True:
            cur = snapshot_gpu_debugger_pids()
            leftover = [(pid, comm) for pid, comm in cur.items() if pid not in before_pids]
            if not leftover or time.monotonic() >= deadline:
                break
            time.sleep(0.15)
        self.assertEqual(leftover, [], f"Orphan {backend_label} PIDs left after stop: {leftover}")

    def test_01_cuda_and_hip_editor_open_and_clangd_isolation(self) -> None:
        """Unconditionally open .cu and .hip kernel fixtures and verify clean load
        with zero bogus clangd C++ errors on unsupported CUDA/HIP headers.
        """
        rows: list[dict[str, str]] = []
        with tempfile.TemporaryDirectory(prefix="gl_gpu_editor_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            write_trust_config(cfg, trusted_workspaces=[ws])

            cu_path, cu_bp = write_cuda_vector_add_fixture(ws)
            hip_path, hip_bp = write_hip_vector_add_fixture(ws)

            for kind, src_path, bp_line in (
                ("cuda_editor", cu_path, cu_bp),
                ("hip_editor", hip_path, hip_bp),
            ):
                with mock.patch.dict(os.environ, _session_env_overrides(), clear=False):
                    with GridLockSession(
                        gridlock_bin=self.gridlock_bin,
                        workspace=ws,
                        target=src_path,
                        extra_args=["--config-dir", str(cfg)],
                        timeout=15.0,
                    ) as session:
                        _assert_frame_responsive(session.frame)
                        wait_for(
                            lambda p=src_path: any(
                                p.name in _safe_node_name(t)
                                for t in find_all(session.frame, role="page tab", max_depth=10)
                            ),
                            timeout=6.0,
                            interval=0.15,
                            description=f"Editor tab opened for {src_path.name}",
                        )
                        # Wait briefly for any async LSP diagnostics and verify
                        # clangd does not emit bogus C++ errors on GPU headers
                        # when the corresponding GPU SDK is not installed.
                        time.sleep(1.0)
                        diag_tab = find_first(
                            session.frame,
                            role="page tab",
                            name_regex=r"^Code Diagnostics",
                            max_depth=10,
                        )
                        diag_tab_name = _safe_node_name(diag_tab) if diag_tab is not None else ""
                        if diag_tab is not None:
                            invoke_action(diag_tab)
                            time.sleep(0.2)
                        diag_cells = [
                            _safe_node_name(c).strip()
                            for role_name in ("tree table", "tree", "table")
                            for tbl in find_all(session.frame, role=role_name, max_depth=12)
                            if "showing" in get_state_names(tbl)
                            for c in find_all(tbl, role="table cell", max_depth=4)
                            if _safe_node_name(c).strip()
                        ]
                        sdk_present = (
                            detect_gpu_toolchains()["cuda"]["ready"]
                            if src_path.suffix == ".cu"
                            else detect_gpu_toolchains()["rocm"]["ready"]
                        )
                        if not sdk_present:
                            self.assertFalse(
                                "(" in diag_tab_name and not diag_tab_name.endswith("(0)"),
                                f"Bogus clangd diagnostics emitted on {src_path.name} without GPU SDK: "
                                f"tab={diag_tab_name!r}, cells={diag_cells[:16]}",
                            )
                        rows.append(
                            {
                                "backend": kind,
                                "target": src_path.name,
                                "status": "PASS",
                                "details": f"opened cleanly (bp_line={bp_line}, diag_tab={diag_tab_name!r})",
                            }
                        )
        print("\n" + format_gpu_backends_report(rows))

    def test_02_rocm_hip_rocgdb_kernel_debug_or_skip(self) -> None:
        """Compile and debug vec_add.hip with auto-detected --offload-arch=<gfx>
        (e.g. gfx1101 for RX 7700 XT) via rocgdb, or skipTest naming missing piece.
        """
        detected = detect_gpu_toolchains()["rocm"]
        gfx_list = detected["gfx_targets"]
        gfx_label = gfx_list[0] if gfx_list else "none"
        if not detected["ready"]:
            rows = [
                {
                    "backend": "rocm/rocgdb",
                    "target": gfx_label,
                    "status": "SKIP",
                    "details": detected["skip_reason"],
                }
            ]
            print("\n" + format_gpu_backends_report(rows))
            self.skipTest(
                f"ROCm GPU debugging skipped (detected gfx={gfx_label}): {detected['skip_reason']}"
            )

        with tempfile.TemporaryDirectory(prefix="gl_rocm_e2e_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            hip_src, _bp = write_hip_vector_add_fixture(ws)
            out_bin = ws / "vec_add_hip"
            cmd = build_hipcc_compile_cmd(str(detected["hipcc"]), hip_src, out_bin, gfx_label)
            comp = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                shell=False,
                timeout=45,
                check=False,
            )
            self.assertEqual(
                comp.returncode,
                0,
                f"hipcc --offload-arch={gfx_label} compile failed: {comp.stderr or comp.stdout}",
            )
            self._run_gpu_debugger_smoke(
                backend_label="rocm/rocgdb",
                engine="rocgdb",
                target_label=gfx_label,
                ws_dir=ws,
                cfg_dir=cfg,
                binary_path=out_bin,
            )

    def test_03_cuda_nvcc_cuda_gdb_kernel_debug_or_skip(self) -> None:
        """Compile and debug vec_add.cu with nvcc -g -G via cuda-gdb, or skipTest
        naming the exact missing CUDA piece.
        """
        detected = detect_gpu_toolchains()["cuda"]
        gpu_label = detected["gpus"][0][:14] if detected["gpus"] else "none"
        if not detected["ready"]:
            rows = [
                {
                    "backend": "cuda/cuda-gdb",
                    "target": gpu_label,
                    "status": "SKIP",
                    "details": detected["skip_reason"],
                }
            ]
            print("\n" + format_gpu_backends_report(rows))
            self.skipTest(f"CUDA GPU debugging skipped: {detected['skip_reason']}")

        with tempfile.TemporaryDirectory(prefix="gl_cuda_e2e_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            cu_src, _bp = write_cuda_vector_add_fixture(ws)
            out_bin = ws / "vec_add_cu"
            cmd = build_nvcc_compile_cmd(str(detected["nvcc"]), cu_src, out_bin)
            comp = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                shell=False,
                timeout=45,
                check=False,
            )
            self.assertEqual(
                comp.returncode,
                0,
                f"nvcc -g -G compile failed: {comp.stderr or comp.stdout}",
            )
            self._run_gpu_debugger_smoke(
                backend_label="cuda/cuda-gdb",
                engine="cuda-gdb",
                target_label=gpu_label,
                ws_dir=ws,
                cfg_dir=cfg,
                binary_path=out_bin,
            )


if __name__ == "__main__":
    unittest.main()
