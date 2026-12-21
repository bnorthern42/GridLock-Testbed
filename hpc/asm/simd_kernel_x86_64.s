/*
 * x86_64 SIMD helper called from OpenMP/pthreads parallel driver.
 * System V AMD64 ABI: %rdi = const double *in, %rsi = double *out, %xmm0 = double scale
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
