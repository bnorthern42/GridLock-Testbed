/*
 * GridLock Fixture: AArch64 Assembly Driver (asm_host_demo on aarch64)
 * Exercises: AAPCS64 C-to-ASM ABI calls, GPR + NEON vector registers, and stack-frame checkpoints.
 * Flags: none. Expected exit: 0.
 */
#include <stdint.h>
#include <stdio.h>

/* Implemented in asm/aarch64/neon_demo.s (AAPCS64 ABI) */
extern int64_t aarch64_neon_demo(int64_t *scalar_out, const float *a, const float *b, float *out);

int main(void) {
    int64_t scalar_out = 0;
    float a[4] = {1.0f, 2.0f, 3.0f, 4.0f};
    float b[4] = {10.0f, 20.0f, 30.0f, 40.0f};
    float out[4] = {0.0f, 0.0f, 0.0f, 0.0f};

    int64_t ret = aarch64_neon_demo(&scalar_out, a, b, out);
    /* CHECKPOINT: asm_aarch64_done (scalar_out=142, out={11,22,33,44}) */
    printf("asm_aarch64_demo: ret=%lld scalar=%lld out=[%.1f, %.1f, %.1f, %.1f]\n",
           (long long)ret, (long long)scalar_out, out[0], out[1], out[2], out[3]);
    return (scalar_out == 142 && out[3] == 44.0f) ? 0 : 1;
}
