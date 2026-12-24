# End-to-End GUI Smoke Harnesses (`e2e/`)

Black-box Linux AT-SPI2 GUI validation harnesses for **GridLock**.

## 1. Lightweight Native `pyatspi` Smoke Runner (`e2e/pyatspi_smoke.py`)

Uses system `python3-pyatspi` directly with `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1` (no KDE/Wayland C++ build required):

```bash
# Offline unit tests (mocked AT-SPI tree, no display required)
CI=true python3 -m unittest e2e/test_pyatspi_smoke.py

# Dry-run prerequisite & binary check (records to qa_results/results.db)
CI=true ./e2e/pyatspi_smoke.py --dry-run

# Live AT-SPI2 smoke run against sibling ../Gridlock/bazel-bin/gridlock
./e2e/pyatspi_smoke.py --timeout 15 --max-depth 6

# Run via QA orchestrator or launch from the Web Dashboard
CI=true bazel run //qa:qa_runner -- --suite pyatspi --dry-run
bazel run //qa:web_dashboard
```

Dumps the accessible widget hierarchy to `qa_results/artifacts/<run_id>/pyatspi_tree.json`, reports `total_nodes` and `unnamed_nodes`, and always terminates the spawned `GridLock` process in `finally`.

## 2. Selenium AT-SPI Scaffold (`e2e/selenium_atspi/`)

Full WebDriver/Appium headless Wayland E2E scaffold for `selenium-webdriver-at-spi` and `kwin_wayland`. See [selenium_atspi/README.md](selenium_atspi/README.md).
