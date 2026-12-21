// GridLock HPC Fixture: Odin MPI Ring Halo Exchange (hpc_odin_mpi_halo)
// Exercises: Odin C-ABI FFI into mpi_shim.c, rank-indexed struct inspection,
// asymmetric heap allocation, halo exchange, and fault-injection flags.
// Flags: --deadlock, --mismatch, --nan. Expected exit: 0 (normal / --nan).
package main

import "core:c"
import "core:fmt"
import "core:math"
import "core:os"

foreign {
    gl_mpi_init                 :: proc() -> c.int ---
    gl_mpi_rank                 :: proc() -> c.int ---
    gl_mpi_size                 :: proc() -> c.int ---
    gl_mpi_barrier              :: proc() ---
    gl_mpi_ssend_double         :: proc(val: f64, dest: c.int, tag: c.int) ---
    gl_mpi_recv_double          :: proc(src: c.int, tag: c.int) -> f64 ---
    gl_mpi_bcast_int            :: proc(val: ^c.int, root: c.int) ---
    gl_mpi_sendrecv_double      :: proc(send_val: f64, dest: c.int, src: c.int, tag: c.int) -> f64 ---
    gl_mpi_allreduce_sum_double :: proc(local_val: f64) -> f64 ---
    gl_mpi_finalize             :: proc() ---
}

RankDomain :: struct {
    rank:        int,
    size:        int,
    left_rank:   int,
    right_rank:  int,
    left_ghost:  f64,
    right_ghost: f64,
    local_cells: [8]f64,
}

main :: proc() {
    gl_mpi_init()
    defer gl_mpi_finalize()

    rank := int(gl_mpi_rank())
    size := int(gl_mpi_size())

    opt_deadlock := false
    opt_mismatch := false
    opt_nan := false
    for arg in os.args[1:] {
        if arg == "--deadlock" { opt_deadlock = true }
        if arg == "--mismatch" { opt_mismatch = true }
        if arg == "--nan" { opt_nan = true }
    }

    dom := RankDomain{
        rank       = rank,
        size       = size,
        left_rank  = (rank - 1 + size) % size,
        right_rank = (rank + 1) % size,
    }
    for i in 0..<8 {
        dom.local_cells[i] = f64(rank + 1) * 10.0 + f64(i)
    }

    // Asymmetric rank allocation for heap imbalance inspection
    heap_buf := make([]f64, (size - rank) * 4096)
    defer delete(heap_buf)
    for i in 0..<len(heap_buf) {
        heap_buf[i] = f64(rank) + 0.5
    }

    // CHECKPOINT: hpc_odin_mpi_init
    gl_mpi_barrier()

    if opt_deadlock && size >= 2 {
        gl_mpi_ssend_double(f64(rank), c.int(dom.right_rank), 77)
        _ = gl_mpi_recv_double(c.int(dom.left_rank), 77)
    }

    if opt_mismatch && size >= 2 {
        val := c.int(rank)
        if rank % 2 == 0 {
            gl_mpi_bcast_int(&val, 0)
        } else {
            gl_mpi_barrier()
        }
    }

    send_right := dom.local_cells[7]
    send_left := dom.local_cells[0]
    if opt_nan && rank == 1 {
        send_right = math.nan_f64()
    }

    dom.left_ghost = gl_mpi_sendrecv_double(send_right, c.int(dom.right_rank), c.int(dom.left_rank), 10)
    dom.right_ghost = gl_mpi_sendrecv_double(send_left, c.int(dom.left_rank), c.int(dom.right_rank), 20)

    local_sum := dom.left_ghost + dom.right_ghost
    for v in dom.local_cells {
        local_sum += v
    }
    global_sum := gl_mpi_allreduce_sum_double(local_sum)

    // CHECKPOINT: hpc_odin_mpi_halo_done
    if rank == 0 {
        fmt.printf("hpc_odin_mpi_halo: ranks=%d left_ghost=%.2f right_ghost=%.2f global_sum=%.2f nan_flag=%v\n",
                   size, dom.left_ghost, dom.right_ghost, global_sum, math.is_nan(global_sum))
    }
}
