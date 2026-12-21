/*
 * GridLock HPC Fixture: AArch64 Parallel NEON Kernel (hpc/asm/simd_kernel_aarch64.s)
 * Exercises: NEON 2x float64 lane broadcast (dup v1.2d) and multiply (fmul) called
 * concurrently from OpenMP workers in parallel_asm_driver.c.
 * AAPCS64 ABI: x0 = const double *in, x1 = double *out, d0 = double scale
 * Breakpoint label: hpc_asm_store_checkpoint
 */
    .text
    .global hpc_asm_scale_pair
    .type hpc_asm_scale_pair, %function
hpc_asm_scale_pair:
    stp     x29, x30, [sp, #-16]!
    mov     x29, sp
    dup     v1.2d, v0.d[0]
    ld1     {v2.2d}, [x0]
    fmul    v2.2d, v2.2d, v1.2d
hpc_asm_store_checkpoint:
    st1     {v2.2d}, [x1]
    ldp     x29, x30, [sp], #16
    ret
    .size hpc_asm_scale_pair, .-hpc_asm_scale_pair

    .section .note.GNU-stack,"",@progbits
