# GridLock Feature Testbed (`gridlock-testbed`)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Standalone, reproducible polyglot and HPC fixture repository (designed as a local sibling repo to `../Gridlock`) that exercises every feature, menu, button, inspector, and workflow in **GridLock** (v0.18.0+).

All targets compile with debug symbols intact (`-g -O0` / debug profile) on Linux (`x86_64` and `aarch64`) without requiring root privileges. The repository is frozen at the `baseline-v1` Git tag so destructive IDE tests (staging, merge conflicts, refactoring, Fix All) can be cleanly reset at any time via `./scripts/reset_testbed.sh`.

## Quickstart (Bazel & Direct Scripts)

```bash
# Build and test all Bazel targets (C, C++, host ASM, refactor, OpenMP, pthreads, QA orchestrator)
CI=true bazel build //...
CI=true bazel test //...

# Run unified non-GUI repository guardrail validator
CI=true ./scripts/validate_repo.sh

# Run full polyglot build & 4-rank MPI smoke suite (includes Fortran, Odin, Zig, Rust, and MPI)
CI=true ./scripts/build_all.sh all
CI=true ./scripts/build_all.sh test

# Run the SQLite QA orchestrator and launch the local Web Dashboard (http://127.0.0.1:8080)
CI=true bazel run //qa:qa_runner -- --dry-run
bazel run //qa:web_dashboard
```

Optional toolchains (`c23`, `odin`, `zig`, `rustc`/`cargo`, `mpifort`, cross-arch assembly, and Caliper) are detected automatically and skipped gracefully if absent on a host machine.

To enable Caliper profiling hooks (when `caliper` is installed via `pkg-config`):

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug -DENABLE_CALIPER=ON
cmake --build build -j
```

## Language/Standard x HPC Support Matrix

Verified on `x86_64` Linux (GCC 16.2.1, Open MPI 5.0.9, Odin dev-2026-07, Zig 0.16.0, Rust 1.100.0):

| Language / Standard | Base Target | MPI (4-rank default) | OpenMP | Hybrid (MPI + Threads/OMP) | Pthreads / Native Threads | Caliper Hook |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **C99** (`c/c99/`) | `c99_demo` (PASS) | Covered by `hpc/c/` | Covered by `hpc/c/` | Covered by `hpc/c/` | Covered by `hpc/c/` | Covered by `hpc/c/` |
| **C11** (`c/c11/`) | `c11_demo` (PASS) | Covered by `hpc/c/` | Covered by `hpc/c/` | Covered by `hpc/c/` | Covered by `hpc/c/` | Covered by `hpc/c/` |
| **C17** (`c/c17/`) | `c17_demo`, `c17_diagnostics_demo`, `c17_conflict_demo` (PASS) | `hpc_c_mpi_halo` (PASS) | `hpc_c_omp_parallel` (PASS) | `hpc_c_hybrid_stencil` (PASS) | `hpc_c_pthreads` (PASS) | `hpc_c_caliper_matmul` (PASS) |
| **C23** (`c/c23/`) | `c23_demo` (PASS, build-gated) | Covered by `hpc/c/` | Covered by `hpc/c/` | Covered by `hpc/c/` | Covered by `hpc/c/` | Covered by `hpc/c/` |
| **C++11** (`cpp/cpp11/`) | `cpp11_demo` (PASS) | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` |
| **C++17** (`cpp/cpp17/`) | `cpp17_demo` (PASS) | `hpc_cpp_mpi_halo` (PASS) | `hpc_cpp_omp_parallel` (PASS) | `hpc_cpp_hybrid_stencil` (PASS) | `hpc_cpp_threads` (PASS) | `hpc_cpp_caliper_matmul` (PASS) |
| **C++20** (`cpp/cpp20/`) | `cpp20_demo` (PASS) | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` |
| **C++23** (`cpp/cpp23/`) | `cpp23_demo` (PASS) | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` | Covered by `hpc/cpp/` |
| **Fortran** (`fortran/`) | `fortran_demo` (PASS) | `hpc_fortran_mpi_halo` (PASS) | `hpc_fortran_omp_parallel` (PASS) | `hpc_fortran_hybrid_stencil` (PASS) | `hpc_fortran_pthreads` (PASS) | `hpc_fortran_caliper` (PASS) |
| **Assembly (`x86_64`)** | `asm_host_demo` (PASS) | N/A (host SIMD helper) | `hpc_asm_parallel` (PASS) | N/A | N/A | N/A |
| **Assembly (`aarch64`)** | `asm/aarch64/` (SKIPPED on `x86_64`) | N/A | `hpc/asm/simd_kernel_aarch64.s` (SKIPPED on `x86_64`) | N/A | N/A | N/A |
| **Assembly (`riscv64`)** | `asm/riscv64/rv64_stub.s` (SKIPPED on `x86_64`) | N/A | N/A | N/A | N/A | N/A |
| **Odin** (`odin/`) | `odin_demo` (PASS) | `hpc_odin_mpi_halo` (PASS) | N/A (uses native thread pool) | `hpc_odin_hybrid` (PASS) | `hpc_odin_threads` (PASS) | N/A (optional C-ABI hook) |
| **Zig** (`zig/`) | `zig_demo` (PASS) | `hpc_zig_mpi_halo` (PASS) | N/A (uses native thread pool) | `hpc_zig_hybrid` (PASS) | `hpc_zig_threads` (PASS) | N/A (optional C-ABI hook) |
| **Rust** (`rust/`) | `rust_demo` (PASS) | `hpc_rust_mpi_halo` (PASS) | N/A (uses native thread pool) | `hpc_rust_hybrid` (PASS) | `hpc_rust_threads` (PASS) | N/A (optional C-ABI hook) |

## Special Runtime Flags for Debugger & Fault Testing

- **MPI Halo Fixtures** (`hpc_{c,cpp,fortran,odin,zig,rust}_mpi_halo`):
  - `--deadlock`: triggers a deterministic ring `MPI_Ssend` stall across ranks.
  - `--mismatch`: triggers a divergent collective (`MPI_Bcast` on even ranks, `MPI_Barrier` on odd ranks).
  - `--nan`: injects a quiet `NaN` on rank 1 during halo exchange so `global_sum` becomes `NaN`.
- **Threads / Pthreads Fixtures** (`hpc_c_pthreads`, `hpc_cpp_threads`, `hpc_fortran_pthreads`, `hpc_odin_threads`, `hpc_zig_threads`, `hpc_rust_threads`):
  - `--deadlock`: triggers an AB/BA mutex lock-order deadlock between worker threads.
- **C++23 Catchpoints & Heap Churn** (`cpp23_demo`):
  - `--sigusr1`: raises `SIGUSR1` (handled by `handle_sigusr1`).
  - `--sigfpe`: enables floating-point traps and triggers `SIGFPE`.
  - `--throw`: throws and catches `std::runtime_error`.
  - `--heap-imbalance`: amplifies large-block allocations in `allocate_burst_large` for heap caller inspection.

## Runtime Matrix, GUI E2E & Git Conflict Reset

```bash
# Runtime & attach-path matrix (Open MPI 5.x PMIx, MPICH/Hydra, libgomp/libomp, UCX/OFI)
CI=true ./scripts/run_matrix.sh --dry-run
CI=true ./scripts/run_matrix.sh

# Headless Selenium AT-SPI GUI E2E harness (auto-detects ../Gridlock/bazel-bin/gridlock)
CI=true ./scripts/run_gui_e2e.sh --dry-run
CI=true ./scripts/run_gui_e2e.sh

# Trigger a real merge conflict in c/c17/conflict_demo.c and reset cleanly back to baseline-v1
git checkout main && git merge test/merge-conflict
./scripts/reset_testbed.sh
```

For manual Bazel MPI builds (pass host MPI flags):

```bash
CI=true bazel build //hpc/c:hpc_c_mpi_halo \
  $(for f in $(mpicc --showme:compile); do echo "--copt=$f"; done) \
  $(for f in $(mpicc --showme:link); do echo "--linkopt=$f"; done)
```

## Testing, Validation & Directory Guides

- **Non-GUI & CI Testing:** [docs/TESTING_NON_GUI.md](docs/TESTING_NON_GUI.md) (Bazel, `scripts/build_all.sh`, runtime matrix, headless Lua assertions, SQLite QA orchestrator, and `./scripts/validate_repo.sh`).
- **GUI & Interactive QA:** [docs/TESTING_GUI.md](docs/TESTING_GUI.md) (Selenium AT-SPI E2E, automatic failure screenshots, `bazel run //qa:web_dashboard` visual inspector, `CHECKLIST.md` + `TEST_CHECKPOINTS.md` walkthroughs, and Git Dock merge-conflict workflow).
- **QA Orchestrator & Web Dashboard:** [qa/README.md](qa/README.md) (`CI=true bazel test //qa:qa_orchestrator_test`, `CI=true bazel run //qa:qa_runner -- --dry-run`, `bazel run //qa:web_dashboard`).
- **Automation Scripts:** [scripts/README.md](scripts/README.md) (`build_all.sh`, `run_matrix.sh`, `run_gui_e2e.sh`, `validate_repo.sh`, `reset_testbed.sh`).
- **Subdirectory Guides:**
  - Base languages: [c/README.md](c/README.md), [cpp/README.md](cpp/README.md), [fortran/README.md](fortran/README.md), [asm/README.md](asm/README.md), [odin/README.md](odin/README.md), [zig/README.md](zig/README.md), [rust/README.md](rust/README.md)
  - HPC, Refactor & Tooling: [hpc/README.md](hpc/README.md), [refactor/README.md](refactor/README.md), [tools/rules/README.md](tools/rules/README.md), [.gridlock/README.md](.gridlock/README.md), [e2e/selenium_atspi/README.md](e2e/selenium_atspi/README.md)

## Companion QA Documents

- [CHECKLIST.md](CHECKLIST.md): Button-by-button and pane-by-pane GridLock QA pass/fail checklist.
- [TEST_CHECKPOINTS.md](TEST_CHECKPOINTS.md): Exact source anchor comments and expected variable values per target.
- `.gridlock/project.toml`, `.gridlock/eventpoints.toml`, `.gridlock/batch_smoke.lua`: GridLock project, EventPoints, and headless Lua fixtures.

## License

This repository is licensed under the **MIT License**. See [LICENSE](LICENSE) for the full license text.
