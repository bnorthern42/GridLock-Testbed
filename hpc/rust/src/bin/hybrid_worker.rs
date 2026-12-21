// GridLock HPC Fixture: Rust Hybrid MPI + Native Threads (hpc_rust_hybrid)
// Exercises: MPI_THREAD_FUNNELED via C-ABI shim combined with std::thread
// workers per rank and deterministic MPI_Allreduce checksum (212.00 for 4 ranks).
// Flags: none (run with mpirun -np 4). Expected exit: 0.
use std::ffi::c_int;
use std::sync::{Arc, Mutex};
use std::thread;

extern "C" {
    fn gl_mpi_init_funneled(provided: *mut c_int) -> c_int;
    fn gl_mpi_rank() -> c_int;
    fn gl_mpi_size() -> c_int;
    fn gl_mpi_allreduce_sum_double(local_val: f64) -> f64;
    fn gl_mpi_finalize();
}

fn main() {
    let mut provided: c_int = 0;
    unsafe {
        gl_mpi_init_funneled(&mut provided);
        let rank = gl_mpi_rank();
        let size = gl_mpi_size();

        let local_sum = Arc::new(Mutex::new(0.0f64));
        let mut handles = Vec::new();

        for tid in 0..2 {
            let acc = Arc::clone(&local_sum);
            handles.push(thread::spawn(move || {
                let partial = (rank + 1) as f64 * 10.0 + (tid + 1) as f64;
                let mut guard = acc.lock().unwrap();
                *guard += partial;
            }));
        }

        for h in handles {
            h.join().unwrap();
        }

        let local_val = *local_sum.lock().unwrap();
        let global_sum = gl_mpi_allreduce_sum_double(local_val);

        // CHECKPOINT: hpc_rust_hybrid_done
        if rank == 0 {
            println!(
                "hpc_rust_hybrid: ranks={} provided={} checksum={:.2}",
                size, provided, global_sum
            );
        }

        gl_mpi_finalize();
    }
}
