/*
 * GridLock HPC Fixture: C MPI Ring Halo Exchange (hpc_c_mpi_halo)
 * Exercises: 4-rank default (up to 32 ranks) Server Rack inspection, rank-indexed
 * struct layout, ghost-cell exchange, MPI Message Queue, Collective Alignment,
 * and asymmetric rank heap imbalance (rank 0 largest, rank N-1 smallest).
 * Flags:
 *   --deadlock  Triggers synchronous ring MPI_Ssend stall across all ranks
 *   --mismatch  Triggers divergent collective (even: MPI_Bcast, odd: MPI_Barrier)
 *   --nan       Injects quiet NaN on rank 1 into halo buffer
 * Expected exit: 0 (normal / --nan).
 */
#include <math.h>
#include <mpi.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct RankDomain {
    int rank;
    int size;
    int left_neighbor;
    int right_neighbor;
    double left_ghost;
    double right_ghost;
    double local_cells[8];
} RankDomain;

int main(int argc, char **argv) {
    MPI_Init(&argc, &argv);

    int rank = 0;
    int size = 1;
    MPI_Comm_rank(MPI_COMM_WORLD, &rank);
    MPI_Comm_size(MPI_COMM_WORLD, &size);

    bool opt_deadlock = false;
    bool opt_mismatch = false;
    bool opt_nan = false;

    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--deadlock") == 0) opt_deadlock = true;
        else if (strcmp(argv[i], "--mismatch") == 0) opt_mismatch = true;
        else if (strcmp(argv[i], "--nan") == 0) opt_nan = true;
    }

    RankDomain dom;
    dom.rank = rank;
    dom.size = size;
    dom.left_neighbor = (rank - 1 + size) % size;
    dom.right_neighbor = (rank + 1) % size;
    dom.left_ghost = 0.0;
    dom.right_ghost = 0.0;

    for (int i = 0; i < 8; ++i) {
        dom.local_cells[i] = (double)(rank + 1) * 10.0 + (double)i;
    }

    /* Asymmetric heap allocation for heap imbalance inspection (rank 0 largest, rank N-1 smallest) */
    size_t heap_elems = (size_t)(size - rank) * 4096U;
    double *rank_heap_buf = (double *)malloc(heap_elems * sizeof(double));
    if (rank_heap_buf) {
        for (size_t i = 0; i < heap_elems; ++i) {
            rank_heap_buf[i] = (double)rank + 0.5;
        }
    }

    /* CHECKPOINT: hpc_c_mpi_init (inspect dom struct and rank_heap_buf across ranks) */
    MPI_Barrier(MPI_COMM_WORLD);

    if (opt_deadlock && size >= 2) {
        double payload = (double)rank;
        double incoming = 0.0;
        /* CHECKPOINT: hpc_c_mpi_deadlock (every rank stalls in MPI_Ssend ring) */
        MPI_Ssend(&payload, 1, MPI_DOUBLE, dom.right_neighbor, 77, MPI_COMM_WORLD);
        MPI_Recv(&incoming, 1, MPI_DOUBLE, dom.left_neighbor, 77, MPI_COMM_WORLD, MPI_STATUS_IGNORE);
    }

    if (opt_mismatch && size >= 2) {
        int val = rank;
        /* CHECKPOINT: hpc_c_mpi_mismatch (divergent collective: even ranks Bcast, odd ranks Barrier) */
        if (rank % 2 == 0) {
            MPI_Bcast(&val, 1, MPI_INT, 0, MPI_COMM_WORLD);
        } else {
            MPI_Barrier(MPI_COMM_WORLD);
        }
    }

    double send_right = dom.local_cells[7];
    double send_left = dom.local_cells[0];
    if (opt_nan && rank == 1) {
        send_right = NAN;
    }

    MPI_Sendrecv(&send_right, 1, MPI_DOUBLE, dom.right_neighbor, 10,
                 &dom.left_ghost, 1, MPI_DOUBLE, dom.left_neighbor, 10,
                 MPI_COMM_WORLD, MPI_STATUS_IGNORE);

    MPI_Sendrecv(&send_left, 1, MPI_DOUBLE, dom.left_neighbor, 20,
                 &dom.right_ghost, 1, MPI_DOUBLE, dom.right_neighbor, 20,
                 MPI_COMM_WORLD, MPI_STATUS_IGNORE);

    double local_sum = dom.left_ghost + dom.right_ghost;
    for (int i = 0; i < 8; ++i) {
        local_sum += dom.local_cells[i];
    }

    double global_sum = 0.0;
    MPI_Allreduce(&local_sum, &global_sum, 1, MPI_DOUBLE, MPI_SUM, MPI_COMM_WORLD);

    /* CHECKPOINT: hpc_c_mpi_halo_done */
    if (rank == 0) {
        printf("hpc_c_mpi_halo: ranks=%d left_ghost=%.2f right_ghost=%.2f global_sum=%.2f nan_flag=%d\n",
               size, dom.left_ghost, dom.right_ghost, global_sum, (int)isnan(global_sum));
    }

    free(rank_heap_buf);
    MPI_Finalize();
    return 0;
}
