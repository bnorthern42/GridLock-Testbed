# Test Checkpoints Reference

Exact source anchor statements and expected runtime values for repeatable debugger verification.
Always locate checkpoints by the `CHECKPOINT:` anchor comment or exact statement text rather than relying on line numbers alone.

## 1. Breakpoints & Conditional Breakpoints

| Target | File | Anchor Statement / Comment | Condition (optional) | Expected Values |
| :--- | :--- | :--- | :--- | :--- |
| `c99_demo` | `c/c99/main.c` | `CHECKPOINT: c99_vla_sum` | (unconditional) | `n == 8`, `scale == 1.5`, `sum == 54.0` |
| `c99_demo` | `c/c99/main.c` | `CHECKPOINT: c99_struct_sizes` | (unconditional) | `padded_sz == 32`, `compact_sz == 16`, `row_sz == 64` |
| `c11_demo` | `c/c11/main.c` | `CHECKPOINT: c11_atomic_done` | (unconditional) | `final_count == 99`, `cas_ok == 1`, `ctr.accumulator == 25.0`, `align_val == 64` |
| `c17_demo` | `c/c17/main.c` | `CHECKPOINT: c17_wave_step` | `step == 6` | `step == 6`, `watched_counter == 21`, `state.iteration == 6` |
| `c23_demo` | `c/c23/main.c` | `CHECKPOINT: c23_features` | (unconditional) | `base_mask == 181`, `shifted == 212`, `enabled == true`, `is_null == true` |
| `cpp11_demo` | `cpp/cpp11/main.cpp` | `CHECKPOINT: cpp11_summary` | (unconditional) | `buf_total == 16.0`, `map_total == 37.5`, `unique_buf->size() == 0` |
| `cpp17_demo` | `cpp/cpp17/main.cpp` | `CHECKPOINT: cpp17_summary` | (unconditional) | `channel_name == "temp_core0"`, `calibrated == 50.0`, `total == 9.25` |
| `cpp20_demo` | `cpp/cpp20/main.cpp` | `CHECKPOINT: cpp20_summary` | (unconditional) | `total == 120`, `ordered == true` |
| `cpp23_demo` | `cpp/cpp23/main.cpp` | `CHECKPOINT: cpp23_summary` | (unconditional) | `expected_val == 42.0`, `field.sum() == 136.8` |
| `fortran_demo` | `fortran/main.f90` | `CHECKPOINT: fortran_stencil_step` | `step == 3` | `step == 3`, `size(field_a, 1) == 8`, `size(field_a, 2) == 6` |
| `fortran_demo` | `fortran/main.f90` | `CHECKPOINT: fortran_summary` | (unconditional) | `checksum2d == 474.0`, `checksum3d == 744.0` |
| `asm_host_demo` | `asm/x86_64/simd_demo.s` | `checkpoint_store_scalar:` | (unconditional) | `%rax == 257` |
| `asm_host_demo` | `asm/x86_64/simd_demo.s` | `checkpoint_store_simd:` | (unconditional) | `%xmm0 == {4.0, 8.0}` |
| `asm_host_demo` | `asm/x86_64/simd_demo.s` | `checkpoint_store_avx2:` | (unconditional, AVX2) | `%ymm2 == {2.0, 4.0, 6.0, 8.0}` |
| `odin_demo` | `odin/main.odin` | `CHECKPOINT: odin_loop_step` | `step == 5` | `total_energy == 15.0`, `particles[3].x == 8.0` |
| `zig_demo` | `zig/src/main.zig` | `CHECKPOINT: zig_loop_step` | `step == 3` | `avg == 9.0`, `samples.len == 4` |
| `rust_demo` | `rust/src/main.rs` | `CHECKPOINT: rust_mode_step` | (unconditional) | Hit 1: `checksum == 42.0`; Hit 2: `checksum == 51.0` |

## 2. Data Watchpoints (Single Variable & Struct Field)

- **Target:** `build/bin/c17_demo` (`c/c17/main.c`)
  - **Single variable watchpoint:** `watched_counter` (write).
    - Expected progression across `step = 1..12`: `1, 3, 6, 10, 15, 21, 28, 36, 45, 55, 66, 78`.
  - **Struct field watchpoint:** `state.energy` (write).
    - Monotonically decreases from ~`31.9` at `step == 1` to `30.202951` at `step == 12`.

## 3. Tracepoints & Timepoints (Low-Count & High-Iteration Stress)

- **Low-count loop:** `c/c17/main.c` at `CHECKPOINT: c17_wave_step` (12 iterations).
  - Log `step`, `watched_counter`, `state.energy`, `state.checksum`.
  - Final hit (`step == 12`): `watched_counter == 78`, `state.checksum == 0xeabf82e5`.
- **High-iteration stress loop:** `c/c17/main.c` at `CHECKPOINT: c17_stress_loop` (10,000 iterations).
  - Use condition `k % 1000 == 0` for sampled timepoints or unconditional for hit-rate stress testing.
  - Final accumulator after loop: `stress_acc == 153840872`.

## 4. Catchpoints & Signals

- **Target:** `build/bin/cpp23_demo` (`cpp/cpp23/main.cpp`)
  - `SIGUSR1`: launch with `--sigusr1`, catch at `CHECKPOINT: cpp23_sigusr1` (`std::raise(SIGUSR1)`). Passing signal to program sets `g_usr1_received == 1`.
  - `SIGFPE`: launch with `--sigfpe`, catch at `CHECKPOINT: cpp23_sigfpe` (`1.0 / zero` with `FE_DIVBYZERO` enabled).
  - C++ exception: launch with `--throw`, set `catch throw`, halt at `CHECKPOINT: cpp23_throw` (`throw std::runtime_error(...)`).

## 5. HPC & Parallel Checkpoints (4-Rank Default)

| Target | File | Anchor Comment | Expected Values (4 ranks, `OMP_NUM_THREADS=2`) |
| :--- | :--- | :--- | :--- |
| `hpc_c_mpi_halo` | `hpc/c/mpi_halo.c` | `CHECKPOINT: hpc_c_mpi_init` | `dom.rank == 0..3`, `dom.local_cells[0] == (rank+1)*10.0`, `heap_elems == (4-rank)*4096` |
| `hpc_c_mpi_halo` | `hpc/c/mpi_halo.c` | `CHECKPOINT: hpc_c_mpi_halo_done` | Rank 0: `dom.left_ghost == 47.0`, `dom.right_ghost == 20.0`, `global_sum == 1140.0` (or `NaN` with `--nan`) |
| `hpc_cpp_mpi_halo` | `hpc/cpp/mpi_halo.cpp` | `CHECKPOINT: hpc_cpp_mpi_halo_done` | Rank 0: `state.left_ghost == 47.0`, `state.right_ghost == 20.0`, `global_sum == 1140.0` |
| `hpc_fortran_mpi_halo` | `hpc/fortran/mpi_halo.f90` | `CHECKPOINT: hpc_fortran_mpi_halo_done` | Rank 0: `dom%left_ghost == 47.0`, `dom%right_ghost == 20.0`, `global_sum == 1140.0` |
| `hpc_odin_mpi_halo` | `hpc/odin/mpi_halo.odin` | `CHECKPOINT: hpc_odin_mpi_halo_done` | Rank 0: `dom.left_ghost == 47.0`, `dom.right_ghost == 20.0`, `global_sum == 1140.0` |
| `hpc_zig_mpi_halo` | `hpc/zig/src/mpi_halo.zig` | `CHECKPOINT: hpc_zig_mpi_halo_done` | Rank 0: `dom.left_ghost == 47.0`, `dom.right_ghost == 20.0`, `global_sum == 1140.0` |
| `hpc_rust_mpi_halo` | `hpc/rust/src/bin/mpi_halo.rs` | `CHECKPOINT: hpc_rust_mpi_halo_done` | Rank 0: `dom.left_ghost == 47.0`, `dom.right_ghost == 20.0`, `global_sum == 1140.0` |
| `hpc_c_omp_parallel` | `hpc/c/omp_parallel.c` | `CHECKPOINT: hpc_c_omp_done` | `reduction_sum == 4160.0`, `task_total == 30` |
| `hpc_cpp_omp_parallel` | `hpc/cpp/omp_parallel.cpp` | `CHECKPOINT: hpc_cpp_omp_done` | `reduction_sum == 4160.0`, `task_total == 30` |
| `hpc_fortran_omp_parallel` | `hpc/fortran/omp_parallel.f90` | `CHECKPOINT: hpc_fortran_omp_done` | `reduction_sum == 4160.0`, `task_total == 30` |
| `hpc_{c,cpp,fortran}_hybrid_stencil` | `hpc/{c,cpp,fortran}/hybrid_stencil.*` | `CHECKPOINT: hpc_*_hybrid_done` | `provided >= 1`, `global_checksum == 8256.000000` |
| `hpc_{odin,zig,rust}_hybrid` | `hpc/{odin,zig,rust}/...` | `CHECKPOINT: hpc_*_hybrid_done` | `provided >= 1`, `global_sum == 212.00` |
| `hpc_*_threads` / `pthreads` | `hpc/*/pthreads_demo.*` or `threads_demo.*` | `CHECKPOINT: hpc_*_done` | `counter == 150` (normal), hangs in AB/BA lock order with `--deadlock` |
| `hpc_asm_parallel` | `hpc/asm/parallel_asm_driver.c` | `CHECKPOINT: hpc_asm_parallel_done` | `total == 408.0`, `output[0] == 3.0`, `output[15] == 48.0` |

## 6. EventPoints Configuration Fixture

See `.gridlock/eventpoints.toml` for pre-configured EventPoints with valid `lua_args` snippets targeting `c17_demo`, `cpp23_demo`, and `hpc_c_mpi_halo`.
