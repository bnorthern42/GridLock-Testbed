/*
 * GridLock HPC Fixture: C++ OpenMP Parallel Regions (hpc_cpp_omp_parallel)
 * Exercises: #pragma omp parallel for reduction, explicit barrier, OpenMP tasks
 * with atomic accumulation, and C++ thread_local storage (tls_worker_tag).
 * Flags: none (control threads via OMP_NUM_THREADS). Expected exit: 0.
 */
#include <iostream>
#include <omp.h>
#include <vector>

static thread_local int tls_worker_tag = 0;

int main() {
    const int n = 64;
    std::vector<double> values(static_cast<std::size_t>(n));
    for (int i = 0; i < n; ++i) {
        values[static_cast<std::size_t>(i)] = static_cast<double>(i + 1);
    }

    double reduction_sum = 0.0;
    int task_total = 0;

    #pragma omp parallel default(none) shared(values, reduction_sum, task_total, n)
    {
        tls_worker_tag = (omp_get_thread_num() + 1) * 100;

        #pragma omp for reduction(+:reduction_sum) schedule(static)
        for (int i = 0; i < n; ++i) {
            reduction_sum += values[static_cast<std::size_t>(i)] * 2.0;
        }

        // CHECKPOINT: hpc_cpp_omp_barrier
        #pragma omp barrier

        #pragma omp single
        {
            for (int t = 1; t <= 4; ++t) {
                #pragma omp task firstprivate(t) shared(task_total)
                {
                    int local_sq = t * t;
                    #pragma omp atomic
                    task_total += local_sq;
                }
            }
            #pragma omp taskwait
        }
    }

    // CHECKPOINT: hpc_cpp_omp_done (reduction_sum=4160.0, task_total=30)
    std::cout << "hpc_cpp_omp_parallel: reduction_sum=" << reduction_sum
              << " task_total=" << task_total
              << " main_tls=" << tls_worker_tag << "\n";
    return (reduction_sum == 4160.0 && task_total == 30) ? 0 : 1;
}
