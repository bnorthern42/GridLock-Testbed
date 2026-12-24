# GUI & Interactive Testing Guide

All display-dependent validation workflows for **GridLock** (v0.18.0+), covering automated black-box Selenium AT-SPI tests, interactive feature/inspector walkthroughs, and destructive Git Dock conflict resolution.

## 1. Automated Black-Box GUI E2E (Selenium AT-SPI)

Drives an unmodified Qt6 Widgets `gridlock` binary over Linux AT-SPI2 (`ACCESSIBILITY_ID` / Qt `objectName`) inside a headless `kwin_wayland` session via `selenium-webdriver-at-spi`:

```bash
# 1. Verify offline selector/path contract tests and host prerequisites
CI=true ./scripts/run_gui_e2e.sh --dry-run

# 2. Run live headless GUI smoke tests against a GridLock binary
GRIDLOCK_BIN=/path/to/gridlock CI=true ./scripts/run_gui_e2e.sh

# 3. Run with WebM video recording and custom timeout
./scripts/run_gui_e2e.sh \
  --gridlock /path/to/gridlock \
  --record-video build/gui_e2e.webm \
  --timeout 120
```

- **Accessibility Contract:** Selectors in `e2e/selenium_atspi/selectors.py` rely on stable `QWidget::setObjectName(...)` identifiers (never fragile pixel coordinates).
- **Automatic Failure Screenshots:** `e2e/selenium_atspi/conftest.py` registers a `pytest_runtest_makereport` hook that captures a headless PNG screenshot (`driver.save_screenshot(...)`) and writes `manifest.json` inside `GRIDLOCK_ARTIFACT_DIR` whenever a live `gridlock_driver` test fails.
- **Local Web Dashboard Visual Inspector:** Run the GUI suite via the SQLite QA orchestrator and inspect captured failure screenshots, optional `.webm` recordings, and stdout/stderr logs side-by-side in a browser (100% offline, zero external CDN dependencies):
  ```bash
  CI=true bazel run //qa:qa_runner -- --suite gui --gridlock ../Gridlock/bazel-bin/gridlock
  bazel run //qa:web_dashboard
  # Open http://127.0.0.1:8080
  ```
- See [e2e/selenium_atspi/README.md](../e2e/selenium_atspi/README.md) and [qa/README.md](../qa/README.md) for setup details.

## 2. Interactive Feature & Inspector Walkthrough

Pair [CHECKLIST.md](../CHECKLIST.md) (button-by-button pass/fail list) with [TEST_CHECKPOINTS.md](../TEST_CHECKPOINTS.md) (exact `CHECKPOINT:` source anchors and expected runtime values):

1. **Execution Control & Server Rack:** Launch `build/bin/hpc_c_mpi_halo` (4 ranks, scaling up to 32 ranks with `--oversubscribe`), toggle **Focused Rank** vs **All Ranks** execution scope, and test **Pause All (`F6`)** and **Stop (`Shift+F5`)**.
2. **Core Inspectors:**
   - **Struct Layout (DWARF padding):** `c99_demo` (`PaddedPacket` vs `CompactPacket` vs `CacheLineRow`) and `c11_demo` (`AlignedCounter`).
   - **Memory Diff & Array Plotter:** `c17_demo` (`wave_curr` across steps `1..12`) and `fortran_demo` (column-major 2D/3D arrays).
   - **Registers / SIMD & Disassembly:** `asm_host_demo` (`checkpoint_store_scalar`, `checkpoint_store_simd`, `checkpoint_store_avx2`) and `hpc_asm_parallel`.
3. **Points & Catchpoints:**
   - Load `.gridlock/eventpoints.toml` for pre-configured tracepoints, 10,000-iteration stress timepoints, watchpoints (`watched_counter`, `state.energy`), and signal catchpoints (`cpp23_demo --sigusr1`, `--sigfpe`, `--throw`).
4. **HPC Inspectors:**
   - **MPI Message Queue & Collective Alignment:** `hpc_c_mpi_halo --deadlock`, `--mismatch`, `--nan`.
   - **OpenMP Inspector (`libgomp` / LLVM `libomp` OMPD):** `hpc_c_omp_parallel`, `hpc_cpp_omp_parallel`, `hpc_fortran_omp_parallel`.
   - **Caliper Profiler:** `hpc_c_caliper_matmul` / `hpc_cpp_caliper_matmul` built with `-DENABLE_CALIPER=ON`.
5. **Editor Modes, LSP Diagnostics & Refactoring:**
   - Test Vim/Emacs modes, What-Key, Command Palette, and Inlay Hints.
   - Open `refactor/flux_solver.hpp`, `refactor/flux_solver.cpp`, and `refactor/main.cpp` for Go-to-Definition, Call Hierarchy (`Ctrl+Alt+H`), Type Hierarchy (`Shift+Alt+H`), Rename (`compute_flux_step`), and Extract Function.
   - Compare `refactor/warnings_sample.cpp` vs `refactor/clean_sample.cpp` and `c/c17/diagnostics_demo.c` for `clangd` / `Fix All` diagnostics, and `refactor/warnings_sample.f90` vs `refactor/clean_sample.f90` for `fortls`.

## 3. Destructive Git Dock & Merge-Conflict Workflow

Use the frozen `baseline-v1` tag and diverging `test/merge-conflict` branch to test staging, unstaging, discard confirmation, and the 3-way conflict resolver safely:

```bash
# 1. Trigger a deterministic merge conflict in c/c17/conflict_demo.c
git checkout main
git merge test/merge-conflict

# 2. Open GridLock's Git Dock to inspect diffs and resolve the conflict in c/c17/conflict_demo.c

# 3. Restore main cleanly back to baseline-v1 (preserves test/merge-conflict)
./scripts/reset_testbed.sh
```
