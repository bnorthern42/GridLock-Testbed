# Odin Base Target (`odin/`)

Optional Odin fixture compiled with debug symbols (`odin build odin -debug`) into `build/bin/odin_demo`.

## Features & Checkpoints
- `main.odin`: Defines `Particle` struct, contiguous slice updates (`advance_particles`), and a 5-step loop checkpoint (`CHECKPOINT: odin_loop_step`, expected `total_energy=15.00`, `last_x=8.00`).

## Build & Run

```bash
# Via scripts/build_all.sh (skipped gracefully if odin is absent)
CI=true ./scripts/build_all.sh optional
./build/bin/odin_demo

# Direct Odin invocation
odin build odin -debug -out:build/bin/odin_demo && ./build/bin/odin_demo
```

See [hpc/README.md](../hpc/README.md) for Odin native threads, MPI FFI, and hybrid worker fixtures.
