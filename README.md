# GridLock Feature Testbed

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[Quick Start](#quick-start) ·
[Language Support](#language-support) ·
[Fault Injection](#fault-injection) ·
[Automated Testing](#automated-testing) ·
[QA Dashboard](#qa-dashboard) ·
[Documentation](#documentation) ·
[License](#license)

A collection of reproducible test programs and automated testing tools designed to test every feature of the [GridLock IDE](https://github.com/bnorthern42/GridLock).

All programs compile with debug symbols intact (`-g -O0` or debug profile) and optimizations disabled, without requiring root privileges.

**Platform:** Linux (`x86_64`, `aarch64`)
**Compatibility:** GridLock v0.18.0+

## What Does It Test?

- **Debugging:** Breakpoints, watchpoints, signals, catchpoints, and memory inspection.
- **Parallel programming:** MPI, OpenMP, pthreads, native threads, and hybrid applications.
- **Fault detection:** Deadlocks, collective mismatches, heap imbalance, and numerical errors.
- **Editor functionality:** Refactoring, LSP diagnostics, syntax highlighting, and code generation.
- **Version control:** Git staging, merge conflicts, and clean repository recovery.
- **GUI automation:** End-to-end testing of IDE panes, menus, dialogs, and workflows.

## Quick Start

### Prerequisites

- **Minimum:** GCC or Clang, Bazel (or CMake), and Python 3.
- **Optional (auto-detected):** Open MPI or MPICH (`mpicc`, `mpirun`), `gfortran`, `odin`, `zig`, `rustc`/`cargo`, `caliper`, and `pyatspi` + `xdotool` for live GUI E2E suites.

### Build and Test

```bash
CI=true bazel build //...
CI=true bazel test //...
```

### Full Language and MPI Suite

```bash
CI=true ./scripts/build_all.sh all
CI=true ./scripts/build_all.sh test
```

Optional toolchains (`c23`, `odin`, `zig`, `rustc`/`cargo`, `mpifort`, cross-arch assembly, and Caliper) are detected automatically and skipped if unavailable.

See the [Non-GUI Testing Guide](docs/TESTING_NON_GUI.md) for additional build configurations and dependencies.

## Language Support

### Supported Standards

| Language | Standards / Architectures | Directory |
| :--- | :--- | :--- |
| **C** | C99, C11, C17, C23 | [`c/`](c/README.md) |
| **C++** | C++11, C++17, C++20, C++23 | [`cpp/`](cpp/README.md) |
| **Fortran** | Fortran 90/2008 | [`fortran/`](fortran/README.md) |
| **Assembly** | `x86_64`, `aarch64`, `riscv64` (stub) | [`asm/`](asm/README.md) |
| **Odin** | Native | [`odin/`](odin/README.md) |
| **Zig** | Native | [`zig/`](zig/README.md) |
| **Rust** | Native | [`rust/`](rust/README.md) |

### Parallel Programming Support

| Language | MPI | OpenMP | Hybrid | Threads | Caliper |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **C** | ✅ | ✅ | ✅ | ✅ | ✅ |
| **C++** | ✅ | ✅ | ✅ | ✅ | ✅ |
| **Fortran** | ✅ | ✅ | ✅ | ✅ | ✅ |
| **Assembly (`x86_64` / `aarch64`)** | - | ✅ | - | - | - |
| **Odin** | ✅ | - | ✅ | ✅ | - |
| **Zig** | ✅ | - | ✅ | ✅ | - |
| **Rust** | ✅ | - | ✅ | ✅ | - |

*✅ Available fixture · - No dedicated fixture. See [HPC Fixtures](hpc/README.md) for individual executable names and run commands.*

## Fault Injection

| Flag | Application | Expected Behavior |
| :--- | :--- | :--- |
| `--deadlock` | MPI halo examples | Deterministic ring `MPI_Ssend` deadlock across ranks |
| `--deadlock` | Thread / pthread examples | AB/BA mutex lock-order deadlock |
| `--mismatch` | MPI halo examples | Divergent collectives (`MPI_Bcast` vs `MPI_Barrier`) |
| `--nan` | MPI halo examples | Quiet `NaN` injected on rank 1 (`global_sum=nan`) |
| `--sigusr1` | C++23 (`cpp23_demo`) | Raises user-defined `SIGUSR1` |
| `--sigfpe` | C++23 (`cpp23_demo`) | Enables FP traps and raises `SIGFPE` |
| `--throw` | C++23 (`cpp23_demo`) | Throws and catches `std::runtime_error` |
| `--heap-imbalance` | C++23 (`cpp23_demo`) | Amplifies large-block allocations for heap inspection |

Example: reproduce a 4-rank MPI deadlock under GridLock or from the shell:

```bash
mpirun --oversubscribe -np 4 ./build/bin/hpc_c_mpi_halo --deadlock
```

> [!WARNING]
> Some fixtures intentionally deadlock, throw exceptions, or raise signals.
> These behaviors are expected and are designed for debugger testing.

## Automated Testing

### Repository Validation

Verify debug symbols, script syntax, Python harness compilation, and repository guardrails:

```bash
CI=true ./scripts/validate_repo.sh
```

### Runtime Testing

Run the runtime compatibility matrix (Open MPI 5.x PMIx, MPICH/Hydra, `libgomp`/`libomp`, UCX/OFI):

```bash
CI=true ./scripts/run_matrix.sh --dry-run
CI=true ./scripts/run_matrix.sh
```

### GUI Testing

Run the headless AT-SPI2 GUI E2E suites (auto-detects `../Gridlock/bazel-bin/gridlock`):

```bash
CI=true ./scripts/run_gui_e2e.sh --dry-run
CI=true ./scripts/run_gui_e2e.sh
```

See the [GUI E2E Suite Catalog](e2e/README.md) and [GUI Testing Guide](docs/TESTING_GUI.md) for individual suites and flags.

## QA Dashboard

The testbed includes a SQLite-backed QA orchestrator and a local web dashboard for inspecting test runs, coverage, and failure screenshots.

### Preview the Test Plan

```bash
CI=true bazel run //qa:qa_runner -- --dry-run
```

### Launch the Dashboard

```bash
bazel run //qa:web_dashboard
```

Open `http://127.0.0.1:8080` in your browser. See [QA Dashboard Documentation](qa/README.md) for suite options (`--suite offline`, `--suite all`, `--no-db`).

## Resetting the Testbed

The `baseline-v1` Git tag provides a known starting point for repeatable IDE testing (staging, merge conflicts, refactoring, and quick fixes).

> [!CAUTION]
> Resetting the testbed discards uncommitted local changes and restores tracked fixtures to `baseline-v1`.
> Save any work you intend to keep before proceeding.

```bash
./scripts/reset_testbed.sh
```

See the [GUI Testing Guide](docs/TESTING_GUI.md) for instructions on reproducing and resolving the built-in merge conflict (`git checkout main && git merge test/merge-conflict`).

## Advanced Configuration

<details>
<summary><strong>Enable Caliper profiling</strong></summary>

When `caliper` is installed via `pkg-config`, `./scripts/build_all.sh` auto-detects it. To configure CMake directly:

```bash
cmake -S . -B build \
    -DCMAKE_BUILD_TYPE=Debug \
    -DENABLE_CALIPER=ON

cmake --build build -j
```

</details>

<details>
<summary><strong>Manual Bazel MPI compilation</strong></summary>

Pass host MPI compile and link flags when building MPI targets directly with Bazel:

```bash
CI=true bazel build //hpc/c:hpc_c_mpi_halo \
    $(for f in $(mpicc --showme:compile); do echo "--copt=$f"; done) \
    $(for f in $(mpicc --showme:link); do echo "--linkopt=$f"; done)
```

</details>

<details>
<summary><strong>Verified compiler versions and architecture notes</strong></summary>

- **Verified `x86_64` Linux baseline:** GCC 16.2.1, Open MPI 5.0.9, Odin `dev-2026-07`, Zig 0.16.0, Rust 1.100.0.
- **Architecture gating:** `asm/aarch64/` and `hpc/asm/simd_kernel_aarch64.s` are skipped on `x86_64`; `asm/riscv64/rv64_stub.s` is a cross-arch stub.
- **C23 gating:** `c/c23/c23_demo` is enabled automatically when the host C compiler supports `-std=c23`.
- **Odin / Zig / Rust threading:** Uses native language thread pools rather than OpenMP; optional C-ABI Caliper hooks are available.

</details>

<details>
<summary><strong>Offline Python suite and QA orchestrator options</strong></summary>

```bash
# Run all offline Python unit tests (e2e + qa) without launching GridLock GUI
CI=true python3 qa/qa_runner.py --suite offline --no-db

# Run all Bazel unit tests (including offline E2E and QA suites)
CI=true bazel test //...
```

</details>

## Documentation

| Guide | Description |
| :--- | :--- |
| [Non-GUI Testing](docs/TESTING_NON_GUI.md) | Builds, CI, runtime validation, and Lua assertions |
| [GUI Testing](docs/TESTING_GUI.md) | AT-SPI2, Selenium, failure screenshots, and merge-conflict workflows |
| [GUI E2E Suite Catalog](e2e/README.md) | Per-suite breakdown and Mermaid workflow diagrams |
| [QA Dashboard](qa/README.md) | SQLite test orchestration, reports, and local web UI |
| [Automation Scripts](scripts/README.md) | Build, matrix, validation, GUI E2E, and reset scripts |
| [HPC Fixtures](hpc/README.md) | Parallel programming executables and fault-injection examples |
| [Refactoring Fixtures](refactor/README.md) | Diagnostics and code transformation samples |
| [QA Checklist](CHECKLIST.md) | Manual button-by-button and pane-by-pane verification |
| [Test Checkpoints](TEST_CHECKPOINTS.md) | Exact breakpoint line anchors and expected values |
| [GridLock Config Fixtures](.gridlock/README.md) | Workspace, EventPoints, and headless Lua smoke configs |
| [Bazel Rules](tools/rules/README.md) | Custom build rule helpers |

## License

This repository is licensed under the **MIT License**. See [LICENSE](LICENSE) for details.
