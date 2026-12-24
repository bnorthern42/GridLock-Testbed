# HPC & Parallel Fixtures (`hpc/`)

Uniform parallel debugging fixtures organized by language to test GridLock's Server Rack, MPI Message Queue, Collective Alignment, OpenMP Inspector (`libgomp` / LLVM `libomp` OMPD), Heap Imbalance tracking, and Caliper Profiler across toolchains.

## Language x Parallel Model Matrix

| Language | MPI (4-rank default) | OpenMP | Hybrid (MPI + Threads/OMP) | Pthreads / Native Threads | Caliper Hook |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **C** (`hpc/c/`) | `mpi_halo.c` | `omp_parallel.c` | `hybrid_stencil.c` | `pthreads_demo.c` | `caliper_matmul.c` |
| **C++** (`hpc/cpp/`) | `mpi_halo.cpp` | `omp_parallel.cpp` | `hybrid_stencil.cpp` | `threads_demo.cpp` | `caliper_matmul.cpp` |
| **Fortran** (`hpc/fortran/`) | `mpi_halo.f90` | `omp_parallel.f90` | `hybrid_stencil.f90` | `pthreads_demo.f90` + `pthreads_bridge.c` | `caliper_stencil.F90` |
| **Odin** (`hpc/odin/`) | `mpi_halo.odin` + `mpi_shim.c` | N/A (native threads) | `hybrid_worker.odin` | `threads_demo.odin` | N/A |
| **Zig** (`hpc/zig/`) | `src/mpi_halo.zig` + `mpi_shim.c` | N/A (native threads) | `src/hybrid_worker.zig` | `src/threads_demo.zig` | N/A |
| **Rust** (`hpc/rust/`) | `src/bin/mpi_halo.rs` + `src/mpi_shim.c` | N/A (native threads) | `src/bin/hybrid_worker.rs` | `src/bin/threads_demo.rs` | N/A |
| **Assembly** (`hpc/asm/`) | N/A | `parallel_asm_driver.c` + host SIMD kernel (`x86_64` / `aarch64`) | N/A | N/A | N/A |

## Common Fault-Injection CLI Flags

- **MPI Halo targets (`hpc_*_mpi_halo`):**
  - `--deadlock`: Deterministic ring `MPI_Ssend` stall across ranks.
  - `--mismatch`: Divergent collective (`MPI_Bcast` on even ranks, `MPI_Barrier` on odd ranks).
  - `--nan`: Injects quiet `NaN` on rank 1 into halo buffer (`global_sum=nan`).
- **Threads / Pthreads targets (`hpc_*_threads`, `hpc_*_pthreads`):**
  - `--deadlock`: AB/BA mutex lock-order deadlock between worker threads.

## Quick Run Examples

```bash
# 4-rank MPI halo (normal, NaN injection, deadlock, collective mismatch)
mpirun --oversubscribe -np 4 ./build/bin/hpc_c_mpi_halo
mpirun --oversubscribe -np 4 ./build/bin/hpc_c_mpi_halo --nan
mpirun --oversubscribe -np 4 ./build/bin/hpc_c_mpi_halo --deadlock
mpirun --oversubscribe -np 4 ./build/bin/hpc_c_mpi_halo --mismatch

# 4-rank Hybrid MPI + OpenMP stencil (deterministic checksum=8256.000000)
OMP_NUM_THREADS=2 mpirun --oversubscribe -np 4 ./build/bin/hpc_c_hybrid_stencil

# Runtime matrix across MPI attach paths, OpenMP runtimes, and UCX/OFI transports
CI=true ./scripts/run_matrix.sh
```
