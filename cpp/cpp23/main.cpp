/*
 * GridLock Fixture: C++23 Base Target (cpp23_demo)
 * Exercises: polymorphism & templates (Type/Call Hierarchy), STL containers, guarded
 * std::expected, signal/exception catchpoints, and asymmetric heap caller tracking.
 * Flags:
 *   --sigusr1         Raise SIGUSR1 (handled by handle_sigusr1)
 *   --sigfpe          Enable FP traps and trigger SIGFPE (1.0 / 0.0)
 *   --throw           Throw and catch std::runtime_error for catchpoint QA
 *   --heap-imbalance  Amplify allocate_burst_large() allocations for heap profiler QA
 * Expected exit: 0 (unless --sigfpe terminates on unhandled trap).
 */
#include <cfenv>
#include <csignal>
#include <cstddef>
#include <cstring>
#include <deque>
#include <iostream>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#if defined(__GLIBC__) && defined(__linux__)
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <fenv.h>
#endif

#if __has_include(<expected>)
#include <expected>
#endif

static volatile sig_atomic_t g_usr1_received = 0;

static void handle_sigusr1(int sig) {
    if (sig == SIGUSR1) {
        g_usr1_received = 1;
    }
}

class SolverBase {
public:
    virtual ~SolverBase() = default;
    virtual std::string name() const = 0;
    virtual double step(double value, double dt) const = 0;
};

class AdvectionSolver : public SolverBase {
public:
    std::string name() const override { return "AdvectionSolver"; }
    double step(double value, double dt) const override { return value - 0.5 * dt * value; }
};

class DiffusionSolver : public SolverBase {
public:
    std::string name() const override { return "DiffusionSolver"; }
    double step(double value, double dt) const override { return value * (1.0 - 0.25 * dt); }
};

template <typename T>
class GridField {
public:
    explicit GridField(std::size_t n, T init) : cells_(n, init) {}
    void apply(const SolverBase &solver, double dt) {
        for (auto &c : cells_) {
            c = static_cast<T>(solver.step(static_cast<double>(c), dt));
        }
    }
    T sum() const {
        T total{};
        for (const auto &c : cells_) {
            total += c;
        }
        return total;
    }
    std::size_t size() const { return cells_.size(); }

private:
    std::vector<T> cells_;
};

#if defined(__cpp_lib_expected) && __cpp_lib_expected >= 202202L
static std::expected<double, std::string> safe_divide(double a, double b) {
    if (b == 0.0) {
        return std::unexpected("division by zero");
    }
    return a / b;
}
#endif

static std::vector<double> *allocate_burst_small(std::size_t count) {
    return new std::vector<double>(count, 1.0);
}

static std::vector<double> *allocate_burst_large(std::size_t count) {
    return new std::vector<double>(count, 2.0);
}

static void run_heap_churn(bool imbalanced) {
    std::deque<std::vector<double> *> small_blocks;
    std::deque<std::vector<double> *> large_blocks;

    for (int i = 0; i < 8; ++i) {
        small_blocks.push_back(allocate_burst_small(64));
        large_blocks.push_back(allocate_burst_large(imbalanced ? 4096 : 256));
    }

    // CHECKPOINT: cpp23_heap_churn (small_blocks.size()=8, large_blocks.size()=8)
    for (auto *p : small_blocks) {
        delete p;
    }
    for (auto *p : large_blocks) {
        delete p;
    }
}

int main(int argc, char **argv) {
    bool trigger_sigusr1 = false;
    bool trigger_sigfpe = false;
    bool trigger_throw = false;
    bool trigger_imbalance = false;

    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--sigusr1") == 0) {
            trigger_sigusr1 = true;
        } else if (std::strcmp(argv[i], "--sigfpe") == 0) {
            trigger_sigfpe = true;
        } else if (std::strcmp(argv[i], "--throw") == 0) {
            trigger_throw = true;
        } else if (std::strcmp(argv[i], "--heap-imbalance") == 0) {
            trigger_imbalance = true;
        }
    }

    std::signal(SIGUSR1, handle_sigusr1);

    std::vector<std::unique_ptr<SolverBase>> solvers;
    solvers.push_back(std::make_unique<AdvectionSolver>());
    solvers.push_back(std::make_unique<DiffusionSolver>());

    GridField<double> field(16, 10.0);
    std::map<std::string, double> history;
    for (const auto &solver : solvers) {
        field.apply(*solver, 0.2);
        history[solver->name()] = field.sum();
    }

    double expected_val = 0.0;
#if defined(__cpp_lib_expected) && __cpp_lib_expected >= 202202L
    auto div_res = safe_divide(84.0, 2.0);
    if (div_res.has_value()) {
        expected_val = *div_res;
    }
#else
    expected_val = 42.0;
#endif

    run_heap_churn(trigger_imbalance);

    if (trigger_sigusr1) {
        /* CHECKPOINT: cpp23_sigusr1 */
        std::raise(SIGUSR1);
    }

    if (trigger_throw) {
        try {
            /* CHECKPOINT: cpp23_throw */
            throw std::runtime_error("gridlock catchpoint test exception");
        } catch (const std::runtime_error &ex) {
            std::cout << "caught: " << ex.what() << "\n";
        }
    }

    if (trigger_sigfpe) {
        /* CHECKPOINT: cpp23_sigfpe */
#if defined(__GLIBC__) && defined(__linux__)
        feenableexcept(FE_DIVBYZERO | FE_INVALID);
        volatile double zero = 0.0;
        volatile double boom = 1.0 / zero;
        (void)boom;
#else
        std::raise(SIGFPE);
#endif
    }

    // CHECKPOINT: cpp23_summary (expected_val=42.0, field.sum()=136.8)
    std::cout << "cpp23_demo: field_sum=" << field.sum()
              << " expected=" << expected_val
              << " usr1=" << static_cast<int>(g_usr1_received) << "\n";
    return 0;
}
