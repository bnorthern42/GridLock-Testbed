# Assembly Base Targets (`asm/`)

Host-architecture assembly fixtures compiled with `-g -O0` for exercising GridLock's Registers/SIMD, Disassembly, and Stack Frame inspectors.

| Directory | Target | Architecture | Features & Checkpoints |
| :--- | :--- | :--- | :--- |
| `asm/x86_64/` | `asm_host_demo` (CMake) / `asm_x86_64_demo` (Bazel) | `x86_64` | AT&T syntax scalar GPRs (`%rax=257`), SSE2 (`%xmm0`), runtime-guarded AVX2 (`%ymm2`), labels `checkpoint_store_scalar`, `checkpoint_store_simd`, `checkpoint_store_avx2` |
| `asm/aarch64/` | `asm_host_demo` (CMake) / `asm_aarch64_demo` (Bazel) | `aarch64` | ARMv8-A GPRs, NEON 4x float32 (`v0.4s..v2.4s`), stack-frame checkpoints (`[sp, #16]`) |
| `asm/riscv64/` | `asm_rv64_stub` (build-gated) | `riscv64` | Minimal RV64 stack-frame stub; skipped on `x86_64` and `aarch64` hosts |

## Host-Arch Gating

Both `CMakeLists.txt` (`CMAKE_SYSTEM_PROCESSOR`) and Bazel (`target_compatible_with = ["@platforms//cpu:..."]`) automatically build the matching host-architecture target and skip cross-architecture targets without requiring cross-compilers.

## Build & Run

```bash
# Bazel (automatically selects host CPU)
CI=true bazel build //asm/...
./bazel-bin/asm/x86_64/asm_x86_64_demo

# Direct CMake build script
CI=true ./scripts/build_all.sh core
./build/bin/asm_host_demo
```
