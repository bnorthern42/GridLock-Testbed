/*
 * GridLock HPC Fixture: x86_64 Parallel SIMD Kernel (hpc/asm/simd_kernel_x86_64.s)
 * Exercises: SSE2 2x double lane broadcast (movddup) and multiply (mulpd) called
 * concurrently from OpenMP workers in parallel_asm_driver.c.
 * System V AMD64 ABI: %rdi = const double *in, %rsi = double *out, %xmm0 = double scale
 * Breakpoint label: hpc_asm_store_checkpoint
 */
    .text
    .globl hpc_asm_scale_pair
    .type hpc_asm_scale_pair, @function
hpc_asm_scale_pair:
    pushq   %rbp
    movq    %rsp, %rbp
    movddup %xmm0, %xmm1        /* broadcast scale to both lanes */
    movupd  (%rdi), %xmm2       /* load 2 doubles */
    mulpd   %xmm1, %xmm2        /* scale both lanes */
hpc_asm_store_checkpoint:
    movupd  %xmm2, (%rsi)       /* store result */
    popq    %rbp
    ret
    .size hpc_asm_scale_pair, .-hpc_asm_scale_pair

    .section .note.GNU-stack,"",@progbits
