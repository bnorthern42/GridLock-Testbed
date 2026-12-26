#!/usr/bin/env bash
# GridLock Feature Testbed: Unified Non-GUI Repository Guardrail Validator
# Audits synchronized root agent files, tracked symlinks, em-dashes, hardcoded
# user paths, Git baseline/conflict branch integrity, DWARF .debug_info, and
# shell/Python harness syntax. Prints a PASS / FAIL / SKIP scorecard.
#
# Usage:
#   ./scripts/validate_repo.sh [--fast]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

FAST_MODE=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --fast)
            FAST_MODE=1
            shift
            ;;
        -h|--help)
            sed -n '2,8p' "$0"
            exit 0
            ;;
        *)
            echo "Error: unknown argument '$1'" >&2
            exit 2
            ;;
    esac
done

declare -a CHECK_NAMES=()
declare -a CHECK_STATUSES=()
declare -a CHECK_NOTES=()
PASS_COUNT=0
FAIL_COUNT=0
SKIP_COUNT=0

record_check() {
    local name="$1"
    local status="$2"
    local note="$3"
    CHECK_NAMES+=("$name")
    CHECK_STATUSES+=("$status")
    CHECK_NOTES+=("$note")
    case "$status" in
        PASS) PASS_COUNT=$((PASS_COUNT + 1)) ;;
        FAIL) FAIL_COUNT=$((FAIL_COUNT + 1)) ;;
        SKIP) SKIP_COUNT=$((SKIP_COUNT + 1)) ;;
    esac
}

# 1. Root Agent Files Sync (regular files, identical, no CLAUDE.md)
if [[ -f AGENTS.md && ! -L AGENTS.md \
   && -f agent.md && ! -L agent.md \
   && -f GEMINI.md && ! -L GEMINI.md \
   && ! -e CLAUDE.md ]] \
   && cmp -s AGENTS.md agent.md && cmp -s AGENTS.md GEMINI.md; then
    record_check "root-agent-files-sync" "PASS" "AGENTS.md, agent.md, GEMINI.md regular & identical; no CLAUDE.md"
else
    record_check "root-agent-files-sync" "FAIL" "Root agent files missing, symlinked, diverged, or CLAUDE.md present"
fi

# 2. Zero Symlinks in Tracked Files
symlink_count="$(GIT_PAGER=cat git ls-files -s | awk '$1 == "120000" {c++} END {print c+0}')"
if [[ "$symlink_count" -eq 0 ]]; then
    record_check "zero-tracked-symlinks" "PASS" "0 symlink entries in git index"
else
    record_check "zero-tracked-symlinks" "FAIL" "$symlink_count tracked symlink(s) found"
fi

# Collect tracked + untracked non-ignored regular files (excluding LICENSE for em-dash legal text)
mapfile -t REPO_FILES < <(GIT_PAGER=cat git ls-files --cached --others --exclude-standard)

# 3. Zero Em-Dashes (U+2014) across docs, source, scripts, and build files (excluding LICENSE)
emdash_hits=0
for f in "${REPO_FILES[@]}"; do
    [[ "$f" == "LICENSE" || ! -f "$f" ]] && continue
    if grep -q $'\xe2\x80\x94' "$f" 2>/dev/null; then
        emdash_hits=$((emdash_hits + 1))
    fi
done
if [[ "$emdash_hits" -eq 0 ]]; then
    record_check "zero-em-dashes" "PASS" "0 files contain U+2014 em-dash (excluding LICENSE)"
else
    record_check "zero-em-dashes" "FAIL" "$emdash_hits file(s) contain U+2014 em-dash"
fi

# 4. Zero Hardcoded User Paths
USER_PATH_PATTERN="/""home/"
path_hits=0
for f in "${REPO_FILES[@]}"; do
    [[ ! -f "$f" ]] && continue
    if grep -q "$USER_PATH_PATTERN" "$f" 2>/dev/null; then
        path_hits=$((path_hits + 1))
    fi
done
if [[ "$path_hits" -eq 0 ]]; then
    record_check "zero-hardcoded-paths" "PASS" "0 files embed absolute user home paths"
else
    record_check "zero-hardcoded-paths" "FAIL" "$path_hits file(s) contain hardcoded user home path"
fi

# 5. Git Baseline Tag & Merge-Conflict Fixture Integrity
if git rev-parse --verify baseline-v1 >/dev/null 2>&1 \
   && git rev-parse --verify test/merge-conflict >/dev/null 2>&1 \
   && [[ -f c/c17/conflict_demo.c ]]; then
    record_check "git-conflict-fixture" "PASS" "baseline-v1 tag, test/merge-conflict branch, and conflict_demo.c intact"
else
    record_check "git-conflict-fixture" "FAIL" "Missing baseline-v1 tag, test/merge-conflict branch, or conflict_demo.c"
fi

# 6. DWARF .debug_info Verification on Built Binaries
check_dwarf_dir() {
    local dir="$1"
    local checked=0
    local missing=0
    if [[ ! -d "$dir" ]]; then
        echo "SKIP 0 0"
        return
    fi
    while IFS= read -r -d '' bin; do
        if file "$bin" 2>/dev/null | grep -E "ELF" >/dev/null; then
            checked=$((checked + 1))
            if ! readelf -S -W "$bin" 2>/dev/null | grep -E '\.debug_info' >/dev/null; then
                missing=$((missing + 1))
            fi
        fi
    done < <(find "$dir" -maxdepth 4 -type f -executable -print0 2>/dev/null)
    if [[ "$checked" -eq 0 ]]; then
        echo "SKIP 0 0"
    elif [[ "$missing" -eq 0 ]]; then
        echo "PASS $checked 0"
    else
        echo "FAIL $checked $missing"
    fi
}

if command -v readelf >/dev/null 2>&1; then
    read -r st_bin n_bin m_bin <<<"$(check_dwarf_dir "$ROOT_DIR/build/bin")"
    if [[ "$st_bin" == "PASS" ]]; then
        record_check "dwarf-debug-info-cmake" "PASS" "$n_bin/$n_bin ELF binaries in build/bin/ contain .debug_info"
    elif [[ "$st_bin" == "SKIP" ]]; then
        record_check "dwarf-debug-info-cmake" "SKIP" "No built ELF binaries in build/bin/ (run ./scripts/build_all.sh all)"
    else
        record_check "dwarf-debug-info-cmake" "FAIL" "$m_bin/$n_bin ELF binaries in build/bin/ missing .debug_info"
    fi

    if [[ -d "$ROOT_DIR/bazel-bin" ]]; then
        read -r st_bz n_bz m_bz <<<"$(check_dwarf_dir "$ROOT_DIR/bazel-bin/c")"
        if [[ "$st_bz" == "PASS" ]]; then
            record_check "dwarf-debug-info-bazel" "PASS" "$n_bz/$n_bz sampled ELF binaries in bazel-bin/c/ contain .debug_info"
        elif [[ "$st_bz" == "SKIP" ]]; then
            record_check "dwarf-debug-info-bazel" "SKIP" "No built ELF binaries in bazel-bin/c/"
        else
            record_check "dwarf-debug-info-bazel" "FAIL" "$m_bz/$n_bz sampled ELF binaries in bazel-bin/c/ missing .debug_info"
        fi
    else
        record_check "dwarf-debug-info-bazel" "SKIP" "bazel-bin/ not present"
    fi
else
    record_check "dwarf-debug-info-cmake" "SKIP" "readelf not installed"
fi

# 7. Shell Script & Python Harness Syntax
bash_fail=0
bash_total=0
for sh_file in "$ROOT_DIR"/scripts/*.sh; do
    [[ -f "$sh_file" ]] || continue
    bash_total=$((bash_total + 1))
    if ! bash -n "$sh_file" 2>/dev/null; then
        bash_fail=$((bash_fail + 1))
    fi
done
if [[ "$bash_fail" -eq 0 && "$bash_total" -gt 0 ]]; then
    record_check "shell-script-syntax" "PASS" "$bash_total/$bash_total scripts/*.sh passed bash -n"
else
    record_check "shell-script-syntax" "FAIL" "$bash_fail/$bash_total scripts/*.sh failed bash -n"
fi

if command -v python3 >/dev/null 2>&1; then
    py_counts="$(
        PYTHONDONTWRITEBYTECODE=1 python3 - "$ROOT_DIR/e2e" "$ROOT_DIR/qa" <<'PY'
import os
import py_compile
import sys
import tempfile
from pathlib import Path

files = sorted(
    p
    for root in sys.argv[1:]
    for p in Path(root).rglob("*.py")
    if "__pycache__" not in p.parts
)
fail = 0
fd, tmp = tempfile.mkstemp(suffix=".pyc")
os.close(fd)
try:
    for path in files:
        try:
            py_compile.compile(str(path), cfile=tmp, doraise=True)
        except (OSError, py_compile.PyCompileError):
            fail += 1
finally:
    if os.path.exists(tmp):
        os.unlink(tmp)
print(f"{len(files)} {fail}")
PY
    )"
    read -r py_total py_fail <<< "$py_counts"
    if [[ "$py_fail" -eq 0 && "$py_total" -gt 0 ]]; then
        record_check "python-harness-syntax" "PASS" "$py_total/$py_total e2e/**/*.py and qa/**/*.py passed py_compile"
    else
        record_check "python-harness-syntax" "FAIL" "$py_fail/$py_total e2e/**/*.py and qa/**/*.py failed py_compile"
    fi
else
    record_check "python-harness-syntax" "SKIP" "python3 unavailable"
fi

# Print scorecard
printf '\n'
printf '%-26s | %-6s | %s\n' "Check" "Status" "Notes"
printf '%-26s-+-%-6s-+-%s\n' "--------------------------" "------" "--------------------------------------------------------"
for i in "${!CHECK_NAMES[@]}"; do
    printf '%-26s | %-6s | %s\n' \
        "${CHECK_NAMES[$i]}" \
        "${CHECK_STATUSES[$i]}" \
        "${CHECK_NOTES[$i]}"
done
printf '\n'
printf '[validate] SUMMARY (mode=%s): pass=%d fail=%d skip=%d\n' \
    "$([[ "$FAST_MODE" -eq 1 ]] && echo fast || echo full)" \
    "$PASS_COUNT" "$FAIL_COUNT" "$SKIP_COUNT"

if [[ "$FAIL_COUNT" -gt 0 ]]; then
    exit 1
fi
exit 0
