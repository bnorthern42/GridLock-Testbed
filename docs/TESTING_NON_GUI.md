# Non-GUI & Headless Testing Guide

All automated, headless, and CI-runnable validation workflows in `gridlock-testbed` that require no graphical display. Every command below is strictly non-interactive (`CI=true`, `GIT_PAGER=cat`) and 100% offline-safe once toolchains are installed.

## 1. Full Polyglot Build & Smoke Tests (`scripts/build_all.sh`)

Builds all available C, C++, Fortran, host-architecture Assembly, Odin, Zig, Rust, Refactor, and HPC targets with debug symbols (`-g -O0` / debug profile) into `build/bin/` and runs every serial and 4-rank MPI smoke test:

```bash
CI=true ./scripts/build_all.sh all
CI=true ./scripts/build_all.sh test
```

- **Build subsets:** `CI=true ./scripts/build_all.sh core` (CMake C/C++/Fortran/ASM/HPC) or `CI=true ./scripts/build_all.sh optional` (Odin, Zig, Rust).
- **Pass criteria:** Exit code `0`, deterministic checksums printed for all built targets, and unavailable optional toolchains skipped cleanly.

## 2. Bazel Build & Smoke Tests

Builds all non-manual Bazel (Bzlmod) targets with DWARF debug symbols (`--compilation_mode=dbg`, `--strip=never`) and smoke-runs key binaries from `bazel-bin/`:

```bash
CI=true bazel build //...
CI=true bazel test //...
```

For manual MPI targets (`//hpc/c:hpc_c_mpi_halo`, `//hpc/c:hpc_c_hybrid_stencil`, `//hpc/cpp:hpc_cpp_mpi_halo`, `//hpc/cpp:hpc_cpp_hybrid_stencil`) or future `@local_mpi` rules under `tools/rules/`:

```bash
CI=true bazel build //hpc/c:hpc_c_mpi_halo \
  $(for f in $(mpicc --showme:compile); do echo "--copt=$f"; done) \
  $(for f in $(mpicc --showme:link); do echo "--linkopt=$f"; done)
```

- **Pass criteria:** `bazel build //...` exits `0`, `readelf -S bazel-bin/c/c17/c17_demo | grep -q '\.debug_info'` succeeds, and `bazel test //...` exits `0`.

## 3. MPI / OpenMP / Transport Runtime Matrix

Validates MPI attach paths (Open MPI 5.x PMIx, Open MPI 4.x MPIR, MPICH/Hydra MPIR, Intel MPI), OpenMP runtimes (`libgomp`, `libomp`, `libiomp`), and local UCX/OFI transport profiles inside isolated `build/matrix/<profile>/` directories:

```bash
# Preview detected toolchains (READY vs SKIP) without compiling or running
CI=true ./scripts/run_matrix.sh --dry-run

# Build and run all available profiles with bounded per-run timeouts
CI=true ./scripts/run_matrix.sh

# Run a single profile, adjust timeout, or attach GridLock headless batch assertions
./scripts/run_matrix.sh --profile ompi5-pmix --timeout 30
./scripts/run_matrix.sh --profile omp-libomp --gridlock /path/to/gridlock
```

- **Pass criteria:** Exit code `0` when all runnable profiles report `PASS` (`SKIP` on absent vendor/MPICH/OMPI4 toolchains is not a failure).

## 4. Headless GridLock CLI & Lua Batch Assertions

Exercises GridLock's headless CLI modes (`--batch-script`, `--mcp-stdio`, `--perf-hud`) using `.gridlock/batch_smoke.lua`:

```bash
# Standalone Lua syntax & binary-presence smoke check
luac -p .gridlock/batch_smoke.lua
lua .gridlock/batch_smoke.lua

# Embedded GridLock headless batch verification
GRIDLOCK_EXPECT_RANKS=4 \
GRIDLOCK_EXPECT_OMP_THREADS=2 \
GRIDLOCK_TARGET_PROFILE=ompi5-pmix \
  gridlock --batch-script .gridlock/batch_smoke.lua
```

- **Pass criteria:** Prints `BATCH_SMOKE_RESULT: PASS (...)` and exits `0`; exits non-zero with `BATCH_SMOKE_RESULT: FAIL (...)` if any rank, checkpoint, or OpenMP assertion fails.

## 5. Offline GUI Harness Contract Tests

Runs the Python selector and path-resolution unit tests without requiring a display or live `gridlock` binary:

```bash
CI=true ./scripts/run_gui_e2e.sh --dry-run
```

- **Pass criteria:** `test_harness_contract.py` passes all tests and prints the `READY` / `SKIP` prerequisite table with exit code `0`.

## 6. Unified Repository Guardrail Validator

Runs the repository audit scorecard checking synchronized root agent files, zero symlinks, zero em-dashes, zero hardcoded user home paths, `test/merge-conflict` integrity, DWARF `.debug_info`, and script/harness syntax:

```bash
CI=true ./scripts/validate_repo.sh
# Or fast mode
./scripts/validate_repo.sh --fast
```

- **Pass criteria:** All non-skipped checks report `PASS` and script exits `0`.

## 7. SQLite QA Orchestrator (`qa/qa_runner.mjs`)

Runs `validate`, `matrix`, `lua`, and `gui` suites through a unified zero-dependency Node.js CLI runner and persists structured run history, stdout/stderr logs, and artifact manifests into `qa_results/results.db`:

```bash
# Run behavioral tests for the SQLite layer, CLI runner, and Web Dashboard HTTP APIs
CI=true bazel test //qa:qa_orchestrator_test

# Execute all suites in dry-run mode and record metrics to qa_results/results.db
CI=true bazel run //qa:qa_runner -- --dry-run

# Execute targeted live suites
CI=true bazel run //qa:qa_runner -- --suite validate
CI=true bazel run //qa:qa_runner -- --suite matrix --timeout 60
CI=true bazel run //qa:qa_runner -- --suite lua --gridlock ../Gridlock/bazel-bin/gridlock
```

- **Pass criteria:** Prints summary table with `Failed : 0`, records the run and per-check `test_cases` rows in `qa_results/results.db`, and exits `0`. See [qa/README.md](../qa/README.md) for schema details.

## Future Work: Tier 3 GPU-Aware MPI (UCX + CUDA)

GPU-aware MPI validation (Open MPI or MPICH over UCX with CUDA) is tracked as a planned Tier 3 matrix slot once GPU test hardware is available. It will validate GPU buffer registration, device-pointer hangs, and CUDA-aware collectives under GridLock.
