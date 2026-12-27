#!/usr/bin/env python3
"""Offline unit tests for e2e/debugger/test_gui_gpu_backends.py (T-044).

Validates CUDA/HIP kernel fixture writers, ``rocminfo`` and Linux KFD sysfs
``gfx*`` target parsing (including RX 7700 XT ``gfx1101``), GPU toolchain
detection/skip reasons, and compiler command construction without a GPU.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.debugger.test_gui_gpu_backends import (  # noqa: E402
    build_hipcc_compile_cmd,
    build_nvcc_compile_cmd,
    decode_kfd_gfx_target_version,
    detect_gpu_toolchains,
    format_gpu_backends_report,
    parse_kfd_topology_gfx_targets,
    parse_rocminfo_gfx_targets,
    write_cuda_vector_add_fixture,
    write_hip_vector_add_fixture,
)


class TestGuiGpuBackendsOffline(unittest.TestCase):
    """Offline contract tests for CUDA and ROCm/HIP GPU backend helpers."""

    def test_write_cuda_and_hip_vector_add_fixtures(self) -> None:
        """Writes minimal .cu and .hip vector-add kernels with breakpoint lines."""
        with tempfile.TemporaryDirectory(prefix="gl_gpu_fix_") as td:
            root = Path(td)
            cu_path, cu_bp = write_cuda_vector_add_fixture(root)
            hip_path, hip_bp = write_hip_vector_add_fixture(root)

            self.assertTrue(cu_path.is_file())
            self.assertEqual(cu_path.suffix, ".cu")
            cu_lines = cu_path.read_text(encoding="utf-8").splitlines()
            self.assertIn("__global__", "\n".join(cu_lines))
            self.assertIn("cuda_runtime.h", "\n".join(cu_lines))
            self.assertGreater(cu_bp, 1)
            self.assertIn("GPU_BP_LINE", cu_lines[cu_bp - 1])

            self.assertTrue(hip_path.is_file())
            self.assertEqual(hip_path.suffix, ".hip")
            hip_lines = hip_path.read_text(encoding="utf-8").splitlines()
            self.assertIn("__global__", "\n".join(hip_lines))
            self.assertIn("hip/hip_runtime.h", "\n".join(hip_lines))
            self.assertGreater(hip_bp, 1)
            self.assertIn("GPU_BP_LINE", hip_lines[hip_bp - 1])

    def test_parse_rocminfo_gfx_targets_extracts_rdna3_and_other_gfx(self) -> None:
        """Extracts gfx1101 (RX 7700 XT) and other gfx* targets cleanly."""
        sample_rocminfo = (
            "*******\n"
            "Agent 1\n"
            "  Name:                    AMD Ryzen 7 7800X3D\n"
            "  Device Type:             CPU\n"
            "*******\n"
            "Agent 2\n"
            "  Name:                    gfx1101\n"
            "  Marketing Name:          AMD Radeon RX 7700 XT\n"
            "  Device Type:             GPU\n"
            "  ISA Info:\n"
            "    Name:                  amdgcn-amd-amdhsa--gfx1101\n"
            "*******\n"
            "Agent 3\n"
            "  Name:                    gfx1030\n"
            "  Device Type:             GPU\n"
        )
        targets = parse_rocminfo_gfx_targets(sample_rocminfo)
        self.assertEqual(targets, ["gfx1101", "gfx1030"])
        self.assertEqual(parse_rocminfo_gfx_targets("Agent 1\n  Device Type: CPU\n"), [])

    def test_decode_and_parse_kfd_topology_gfx_targets(self) -> None:
        """Decodes KFD gfx_target_version integers including 110001 -> gfx1101."""
        self.assertEqual(decode_kfd_gfx_target_version(110001), "gfx1101")
        self.assertEqual(decode_kfd_gfx_target_version(110000), "gfx1100")
        self.assertEqual(decode_kfd_gfx_target_version(100300), "gfx1030")
        self.assertEqual(decode_kfd_gfx_target_version(90010), "gfx90a")
        self.assertIsNone(decode_kfd_gfx_target_version(0))

        with tempfile.TemporaryDirectory(prefix="gl_kfd_topo_") as td:
            nodes = Path(td)
            (nodes / "0").mkdir()
            (nodes / "0" / "properties").write_text("cpu_cores_count 16\ngfx_target_version 0\n", encoding="utf-8")
            (nodes / "1").mkdir()
            (nodes / "1" / "properties").write_text("simd_count 54\ngfx_target_version 110001\n", encoding="utf-8")
            self.assertEqual(parse_kfd_topology_gfx_targets(nodes), ["gfx1101"])

    def test_detect_gpu_toolchains_reports_ready_and_exact_skip_reasons(self) -> None:
        """Returns clean skip reasons naming exact missing tools/GPUs."""
        none_res = detect_gpu_toolchains(
            which_fn=lambda _n: None,
            rocminfo_text="",
            kfd_nodes_dir=Path("/nonexistent/kfd/nodes"),
            nvidia_smi_out="",
        )
        self.assertFalse(none_res["rocm"]["ready"])
        self.assertIn("hipcc", none_res["rocm"]["skip_reason"])
        self.assertFalse(none_res["cuda"]["ready"])
        self.assertIn("nvcc", none_res["cuda"]["skip_reason"])

        # Present RX 7700 XT + hipcc + rocgdb + headers -> ready
        rocm_which = lambda name: f"/opt/rocm/bin/{name}" if name in ("hipcc", "rocgdb") else None
        rocm_ready = detect_gpu_toolchains(
            which_fn=rocm_which,
            rocminfo_text="  Name: gfx1101\n  Marketing Name: AMD Radeon RX 7700 XT\n",
            kfd_nodes_dir=Path("/nonexistent/kfd/nodes"),
            nvidia_smi_out="",
            rocgdb_ok=True,
            hip_headers_ok=True,
        )
        self.assertTrue(rocm_ready["rocm"]["ready"])
        self.assertEqual(rocm_ready["rocm"]["gfx_targets"], ["gfx1101"])
        self.assertEqual(rocm_ready["rocm"]["skip_reason"], "")

        # Present GPU + tools, but rocgdb unusable -> explicit skip naming rocgdb
        rocm_bad_gdb = detect_gpu_toolchains(
            which_fn=rocm_which,
            rocminfo_text="  Name: gfx1101\n",
            kfd_nodes_dir=Path("/nonexistent/kfd/nodes"),
            nvidia_smi_out="",
            rocgdb_ok=False,
            rocgdb_error="No working ROCgdb Python Version found",
            hip_headers_ok=True,
        )
        self.assertFalse(rocm_bad_gdb["rocm"]["ready"])
        self.assertIn("rocgdb", rocm_bad_gdb["rocm"]["skip_reason"].lower())

        # Present CUDA toolchain + NVIDIA GPU -> ready
        cuda_which = lambda name: f"/usr/local/cuda/bin/{name}" if name in ("nvcc", "cuda-gdb") else None
        cuda_ready = detect_gpu_toolchains(
            which_fn=cuda_which,
            rocminfo_text="",
            kfd_nodes_dir=Path("/nonexistent/kfd/nodes"),
            nvidia_smi_out="NVIDIA GeForce RTX 4080, 16384 MiB\n",
            cuda_gdb_ok=True,
        )
        self.assertTrue(cuda_ready["cuda"]["ready"])
        self.assertEqual(cuda_ready["cuda"]["skip_reason"], "")

    def test_compile_commands_use_detected_gfx_and_debug_flags(self) -> None:
        """Builds hipcc command with detected --offload-arch and nvcc with -g -G."""
        hip_cmd = build_hipcc_compile_cmd("/usr/bin/hipcc", Path("a.hip"), Path("a.out"), "gfx1101")
        self.assertIn("-g", hip_cmd)
        self.assertIn("-O0", hip_cmd)
        self.assertIn("--offload-arch=gfx1101", hip_cmd)
        self.assertNotIn("--offload-arch=gfx90a", hip_cmd)
        self.assertNotIn("--offload-arch=gfx942", hip_cmd)

        nvcc_cmd = build_nvcc_compile_cmd("/usr/local/cuda/bin/nvcc", Path("a.cu"), Path("a.out"))
        self.assertIn("-g", nvcc_cmd)
        self.assertIn("-G", nvcc_cmd)

    def test_format_gpu_backends_report_has_no_em_dashes(self) -> None:
        """Formats report table cleanly with zero Unicode em-dashes."""
        tbl = format_gpu_backends_report(
            [{"backend": "rocm", "target": "gfx1101", "status": "SKIP", "details": "hip headers missing"}]
        )
        self.assertIn("gfx1101", tbl)
        self.assertNotIn("\u2014", tbl)


if __name__ == "__main__":
    unittest.main()
