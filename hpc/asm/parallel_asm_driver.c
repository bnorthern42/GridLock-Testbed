/*
 * GridLock HPC Fixture: Parallel Host-Arch Assembly Driver (hpc_asm_parallel)
 * Exercises: OpenMP parallel-for workers invoking a host-architecture SIMD
 * assembly kernel (x86_64 SSE2 or AArch64 NEON) for ABI and register inspection
 * alongside multithreaded execution. Flags: none. Expected exit: 0 (total=408.0).
 */
#include <omp.h>
#include <stdio.h>

extern void hpc_asm_scale_pair(const double *in_pair, double *out_pair, double scale);

int main(void) {
    const int n_pairs = 8;
    double input[16];
    double output[16];

    for (int i = 0; i < 16; ++i) {
        input[i] = (double)(i + 1);
        output[i] = 0.0;
    }

    #pragma omp parallel for schedule(static)
    for (int p = 0; p < n_pairs; ++p) {
        hpc_asm_scale_pair(&input[p * 2], &output[p * 2], 3.0);
    }

    double total = 0.0;
    for (int i = 0; i < 16; ++i) {
        total += output[i];
    }

    /* CHECKPOINT: hpc_asm_parallel_done (total=408.0) */
    printf("hpc_asm_parallel: total=%.2f out[0]=%.1f out[15]=%.1f\n", total, output[0], output[15]);
    return (total == 408.0) ? 0 : 1;
}
