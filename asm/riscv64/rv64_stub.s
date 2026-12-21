/*
 * GridLock Fixture: Optional RISC-V 64-bit (RV64) Assembly Stub (asm/riscv64/rv64_stub.s)
 * Exercises: minimal RV64 stack frame and register add (a0 = a0 + a1).
 * Build-gated on non-riscv64 hosts so x86_64 and aarch64 builds always succeed.
 */
    .text
    .globl rv64_add_stub
    .type rv64_add_stub, @function
rv64_add_stub:
    addi    sp, sp, -16
    sd      ra, 8(sp)
    add     a0, a0, a1
    sd      a0, 0(sp)
    ld      ra, 8(sp)
    addi    sp, sp, 16
    ret
    .size rv64_add_stub, .-rv64_add_stub
