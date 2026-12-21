#include <compare>
#include <concepts>
#include <iostream>
#include <numeric>
#include <ranges>
#include <span>
#include <string>
#include <vector>

#if __has_include(<format>)
#include <format>
#endif

template <typename T>
concept NumericScalar = std::integral<T> || std::floating_point<T>;

struct VersionTag {
    int major;
    int minor;
    int patch;
    auto operator<=>(const VersionTag &) const = default;
};

template <NumericScalar T>
T sum_span(std::span<const T> values) {
    T acc{};
    for (T v : values) {
        acc += v;
    }
    return acc;
}

int main() {
    std::vector<int> data = {1, 2, 3, 4, 5, 6, 7, 8};
    std::vector<int> even_squares;

    for (int v : data | std::views::filter([](int x) { return x % 2 == 0; })
                      | std::views::transform([](int x) { return x * x; })) {
        even_squares.push_back(v);
    }

    int total = sum_span<int>(even_squares);
    VersionTag v1{0, 18, 0};
    VersionTag v2{0, 19, 0};
    bool ordered = (v1 < v2);

#if defined(__cpp_lib_format) && __cpp_lib_format >= 201907L
    std::string msg = std::format("cpp20_demo: even_sq_sum={} ordered={}", total, ordered ? 1 : 0);
#else
    std::string msg = "cpp20_demo: even_sq_sum=" + std::to_string(total)
                      + " ordered=" + (ordered ? "1" : "0");
#endif

    // CHECKPOINT: cpp20_summary (total=120, ordered=true)
    std::cout << msg << "\n";
    return (total == 120 && ordered) ? 0 : 1;
}
