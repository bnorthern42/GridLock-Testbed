/*
 * GridLock HPC Fixture: C++ MPI Ring Halo Exchange (hpc_cpp_mpi_halo)
 * Exercises: 4-rank default MPI halo exchange with STL containers, Server Rack
 * rank inspection, asymmetric rank heap allocation, and fault-injection modes.
 * Flags:
 *   --deadlock  Triggers synchronous ring MPI_Ssend stall across all ranks
 *   --mismatch  Triggers divergent collective (even: MPI_Bcast, odd: MPI_Barrier)
 *   --nan       Injects quiet NaN on rank 1 into halo buffer
 * Expected exit: 0 (normal / --nan).
 */
#include <cmath>
#include <cstring>
#include <iostream>
#include <limits>
#include <mpi.h>
#include <vector>

struct CppRankState {
    int rank;
    int size;
    int left;
    int right;
    double left_ghost;
    double right_ghost;
    std::vector<double> cells;
};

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
        if (std::strcmp(argv[i], "--deadlock") == 0) opt_deadlock = true;
        else if (std::strcmp(argv[i], "--mismatch") == 0) opt_mismatch = true;
        else if (std::strcmp(argv[i], "--nan") == 0) opt_nan = true;
    }

    CppRankState state{
        rank,
        size,
        (rank - 1 + size) % size,
        (rank + 1) % size,
        0.0,
        0.0,
        std::vector<double>(8, 0.0)
    };

    for (int i = 0; i < 8; ++i) {
        state.cells[static_cast<std::size_t>(i)] = static_cast<double>(rank + 1) * 10.0 + static_cast<double>(i);
    }

    // Asymmetric rank allocation for heap imbalance inspection
    std::vector<double> rank_heap(static_cast<std::size_t>(size - rank) * 4096U, static_cast<double>(rank));

    // CHECKPOINT: hpc_cpp_mpi_init
    MPI_Barrier(MPI_COMM_WORLD);

    if (opt_deadlock && size >= 2) {
        double send_val = static_cast<double>(rank);
        double recv_val = 0.0;
        MPI_Ssend(&send_val, 1, MPI_DOUBLE, state.right, 88, MPI_COMM_WORLD);
        MPI_Recv(&recv_val, 1, MPI_DOUBLE, state.left, 88, MPI_COMM_WORLD, MPI_STATUS_IGNORE);
    }

    if (opt_mismatch && size >= 2) {
        int val = rank;
        if (rank % 2 == 0) {
            MPI_Bcast(&val, 1, MPI_INT, 0, MPI_COMM_WORLD);
        } else {
            MPI_Barrier(MPI_COMM_WORLD);
        }
    }

    double send_right = state.cells.back();
    double send_left = state.cells.front();
    if (opt_nan && rank == 1) {
        send_right = std::numeric_limits<double>::quiet_NaN();
    }

    MPI_Sendrecv(&send_right, 1, MPI_DOUBLE, state.right, 10,
                 &state.left_ghost, 1, MPI_DOUBLE, state.left, 10,
                 MPI_COMM_WORLD, MPI_STATUS_IGNORE);

    MPI_Sendrecv(&send_left, 1, MPI_DOUBLE, state.left, 20,
                 &state.right_ghost, 1, MPI_DOUBLE, state.right, 20,
                 MPI_COMM_WORLD, MPI_STATUS_IGNORE);

    double local_sum = state.left_ghost + state.right_ghost;
    for (double v : state.cells) {
        local_sum += v;
    }

    double global_sum = 0.0;
    MPI_Allreduce(&local_sum, &global_sum, 1, MPI_DOUBLE, MPI_SUM, MPI_COMM_WORLD);

    // CHECKPOINT: hpc_cpp_mpi_halo_done
    if (rank == 0) {
        std::cout << "hpc_cpp_mpi_halo: ranks=" << size
                  << " left_ghost=" << state.left_ghost
                  << " right_ghost=" << state.right_ghost
                  << " global_sum=" << global_sum
                  << " nan_flag=" << (std::isnan(global_sum) ? 1 : 0)
                  << " heap_elems=" << rank_heap.size() << "\n";
    }

    MPI_Finalize();
    return 0;
}
