# GridLock Feature Testbed (`gridlock-testbed`)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Standalone, reproducible polyglot and HPC validation repository designed to exercise every feature, menu, button, inspector, and workflow in **GridLock** (v0.18.0+).

All targets compile with debug symbols intact (`-g -O0` / debug profile) on Linux (`x86_64` and `aarch64`) without requiring root privileges. The repository is frozen at the `baseline-v1` Git tag so destructive IDE tests (staging, merge conflicts, refactoring, Fix All) can be cleanly reset at any time.

## Quickstart

```bash
# Build all available core and optional targets (Debug, -g -O0)
make all

# Run smoke tests for every built serial and 4-rank MPI target
make test

# Build only CMake core targets (C, C++, Fortran, host ASM, refactor, C/C++/Fortran HPC)
make core

# Build only optional toolchains (Odin, Zig, Rust)
make optional

# Clean all build artifacts
make clean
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

### Skipped Optional Targets on Current Host (`x86_64`)
- `asm/aarch64/` and `hpc/asm/simd_kernel_aarch64.s`: build-gated for `aarch64` hosts (no cross-compiler required).
- `asm/riscv64/rv64_stub.s`: build-gated for `riscv64` hosts.
- Note on Odin + OpenMPI: if Odin is installed via Nix while OpenMPI is installed in `/usr/lib64`, `scripts/build_all.sh` sets `LD_LIBRARY_PATH` to include `/usr/lib64` when running `hpc_odin_mpi_halo` and `hpc_odin_hybrid`.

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

## Git Workbench, Merge Conflict & Ignored-File Testing

1. **Trigger a real merge conflict in the Git Dock:**
   ```bash
   git checkout main
   git merge test/merge-conflict
   ```
   This creates a deterministic conflict in `c/c17/conflict_demo.c` between `CONFLICT_REGION_START` and `CONFLICT_REGION_END`.

2. **Test untracked vs ignored files:**
   Create `scratch_ignored.txt` (listed in `.gitignore`) alongside an untracked file such as `scratch_untracked.txt` to verify that the Git Dock hides ignored files while displaying untracked ones.

3. **Reset cleanly back to `baseline-v1`:**
   ```bash
   ./scripts/reset_testbed.sh
   # or
   make reset
   ```
   This aborts any active merge, resets `main` hard to `baseline-v1`, removes untracked non-ignored files, and preserves the `test/merge-conflict` branch.

## Bazel Build (Optional)

An additive Bazel (Bzlmod) build system is provided alongside CMake/Makefile for C, C++, host-architecture assembly, refactor, and HPC (OpenMP, pthreads, Caliper-optional, and manual MPI) targets with debug symbols (`-g -O0`, `--strip=never`) enabled by default in `.bazelrc`:

```bash
# Build all non-manual Bazel targets (host-arch assembly is selected automatically)
bazel build //...

# Or use the convenience Makefile wrappers (gracefully skipped if Bazel is absent)
make bazel-build
make bazel-test
```

MPI targets (`//hpc/c:hpc_c_mpi_halo`, `//hpc/c:hpc_c_hybrid_stencil`, `//hpc/cpp:hpc_cpp_mpi_halo`, `//hpc/cpp:hpc_cpp_hybrid_stencil`) are tagged `manual` so `bazel build //...` stays portable across distros. Pass your host MPI flags to build them:

```bash
bazel build //hpc/c:hpc_c_mpi_halo \
  $(for f in $(mpicc --showme:compile); do echo "--copt=$f"; done) \
  $(for f in $(mpicc --showme:link); do echo "--linkopt=$f"; done)
```

## Runtime & Attach-Path Matrix

Use `scripts/run_matrix.sh` (or `make matrix` / `make matrix-dry-run`) to validate GridLock's MPI attach paths, OpenMP runtimes, and transport backends in isolated `build/matrix/<profile>/` directories without touching `build/bin/`:

| Tier | Scope | Profiles / Toolchains | Purpose |
| :--- | :--- | :--- | :--- |
| **Tier 1 (Local / CI)** | Single-node Linux dev & CI | Open MPI 5.x (`ompi5-pmix`, PMIx), MPICH/Hydra (`mpich-hydra`, MPIR), GNU `libgomp` (`omp-libgomp`), LLVM `libomp` (`omp-libomp`, OMPD), UCX/OFI local transport profiles (`ompi-ucx-local`, `ompi-ofi-local`, `mpich-ofi-local`, `mpich-ucx-local`) | Verifies PMIx vs MPIR attach, `libgomp` fallback vs LLVM OMPD, and local shared-memory/TCP transport behavior |
| **Tier 2 (Cluster / Optional)** | Multi-node / vendor stacks | Open MPI 4.x (`ompi4-mpir`, legacy `MPIR_proctable`), Intel MPI (`intel-mpi`) + Intel OneAPI `libiomp` (`omp-libiomp`), Slurm `srun` | Auto-skipped when unavailable on single-node hosts; exercises legacy MPIR and cluster launchers where installed |
| **Tier 3 (Future Work: GPU-Aware MPI)** | Planned GPU validation | Open MPI or MPICH over UCX with CUDA | Deferred until GPU test hardware is available; will cover GPU buffer registration, device-pointer hangs, and CUDA-aware collectives |

```bash
# Inspect detected host profiles (READY vs SKIP) without compiling or running
CI=true make matrix-dry-run

# Build and run all available matrix profiles with bounded per-run timeouts
CI=true make matrix

# Run a single profile or attach GridLock headless batch assertions
./scripts/run_matrix.sh --profile ompi5-pmix --timeout 30
./scripts/run_matrix.sh --profile omp-libomp --gridlock /path/to/gridlock

# Run headless Lua batch assertions directly
GRIDLOCK_EXPECT_RANKS=4 GRIDLOCK_EXPECT_OMP_THREADS=2 \
  gridlock --batch-script .gridlock/batch_smoke.lua
```

## Headless GUI E2E Testing (Selenium AT-SPI)

A black-box Qt6 Widgets GUI E2E harness lives under `e2e/selenium_atspi/` and drives an unmodified `gridlock` binary via Linux AT-SPI2 (`ACCESSIBILITY_ID` / Qt `objectName`) inside a virtual `kwin_wayland` session using `selenium-webdriver-at-spi`:

```bash
# Run offline selector/path contract tests and print host readiness (READY vs SKIP)
CI=true make gui-e2e-dry-run

# Run live headless GUI E2E tests (gracefully skips live GUI if prerequisites are missing)
CI=true make gui-e2e

# Launch explicitly against a GridLock binary with optional WebM recording
./scripts/run_gui_e2e.sh --gridlock /path/to/gridlock --record-video build/gui_e2e.webm
```

See [e2e/selenium_atspi/README.md](e2e/selenium_atspi/README.md) for Python venv setup and the Qt6 `setObjectName()` contract.

## Testing, Validation & Directory Guides

- **Non-GUI & CI Testing:** [docs/TESTING_NON_GUI.md](docs/TESTING_NON_GUI.md) (CMake, Bazel, runtime matrix, headless Lua batch assertions, SQLite QA orchestrator, and `CI=true make validate`).
- **GUI & Interactive QA:** [docs/TESTING_GUI.md](docs/TESTING_GUI.md) (Selenium AT-SPI E2E, automatic failure screenshots, `bazel run //qa:web_dashboard` visual inspector, `CHECKLIST.md` + `TEST_CHECKPOINTS.md` walkthroughs, and Git Dock merge-conflict workflow).
- **QA Orchestrator & Web Dashboard:** [qa/README.md](qa/README.md) (`CI=true bazel test //qa:qa_orchestrator_test`, `CI=true bazel run //qa:qa_runner -- --dry-run`, `bazel run //qa:web_dashboard`).
- **Subdirectory Guides:**
  - Base languages: [c/README.md](c/README.md), [cpp/README.md](cpp/README.md), [fortran/README.md](fortran/README.md), [asm/README.md](asm/README.md), [odin/README.md](odin/README.md), [zig/README.md](zig/README.md), [rust/README.md](rust/README.md)
  - HPC, Refactor & Tooling: [hpc/README.md](hpc/README.md), [refactor/README.md](refactor/README.md), [tools/rules/README.md](tools/rules/README.md), [.gridlock/README.md](.gridlock/README.md), [scripts/README.md](scripts/README.md), [e2e/selenium_atspi/README.md](e2e/selenium_atspi/README.md), [qa/README.md](qa/README.md)

## Companion QA Documents

- [CHECKLIST.md](CHECKLIST.md): Button-by-button and pane-by-pane GridLock QA pass/fail checklist.
- [TEST_CHECKPOINTS.md](TEST_CHECKPOINTS.md): Exact source anchor comments and expected variable values per target.
- `.gridlock/project.toml`, `.gridlock/eventpoints.toml`, `.gridlock/batch_smoke.lua`: GridLock project, EventPoints, and headless Lua fixtures.

## License

This repository is licensed under the **MIT License**. See [LICENSE](LICENSE) for the full license text.
