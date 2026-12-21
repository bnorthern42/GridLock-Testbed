/*
 * GridLock HPC Fixture: C OpenMP Parallel Regions (hpc_c_omp_parallel)
 * Exercises: libgomp/OMPD thread inspection, #pragma omp parallel for reduction,
 * explicit barrier synchronization, tasking (#pragma omp task/taskwait), and
 * threadprivate storage (g_tls_accumulator).
 * Flags: none (control threads via OMP_NUM_THREADS). Expected exit: 0.
 */
#include <omp.h>
#include <stdio.h>

static int g_tls_accumulator = 0;
#pragma omp threadprivate(g_tls_accumulator)

int main(void) {
    const int n = 64;
    double data[64];
    for (int i = 0; i < n; ++i) {
        data[i] = (double)(i + 1);
    }

    double reduction_sum = 0.0;
    int task_total = 0;

    #pragma omp parallel default(none) shared(data, reduction_sum, task_total, n)
    {
        int tid = omp_get_thread_num();
        g_tls_accumulator = (tid + 1) * 10;

        #pragma omp for reduction(+:reduction_sum) schedule(static)
        for (int i = 0; i < n; ++i) {
            reduction_sum += data[i] * 2.0;
        }

        /* CHECKPOINT: hpc_c_omp_barrier */
        #pragma omp barrier

        #pragma omp single
        {
            for (int t = 1; t <= 4; ++t) {
                #pragma omp task firstprivate(t) shared(task_total)
                {
                    int local_val = t * t;
                    #pragma omp atomic
                    task_total += local_val;
                }
            }
            #pragma omp taskwait
        }
    }

    /* CHECKPOINT: hpc_c_omp_done (reduction_sum=4160.0, task_total=30) */
    printf("hpc_c_omp_parallel: reduction_sum=%.2f task_total=%d\n",
           reduction_sum, task_total);
    return (reduction_sum == 4160.0 && task_total == 30) ? 0 : 1;
}
