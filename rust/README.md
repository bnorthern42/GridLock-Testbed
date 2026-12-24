# Rust Base Target (`rust/`)

Optional zero-dependency Rust crate (`rust_demo`) built with Cargo's `dev` profile (`debug = true`, `opt-level = 0`) into `build/bin/rust_demo`.

## Features & Checkpoints
- `Cargo.toml`: Zero external crates (100% offline-safe).
- `src/main.rs`: Defines `Cell` struct, `OpMode` enum (`Scale`, `Offset`), iterator sum, and `CHECKPOINT: rust_mode_step` (Hit 1: `checksum=42.0`, Hit 2: `checksum=51.0`).

## Build & Run

```bash
# Via scripts/build_all.sh (skipped gracefully if cargo is absent)
CI=true ./scripts/build_all.sh optional
./build/bin/rust_demo

# Direct Cargo invocation
cargo build --manifest-path rust/Cargo.toml && ./rust/target/debug/rust_demo
```

See [hpc/README.md](../hpc/README.md) for Rust native threads, MPI FFI, and hybrid worker fixtures.
