// GridLock E2E Fixture: Odin MPI Toolbar np Linkage Verification (odin_mpi)
// Links against system libmpi via mpi_shim.c, performs MPI_Barrier + MPI_Allreduce,
// pauses cleanly at mpi_inspect_checkpoint, and flushes per-rank POLY_MPI stdout.
package main

import "core:c"
import "core:c/libc"

foreign {
    gl_mpi_init                 :: proc() -> c.int ---
    gl_mpi_rank                 :: proc() -> c.int ---
    gl_mpi_size                 :: proc() -> c.int ---
    gl_mpi_barrier              :: proc() ---
    gl_mpi_allreduce_sum_double :: proc(local_val: f64) -> f64 ---
    gl_mpi_finalize             :: proc() ---
}

g_mpi_probe: c.int = 0

@(export, link_name="mpi_inspect_checkpoint")
mpi_inspect_checkpoint :: proc "c" (rank: c.int, size: c.int, sum_val: c.int) {
    g_mpi_probe = rank + size + sum_val
    g_mpi_probe += 1
}

main :: proc() {
    gl_mpi_init()
    defer gl_mpi_finalize()

    rank := gl_mpi_rank()
    size := gl_mpi_size()

    gl_mpi_barrier()
    global_sum := gl_mpi_allreduce_sum_double(f64(rank + 1))
    sum_int := c.int(global_sum + 0.5)

    mpi_inspect_checkpoint(rank, size, sum_int)

    libc.printf("POLY_MPI lang=odin rank=%d size=%d sum=%d\n", rank, size, sum_int)
    libc.fflush(nil)
    gl_mpi_barrier()
}
