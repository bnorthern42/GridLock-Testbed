# C++ Base Targets (`cpp/`)

Self-contained C++ fixtures compiled with full debug symbols (`-g -O0`) spanning C++11, C++17, C++20, and C++23.

| Directory | Target | Standard | GridLock Features Exercised |
| :--- | :--- | :--- | :--- |
| `cpp/cpp11/` | `cpp11_demo` | `-std=c++11` | `std::unique_ptr`, `std::shared_ptr`, move semantics (`MoveBuffer`), lambdas, `std::unordered_map`, range-for |
| `cpp/cpp17/` | `cpp17_demo` | `-std=c++17` | Structured bindings, `std::optional`, `std::variant` + `std::visit`, `if constexpr`, `std::string_view` |
| `cpp/cpp20/` | `cpp20_demo` | `-std=c++20` | Concepts (`NumericScalar`), `std::ranges`/`std::views`, `std::span`, `<=>`, guarded `std::format` |
| `cpp/cpp23/` | `cpp23_demo` | `-std=c++23` | Class hierarchy (`SolverBase`), templates (`GridField<T>`), STL containers, guarded `std::expected`, catchpoints, heap churn |

## `cpp23_demo` Runtime Flags

- `--sigusr1`: Raises `SIGUSR1` (handled by `handle_sigusr1`).
- `--sigfpe`: Enables FP traps (`FE_DIVBYZERO | FE_INVALID`) and triggers `SIGFPE`.
- `--throw`: Throws and catches `std::runtime_error` for C++ exception catchpoint QA.
- `--heap-imbalance`: Amplifies allocations in `allocate_burst_large()` for heap caller inspection.

## Build & Run

```bash
# Bazel
CI=true bazel build //cpp/...
./bazel-bin/cpp/cpp23/cpp23_demo

# Direct CMake build script
CI=true ./scripts/build_all.sh core
./build/bin/cpp23_demo --sigusr1 --throw --heap-imbalance
```
