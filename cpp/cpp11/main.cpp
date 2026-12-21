/*
 * GridLock Fixture: C++11 Base Target (cpp11_demo)
 * Exercises: smart pointers (unique_ptr, shared_ptr), move semantics, lambdas,
 * std::unordered_map, and range-for inspection in Variables / Watches panes.
 * Flags: none. Expected exit: 0.
 */
#include <iostream>
#include <memory>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

/* Move-only heap buffer to verify moved-from state (size() == 0) in debugger */
class MoveBuffer {
public:
    explicit MoveBuffer(std::size_t n) : data_(n, 1.0) {}
    MoveBuffer(MoveBuffer &&other) noexcept : data_(std::move(other.data_)) {}
    MoveBuffer &operator=(MoveBuffer &&other) noexcept {
        if (this != &other) {
            data_ = std::move(other.data_);
        }
        return *this;
    }
    MoveBuffer(const MoveBuffer &) = delete;
    MoveBuffer &operator=(const MoveBuffer &) = delete;

    std::size_t size() const { return data_.size(); }
    double sum() const {
        double total = 0.0;
        for (double v : data_) {
            total += v;
        }
        return total;
    }

private:
    std::vector<double> data_;
};

int main() {
    auto unique_buf = std::unique_ptr<MoveBuffer>(new MoveBuffer(16));
    auto moved_buf = std::move(*unique_buf);
    auto shared_scale = std::make_shared<double>(2.5);

    std::unordered_map<std::string, int> weights = {
        {"alpha", 3},
        {"beta", 5},
        {"gamma", 7}
    };

    auto weighted_sum = [&shared_scale](const std::unordered_map<std::string, int> &m) {
        double acc = 0.0;
        for (const auto &kv : m) {
            acc += static_cast<double>(kv.second) * (*shared_scale);
        }
        return acc;
    };

    double map_total = weighted_sum(weights);
    double buf_total = moved_buf.sum();

    // CHECKPOINT: cpp11_summary (buf_total=16.0, map_total=37.5, unique_buf->size()=0)
    std::cout << "cpp11_demo: buf_total=" << buf_total
              << " map_total=" << map_total
              << " moved_from_size=" << unique_buf->size() << "\n";
    return (buf_total == 16.0 && map_total == 37.5) ? 0 : 1;
}
