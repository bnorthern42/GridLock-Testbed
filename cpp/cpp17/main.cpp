/*
 * GridLock Fixture: C++17 Base Target (cpp17_demo)
 * Exercises: structured bindings, std::optional, std::variant + std::visit,
 * if constexpr compile-time dispatch, and std::string_view pretty-printing.
 * Flags: none. Expected exit: 0.
 */
#include <iostream>
#include <optional>
#include <string>
#include <string_view>
#include <tuple>
#include <type_traits>
#include <variant>

using SensorReading = std::variant<int, double, std::string>;

/* Compile-time branch selection via if constexpr for arithmetic vs string types */
template <typename T>
double normalize_value(const T &val) {
    if constexpr (std::is_arithmetic_v<T>) {
        return static_cast<double>(val) * 0.5;
    } else {
        return static_cast<double>(val.size());
    }
}

static std::optional<std::tuple<std::string_view, double>> parse_channel(std::string_view tag, double raw) {
    if (tag.empty() || raw < 0.0) {
        return std::nullopt;
    }
    return std::make_tuple(tag, raw * 1.25);
}

int main() {
    auto parsed = parse_channel("temp_core0", 40.0);
    double calibrated = 0.0;
    std::string_view channel_name = "invalid";

    if (parsed.has_value()) {
        auto [name, value] = *parsed;
        channel_name = name;
        calibrated = value;
    }

    SensorReading samples[3] = {10, 4.5, std::string("ok")};
    double total = 0.0;
    for (const auto &sample : samples) {
        total += std::visit([](const auto &v) { return normalize_value(v); }, sample);
    }

    // CHECKPOINT: cpp17_summary (channel_name="temp_core0", calibrated=50.0, total=9.25)
    std::cout << "cpp17_demo: channel=" << channel_name
              << " calibrated=" << calibrated
              << " variant_total=" << total << "\n";
    return (calibrated == 50.0 && total == 9.25) ? 0 : 1;
}
