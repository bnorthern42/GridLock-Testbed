# Zig Base Target (`zig/`)

Optional Zig fixture compiled in Debug mode (`-O Debug`) with DWARF info intact into `build/bin/zig_demo`.

## Features & Checkpoints
- `build.zig`: Standard Zig build manifest preferring `.Debug` optimization.
- `src/main.zig`: Defines `Sample` struct, error union (`CalcError!f64`), slices, and a 4-step loop checkpoint (`CHECKPOINT: zig_loop_step`, expected `avg=9.00`, `count=4`).

## Build & Run

```bash
# Via scripts/build_all.sh (skipped gracefully if zig is absent)
CI=true ./scripts/build_all.sh optional
./build/bin/zig_demo

# Direct Zig invocation
zig build-exe -O Debug zig/src/main.zig -femit-bin=build/bin/zig_demo && ./build/bin/zig_demo
```

See [hpc/README.md](../hpc/README.md) for Zig native threads, MPI FFI, and hybrid worker fixtures.
