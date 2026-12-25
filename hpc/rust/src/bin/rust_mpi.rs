// GridLock E2E Fixture: Rust MPI Toolbar np Linkage Verification (rust_mpi)
// Links against system libmpi via libmpi_shim.a, performs MPI_Barrier + MPI_Allreduce,
// pauses cleanly at mpi_inspect_checkpoint, and flushes per-rank POLY_MPI stdout.
use std::ffi::c_int;
use std::io::{self, Write};
use std::sync::atomic::{AtomicI32, Ordering};

extern "C" {
    fn gl_mpi_init() -> c_int;
    fn gl_mpi_rank() -> c_int;
    fn gl_mpi_size() -> c_int;
    fn gl_mpi_barrier();
    fn gl_mpi_allreduce_sum_double(local_val: f64) -> f64;
    fn gl_mpi_finalize();
}

static MPI_PROBE: AtomicI32 = AtomicI32::new(0);

#[no_mangle]
#[inline(never)]
pub extern "C" fn mpi_inspect_checkpoint(rank: c_int, size: c_int, sum_val: c_int) {
    let v = MPI_PROBE.fetch_add(rank + size + sum_val, Ordering::SeqCst);
    MPI_PROBE.store(v + 1, Ordering::SeqCst);
}

fn main() {
    unsafe {
        gl_mpi_init();
        let rank = gl_mpi_rank();
        let size = gl_mpi_size();

        gl_mpi_barrier();
        let global_sum = gl_mpi_allreduce_sum_double((rank + 1) as f64);
        let sum_int = (global_sum + 0.5) as c_int;

        mpi_inspect_checkpoint(rank, size, sum_int);

        println!("POLY_MPI lang=rust rank={} size={} sum={}", rank, size, sum_int);
        let _ = io::stdout().flush();

        gl_mpi_barrier();
        gl_mpi_finalize();
    }
}
