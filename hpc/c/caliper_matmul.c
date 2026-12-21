/*
 * GridLock HPC Fixture: C Caliper Profiling Hook (hpc_c_caliper_matmul)
 * Exercises: optional #ifdef USE_CALIPER region annotations comparing cache-unfriendly
 * ijk vs cache-friendly ikj 32x32 matrix multiplication loop orders.
 * Compiles cleanly with no-op macros when Caliper is disabled.
 * Flags: none. Expected exit: 0.
 */
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>

#ifdef USE_CALIPER
#include <caliper/cali.h>
#define CALI_REGION_BEGIN(name) CALI_MARK_BEGIN(name)
#define CALI_REGION_END(name)   CALI_MARK_END(name)
#else
#define CALI_REGION_BEGIN(name) ((void)0)
#define CALI_REGION_END(name)   ((void)0)
#endif

static void matmul_ijk(const double *A, const double *B, double *C, size_t n) {
    CALI_REGION_BEGIN("matmul_ijk");
    for (size_t i = 0; i < n; ++i) {
        for (size_t j = 0; j < n; ++j) {
            double acc = 0.0;
            for (size_t k = 0; k < n; ++k) {
                acc += A[i * n + k] * B[k * n + j];
            }
            C[i * n + j] = acc;
        }
    }
    CALI_REGION_END("matmul_ijk");
}

static void matmul_ikj(const double *A, const double *B, double *C, size_t n) {
    CALI_REGION_BEGIN("matmul_ikj");
    for (size_t i = 0; i < n * n; ++i) {
        C[i] = 0.0;
    }
    for (size_t i = 0; i < n; ++i) {
        for (size_t k = 0; k < n; ++k) {
            double a_ik = A[i * n + k];
            for (size_t j = 0; j < n; ++j) {
                C[i * n + j] += a_ik * B[k * n + j];
            }
        }
    }
    CALI_REGION_END("matmul_ikj");
}

int main(void) {
    const size_t n = 32;
    double *A = (double *)malloc(n * n * sizeof(double));
    double *B = (double *)malloc(n * n * sizeof(double));
    double *C1 = (double *)malloc(n * n * sizeof(double));
    double *C2 = (double *)malloc(n * n * sizeof(double));
    if (!A || !B || !C1 || !C2) {
        free(A); free(B); free(C1); free(C2);
        return 1;
    }

    for (size_t i = 0; i < n * n; ++i) {
        A[i] = (double)((i % 7) + 1) * 0.25;
        B[i] = (double)((i % 5) + 1) * 0.5;
    }

    matmul_ijk(A, B, C1, n);
    matmul_ikj(A, B, C2, n);

    double sum1 = 0.0, sum2 = 0.0;
    for (size_t i = 0; i < n * n; ++i) {
        sum1 += C1[i];
        sum2 += C2[i];
    }

    /* CHECKPOINT: hpc_c_caliper_done */
    printf("hpc_c_caliper_matmul: n=%zu ijk_sum=%.4f ikj_sum=%.4f\n", n, sum1, sum2);

    free(A); free(B); free(C1); free(C2);
    return 0;
}
