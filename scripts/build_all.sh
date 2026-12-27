#!/usr/bin/env bash
# GridLock Feature Testbed: Polyglot Build & Smoke-Test Runner
# Detects available compilers/standards (CMake core, Odin, Zig, Rust, Open MPI)
# and builds every supported target with debug symbols into build/bin/.
# Usage: ./scripts/build_all.sh [all|core|optional|test]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

MODE="${1:-all}"
BUILD_DIR="$ROOT_DIR/build"
BIN_DIR="$BUILD_DIR/bin"
mkdir -p "$BIN_DIR"

log() {
    printf '[gridlock-testbed] %s\n' "$*"
}

detect_caliper() {
    if command -v pkg-config >/dev/null 2>&1 && pkg-config --exists caliper 2>/dev/null; then
        return 0
    fi
    if command -v ldconfig >/dev/null 2>&1 && ldconfig -p 2>/dev/null | grep -q 'libcaliper\.so'; then
        return 0
    fi
    local dir
    for dir in /usr/local/lib64 /usr/local/lib /usr/lib64 /usr/lib; do
        if compgen -G "${dir}/libcaliper.so*" >/dev/null 2>&1; then
            return 0
        fi
    done
    return 1
}

build_core() {
    local cmake_args=("-DCMAKE_BUILD_TYPE=Debug")
    if detect_caliper; then
        log "Detected libcaliper; configuring with -DENABLE_CALIPER=ON"
        cmake_args+=("-DENABLE_CALIPER=ON")
    else
        log "libcaliper not detected; configuring with -DENABLE_CALIPER=OFF (no-op hooks)"
        cmake_args+=("-DENABLE_CALIPER=OFF")
    fi
    log "Configuring CMake core/HPC targets (Debug, -g -O0)..."
    cmake -S "$ROOT_DIR" -B "$BUILD_DIR" "${cmake_args[@]}"
    cmake --build "$BUILD_DIR" -j"$(nproc 2>/dev/null || echo 4)"
}

build_optional() {
    # 1. Odin (base + threads + MPI/hybrid if mpicc available)
    if command -v odin >/dev/null 2>&1; then
        log "Building Odin base and threads fixtures..."
        odin build "$ROOT_DIR/odin" -debug -out:"$BIN_DIR/odin_demo"
        odin build "$ROOT_DIR/hpc/odin/threads_demo.odin" -file -debug -out:"$BIN_DIR/hpc_odin_threads"
        odin build "$ROOT_DIR/hpc/odin/threads_barrier.odin" -file -debug -out:"$BIN_DIR/odin_threads"

        if command -v mpicc >/dev/null 2>&1; then
            log "Building Odin MPI and hybrid fixtures..."
            mpicc -g -O0 -fPIC -c "$ROOT_DIR/hpc/odin/mpi_shim.c" -o "$BUILD_DIR/odin_mpi_shim.o"
            MPI_LINK_FLAGS="$(mpicc --showme:link 2>/dev/null || mpicc -show 2>/dev/null | sed 's/^[^ ]* //')"
            odin build "$ROOT_DIR/hpc/odin/mpi_halo.odin" -file -debug \
                -extra-linker-flags:"$BUILD_DIR/odin_mpi_shim.o $MPI_LINK_FLAGS -Wl,--disable-new-dtags -Wl,-rpath,/usr/lib64" \
                -out:"$BIN_DIR/hpc_odin_mpi_halo"
            odin build "$ROOT_DIR/hpc/odin/hybrid_worker.odin" -file -debug \
                -extra-linker-flags:"$BUILD_DIR/odin_mpi_shim.o $MPI_LINK_FLAGS -Wl,--disable-new-dtags -Wl,-rpath,/usr/lib64" \
                -out:"$BIN_DIR/hpc_odin_hybrid"
            odin build "$ROOT_DIR/hpc/odin/mpi_poly.odin" -file -debug \
                -extra-linker-flags:"$BUILD_DIR/odin_mpi_shim.o $MPI_LINK_FLAGS -Wl,--disable-new-dtags -Wl,-rpath,/usr/lib64" \
                -out:"$BIN_DIR/odin_mpi"
        else
            log "Skipping Odin MPI/hybrid: mpicc not found"
        fi
    else
        log "Skipping Odin targets: odin compiler not found"
    fi

    # 2. Zig (base + threads + MPI/hybrid if mpicc available)
    if command -v zig >/dev/null 2>&1; then
        log "Building Zig base and threads fixtures..."
        zig build-exe -O Debug "$ROOT_DIR/zig/src/main.zig" -femit-bin="$BIN_DIR/zig_demo"
        zig build-exe -O Debug "$ROOT_DIR/hpc/zig/src/threads_demo.zig" -femit-bin="$BIN_DIR/hpc_zig_threads"
        zig build-exe -O Debug "$ROOT_DIR/hpc/zig/src/threads_barrier.zig" -femit-bin="$BIN_DIR/zig_threads"

        if command -v mpicc >/dev/null 2>&1; then
            log "Building Zig MPI and hybrid fixtures..."
            mpicc -g -O0 -c "$ROOT_DIR/hpc/zig/mpi_shim.c" -o "$BUILD_DIR/zig_mpi_shim.o"
            ZIG_MPI_ARGS=()
            for tok in $(mpicc --showme:link 2>/dev/null || echo '-lmpi'); do
                case "$tok" in
                    -L*)
                        dir="${tok#-L}"
                        ZIG_MPI_ARGS+=("-L$dir" "-rpath" "$dir")
                        ;;
                    -l*)
                        ZIG_MPI_ARGS+=("$tok")
                        ;;
                esac
            done
            zig build-exe -O Debug -lc "$ROOT_DIR/hpc/zig/src/mpi_halo.zig" \
                "$BUILD_DIR/zig_mpi_shim.o" "${ZIG_MPI_ARGS[@]}" -femit-bin="$BIN_DIR/hpc_zig_mpi_halo"
            zig build-exe -O Debug -lc "$ROOT_DIR/hpc/zig/src/hybrid_worker.zig" \
                "$BUILD_DIR/zig_mpi_shim.o" "${ZIG_MPI_ARGS[@]}" -femit-bin="$BIN_DIR/hpc_zig_hybrid"
            zig build-exe -O Debug -lc "$ROOT_DIR/hpc/zig/src/mpi_poly.zig" \
                "$BUILD_DIR/zig_mpi_shim.o" "${ZIG_MPI_ARGS[@]}" -femit-bin="$BIN_DIR/zig_mpi"
        else
            log "Skipping Zig MPI/hybrid: mpicc not found"
        fi
    else
        log "Skipping Zig targets: zig compiler not found"
    fi

    # 3. Rust (base + threads + MPI/hybrid if mpicc available)
    if command -v cargo >/dev/null 2>&1; then
        log "Building Rust base fixture..."
        cargo build --manifest-path "$ROOT_DIR/rust/Cargo.toml"
        cp "$ROOT_DIR/rust/target/debug/rust_demo" "$BIN_DIR/rust_demo"

        if command -v mpicc >/dev/null 2>&1; then
            log "Building Rust HPC (threads, MPI, hybrid) fixtures..."
            cargo build --manifest-path "$ROOT_DIR/hpc/rust/Cargo.toml" --features mpi
            cp "$ROOT_DIR/hpc/rust/target/debug/hpc_rust_threads" "$BIN_DIR/hpc_rust_threads"
            cp "$ROOT_DIR/hpc/rust/target/debug/hpc_rust_mpi_halo" "$BIN_DIR/hpc_rust_mpi_halo"
            cp "$ROOT_DIR/hpc/rust/target/debug/hpc_rust_hybrid" "$BIN_DIR/hpc_rust_hybrid"
            cp "$ROOT_DIR/hpc/rust/target/debug/rust_threads" "$BIN_DIR/rust_threads"
            cp "$ROOT_DIR/hpc/rust/target/debug/rust_mpi" "$BIN_DIR/rust_mpi"
        else
            log "Building Rust HPC threads fixture (skipping MPI: mpicc not found)..."
            cargo build --manifest-path "$ROOT_DIR/hpc/rust/Cargo.toml"
            cp "$ROOT_DIR/hpc/rust/target/debug/hpc_rust_threads" "$BIN_DIR/hpc_rust_threads"
            cp "$ROOT_DIR/hpc/rust/target/debug/rust_threads" "$BIN_DIR/rust_threads"
        fi
    else
        log "Skipping Rust targets: cargo not found"
    fi
}

run_smoke_tests() {
    log "Running smoke tests for all built binaries..."
    local serial_bins=(
        c99_demo c11_demo c17_demo c17_diagnostics_demo c17_conflict_demo c23_demo
        cpp11_demo cpp17_demo cpp20_demo cpp23_demo
        fortran_demo asm_host_demo odin_demo zig_demo rust_demo
        refactor_demo refactor_clean_cpp refactor_warnings_cpp
        refactor_clean_f90 refactor_warnings_f90
        hpc_c_omp_parallel hpc_c_pthreads hpc_c_caliper_matmul
        hpc_cpp_omp_parallel hpc_cpp_threads hpc_cpp_caliper_matmul
        hpc_fortran_omp_parallel hpc_fortran_pthreads hpc_fortran_caliper
        hpc_asm_parallel hpc_odin_threads hpc_zig_threads hpc_rust_threads
    )

    for b in "${serial_bins[@]}"; do
        if [[ -x "$BIN_DIR/$b" ]]; then
            log "RUN $b"
            OMP_NUM_THREADS=2 "$BIN_DIR/$b"
        fi
    done

    if command -v mpirun >/dev/null 2>&1; then
        local mpi_bins=(
            hpc_c_mpi_halo hpc_c_hybrid_stencil
            hpc_cpp_mpi_halo hpc_cpp_hybrid_stencil
            hpc_fortran_mpi_halo hpc_fortran_hybrid_stencil
            hpc_odin_mpi_halo hpc_odin_hybrid
            hpc_zig_mpi_halo hpc_zig_hybrid
            hpc_rust_mpi_halo hpc_rust_hybrid
        )
        for b in "${mpi_bins[@]}"; do
            if [[ -x "$BIN_DIR/$b" ]]; then
                log "RUN mpirun -np 4 $b"
                if [[ "$b" == hpc_odin_* && -d /usr/lib64 ]]; then
                    OMP_NUM_THREADS=2 LD_LIBRARY_PATH="${LD_LIBRARY_PATH:+$LD_LIBRARY_PATH:}/usr/lib64" \
                        mpirun --oversubscribe -np 4 "$BIN_DIR/$b"
                else
                    OMP_NUM_THREADS=2 mpirun --oversubscribe -np 4 "$BIN_DIR/$b"
                fi
            fi
        done
    else
        log "Skipping MPI smoke tests: mpirun not found"
    fi
}

case "$MODE" in
    core)
        build_core
        ;;
    optional)
        build_optional
        ;;
    all)
        build_core
        build_optional
        ;;
    test)
        run_smoke_tests
        ;;
    *)
        echo "Usage: $0 [all|core|optional|test]" >&2
        exit 1
        ;;
esac
