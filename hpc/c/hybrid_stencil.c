/*
 * GridLock HPC Fixture: C Hybrid MPI + OpenMP Stencil (hpc_c_hybrid_stencil)
 * Exercises: MPI_THREAD_FUNNELED initialization, periodic halo MPI_Sendrecv
 * on the main thread, OpenMP parallel-for stencil updates, and a deterministic
 * global checksum (8256.000000 for 4 ranks).
 * Flags: none (run with OMP_NUM_THREADS=2 mpirun -np 4). Expected exit: 0.
 */
#include <mpi.h>
#include <omp.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    int provided = 0;
    MPI_Init_thread(&argc, &argv, MPI_THREAD_FUNNELED, &provided);

    int rank = 0;
    int size = 1;
    MPI_Comm_rank(MPI_COMM_WORLD, &rank);
    MPI_Comm_size(MPI_COMM_WORLD, &size);

    const int n_local = 32;
    double *curr = (double *)calloc((size_t)(n_local + 2), sizeof(double));
    double *next = (double *)calloc((size_t)(n_local + 2), sizeof(double));
    if (!curr || !next) {
        free(curr);
        free(next);
        MPI_Abort(MPI_COMM_WORLD, 1);
    }

    for (int i = 1; i <= n_local; ++i) {
        curr[i] = (double)(rank * n_local + i);
    }

    int left = (rank - 1 + size) % size;
    int right = (rank + 1) % size;

    for (int step = 0; step < 6; ++step) {
        MPI_Sendrecv(&curr[n_local], 1, MPI_DOUBLE, right, 1,
                     &curr[0], 1, MPI_DOUBLE, left, 1,
                     MPI_COMM_WORLD, MPI_STATUS_IGNORE);
        MPI_Sendrecv(&curr[1], 1, MPI_DOUBLE, left, 2,
                     &curr[n_local + 1], 1, MPI_DOUBLE, right, 2,
                     MPI_COMM_WORLD, MPI_STATUS_IGNORE);

        #pragma omp parallel for schedule(static)
        for (int i = 1; i <= n_local; ++i) {
            next[i] = 0.25 * curr[i - 1] + 0.5 * curr[i] + 0.25 * curr[i + 1];
        }

        double *tmp = curr;
        curr = next;
        next = tmp;
    }

    double local_checksum = 0.0;
    #pragma omp parallel for reduction(+:local_checksum)
    for (int i = 1; i <= n_local; ++i) {
        local_checksum += curr[i];
    }

    double global_checksum = 0.0;
    MPI_Allreduce(&local_checksum, &global_checksum, 1, MPI_DOUBLE, MPI_SUM, MPI_COMM_WORLD);

    /* CHECKPOINT: hpc_c_hybrid_done */
    if (rank == 0) {
        printf("hpc_c_hybrid_stencil: ranks=%d provided=%d checksum=%.6f\n",
               size, provided, global_checksum);
    }

    free(curr);
    free(next);
    MPI_Finalize();
    return 0;
}
