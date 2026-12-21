/*
 * GridLock Fixture: AArch64 (ARMv8-A) Assembly Demo (asm/aarch64/neon_demo.s)
 * Exercises: general-purpose registers (x9..x11), NEON 4x float32 registers (v0..v2),
 * and stack-frame store/load checkpoints ([sp, #16]).
 *
 * AAPCS64 args:
 *   x0 = int64_t *scalar_out
 *   x1 = const float *a
 *   x2 = const float *b
 *   x3 = float *out
 */
    .text
    .global aarch64_neon_demo
    .type aarch64_neon_demo, %function
aarch64_neon_demo:
    stp     x29, x30, [sp, #-48]!
    mov     x29, sp

    /* Save scalar checkpoints on the stack frame */
    mov     x9, #42
    mov     x10, #100
    add     x11, x9, x10
    str     x11, [sp, #16]
    str     x11, [x0]

    /* NEON 4x float32 vector add: out = a + b */
    ld1     {v0.4s}, [x1]
    ld1     {v1.4s}, [x2]
    fadd    v2.4s, v0.4s, v1.4s
    st1     {v2.4s}, [x3]

    ldr     x0, [sp, #16]
    ldp     x29, x30, [sp], #48
    ret
    .size aarch64_neon_demo, .-aarch64_neon_demo

    .section .note.GNU-stack,"",@progbits
