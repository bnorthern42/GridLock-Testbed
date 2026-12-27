#!/usr/bin/env bash
# GridLock Feature Testbed: MPI / OpenMP / Transport Runtime Matrix Runner
# Detects installed MPI and OpenMP toolchains, builds existing HPC fixtures into
# isolated build/matrix/<profile>/ directories with debug symbols (-g -O0), runs
# bounded smoke tests, and prints a PASS / FAIL / SKIP summary table.
#
# Usage:
#   ./scripts/run_matrix.sh [--dry-run] [--profile <name>] [--timeout <sec>] [--gridlock <path>]
#
# Profiles (optional toolchains SKIP cleanly when absent):
#   MPI Attach:  ompi5-pmix, ompi4-mpir, mpich-hydra, intel-mpi
#   Transport:   ompi-ucx-local, ompi-ofi-local, mpich-ofi-local, mpich-ucx-local
#   OpenMP:      omp-libgomp, omp-libomp, omp-libiomp
#
# Optional toolchain overrides (environment variables):
#   OMPI4_MPICC / OMPI4_MPIRUN   Open MPI 4.x compiler/launcher
#   MPICH_MPICC / MPICH_MPIRUN   MPICH compiler/launcher (auto-probes /usr/lib64/mpich/bin)
#   INTEL_MPICC / INTEL_MPIRUN   Intel oneAPI MPI mpiicx/mpiicc + mpiexec.hydra
#   INTEL_ICX                    Intel oneAPI icx compiler for omp-libiomp
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

DRY_RUN=0
SELECTED_PROFILE=""
RUN_TIMEOUT=30
GRIDLOCK_BIN="${GRIDLOCK_BIN:-}"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --profile)
            if [[ $# -lt 2 ]]; then
                echo "Error: --profile requires a profile name" >&2
                exit 2
            fi
            SELECTED_PROFILE="$2"
            shift 2
            ;;
        --timeout)
            if [[ $# -lt 2 ]]; then
                echo "Error: --timeout requires a value in seconds" >&2
                exit 2
            fi
            RUN_TIMEOUT="$2"
            shift 2
            ;;
        --gridlock)
            if [[ $# -lt 2 ]]; then
                echo "Error: --gridlock requires a binary path" >&2
                exit 2
            fi
            GRIDLOCK_BIN="$2"
            shift 2
            ;;
        -h|--help)
            sed -n '2,20p' "$0"
            exit 0
            ;;
        *)
            echo "Error: unknown argument '$1'" >&2
            exit 2
            ;;
    esac
done

if [[ "$GRIDLOCK_BIN" == "auto" ]]; then
    if [[ -x "$ROOT_DIR/../Gridlock/bazel-bin/gridlock" ]]; then
        GRIDLOCK_BIN="$ROOT_DIR/../Gridlock/bazel-bin/gridlock"
    else
        echo "Error: --gridlock auto could not find ../Gridlock/bazel-bin/gridlock" >&2
        exit 2
    fi
fi

MATRIX_ROOT="$ROOT_DIR/build/matrix"
ALL_PROFILES=(
    ompi5-pmix
    ompi4-mpir
    mpich-hydra
    intel-mpi
    ompi-ucx-local
    ompi-ofi-local
    mpich-ofi-local
    mpich-ucx-local
    omp-libgomp
    omp-libomp
    omp-libiomp
)

if [[ -n "$SELECTED_PROFILE" ]]; then
    valid_profile=0
    for p in "${ALL_PROFILES[@]}"; do
        if [[ "$p" == "$SELECTED_PROFILE" ]]; then
            valid_profile=1
            break
        fi
    done
    if [[ "$valid_profile" -eq 0 ]]; then
        echo "Error: unknown profile '$SELECTED_PROFILE'" >&2
        echo "Valid profiles: ${ALL_PROFILES[*]}" >&2
        exit 2
    fi
fi

# Toolchain detection helpers (no hardcoded user paths)
detect_ompi_major() {
    if ! command -v mpirun >/dev/null 2>&1; then
        echo ""
        return
    fi
    local ver
    ver="$(mpirun --version 2>&1 | head -n 1 || true)"
    if [[ "$ver" == *"Open MPI"* ]]; then
        echo "$ver" | sed -nE 's/.*Open MPI[^0-9]*([0-9]+)\..*/\1/p'
    else
        echo ""
    fi
}

OMPI_MAJOR="$(detect_ompi_major)"
OMPI_MPICC=""
OMPI_MPIRUN=""
if [[ -n "$OMPI_MAJOR" ]] && command -v mpicc >/dev/null 2>&1; then
    OMPI_MPICC="$(command -v mpicc)"
    OMPI_MPIRUN="$(command -v mpirun)"
fi

OMPI4_MPICC_BIN="${OMPI4_MPICC:-}"
OMPI4_MPIRUN_BIN="${OMPI4_MPIRUN:-}"
if [[ -z "$OMPI4_MPICC_BIN" && "$OMPI_MAJOR" == "4" ]]; then
    OMPI4_MPICC_BIN="$OMPI_MPICC"
    OMPI4_MPIRUN_BIN="$OMPI_MPIRUN"
fi

MPICH_MPICC_BIN="${MPICH_MPICC:-}"
MPICH_MPIRUN_BIN="${MPICH_MPIRUN:-}"
if [[ -z "$MPICH_MPICC_BIN" ]]; then
    if command -v mpicc.mpich >/dev/null 2>&1; then
        MPICH_MPICC_BIN="$(command -v mpicc.mpich)"
        MPICH_MPIRUN_BIN="$(command -v mpiexec.mpich 2>/dev/null || command -v mpirun.mpich 2>/dev/null || true)"
    else
        for mpich_dir in /usr/lib64/mpich/bin /usr/lib/mpich/bin \
            /usr/lib/x86_64-linux-gnu/mpich/bin /usr/lib/aarch64-linux-gnu/mpich/bin; do
            if [[ -x "${mpich_dir}/mpicc" ]]; then
                MPICH_MPICC_BIN="${mpich_dir}/mpicc"
                if [[ -x "${mpich_dir}/mpiexec.hydra" ]]; then
                    MPICH_MPIRUN_BIN="${mpich_dir}/mpiexec.hydra"
                elif [[ -x "${mpich_dir}/mpirun" ]]; then
                    MPICH_MPIRUN_BIN="${mpich_dir}/mpirun"
                fi
                break
            fi
        done
    fi
    if [[ -z "$MPICH_MPICC_BIN" ]] && command -v mpicc >/dev/null 2>&1 && [[ -z "$OMPI_MAJOR" ]]; then
        if mpirun --version 2>&1 | grep -qi "HYDRA"; then
            MPICH_MPICC_BIN="$(command -v mpicc)"
            MPICH_MPIRUN_BIN="$(command -v mpirun)"
        fi
    fi
fi

INTEL_MPICC_BIN="${INTEL_MPICC:-}"
INTEL_MPIRUN_BIN="${INTEL_MPIRUN:-}"
if [[ -z "$INTEL_MPICC_BIN" ]]; then
    if command -v mpiicx >/dev/null 2>&1; then
        INTEL_MPICC_BIN="$(command -v mpiicx)"
    elif command -v mpiicc >/dev/null 2>&1; then
        INTEL_MPICC_BIN="$(command -v mpiicc)"
    elif [[ -x /opt/intel/oneapi/mpi/latest/bin/mpiicx ]]; then
        INTEL_MPICC_BIN="/opt/intel/oneapi/mpi/latest/bin/mpiicx"
    elif [[ -x /opt/intel/oneapi/mpi/latest/bin/mpiicc ]]; then
        INTEL_MPICC_BIN="/opt/intel/oneapi/mpi/latest/bin/mpiicc"
    fi
fi
if [[ -n "$INTEL_MPICC_BIN" && -z "$INTEL_MPIRUN_BIN" ]]; then
    intel_mpi_dir="$(dirname "$INTEL_MPICC_BIN")"
    if [[ -x "${intel_mpi_dir}/mpiexec.hydra" ]]; then
        INTEL_MPIRUN_BIN="${intel_mpi_dir}/mpiexec.hydra"
    elif command -v mpiexec.hydra >/dev/null 2>&1; then
        INTEL_MPIRUN_BIN="$(command -v mpiexec.hydra)"
    elif [[ -x "${intel_mpi_dir}/mpirun" ]]; then
        INTEL_MPIRUN_BIN="${intel_mpi_dir}/mpirun"
    elif command -v mpirun >/dev/null 2>&1; then
        INTEL_MPIRUN_BIN="$(command -v mpirun)"
    fi
fi

HAS_OMPI_UCX=0
HAS_OMPI_OFI=0
if [[ -n "$OMPI_MAJOR" ]] && command -v ompi_info >/dev/null 2>&1; then
    if ompi_info --param pml all 2>/dev/null | grep -qi "MCA pml: ucx"; then
        HAS_OMPI_UCX=1
    fi
    if ompi_info --param mtl all 2>/dev/null | grep -qi "MCA mtl: ofi"; then
        HAS_OMPI_OFI=1
    fi
fi

HAS_GCC_OMP=0
if command -v gcc >/dev/null 2>&1; then
    HAS_GCC_OMP=1
fi

HAS_CLANG_LIBOMP=0
if command -v clang >/dev/null 2>&1; then
    tmp_omp_probe="$(mktemp /tmp/gl_libomp_probe.XXXXXX)"
    if printf '#include <omp.h>\nint main(void){return omp_get_max_threads()>0?0:1;}\n' \
        | clang -x c -fopenmp=libomp - -o "$tmp_omp_probe" >/dev/null 2>&1; then
        HAS_CLANG_LIBOMP=1
    fi
    rm -f "$tmp_omp_probe"
fi

ICX_BIN="${INTEL_ICX:-}"
HAS_ICX_OMP=0
if [[ -z "$ICX_BIN" ]]; then
    if command -v icx >/dev/null 2>&1; then
        ICX_BIN="$(command -v icx)"
    elif [[ -x /opt/intel/oneapi/compiler/latest/bin/icx ]]; then
        ICX_BIN="/opt/intel/oneapi/compiler/latest/bin/icx"
    fi
fi
if [[ -n "$ICX_BIN" && -x "$ICX_BIN" ]]; then
    HAS_ICX_OMP=1
fi

run_bounded() {
    if command -v timeout >/dev/null 2>&1; then
        timeout "${RUN_TIMEOUT}s" "$@"
    else
        "$@"
    fi
}

declare -a RESULT_PROFILES=()
declare -a RESULT_CATEGORIES=()
declare -a RESULT_STATUSES=()
declare -a RESULT_NOTES=()
FAIL_COUNT=0
PASS_COUNT=0
SKIP_COUNT=0
READY_COUNT=0

record_result() {
    local profile="$1"
    local category="$2"
    local status="$3"
    local note="$4"
    RESULT_PROFILES+=("$profile")
    RESULT_CATEGORIES+=("$category")
    RESULT_STATUSES+=("$status")
    RESULT_NOTES+=("$note")
    case "$status" in
        PASS)  PASS_COUNT=$((PASS_COUNT + 1)) ;;
        FAIL)  FAIL_COUNT=$((FAIL_COUNT + 1)) ;;
        SKIP)  SKIP_COUNT=$((SKIP_COUNT + 1)) ;;
        READY) READY_COUNT=$((READY_COUNT + 1)) ;;
    esac
}

run_gridlock_batch_if_requested() {
    local profile="$1"
    local bin_path="$2"
    local expect_ranks="$3"
    local expect_omp="$4"
    if [[ -z "$GRIDLOCK_BIN" ]]; then
        return 0
    fi
    if [[ ! -x "$GRIDLOCK_BIN" ]]; then
        echo "[matrix] GridLock binary not executable: $GRIDLOCK_BIN" >&2
        return 1
    fi
    local batch_out=""
    local batch_rc=0
    batch_out="$(
        GRIDLOCK_TARGET_PROFILE="$profile" \
        GRIDLOCK_TARGET_BIN="$bin_path" \
        GRIDLOCK_EXPECT_RANKS="$expect_ranks" \
        GRIDLOCK_EXPECT_OMP_THREADS="$expect_omp" \
            run_bounded "$GRIDLOCK_BIN" --batch-script "$ROOT_DIR/.gridlock/batch_smoke.lua" 2>&1 | tr -d '\0'
    )" || batch_rc=$?
    if [[ "$batch_rc" -ne 0 ]] && grep -q "GRIDLOCK_HAS_LUA=0" <<<"$batch_out"; then
        # Fall back to GridLock's native headless --batch mode when built without Lua
        run_bounded "$GRIDLOCK_BIN" --batch --target "$bin_path" --ranks "$expect_ranks" --timeout "$RUN_TIMEOUT"
        return $?
    fi
    printf '%s\n' "$batch_out"
    return "$batch_rc"
}

run_mpi_profile() {
    local profile="$1"
    local category="$2"
    local cc_bin="$3"
    local launcher="$4"
    local extra_env="$5"
    local note_ready="$6"
    local use_oversubscribe="$7"

    if [[ -z "$cc_bin" || -z "$launcher" ]]; then
        record_result "$profile" "$category" "SKIP" "$note_ready"
        return
    fi

    if [[ "$DRY_RUN" -eq 1 ]]; then
        record_result "$profile" "$category" "READY" "$note_ready"
        return
    fi

    local out_dir="$MATRIX_ROOT/$profile"
    local bin_path="$out_dir/mpi_halo"
    mkdir -p "$out_dir"

    if ! "$cc_bin" -std=c17 -g -O0 -Wall -Wextra "$ROOT_DIR/hpc/c/mpi_halo.c" -lm -o "$bin_path" >"$out_dir/build.log" 2>&1; then
        record_result "$profile" "$category" "FAIL" "compile failed (see build/matrix/$profile/build.log)"
        return
    fi

    local launch_cmd=("$launcher")
    if [[ "$use_oversubscribe" -eq 1 ]]; then
        launch_cmd+=(--oversubscribe)
    fi
    launch_cmd+=(-np 4 "$bin_path")

    local run_rc=0
    if [[ -n "$extra_env" ]]; then
        # shellcheck disable=SC2086
        run_bounded env $extra_env "${launch_cmd[@]}" >"$out_dir/run.log.raw" 2>&1 || run_rc=$?
    else
        run_bounded "${launch_cmd[@]}" >"$out_dir/run.log.raw" 2>&1 || run_rc=$?
    fi
    tr -d '\0' <"$out_dir/run.log.raw" >"$out_dir/run.log"
    rm -f "$out_dir/run.log.raw"

    if [[ "$run_rc" -ne 0 ]]; then
        if [[ "$category" == "Transport" ]] && grep -qiE \
            "No components were able to be opened in the pml framework|unsupported netmod|invalid value for MPIR_CVAR_CH4_NETMOD|FI_PROVIDER|libfabric.*no provider" \
            "$out_dir/run.log"; then
            record_result "$profile" "$category" "SKIP" "transport backend unavailable at runtime on this host"
            return
        fi
        record_result "$profile" "$category" "FAIL" "runtime error or timeout (see build/matrix/$profile/run.log)"
        return
    fi
    if grep -q "ranks=4" "$out_dir/run.log" && grep -q "global_sum=1140.00" "$out_dir/run.log"; then
        if ! run_gridlock_batch_if_requested "$profile" "$bin_path" 4 1 >"$out_dir/gridlock_batch.log" 2>&1; then
            record_result "$profile" "$category" "FAIL" "gridlock --batch-script failed (see build/matrix/$profile/gridlock_batch.log)"
            return
        fi
        record_result "$profile" "$category" "PASS" "$note_ready"
    else
        record_result "$profile" "$category" "FAIL" "unexpected checksum output (see build/matrix/$profile/run.log)"
    fi
}

run_omp_profile() {
    local profile="$1"
    local compiler="$2"
    local omp_flag="$3"
    local available="$4"
    local note_label="$5"

    if [[ "$available" -eq 0 ]]; then
        record_result "$profile" "OpenMP" "SKIP" "$note_label"
        return
    fi

    if [[ "$DRY_RUN" -eq 1 ]]; then
        record_result "$profile" "OpenMP" "READY" "$note_label"
        return
    fi

    local out_dir="$MATRIX_ROOT/$profile"
    local bin_path="$out_dir/omp_parallel"
    mkdir -p "$out_dir"

    if ! "$compiler" -std=c17 -g -O0 -Wall -Wextra "$omp_flag" "$ROOT_DIR/hpc/c/omp_parallel.c" -o "$bin_path" >"$out_dir/build.log" 2>&1; then
        record_result "$profile" "OpenMP" "FAIL" "compile failed (see build/matrix/$profile/build.log)"
        return
    fi

    local run_rc=0
    OMP_NUM_THREADS=2 run_bounded "$bin_path" >"$out_dir/run.log.raw" 2>&1 || run_rc=$?
    tr -d '\0' <"$out_dir/run.log.raw" >"$out_dir/run.log"
    rm -f "$out_dir/run.log.raw"
    if [[ "$run_rc" -ne 0 ]]; then
        record_result "$profile" "OpenMP" "FAIL" "runtime error or timeout (see build/matrix/$profile/run.log)"
        return
    fi

    if grep -q "reduction_sum=4160.00" "$out_dir/run.log" && grep -q "task_total=30" "$out_dir/run.log"; then
        if ! run_gridlock_batch_if_requested "$profile" "$bin_path" 1 2 >"$out_dir/gridlock_batch.log" 2>&1; then
            record_result "$profile" "OpenMP" "FAIL" "gridlock --batch-script failed (see build/matrix/$profile/gridlock_batch.log)"
            return
        fi
        record_result "$profile" "OpenMP" "PASS" "$note_label"
    else
        record_result "$profile" "OpenMP" "FAIL" "unexpected output (see build/matrix/$profile/run.log)"
    fi
}

should_run() {
    [[ -z "$SELECTED_PROFILE" || "$SELECTED_PROFILE" == "$1" ]]
}

# 1. MPI Attach-Path Profiles
if should_run "ompi5-pmix"; then
    if [[ "$OMPI_MAJOR" == "5" ]]; then
        run_mpi_profile "ompi5-pmix" "MPI Attach" "$OMPI_MPICC" "$OMPI_MPIRUN" "" "Open MPI 5.x PMIx 4-rank attach" 1
    else
        record_result "ompi5-pmix" "MPI Attach" "SKIP" "Open MPI 5.x not detected"
    fi
fi

if should_run "ompi4-mpir"; then
    if [[ -n "$OMPI4_MPICC_BIN" && -n "$OMPI4_MPIRUN_BIN" ]]; then
        run_mpi_profile "ompi4-mpir" "MPI Attach" "$OMPI4_MPICC_BIN" "$OMPI4_MPIRUN_BIN" "" "Open MPI 4.x legacy MPIR_proctable" 1
    else
        record_result "ompi4-mpir" "MPI Attach" "SKIP" "Open MPI 4.x not installed (host Open MPI=${OMPI_MAJOR:-none})"
    fi
fi

if should_run "mpich-hydra"; then
    if [[ -n "$MPICH_MPICC_BIN" && -n "$MPICH_MPIRUN_BIN" ]]; then
        run_mpi_profile "mpich-hydra" "MPI Attach" "$MPICH_MPICC_BIN" "$MPICH_MPIRUN_BIN" "" "MPICH / Hydra MPIR attach" 0
    else
        record_result "mpich-hydra" "MPI Attach" "SKIP" "MPICH not installed (set MPICH_MPICC/MPICH_MPIRUN to override)"
    fi
fi

if should_run "intel-mpi"; then
    if [[ -n "$INTEL_MPICC_BIN" && -n "$INTEL_MPIRUN_BIN" ]]; then
        run_mpi_profile "intel-mpi" "MPI Attach" "$INTEL_MPICC_BIN" "$INTEL_MPIRUN_BIN" "" "Intel MPI OneAPI runtime" 0
    else
        record_result "intel-mpi" "MPI Attach" "SKIP" "Intel MPI (mpiicx/mpiicc) not installed"
    fi
fi

# 2. Local Transport Profiles (2x2 UCX/OFI matrix)
if should_run "ompi-ucx-local"; then
    if [[ -n "$OMPI_MAJOR" && "$HAS_OMPI_UCX" -eq 1 ]]; then
        run_mpi_profile "ompi-ucx-local" "Transport" "$OMPI_MPICC" "$OMPI_MPIRUN" \
            "OMPI_MCA_pml=ucx UCX_TLS=sm,tcp,self" "Open MPI over UCX (sm,tcp,self)" 1
    else
        record_result "ompi-ucx-local" "Transport" "SKIP" "Open MPI UCX PML unavailable"
    fi
fi

if should_run "ompi-ofi-local"; then
    if [[ -n "$OMPI_MAJOR" && "$HAS_OMPI_OFI" -eq 1 ]]; then
        run_mpi_profile "ompi-ofi-local" "Transport" "$OMPI_MPICC" "$OMPI_MPIRUN" \
            "OMPI_MCA_pml=cm OMPI_MCA_mtl=ofi" "Open MPI over OFI MTL (libfabric)" 1
    else
        record_result "ompi-ofi-local" "Transport" "SKIP" "Open MPI OFI MTL unavailable"
    fi
fi

if should_run "mpich-ofi-local"; then
    if [[ -n "$MPICH_MPICC_BIN" && -n "$MPICH_MPIRUN_BIN" ]]; then
        run_mpi_profile "mpich-ofi-local" "Transport" "$MPICH_MPICC_BIN" "$MPICH_MPIRUN_BIN" \
            "MPIR_CVAR_CH4_NETMOD=ofi FI_PROVIDER=sockets" "MPICH CH4 OFI netmod (sockets)" 0
    else
        record_result "mpich-ofi-local" "Transport" "SKIP" "MPICH not installed"
    fi
fi

if should_run "mpich-ucx-local"; then
    if [[ -n "$MPICH_MPICC_BIN" && -n "$MPICH_MPIRUN_BIN" ]]; then
        run_mpi_profile "mpich-ucx-local" "Transport" "$MPICH_MPICC_BIN" "$MPICH_MPIRUN_BIN" \
            "MPIR_CVAR_CH4_NETMOD=ucx UCX_TLS=sm,tcp,self" "MPICH CH4 UCX netmod (sm,tcp,self)" 0
    else
        record_result "mpich-ucx-local" "Transport" "SKIP" "MPICH not installed"
    fi
fi

# 3. OpenMP Runtime Profiles
if should_run "omp-libgomp"; then
    run_omp_profile "omp-libgomp" "gcc" "-fopenmp" "$HAS_GCC_OMP" "GCC libgomp fallback runtime"
fi

if should_run "omp-libomp"; then
    run_omp_profile "omp-libomp" "clang" "-fopenmp=libomp" "$HAS_CLANG_LIBOMP" "Clang LLVM libomp / OMPD runtime"
fi

if should_run "omp-libiomp"; then
    run_omp_profile "omp-libiomp" "${ICX_BIN:-icx}" "-fiopenmp" "$HAS_ICX_OMP" "Intel OneAPI icx libiomp runtime"
fi

# Print structured summary table
printf '\n'
printf '%-18s | %-12s | %-6s | %s\n' "Profile" "Category" "Status" "Notes"
printf '%-18s-+-%-12s-+-%-6s-+-%s\n' "------------------" "------------" "------" "----------------------------------------------"
for i in "${!RESULT_PROFILES[@]}"; do
    printf '%-18s | %-12s | %-6s | %s\n' \
        "${RESULT_PROFILES[$i]}" \
        "${RESULT_CATEGORIES[$i]}" \
        "${RESULT_STATUSES[$i]}" \
        "${RESULT_NOTES[$i]}"
done
printf '\n'

if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[matrix] DRY-RUN SUMMARY: ready=%d skip=%d\n' "$READY_COUNT" "$SKIP_COUNT"
    exit 0
fi

printf '[matrix] SUMMARY: pass=%d fail=%d skip=%d\n' "$PASS_COUNT" "$FAIL_COUNT" "$SKIP_COUNT"
if [[ "$FAIL_COUNT" -gt 0 ]]; then
    exit 1
fi
exit 0
