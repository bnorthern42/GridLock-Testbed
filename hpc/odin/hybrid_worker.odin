// GridLock HPC Fixture: Odin Hybrid MPI + Native Threads (hpc_odin_hybrid)
// Exercises: MPI_THREAD_FUNNELED via C-ABI shim combined with core:thread
// workers per rank and deterministic MPI_Allreduce checksum (212.00 for 4 ranks).
// Flags: none (run with mpirun -np 4). Expected exit: 0.
package main

import "core:c"
import "core:fmt"
import "core:sync"
import "core:thread"

foreign {
    gl_mpi_init_funneled        :: proc(provided: ^c.int) -> c.int ---
    gl_mpi_rank                 :: proc() -> c.int ---
    gl_mpi_size                 :: proc() -> c.int ---
    gl_mpi_allreduce_sum_double :: proc(local_val: f64) -> f64 ---
    gl_mpi_finalize             :: proc() ---
}

WorkerCtx :: struct {
    rank:      int,
    tid:       int,
    mtx:       ^sync.Mutex,
    local_sum: ^f64,
}

hybrid_thread_proc :: proc(t: ^thread.Thread) {
    ctx := (^WorkerCtx)(t.data)
    partial := f64(ctx.rank + 1) * 10.0 + f64(ctx.tid + 1)
    sync.mutex_lock(ctx.mtx)
    ctx.local_sum^ += partial
    sync.mutex_unlock(ctx.mtx)
}

main :: proc() {
    provided: c.int = 0
    gl_mpi_init_funneled(&provided)
    defer gl_mpi_finalize()

    rank := int(gl_mpi_rank())
    size := int(gl_mpi_size())

    mtx: sync.Mutex
    local_sum := 0.0
    ctxs: [2]WorkerCtx
    threads: [2]^thread.Thread

    for i in 0..<2 {
        ctxs[i] = WorkerCtx{rank = rank, tid = i, mtx = &mtx, local_sum = &local_sum}
        threads[i] = thread.create(hybrid_thread_proc)
        threads[i].data = &ctxs[i]
        thread.start(threads[i])
    }
    for i in 0..<2 {
        thread.join(threads[i])
        thread.destroy(threads[i])
    }

    global_sum := gl_mpi_allreduce_sum_double(local_sum)

    // CHECKPOINT: hpc_odin_hybrid_done
    if rank == 0 {
        fmt.printf("hpc_odin_hybrid: ranks=%d provided=%d checksum=%.2f\n", size, int(provided), global_sum)
    }
}
