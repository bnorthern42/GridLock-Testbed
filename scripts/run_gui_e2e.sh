#!/usr/bin/env bash
# GridLock Feature Testbed: Headless Selenium AT-SPI GUI E2E Runner
# Runs offline harness contract tests first, checks host AT-SPI2 / Wayland / pytest
# prerequisites, and launches live black-box Qt6 GUI E2E tests via
# selenium-webdriver-at-spi-run when all prerequisites and GRIDLOCK_BIN are present.
#
# Usage:
#   ./scripts/run_gui_e2e.sh [--dry-run] [--gridlock <path>] [--record-video <path.webm>] [--timeout <sec>]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

DRY_RUN=0
GRIDLOCK_BIN="${GRIDLOCK_BIN:-}"
RECORD_VIDEO=""
RUN_TIMEOUT=120

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --gridlock)
            if [[ $# -lt 2 ]]; then
                echo "Error: --gridlock requires a binary path" >&2
                exit 2
            fi
            GRIDLOCK_BIN="$2"
            shift 2
            ;;
        --record-video)
            if [[ $# -lt 2 ]]; then
                echo "Error: --record-video requires an output .webm path" >&2
                exit 2
            fi
            RECORD_VIDEO="$2"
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
        -h|--help)
            sed -n '2,9p' "$0"
            exit 0
            ;;
        *)
            echo "Error: unknown argument '$1'" >&2
            exit 2
            ;;
    esac
done

HARNESS_DIR="$ROOT_DIR/e2e/selenium_atspi"
CONTRACT_TEST="$HARNESS_DIR/test_harness_contract.py"
SMOKE_TEST="$HARNESS_DIR/test_smoke_gui.py"

echo "[gui-e2e] Running offline harness contract tests..."
if command -v pytest >/dev/null 2>&1; then
    PYTHONDONTWRITEBYTECODE=1 pytest -q -o cache_dir=/tmp/gl_pytest_cache "$CONTRACT_TEST"
else
    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest "$CONTRACT_TEST"
fi

# Probe live GUI E2E prerequisites
if [[ -z "$GRIDLOCK_BIN" && -x "$ROOT_DIR/../Gridlock/bazel-bin/gridlock" ]]; then
    GRIDLOCK_BIN="$ROOT_DIR/../Gridlock/bazel-bin/gridlock"
fi

HAS_PYTEST=0
HAS_ATSPI_RUN=0
HAS_KWIN=0
HAS_APPIUM=0
HAS_GRIDLOCK=0

if command -v pytest >/dev/null 2>&1; then HAS_PYTEST=1; fi
if command -v selenium-webdriver-at-spi-run >/dev/null 2>&1; then HAS_ATSPI_RUN=1; fi
if command -v kwin_wayland >/dev/null 2>&1; then HAS_KWIN=1; fi
if python3 -c "import appium, selenium" >/dev/null 2>&1; then HAS_APPIUM=1; fi
if [[ -n "$GRIDLOCK_BIN" && -x "$GRIDLOCK_BIN" ]]; then HAS_GRIDLOCK=1; fi

status_word() {
    if [[ "$1" -eq 1 ]]; then echo "READY"; else echo "SKIP"; fi
}

printf '\n'
printf '%-30s | %-6s | %s\n' "Prerequisite" "Status" "Notes"
printf '%-30s-+-%-6s-+-%s\n' "------------------------------" "------" "--------------------------------------------"
printf '%-30s | %-6s | %s\n' "offline-contract-tests" "PASS" "selectors and resolve_fixture_path verified"
printf '%-30s | %-6s | %s\n' "pytest" "$(status_word "$HAS_PYTEST")" "Python test runner"
printf '%-30s | %-6s | %s\n' "appium + selenium (python)" "$(status_word "$HAS_APPIUM")" "Install from e2e/selenium_atspi/requirements.txt"
printf '%-30s | %-6s | %s\n' "selenium-webdriver-at-spi-run" "$(status_word "$HAS_ATSPI_RUN")" "KDE AT-SPI2 WebDriver wrapper"
printf '%-30s | %-6s | %s\n' "kwin_wayland" "$(status_word "$HAS_KWIN")" "Headless Wayland compositor"
printf '%-30s | %-6s | %s\n' "GRIDLOCK_BIN" "$(status_word "$HAS_GRIDLOCK")" "${GRIDLOCK_BIN:-unset (pass --gridlock <path>)}"
printf '\n'

if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[gui-e2e] DRY-RUN complete: contract tests passed."
    exit 0
fi

if [[ "$HAS_PYTEST" -eq 0 || "$HAS_ATSPI_RUN" -eq 0 || "$HAS_APPIUM" -eq 0 || "$HAS_GRIDLOCK" -eq 0 ]]; then
    echo "[gui-e2e] SKIP live Selenium AT-SPI GUI tests: one or more prerequisites are missing."
    exit 0
fi

echo "[gui-e2e] Launching headless Selenium AT-SPI GUI smoke suite..."
WRAPPER_CMD=(selenium-webdriver-at-spi-run)
if [[ -n "$RECORD_VIDEO" ]]; then
    WRAPPER_CMD+=(--record-video "$RECORD_VIDEO")
fi
WRAPPER_CMD+=(-- pytest -q -m gui_e2e "$SMOKE_TEST")

if command -v timeout >/dev/null 2>&1; then
    GRIDLOCK_BIN="$GRIDLOCK_BIN" GRIDLOCK_TESTBED_ROOT="$ROOT_DIR" \
        timeout "${RUN_TIMEOUT}s" "${WRAPPER_CMD[@]}"
else
    GRIDLOCK_BIN="$GRIDLOCK_BIN" GRIDLOCK_TESTBED_ROOT="$ROOT_DIR" \
        "${WRAPPER_CMD[@]}"
fi
