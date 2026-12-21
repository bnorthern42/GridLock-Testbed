/*
 * GridLock HPC Fixture: C-ABI MPI Shim for Rust (hpc/rust/src/mpi_shim.c)
 * Wraps opaque MPI_COMM_WORLD and MPI_* calls behind plain C symbols so Rust FFI
 * binaries stay 100% offline-safe (zero crates.io deps) and portable across MPI stacks.
 */
#include <mpi.h>

int gl_mpi_init(void) {
    return MPI_Init(NULL, NULL);
}

int gl_mpi_init_funneled(int *provided) {
    return MPI_Init_thread(NULL, NULL, MPI_THREAD_FUNNELED, provided);
}

int gl_mpi_rank(void) {
    int rank = 0;
    MPI_Comm_rank(MPI_COMM_WORLD, &rank);
    return rank;
}

int gl_mpi_size(void) {
    int size = 1;
    MPI_Comm_size(MPI_COMM_WORLD, &size);
    return size;
}

void gl_mpi_barrier(void) {
    MPI_Barrier(MPI_COMM_WORLD);
}

void gl_mpi_ssend_double(double val, int dest, int tag) {
    MPI_Ssend(&val, 1, MPI_DOUBLE, dest, tag, MPI_COMM_WORLD);
}

double gl_mpi_recv_double(int src, int tag) {
    double val = 0.0;
    MPI_Recv(&val, 1, MPI_DOUBLE, src, tag, MPI_COMM_WORLD, MPI_STATUS_IGNORE);
    return val;
}

void gl_mpi_bcast_int(int *val, int root) {
    MPI_Bcast(val, 1, MPI_INT, root, MPI_COMM_WORLD);
}

double gl_mpi_sendrecv_double(double send_val, int dest, int src, int tag) {
    double recv_val = 0.0;
    MPI_Sendrecv(&send_val, 1, MPI_DOUBLE, dest, tag,
                 &recv_val, 1, MPI_DOUBLE, src, tag,
                 MPI_COMM_WORLD, MPI_STATUS_IGNORE);
    return recv_val;
}

double gl_mpi_allreduce_sum_double(double local_val) {
    double global_val = 0.0;
    MPI_Allreduce(&local_val, &global_val, 1, MPI_DOUBLE, MPI_SUM, MPI_COMM_WORLD);
    return global_val;
}

void gl_mpi_finalize(void) {
    MPI_Finalize();
}
