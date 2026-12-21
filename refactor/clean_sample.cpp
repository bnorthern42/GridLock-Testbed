/*
 * GridLock Diagnostics Fixture: Clean C++ Baseline (refactor_clean_cpp)
 * Exercises: zero-warning clangd baseline paired against refactor/warnings_sample.cpp.
 * Flags: none. Expected exit: 0 (sum=20).
 */
#include <iostream>
#include <vector>

/* Clean C++ counterpart for clangd diagnostics comparison */
int main() {
    std::vector<int> values = {2, 4, 6, 8};
    int sum = 0;
    for (int v : values) {
        sum += v;
    }
    std::cout << "clean_sample: sum=" << sum << "\n";
    return 0;
}
