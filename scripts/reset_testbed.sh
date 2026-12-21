#!/usr/bin/env bash
# GridLock Feature Testbed: Safe Baseline Reset Utility
# Aborts any in-progress merge/rebase, resets 'main' to the frozen 'baseline-v1' tag,
# cleans untracked non-ignored files, and preserves the 'test/merge-conflict' branch.
# Usage: ./scripts/reset_testbed.sh (or `make reset`)
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if ! git rev-parse --verify baseline-v1 >/dev/null 2>&1; then
    echo "Error: Git tag 'baseline-v1' does not exist in this repository." >&2
    exit 1
fi

echo "[reset_testbed] Aborting any in-progress merge or rebase..."
git merge --abort >/dev/null 2>&1 || true
git rebase --abort >/dev/null 2>&1 || true

echo "[reset_testbed] Checking out 'main' and resetting hard to 'baseline-v1'..."
git checkout main
git reset --hard baseline-v1

echo "[reset_testbed] Removing untracked files (preserving .gitignore paths)..."
git clean -fd

if git rev-parse --verify test/merge-conflict >/dev/null 2>&1; then
    echo "[reset_testbed] Preserved branch 'test/merge-conflict'."
else
    echo "[reset_testbed] Warning: branch 'test/merge-conflict' was not found."
fi

echo "[reset_testbed] Repository is clean and restored to baseline-v1."
git status --short --branch
