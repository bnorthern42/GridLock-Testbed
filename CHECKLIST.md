# GridLock Feature QA Checklist

Button-by-button and workflow-by-workflow validation checklist for **GridLock** (v0.18.0+) using `gridlock-testbed`.
Run `./scripts/reset_testbed.sh` before starting a fresh test pass.

## 1. Execution Control & Process Management
- [ ] **Build** project via Bazel (`CI=true bazel build //...`) or `./scripts/build_all.sh all` and verify debug binaries are generated.
- [ ] **Run / Launch** `build/bin/c17_demo` and verify normal exit (`code 0`).
- [ ] **Stop (`Shift+F5`)** during an active pause or `--deadlock` run (`hpc_c_pthreads --deadlock`) and confirm clean termination.
- [ ] **Step Over / Step Into / Step Out** through `c/c99/main.c` (`accumulate_vla`) and `cpp/cpp23/main.cpp` (`GridField::apply`).
- [ ] **Pause All (`F6`)** on a 4-rank MPI run (`mpirun -np 4 build/bin/hpc_c_mpi_halo --deadlock`) and confirm all ranks halt.
- [ ] **Attach to Process**: launch `build/bin/hpc_c_pthreads --deadlock` externally, attach via PID picker, inspect blocked mutex stacks, and detach/kill.

## 2. Server Rack & Execution Scope
- [ ] Launch 4-rank MPI job (`hpc_c_mpi_halo`) and verify all 4 ranks appear in the **Server Rack**.
- [ ] Toggle **Execution Scope** between **Focused Rank** and **All Ranks**; verify stepping affects only the selected scope.
- [ ] Scale test: launch `hpc_c_mpi_halo` with 8 to 32 ranks (`--oversubscribe`) and verify rack grouping and filtering remain responsive.
- [ ] Switch focused rank (`rank 0` vs `rank 3`) and confirm Variables, Stack, and Memory views update to that rank's state.

## 3. Core Debugger Inspectors
- [ ] **Variables**: inspect `c99_demo` (`PaddedPacket`, `CompactPacket`, VLA), `cpp17_demo` (`std::optional`, `std::variant`), `fortran_demo` (2D/3D column-major arrays), `odin_demo`, `zig_demo`, and `rust_demo`.
- [ ] **Watches**: add expressions `watched_counter`, `state.energy`, and `wave_curr[0]` in `c17_demo`; confirm live updates across iterations.
- [ ] **Registers / SIMD**: break at `checkpoint_store_scalar`, `checkpoint_store_simd`, and `checkpoint_store_avx2` in `asm_host_demo` (`x86_64`) or `aarch64_neon_demo` (`aarch64`) and verify GPR + XMM/YMM (or NEON `v0..v2`) register values.
- [ ] **Disassembly**: open Disassembly view on `asm_host_demo` and `hpc_asm_parallel`; step instruction-by-instruction across SIMD store checkpoints.
- [ ] **Struct Layout (DWARF Padding)**: inspect `PaddedPacket` (32 bytes) vs `CompactPacket` (16 bytes) vs `CacheLineRow` (64 bytes) in `c99_demo`, plus `AlignedCounter` (64-byte aligned) in `c11_demo`.
- [ ] **Memory View & Memory Diff**: capture memory snapshot of `wave_curr` in `c17_demo` at `step == 1`, advance to `step == 6`, and inspect byte/double diffs.
- [ ] **Array Plotter**: plot `wave_curr[0..63]` in `c17_demo` across steps `1..12` and verify sine-wave damping curve; plot 2D `field_a` in `fortran_demo`.

## 4. Breakpoints, Watchpoints, Tracepoints, Timepoints & Catchpoints
- [ ] **Standard & Conditional Breakpoint**: set conditional breakpoint `step == 6` at `CHECKPOINT: c17_wave_step` in `c/c17/main.c`.
- [ ] **Data Watchpoint**: set write watchpoints on `watched_counter` and `state.energy` in `c/c17/main.c`.
- [ ] **Tracepoint (Low-Count & Stress)**: attach tracepoint at `CHECKPOINT: c17_wave_step` (12 hits) and stress-test at `CHECKPOINT: c17_stress_loop` (10,000 iterations).
- [ ] **Timepoint**: measure elapsed timing across `CHECKPOINT: c17_stress_loop`.
- [ ] **Catchpoints / Signals**:
  - [ ] Catch `SIGUSR1` on `cpp23_demo --sigusr1`.
  - [ ] Catch `SIGFPE` on `cpp23_demo --sigfpe`.
  - [ ] Catch C++ `throw` on `cpp23_demo --throw`.
- [ ] **EventPoints Config**: load `.gridlock/eventpoints.toml` and verify eventpoints bind cleanly.

## 5. HPC Inspectors (MPI, OpenMP, Heap, Caliper)
- [ ] **MPI Message Queue**: run `hpc_c_mpi_halo --deadlock` (4 ranks), pause, and inspect pending `MPI_Ssend` / unmatched queues.
- [ ] **Collective Alignment**: run `hpc_c_mpi_halo --mismatch` (4 ranks) and verify divergent collective (`MPI_Bcast` vs `MPI_Barrier`) is highlighted.
- [ ] **Halo NaN Detection**: run `hpc_c_mpi_halo --nan` (4 ranks) and confirm `NaN` propagation into `dom.left_ghost` on rank 2 and `global_sum`.
- [ ] **Heap Caller & Imbalance Tracking**:
  - [ ] Inspect asymmetric `rank_heap_buf` across rank 0 vs rank N-1 in `hpc_c_mpi_halo` / `hpc_cpp_mpi_halo`.
  - [ ] Inspect `allocate_burst_small` vs `allocate_burst_large` in `cpp23_demo --heap-imbalance`.
- [ ] **OpenMP Inspector (libgomp / OMPD)**: inspect parallel-for teams, barrier state, tasks, and thread-local variables in `hpc_c_omp_parallel`, `hpc_cpp_omp_parallel`, and `hpc_fortran_omp_parallel`.
- [ ] **Hybrid MPI + OpenMP**: inspect `MPI_THREAD_FUNNELED` ranks + worker threads in `hpc_c_hybrid_stencil`, `hpc_cpp_hybrid_stencil`, and `hpc_fortran_hybrid_stencil`.
- [ ] **Caliper Profiler**: run `hpc_c_caliper_matmul` / `hpc_cpp_caliper_matmul` (built with `-DENABLE_CALIPER=ON`) and compare `matmul_ijk` vs `matmul_ikj` region timings.

## 6. Editor Modes, LSP & Diagnostics
- [ ] **Editor Modes**: toggle Vim mode, Emacs mode, and standard mode; verify cursor/motion bindings.
- [ ] **What-Key & Command Palette**: invoke What-Key overlay and Command Palette; run commands by fuzzy search.
- [ ] **Inlay Hints & Snippets**: open `cpp/cpp20/main.cpp` and `refactor/flux_solver.cpp`; verify parameter/type inlay hints and snippet expansion.
- [ ] **LSP Diagnostics & Fix All**:
  - [ ] Open `c/c17/diagnostics_demo.c` and `refactor/warnings_sample.cpp` vs `refactor/clean_sample.cpp`; verify `clangd` warnings and test `Fix All`.
  - [ ] Open `refactor/warnings_sample.f90` vs `refactor/clean_sample.f90`; verify `fortls` / Fortran warnings.

## 7. Refactoring, Navigation & Search
- [ ] **Go-to-Definition** on `compute_flux_step` from `refactor/main.cpp` to `refactor/flux_solver.cpp`.
- [ ] **Call Hierarchy (`Ctrl+Alt+H`)** on `compute_flux_step` and `evaluate_face` in `refactor/`.
- [ ] **Type Hierarchy (`Shift+Alt+H`)** on `FluxModel` (`refactor/flux_solver.hpp`) and `SolverBase` (`cpp/cpp23/main.cpp`).
- [ ] **Refactor Rename**: rename `compute_flux_step` across `flux_solver.hpp`, `flux_solver.cpp`, and `main.cpp`; rebuild `refactor_demo` to verify.
- [ ] **Extract Function**: extract the marked loop block inside `compute_flux_step` (`refactor/flux_solver.cpp`).
- [ ] **Find-in-Files**: search for `CHECKPOINT:` across the repository and jump to results.

## 8. Git Dock & Conflict Resolution
- [ ] **Stage / Unstage / Diff**: edit `c/c17/conflict_demo.c`, inspect inline diff, stage hunk/file, and unstage.
- [ ] **Discard Confirmation**: trigger Discard on modified file and verify confirmation dialog protects changes.
- [ ] **History**: open Git history view and verify `baseline-v1` tag and `test/merge-conflict` branch are visible.
- [ ] **Conflict Resolver**: run `git merge test/merge-conflict` on `main`, open `c/c17/conflict_demo.c` in the conflict resolver, resolve conflict, and verify clean build.
- [ ] **Ignored vs Untracked**: create `scratch_ignored.txt` (ignored) and verify Git Dock ignores it; run `./scripts/reset_testbed.sh` afterward.

## 9. Workspace Layout, Plugins & Headless CLI
- [ ] **Detachable Panes & Redock (`Ctrl+Shift+R`)**: detach Variables and Server Rack panes into floating windows, then redock all with `Ctrl+Shift+R`.
- [ ] **Plugin Playground Reload (`Ctrl+Alt+Shift+R`)**: edit a playground Lua script and trigger reload with `Ctrl+Alt+Shift+R`.
- [ ] **Headless CLI**:
  - [ ] `--batch` / `--batch-script .gridlock/batch_smoke.lua` executes cleanly and logs PASS.
  - [ ] `--mcp-stdio` starts and responds to basic MCP tool handshake.
  - [ ] `--perf-hud` toggles frame-time / UI telemetry HUD cleanly.

## 10. Runtime Matrix & Headless Batch Verification
- [ ] **Matrix Dry-Run & Execution**: run `CI=true ./scripts/run_matrix.sh --dry-run` and `CI=true ./scripts/run_matrix.sh`; verify available profiles report `PASS` and unavailable optional toolchains cleanly `SKIP`.
- [ ] **PMIx vs MPIR Attach**: verify 4-rank attach on `ompi5-pmix` (PMIx) and, where installed, `ompi4-mpir` / `mpich-hydra` (`MPIR_proctable`).
- [ ] **OpenMP Runtime Parity**: verify thread/barrier/task inspection across `omp-libgomp` (GNU `libgomp`) and `omp-libomp` (LLVM `libomp` / OMPD).
- [ ] **Local Transport Matrix**: verify `ompi-ucx-local` (`UCX_TLS=sm,tcp,self`) and `ompi-ofi-local` (`FI_PROVIDER`) smoke runs complete cleanly without hangs.
- [ ] **Headless `--batch-script` Assertions**: run `.gridlock/batch_smoke.lua` via `--batch-script` (or `--gridlock <path>` in `scripts/run_matrix.sh`) and verify `BATCH_SMOKE_RESULT: PASS` on valid runs and non-zero exit with `BATCH_SMOKE_RESULT: FAIL (...)` when an assertion is intentionally mismatched.
- [ ] **Headless Selenium AT-SPI GUI E2E**:
  - [ ] Run `CI=true ./scripts/run_gui_e2e.sh --dry-run` and verify offline selector/path contract tests pass and prerequisite readiness prints cleanly.
  - [ ] When `selenium-webdriver-at-spi-run`, `kwin_wayland`, and Python `Appium-Python-Client`/`selenium` are installed, run `./scripts/run_gui_e2e.sh --gridlock <path>` and verify `test_smoke_gui.py` validates Main Window, Run/Stop, Server Rack, and Git Dock via `ACCESSIBILITY_ID` (`objectName`).
