# Selenium AT-SPI Headless GUI E2E Harness

Black-box end-to-end GUI test suite for driving an unmodified Qt6 Widgets **GridLock** binary against `gridlock-testbed` fixtures via Linux AT-SPI2 (`ACCESSIBILITY_ID` / Qt `objectName`).

## Why AT-SPI2 (`objectName`)

- Avoids brittle pixel-coordinate clicking and font/DPI flakiness.
- Interacts with real Qt6 accessibility nodes exposed over D-Bus AT-SPI2.
- Runs headlessly inside a virtual Wayland compositor (`kwin_wayland`) via KDE's `selenium-webdriver-at-spi`.

## Prerequisites

1. **System packages (Linux):**
   - `selenium-webdriver-at-spi` (provides `selenium-webdriver-at-spi-run`)
   - `kwin_wayland` (headless Wayland compositor for virtual display sessions)
   - `python3` (3.10+)
2. **Python virtual environment:**
   ```bash
   python3 -m venv .venv-gui-e2e
   source .venv-gui-e2e/bin/activate
   pip install -r e2e/selenium_atspi/requirements.txt
   ```
3. **Target binary:**
   - Built `gridlock` binary passed via `--gridlock /path/to/gridlock` or `GRIDLOCK_BIN=/path/to/gridlock`.
   - Built `gridlock-testbed` fixtures (`CI=true bazel build //...` or `CI=true ./scripts/build_all.sh core`).

## Running Headlessly

```bash
# Offline harness contract tests + host readiness check (no live GUI required)
CI=true ./scripts/run_gui_e2e.sh --dry-run

# Live headless GUI E2E run
./scripts/run_gui_e2e.sh --gridlock /path/to/gridlock

# Live run with WebM video recording on failure/debugging
./scripts/run_gui_e2e.sh --gridlock /path/to/gridlock --record-video build/gui_e2e.webm --timeout 120
```

## Qt6 `setObjectName()` Accessibility Contract

Every selector in `e2e/selenium_atspi/selectors.py` maps to a stable Qt6 `QWidget::setObjectName(...)` identifier exposed to AT-SPI2 as `ACCESSIBILITY_ID`. Keep `objectName` values:
- Non-empty, ASCII, and free of whitespace.
- Stable across translations and theme changes (never rely on localized button text alone).
- Unique per top-level window, dock widget, and toolbar action.
