# Refactoring, Navigation & Diagnostics Fixtures (`refactor/`)

Multi-file C++ and Fortran fixtures designed for testing LSP navigation, refactoring actions, and diagnostics in GridLock (`clangd`, `fortls`, and Fix All).

## Files & Purposes

| File(s) | Target | GridLock Features Exercised |
| :--- | :--- | :--- |
| `flux_solver.hpp`, `flux_solver.cpp`, `main.cpp` | `refactor_demo` (CMake) / `refactor_main` (Bazel) | Cross-file **Rename** (`compute_flux_step`), **Extract Function** (marked loop block), **Go-to-Definition**, **Call Hierarchy (`Ctrl+Alt+H`)**, and **Type Hierarchy (`Shift+Alt+H` on `FluxModel`)** |
| `clean_sample.cpp` vs `warnings_sample.cpp` | `refactor_clean_cpp`, `refactor_warnings_cpp` | Zero-warning vs intentional-warning C++ pair for `clangd` diagnostics and `Fix All` |
| `clean_sample.f90` vs `warnings_sample.f90` | `refactor_clean_f90`, `refactor_warnings_f90` | Zero-warning vs intentional-warning Fortran pair for `fortls` / `gfortran -Wall` diagnostics |

## Build & Run

```bash
# Bazel
CI=true bazel build //refactor/...
./bazel-bin/refactor/refactor_main

# Direct CMake build script
CI=true ./scripts/build_all.sh core
./build/bin/refactor_demo
```

After testing destructive Rename or Extract Function operations, restore the repository cleanly with `./scripts/reset_testbed.sh`.
