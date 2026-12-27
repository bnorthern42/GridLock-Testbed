#!/usr/bin/env python3
"""Offline-testable helpers for CUDA and ROCm/HIP GPU backend E2E tests (T-044).

Provides disposable ``.cu`` / ``.hip`` vector-add kernel generators, ``rocminfo``
and Linux KFD sysfs ``gfx*`` auto-detection (including consumer RDNA 3 GPUs such
as RX 7700 XT ``gfx1101``), toolchain readiness probes, and compiler commands.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any


_GFX_TOKEN_RE = re.compile(r"\b(gfx[0-9a-f]{3,4})\b", re.IGNORECASE)

_KFD_GFX_VER_RE = re.compile(r"^\s*gfx_target_version\s+(\d+)\s*$", re.MULTILINE)

GPU_ORPHAN_COMMS: frozenset[str] = frozenset(
    {"rocgdb", "cuda-gdb", "gdb", "vec_add_hip", "vec_add_cu"}
)

_CUDA_VECTOR_ADD_SOURCE = """\
#include <cuda_runtime.h>
#include <stdio.h>

__global__ void vec_add_kernel(const float* a, const float* b, float* c, int n) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    if (idx < n) {
        c[idx] = a[idx] + b[idx]; /* GPU_BP_LINE */
    }
}

int main(void) {
    const int n = 32;
    const size_t bytes = (size_t)n * sizeof(float);
    float ha[32], hb[32], hc[32];
    for (int i = 0; i < n; ++i) {
        ha[i] = (float)i;
        hb[i] = (float)(i * 2);
        hc[i] = 0.0f;
    }
    float *da = NULL, *db = NULL, *dc = NULL;
    if (cudaMalloc(&da, bytes) != cudaSuccess ||
        cudaMalloc(&db, bytes) != cudaSuccess ||
        cudaMalloc(&dc, bytes) != cudaSuccess) {
        return 1;
    }
    cudaMemcpy(da, ha, bytes, cudaMemcpyHostToDevice);
    cudaMemcpy(db, hb, bytes, cudaMemcpyHostToDevice);
    vec_add_kernel<<<1, n>>>(da, db, dc, n);
    cudaDeviceSynchronize();
    cudaMemcpy(hc, dc, bytes, cudaMemcpyDeviceToHost);
    printf("cuda_vec_add hc[5]=%.1f\\n", hc[5]);
    cudaFree(da);
    cudaFree(db);
    cudaFree(dc);
    return 0;
}
"""

_HIP_VECTOR_ADD_SOURCE = """\
#include <hip/hip_runtime.h>
#include <stdio.h>

__global__ void vec_add_kernel(const float* a, const float* b, float* c, int n) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    if (idx < n) {
        c[idx] = a[idx] + b[idx]; /* GPU_BP_LINE */
    }
}

int main(void) {
    const int n = 32;
    const size_t bytes = (size_t)n * sizeof(float);
    float ha[32], hb[32], hc[32];
    for (int i = 0; i < n; ++i) {
        ha[i] = (float)i;
        hb[i] = (float)(i * 2);
        hc[i] = 0.0f;
    }
    float *da = NULL, *db = NULL, *dc = NULL;
    if (hipMalloc(&da, bytes) != hipSuccess ||
        hipMalloc(&db, bytes) != hipSuccess ||
        hipMalloc(&dc, bytes) != hipSuccess) {
        return 1;
    }
    hipMemcpy(da, ha, bytes, hipMemcpyHostToDevice);
    hipMemcpy(db, hb, bytes, hipMemcpyHostToDevice);
    hipLaunchKernelGGL(vec_add_kernel, dim3(1), dim3(n), 0, 0, da, db, dc, n);
    hipDeviceSynchronize();
    hipMemcpy(hc, dc, bytes, hipMemcpyDeviceToHost);
    printf("hip_vec_add hc[5]=%.1f\\n", hc[5]);
    hipFree(da);
    hipFree(db);
    hipFree(dc);
    return 0;
}
"""


def _find_marker_line(source: str, marker: str = "GPU_BP_LINE") -> int:
    for idx, line in enumerate(source.splitlines(), start=1):
        if marker in line:
            return idx
    raise ValueError(f"Marker '{marker}' not found in fixture source")


def write_cuda_vector_add_fixture(out_dir: str | Path) -> tuple[Path, int]:
    """Write a minimal disposable ``vec_add.cu`` kernel fixture inside ``out_dir``.

    Args:
        out_dir: Temporary directory for generated source.

    Returns:
        Tuple ``(source_path, breakpoint_line)``.
    """
    root = Path(out_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = root / "vec_add.cu"
    path.write_text(_CUDA_VECTOR_ADD_SOURCE, encoding="utf-8")
    return path, _find_marker_line(_CUDA_VECTOR_ADD_SOURCE)


def write_hip_vector_add_fixture(out_dir: str | Path) -> tuple[Path, int]:
    """Write a minimal disposable ``vec_add.hip`` kernel fixture inside ``out_dir``.

    Args:
        out_dir: Temporary directory for generated source.

    Returns:
        Tuple ``(source_path, breakpoint_line)``.
    """
    root = Path(out_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = root / "vec_add.hip"
    path.write_text(_HIP_VECTOR_ADD_SOURCE, encoding="utf-8")
    return path, _find_marker_line(_HIP_VECTOR_ADD_SOURCE)


def parse_rocminfo_gfx_targets(text: str) -> list[str]:
    """Extract unique ``gfx*`` GPU target identifiers from ``rocminfo`` output.

    Args:
        text: Captured stdout from ``rocminfo``.

    Returns:
        Ordered list of deduplicated lowercase ``gfx*`` target strings
        (e.g., ``["gfx1101"]`` for AMD Radeon RX 7700 XT).
    """
    seen: set[str] = set()
    targets: list[str] = []
    for match in _GFX_TOKEN_RE.finditer(text or ""):
        tok = match.group(1).lower()
        if tok not in seen:
            seen.add(tok)
            targets.append(tok)
    return targets


def decode_kfd_gfx_target_version(raw_value: int) -> str | None:
    """Decode Linux KFD ``gfx_target_version`` integer into a ``gfx*`` ISA name.

    Uses the standard Linux amdkfd encoding ``major * 10000 + minor * 100 + stepping``
    (e.g., ``110001`` -> ``"gfx1101"`` for RX 7700 XT, ``90010`` -> ``"gfx90a"``).

    Args:
        raw_value: Integer value from ``/sys/class/kfd/kfd/topology/nodes/*/properties``.

    Returns:
        Lowercase ``gfx*`` string, or ``None`` for CPU nodes (``0``).
    """
    val = int(raw_value)
    if val <= 0:
        return None
    major = val // 10000
    minor = (val // 100) % 100
    stepping = val % 100
    if major <= 0:
        return None
    return f"gfx{major}{minor:x}{stepping:x}"


def parse_kfd_topology_gfx_targets(
    kfd_nodes_dir: Path = Path("/sys/class/kfd/kfd/topology/nodes"),
) -> list[str]:
    """Read AMD GPU ``gfx*`` targets from Linux KFD sysfs topology nodes.

    Args:
        kfd_nodes_dir: Path to ``/sys/class/kfd/kfd/topology/nodes``.

    Returns:
        Deduplicated list of detected ``gfx*`` target strings.
    """
    if not kfd_nodes_dir.is_dir():
        return []
    seen: set[str] = set()
    targets: list[str] = []
    for node_dir in sorted(kfd_nodes_dir.iterdir()):
        props = node_dir / "properties"
        if not props.is_file():
            continue
        try:
            text = props.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = _KFD_GFX_VER_RE.search(text)
        if not match:
            continue
        gfx = decode_kfd_gfx_target_version(int(match.group(1)))
        if gfx and gfx not in seen:
            seen.add(gfx)
            targets.append(gfx)
    return targets


def _probe_debugger_runnable(binary: str) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            shell=False,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    low = combined.lower()
    if (
        proc.returncode != 0
        or "rocgdb execution failed" in low
        or "no working rocgdb python" in low
    ):
        first_line = combined.splitlines()[-1] if combined else f"rc={proc.returncode}"
        return False, first_line
    return True, combined.splitlines()[0] if combined else "ok"


def _hip_headers_available() -> bool:
    for inc in ("/opt/rocm/include/hip/hip_runtime.h", "/usr/include/hip/hip_runtime.h"):
        if Path(inc).is_file():
            return True
    return False


def detect_gpu_toolchains(
    *,
    which_fn: Callable[[str], str | None] | None = None,
    rocminfo_text: str | None = None,
    kfd_nodes_dir: Path = Path("/sys/class/kfd/kfd/topology/nodes"),
    nvidia_smi_out: str | None = None,
    rocgdb_ok: bool | None = None,
    rocgdb_error: str = "",
    hip_headers_ok: bool | None = None,
    cuda_gdb_ok: bool | None = None,
    cuda_gdb_error: str = "",
) -> dict[str, dict[str, Any]]:
    """Detect ROCm/HIP and CUDA toolchains and hardware GPUs cleanly.

    Args:
        which_fn: Optional ``shutil.which`` replacement for offline testing.
        rocminfo_text: Optional pre-captured ``rocminfo`` output.
        kfd_nodes_dir: Path to Linux KFD topology nodes directory.
        nvidia_smi_out: Optional pre-captured ``nvidia-smi -L`` output.
        rocgdb_ok: Optional override for ``rocgdb --version`` usability probe.
        rocgdb_error: Optional diagnostic message when ``rocgdb_ok`` is False.
        hip_headers_ok: Optional override for ``hip/hip_runtime.h`` availability.
        cuda_gdb_ok: Optional override for ``cuda-gdb --version`` usability probe.
        cuda_gdb_error: Optional diagnostic message when ``cuda_gdb_ok`` is False.

    Returns:
        Dictionary with ``"rocm"`` and ``"cuda"`` status dicts containing
        ``ready``, ``skip_reason``, ``gfx_targets`` / ``gpus``, and binary paths.
    """
    resolver = which_fn or shutil.which

    # --- ROCm / HIP ---
    hipcc_bin = resolver("hipcc")
    rocgdb_bin = resolver("rocgdb")
    if rocminfo_text is None:
        rocminfo_bin = resolver("rocminfo")
        if rocminfo_bin:
            p = subprocess.run(
                [rocminfo_bin],
                capture_output=True,
                text=True,
                shell=False,
                timeout=10,
                check=False,
            )
            rocminfo_text = p.stdout or ""
        else:
            rocminfo_text = ""

    gfx_targets = parse_rocminfo_gfx_targets(rocminfo_text)
    if not gfx_targets:
        gfx_targets = parse_kfd_topology_gfx_targets(kfd_nodes_dir)

    rocm_missing: list[str] = []
    if not hipcc_bin:
        rocm_missing.append("hipcc not found on PATH")
    if not rocgdb_bin:
        rocm_missing.append("rocgdb not found on PATH")
    if not gfx_targets:
        rocm_missing.append("no compatible ROCm GPU detected (rocminfo/KFD)")
    if hipcc_bin:
        hdrs_ok = _hip_headers_available() if hip_headers_ok is None else bool(hip_headers_ok)
        if not hdrs_ok:
            rocm_missing.append("hip/hip_runtime.h not installed (install rocm-hip-devel)")
    if rocgdb_bin:
        if rocgdb_ok is None:
            ok_rg, msg_rg = _probe_debugger_runnable(rocgdb_bin)
        else:
            ok_rg, msg_rg = bool(rocgdb_ok), rocgdb_error or "unusable"
        if not ok_rg:
            rocm_missing.append(f"rocgdb unusable ({msg_rg})")

    rocm_info: dict[str, Any] = {
        "ready": not rocm_missing,
        "hipcc": hipcc_bin,
        "rocgdb": rocgdb_bin,
        "gfx_targets": gfx_targets,
        "skip_reason": "; ".join(rocm_missing),
    }

    # --- CUDA ---
    nvcc_bin = resolver("nvcc")
    cuda_gdb_bin = resolver("cuda-gdb")
    if nvidia_smi_out is None:
        smi_bin = resolver("nvidia-smi")
        if smi_bin:
            p = subprocess.run(
                [smi_bin, "-L"],
                capture_output=True,
                text=True,
                shell=False,
                timeout=10,
                check=False,
            )
            nvidia_smi_out = p.stdout or ""
        else:
            nvidia_smi_out = ""
    nvidia_gpus = [ln.strip() for ln in (nvidia_smi_out or "").splitlines() if ln.strip()]

    cuda_missing: list[str] = []
    if not nvcc_bin:
        cuda_missing.append("nvcc not found on PATH")
    if not cuda_gdb_bin:
        cuda_missing.append("cuda-gdb not found on PATH")
    if not nvidia_gpus:
        cuda_missing.append("no NVIDIA GPU detected via nvidia-smi")
    if cuda_gdb_bin:
        if cuda_gdb_ok is None:
            ok_cg, msg_cg = _probe_debugger_runnable(cuda_gdb_bin)
        else:
            ok_cg, msg_cg = bool(cuda_gdb_ok), cuda_gdb_error or "unusable"
        if not ok_cg:
            cuda_missing.append(f"cuda-gdb unusable ({msg_cg})")

    cuda_info: dict[str, Any] = {
        "ready": not cuda_missing,
        "nvcc": nvcc_bin,
        "cuda_gdb": cuda_gdb_bin,
        "gpus": nvidia_gpus,
        "skip_reason": "; ".join(cuda_missing),
    }

    return {"rocm": rocm_info, "cuda": cuda_info}


def build_hipcc_compile_cmd(
    hipcc_bin: str,
    src_path: Path,
    out_path: Path,
    gfx_arch: str,
) -> list[str]:
    """Build a ``hipcc`` debug compile command targeting ``gfx_arch``.

    Args:
        hipcc_bin: Path to ``hipcc``.
        src_path: Path to ``.hip`` source file.
        out_path: Output binary path.
        gfx_arch: Auto-detected AMD GPU target (e.g., ``"gfx1101"``).

    Returns:
        Argv list suitable for ``subprocess.run(..., shell=False)``.
    """
    return [
        hipcc_bin,
        "-g",
        "-O0",
        f"--offload-arch={gfx_arch}",
        str(src_path),
        "-o",
        str(out_path),
    ]


def build_nvcc_compile_cmd(
    nvcc_bin: str,
    src_path: Path,
    out_path: Path,
) -> list[str]:
    """Build an ``nvcc`` debug compile command with host+device symbols (``-g -G``).

    Args:
        nvcc_bin: Path to ``nvcc``.
        src_path: Path to ``.cu`` source file.
        out_path: Output binary path.

    Returns:
        Argv list suitable for ``subprocess.run(..., shell=False)``.
    """
    return [nvcc_bin, "-g", "-G", str(src_path), "-o", str(out_path)]


def snapshot_gpu_debugger_pids(proc_root: Path = Path("/proc")) -> dict[int, str]:
    """Snapshot live non-zombie GPU debugger and target PIDs from ``/proc``."""
    found: dict[int, str] = {}
    if not proc_root.is_dir():
        return found
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat_txt = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lp = stat_txt.find("(")
        rp = stat_txt.rfind(")")
        if lp < 0 or rp <= lp:
            continue
        comm = stat_txt[lp + 1 : rp]
        rest = stat_txt[rp + 2 :].split()
        state = rest[0] if rest else ""
        if state != "Z" and comm in GPU_ORPHAN_COMMS:
            found[int(entry.name)] = comm
    return found


def format_gpu_backends_report(rows: Sequence[dict[str, str]]) -> str:
    """Format a compact ASCII summary table for GPU backend tests."""
    header = (
        f"{'Backend':<14} | {'Target':<14} | {'Status':<6} | Details\n"
        + "-" * 14
        + "-+-"
        + "-" * 14
        + "-+-"
        + "-" * 6
        + "-+-"
        + "-" * 42
    )
    lines = [header]
    for row in rows:
        lines.append(
            f"{row.get('backend', ''):<14} | {row.get('target', ''):<14} | "
            f"{row.get('status', ''):<6} | {row.get('details', '')}"
        )
    return "\n".join(lines)
