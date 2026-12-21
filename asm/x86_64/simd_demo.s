/*
 * x86_64 AT&T syntax assembly demo
 * Exercises scalar GPRs, SSE2 XMM registers, optional AVX2 YMM registers,
 * and explicit memory store checkpoints.
 *
 * System V AMD64 ABI args:
 *   %rdi = int64_t *scalar_out
 *   %rsi = const double *a
 *   %rdx = const double *b
 *   %rcx = double *out
 */
    .text
    .globl x86_scalar_and_sse_demo
    .type x86_scalar_and_sse_demo, @function
x86_scalar_and_sse_demo:
    pushq   %rbp
    movq    %rsp, %rbp
    subq    $32, %rsp

    /* Scalar arithmetic in GPRs */
    movq    $10, %rax
    movq    $25, %r10
    imulq   %r10, %rax          /* %rax = 250 */
    addq    $7, %rax            /* %rax = 257 */
    movq    %rax, -8(%rbp)
checkpoint_store_scalar:
    movq    %rax, (%rdi)        /* store scalar_out = 257 */

    /* SSE2 vector arithmetic on 2 doubles: out = 2 * (a + b) */
    movupd  (%rsi), %xmm0       /* a[0..1] */
    movupd  (%rdx), %xmm1       /* b[0..1] */
    addpd   %xmm1, %xmm0        /* xmm0 = a + b */
    addpd   %xmm0, %xmm0        /* xmm0 = 2 * (a + b) */
checkpoint_store_simd:
    movupd  %xmm0, (%rcx)

    leave
    ret
    .size x86_scalar_and_sse_demo, .-x86_scalar_and_sse_demo

/*
 * AVX2 4x double vector add: out[0..3] = a[0..3] + b[0..3]
 * Args: %rdi = a, %rsi = b, %rdx = out
 */
    .globl x86_avx2_add4
    .type x86_avx2_add4, @function
x86_avx2_add4:
    pushq   %rbp
    movq    %rsp, %rbp
    vmovupd (%rdi), %ymm0
    vmovupd (%rsi), %ymm1
    vaddpd  %ymm1, %ymm0, %ymm2
checkpoint_store_avx2:
    vmovupd %ymm2, (%rdx)
    vzeroupper
    popq    %rbp
    ret
    .size x86_avx2_add4, .-x86_avx2_add4

    .section .note.GNU-stack,"",@progbits
