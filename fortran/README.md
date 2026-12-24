# Fortran Base Target (`fortran/`)

Modern free-form Fortran (`.f90`) fixture compiled with `-g -O0` (build-gated when `gfortran` is installed).

## Files & Features
- `stencil_mod.f90`: Module `stencil_mod` defining allocatable 2D (`8x6`) and 3D (`4x4x3`) column-major arrays, a 5-point stencil kernel (`step_stencil_2d`), and `compute_checksum`.
- `main.f90`: Runs 5 stencil iterations with `CHECKPOINT: fortran_stencil_step` and prints deterministic checksums (`checksum2d=474.0000`, `checksum3d=744.0000`).

## Build & Run

```bash
# Direct CMake build script
CI=true ./scripts/build_all.sh core
./build/bin/fortran_demo
```

See [hpc/README.md](../hpc/README.md) for Fortran MPI, OpenMP, Hybrid, Pthreads (`iso_c_binding`), and Caliper fixtures.
