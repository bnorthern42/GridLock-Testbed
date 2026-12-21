#include <stdio.h>

/* Intentional compiler warnings for LSP diagnostics and Fix All testing */
static int compute_with_warnings(int input_val, int unused_param) {
    int unused_local = 12345;
    unsigned int limit = 10U;
    int total = 0;

    for (int i = 0; i < limit; ++i) {
        total += input_val + i;
    }

    if (total = 55) {
        return total;
    }
    return total;
}

int main(void) {
    int unused_main_var = 99;
    int result = compute_with_warnings(1, 2);
    printf("c17_diagnostics_demo: result=%d\n", result);
    return 0;
}
