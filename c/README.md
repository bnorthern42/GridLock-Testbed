# C Base Targets (`c/`)

Self-contained C fixtures compiled with full debug symbols (`-g -O0`) spanning ISO C99, C11, C17, and C23.

| Directory | Target(s) | Standard | GridLock Features Exercised |
| :--- | :--- | :--- | :--- |
| `c/c99/` | `c99_demo` | `-std=c99` | VLAs, designated initializers, `<stdbool.h>`, DWARF struct padding (`PaddedPacket` vs `CompactPacket` vs `CacheLineRow`) |
| `c/c11/` | `c11_demo` | `-std=c11` | `_Generic`, `_Alignas(64)` / `_Alignof`, `_Static_assert`, `<stdatomic.h>` fetch-add and CAS |
| `c/c17/` | `c17_demo` | `-std=c17` | Dynamic arrays (Array Plotter, Memory Diff), watchpoints (`watched_counter`, `state.energy`), 12-step and 10k-step tracepoint/timepoint loops |
| `c/c17/` | `c17_diagnostics_demo` | `-std=c17` | Intentional `-Wall -Wextra` warnings for `clangd` diagnostics and Fix All QA |
| `c/c17/` | `c17_conflict_demo` | `-std=c17` | Protected Git merge-conflict fixture diverged by `test/merge-conflict` |
| `c/c23/` | `c23_demo` | `-std=c23` / `-std=c2x` | Build-gated `constexpr`, `nullptr`, native `bool`/`true`/`false`, `typeof`, binary literals |

## Build & Run

```bash
# Bazel
CI=true bazel build //c/...
./bazel-bin/c/c17/c17_demo

# Direct CMake build script
CI=true ./scripts/build_all.sh core
./build/bin/c99_demo
./build/bin/c17_demo
```

See [TEST_CHECKPOINTS.md](../TEST_CHECKPOINTS.md) for exact `CHECKPOINT:` anchors and expected values.
