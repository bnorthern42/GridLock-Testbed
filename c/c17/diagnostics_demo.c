/*
 * GridLock Fixture: C17 Diagnostics & Fix All Target (c17_diagnostics_demo)
 * Exercises: intentional compiler/clangd warnings (unused parameter, unused locals,
 * sign-compare, and assignment inside condition) for LSP diagnostics and Fix All QA.
 * Flags: none. Expected exit: 0.
 */
#include <stdio.h>

/* Intentional compiler warnings for LSP diagnostics and Fix All testing */
static int compute_with_warnings(int input_val, int unused_param) { /* INTENTIONAL: -Wunused-parameter */
    int unused_local = 12345; /* INTENTIONAL: -Wunused-variable */
    unsigned int limit = 10U;
    int total = 0;

    for (int i = 0; i < limit; ++i) { /* INTENTIONAL: -Wsign-compare */
        total += input_val + i;
    }

    if (total = 55) { /* INTENTIONAL: -Wparentheses (assignment in condition) */
        return total;
    }
    return total;
}

int main(void) {
    int unused_main_var = 99; /* INTENTIONAL: -Wunused-variable */
    int result = compute_with_warnings(1, 2);
    printf("c17_diagnostics_demo: result=%d\n", result);
    return 0;
}
