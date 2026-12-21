// GridLock HPC Fixture: Rust MPI Ring Halo Exchange (hpc_rust_mpi_halo)
// Exercises: Rust extern "C" FFI into libmpi_shim.a, rank-indexed struct inspection,
// asymmetric Vec<f64> heap allocation, halo exchange, and fault-injection flags.
// Flags: --deadlock, --mismatch, --nan. Expected exit: 0 (normal / --nan).
use std::env;
use std::ffi::c_int;

extern "C" {
    fn gl_mpi_init() -> c_int;
    fn gl_mpi_rank() -> c_int;
    fn gl_mpi_size() -> c_int;
    fn gl_mpi_barrier();
    fn gl_mpi_ssend_double(val: f64, dest: c_int, tag: c_int);
    fn gl_mpi_recv_double(src: c_int, tag: c_int) -> f64;
    fn gl_mpi_bcast_int(val: *mut c_int, root: c_int);
    fn gl_mpi_sendrecv_double(send_val: f64, dest: c_int, src: c_int, tag: c_int) -> f64;
    fn gl_mpi_allreduce_sum_double(local_val: f64) -> f64;
    fn gl_mpi_finalize();
}

#[allow(dead_code)]
#[derive(Debug)]
struct RankDomain {
    rank: i32,
    size: i32,
    left_rank: i32,
    right_rank: i32,
    left_ghost: f64,
    right_ghost: f64,
    local_cells: [f64; 8],
}

fn main() {
    let args: Vec<String> = env::args().collect();
    let opt_deadlock = args.iter().any(|a| a == "--deadlock");
    let opt_mismatch = args.iter().any(|a| a == "--mismatch");
    let opt_nan = args.iter().any(|a| a == "--nan");

    unsafe {
        gl_mpi_init();
        let rank = gl_mpi_rank();
        let size = gl_mpi_size();

        let mut dom = RankDomain {
            rank,
            size,
            left_rank: (rank - 1 + size) % size,
            right_rank: (rank + 1) % size,
            left_ghost: 0.0,
            right_ghost: 0.0,
            local_cells: [0.0; 8],
        };
        for i in 0..8 {
            dom.local_cells[i] = (rank + 1) as f64 * 10.0 + i as f64;
        }

        // Asymmetric rank allocation for heap imbalance inspection
        let heap_buf: Vec<f64> = vec![rank as f64 + 0.5; ((size - rank) as usize) * 4096];

        // CHECKPOINT: hpc_rust_mpi_init
        gl_mpi_barrier();

        if opt_deadlock && size >= 2 {
            gl_mpi_ssend_double(rank as f64, dom.right_rank, 77);
            let _ = gl_mpi_recv_double(dom.left_rank, 77);
        }

        if opt_mismatch && size >= 2 {
            let mut val: c_int = rank;
            if rank % 2 == 0 {
                gl_mpi_bcast_int(&mut val, 0);
            } else {
                gl_mpi_barrier();
            }
        }

        let mut send_right = dom.local_cells[7];
        let send_left = dom.local_cells[0];
        if opt_nan && rank == 1 {
            send_right = f64::NAN;
        }

        dom.left_ghost = gl_mpi_sendrecv_double(send_right, dom.right_rank, dom.left_rank, 10);
        dom.right_ghost = gl_mpi_sendrecv_double(send_left, dom.left_rank, dom.right_rank, 20);

        let local_sum: f64 = dom.left_ghost + dom.right_ghost + dom.local_cells.iter().sum::<f64>();
        let global_sum = gl_mpi_allreduce_sum_double(local_sum);

        // CHECKPOINT: hpc_rust_mpi_halo_done
        if rank == 0 {
            println!(
                "hpc_rust_mpi_halo: ranks={} left_ghost={:.2} right_ghost={:.2} global_sum={:.2} nan={} heap_len={}",
                size,
                dom.left_ghost,
                dom.right_ghost,
                global_sum,
                global_sum.is_nan(),
                heap_buf.len()
            );
        }

        gl_mpi_finalize();
    }
}
