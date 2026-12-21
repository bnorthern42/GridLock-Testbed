/*
 * GridLock HPC Fixture: C++ Hybrid MPI + OpenMP Stencil (hpc_cpp_hybrid_stencil)
 * Exercises: MPI_THREAD_FUNNELED initialization, periodic halo exchange, OpenMP
 * parallel-for 1D stencil updates, and deterministic global checksum (8256.000000).
 * Flags: none (run with OMP_NUM_THREADS=2 mpirun -np 4). Expected exit: 0.
 */
#include <iomanip>
#include <iostream>
#include <mpi.h>
#include <omp.h>
#include <utility>
#include <vector>

int main(int argc, char **argv) {
    int provided = 0;
    MPI_Init_thread(&argc, &argv, MPI_THREAD_FUNNELED, &provided);

    int rank = 0;
    int size = 1;
    MPI_Comm_rank(MPI_COMM_WORLD, &rank);
    MPI_Comm_size(MPI_COMM_WORLD, &size);

    const int n_local = 32;
    std::vector<double> curr(static_cast<std::size_t>(n_local + 2), 0.0);
    std::vector<double> next(static_cast<std::size_t>(n_local + 2), 0.0);

    for (int i = 1; i <= n_local; ++i) {
        curr[static_cast<std::size_t>(i)] = static_cast<double>(rank * n_local + i);
    }

    int left = (rank - 1 + size) % size;
    int right = (rank + 1) % size;

    for (int step = 0; step < 6; ++step) {
        MPI_Sendrecv(&curr[static_cast<std::size_t>(n_local)], 1, MPI_DOUBLE, right, 1,
                     &curr[0], 1, MPI_DOUBLE, left, 1,
                     MPI_COMM_WORLD, MPI_STATUS_IGNORE);
        MPI_Sendrecv(&curr[1], 1, MPI_DOUBLE, left, 2,
                     &curr[static_cast<std::size_t>(n_local + 1)], 1, MPI_DOUBLE, right, 2,
                     MPI_COMM_WORLD, MPI_STATUS_IGNORE);

        #pragma omp parallel for schedule(static)
        for (int i = 1; i <= n_local; ++i) {
            auto idx = static_cast<std::size_t>(i);
            next[idx] = 0.25 * curr[idx - 1] + 0.5 * curr[idx] + 0.25 * curr[idx + 1];
        }

        std::swap(curr, next);
    }

    double local_checksum = 0.0;
    #pragma omp parallel for reduction(+:local_checksum)
    for (int i = 1; i <= n_local; ++i) {
        local_checksum += curr[static_cast<std::size_t>(i)];
    }

    double global_checksum = 0.0;
    MPI_Allreduce(&local_checksum, &global_checksum, 1, MPI_DOUBLE, MPI_SUM, MPI_COMM_WORLD);

    // CHECKPOINT: hpc_cpp_hybrid_done
    if (rank == 0) {
        std::cout << "hpc_cpp_hybrid_stencil: ranks=" << size
                  << " provided=" << provided
                  << " checksum=" << std::fixed << std::setprecision(6) << global_checksum << "\n";
    }

    MPI_Finalize();
    return 0;
}
