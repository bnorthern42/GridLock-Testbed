/*
 * GridLock Fixture: x86_64 Assembly Driver (asm_host_demo on x86_64)
 * Exercises: C-to-ASM ABI calls, GPR/SSE2/AVX2 Registers & Disassembly panes.
 * Runtime CPUID guard invokes x86_avx2_add4 only when host supports AVX2.
 * Flags: none. Expected exit: 0.
 */
#include <stdint.h>
#include <stdio.h>

/* Implemented in asm/x86_64/simd_demo.s (System V AMD64 ABI) */
extern int64_t x86_scalar_and_sse_demo(int64_t *scalar_out, const double *a, const double *b, double *out);
extern void x86_avx2_add4(const double *a, const double *b, double *out);

int main(void) {
    int64_t scalar_out = 0;
    double a[4] = {1.5, 2.5, 3.5, 4.5};
    double b[4] = {0.5, 1.5, 2.5, 3.5};
    double sse_out[2] = {0.0, 0.0};
    double avx_out[4] = {0.0, 0.0, 0.0, 0.0};

    int64_t ret = x86_scalar_and_sse_demo(&scalar_out, a, b, sse_out);

    int has_avx2 = 0;
#if defined(__GNUC__) || defined(__clang__)
    if (__builtin_cpu_supports("avx2")) {
        has_avx2 = 1;
        x86_avx2_add4(a, b, avx_out);
    }
#endif

    /* CHECKPOINT: asm_x86_64_done (scalar_out=257, sse_out={4.0, 8.0}) */
    printf("asm_x86_64_demo: ret=%lld scalar=%lld sse=[%.1f, %.1f] avx2=%d avx=[%.1f, %.1f, %.1f, %.1f]\n",
           (long long)ret, (long long)scalar_out, sse_out[0], sse_out[1],
           has_avx2, avx_out[0], avx_out[1], avx_out[2], avx_out[3]);
    return (scalar_out == 257 && sse_out[0] == 4.0 && sse_out[1] == 8.0) ? 0 : 1;
}
