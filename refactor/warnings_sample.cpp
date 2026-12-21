/*
 * GridLock Diagnostics Fixture: Warning-Bearing C++ Sample (refactor_warnings_cpp)
 * Exercises: intentional clangd / -Wall -Wextra warnings (unused parameter,
 * unused locals, signed/unsigned loop compare) for LSP Diagnostics & Fix All QA.
 * Flags: none. Expected exit: 0 (res=24).
 */
#include <iostream>
#include <vector>

/* Warning-bearing C++ fixture for clangd diagnostics and Fix All testing */
static int helper_with_warnings(int used_arg, int unused_arg) { /* INTENTIONAL: -Wunused-parameter */
    int unused_local = 42; /* INTENTIONAL: -Wunused-variable */
    std::vector<int> values = {2, 4, 6, 8};
    int sum = 0;

    for (int i = 0; i < values.size(); ++i) { /* INTENTIONAL: -Wsign-compare */
        sum += values[i] + used_arg;
    }
    return sum;
}

int main() {
    int unused_top = 7; /* INTENTIONAL: -Wunused-variable */
    int res = helper_with_warnings(1, 2);
    std::cout << "warnings_sample: res=" << res << "\n";
    return 0;
}
