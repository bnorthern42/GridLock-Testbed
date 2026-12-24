# Bazel Custom Starlark Rules Directory (`tools/rules/`)

Reserved extension point for thin host-toolchain Bazel Starlark rules and Bzlmod repository extensions complementing the core `rules_cc` Bazel build in `MODULE.bazel`.

## Intended Rule Modules
- `fortran.bzl`: Thin host `gfortran` / `mpifort` build rules for Fortran targets.
- `odin.bzl`: Thin host `odin build -debug` rules for Odin targets.
- `zig.bzl`: Thin host `zig build-exe -O Debug` rules for Zig targets.
- `rust.bzl`: Thin host `rustc` / `cargo` debug rules for Rust targets.
- `@local_mpi` Bzlmod repository extension: Auto-detects host `mpicc --showme:compile` / `--showme:link` flags so MPI targets can be built without manual `--copt`/`--linkopt` arguments.

Until these optional Starlark rules are added, Fortran, Odin, Zig, Rust, and MPI targets build via `CMakeLists.txt` / `scripts/build_all.sh` (`CI=true ./scripts/build_all.sh all`), and C/C++ MPI targets build in Bazel by passing host `mpicc` flags (see [docs/TESTING_NON_GUI.md](../../docs/TESTING_NON_GUI.md)).
