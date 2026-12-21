#include <iostream>
#include <vector>

/* Warning-bearing C++ fixture for clangd diagnostics and Fix All testing */
static int helper_with_warnings(int used_arg, int unused_arg) {
    int unused_local = 42;
    std::vector<int> values = {2, 4, 6, 8};
    int sum = 0;

    for (int i = 0; i < values.size(); ++i) {
        sum += values[i] + used_arg;
    }
    return sum;
}

int main() {
    int unused_top = 7;
    int res = helper_with_warnings(1, 2);
    std::cout << "warnings_sample: res=" << res << "\n";
    return 0;
}
