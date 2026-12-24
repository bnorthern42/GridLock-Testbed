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

## 2. Reusable Native `pyatspi` Driver Harness (`e2e/pyatspi_harness.py`)

Provides `GridLockSession` (PID-matched AT-SPI2 launch/teardown with failure tree + log capture), node lookup/polling (`find_first`, `find_all`, `wait_for`), and safe AT-SPI2 interaction/state helpers (`invoke_action`, `set_text`, `get_state_names`, `is_enabled`, `is_checked`):

```bash
# Offline unit tests for the driver harness (mocked AT-SPI nodes, no display required)
CI=true python3 -m unittest -v e2e/test_pyatspi_harness.py

# Chrome, toolbars, and menu bar suite (offline contract + live AT-SPI2)
CI=true python3 -m unittest -v e2e/test_gui_chrome_and_menus_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_chrome_and_menus.py

# Left and side docks suite (offline contract + live AT-SPI2)
CI=true python3 -m unittest -v e2e/test_gui_docks_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_docks.py

# Bottom tabs, DISASM controls, and status bar suite (offline contract + live AT-SPI2)
CI=true python3 -m unittest -v e2e/test_gui_tabs_and_views_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_tabs_and_views.py

# Edge cases (invalid inputs, rapid switching, dual-window PID isolation) & full runner
CI=true python3 -m unittest -v e2e/test_gui_edge_cases_offline.py
CI=true ./e2e/run_all_gui_tests.py --dry-run
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock ./e2e/run_all_gui_tests.py

# Real OpenMP/MPI execution, DISASM, Registers, Call Stack & Watch (offline + live AT-SPI2)
CI=true python3 -m unittest -v e2e/test_gui_hpc_execution_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_hpc_execution.py

# Find in Files search & Command Palette coverage (offline + live AT-SPI2)
CI=true python3 -m unittest -v e2e/test_gui_search_and_palette_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_search_and_palette.py

# clangd LSP diagnostics, editor navigation, formatting & View toggles (offline + live AT-SPI2)
CI=true python3 -m unittest -v e2e/test_gui_lsp_and_editor_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_lsp_and_editor.py

# Isolated Lua init.lua reload, plugins dock & snippets UI (offline + live AT-SPI2)
CI=true python3 -m unittest -v e2e/test_gui_plugins_and_snippets_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_plugins_and_snippets.py

# Git / VCS dock, sub-views, dialogs & plumbing runner in a temp repo (offline + live AT-SPI2)
CI=true python3 -m unittest -v e2e/test_gui_git_vcs_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_git_vcs.py

# Full 17-dialog menu audit (offline + live AT-SPI2)
CI=true python3 -m unittest -v e2e/test_gui_all_dialogs_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_all_dialogs.py

# Polyglot 7-language debug smoke matrix (set GRIDLOCK_FULL_MATRIX=1 for every binary)
CI=true python3 -m unittest -v e2e/test_gui_polyglot_matrix_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_polyglot_matrix.py

# Runtime matrix (build/matrix/*) & GDB/MI vs LLDB-DAP backend parity (offline + live AT-SPI2)
CI=true python3 -m unittest -v e2e/test_gui_backend_and_matrix_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_backend_and_matrix.py

# HPC tools (Memory View, Evaluator, MPI/OpenMP/Threads, Compare Ranks, Caliper, MI trace, patch safety)
CI=true python3 -m unittest -v e2e/test_gui_hpc_tools_and_patching_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_hpc_tools_and_patching.py

# Session persistence, layout recovery (ZEN/Redock/Reset), and negative error resilience (offline + live)
CI=true python3 -m unittest -v e2e/test_gui_sessions_and_resilience_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_sessions_and_resilience.py

# Multi-resolution layout geometry audit & Tesseract OCR legibility (optional host deps: tesseract, import/spectacle/grim, xdotool)
CI=true python3 -m unittest -v e2e/test_gui_resolutions_and_ocr_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_resolutions_and_ocr.py

# Theme sweep across every GridLock theme (contrast stats + Tesseract OCR legibility)
CI=true python3 -m unittest -v e2e/test_gui_themes_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_themes.py

# Deep walkthrough of Execution Control Center (all sections/tabs + paused 2-rank MPI)
CI=true python3 -m unittest -v e2e/test_gui_execution_center_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_execution_center.py

# Functional validation for Signals & Catchpoints, Process Checkpoints, Tracepoints, and Timepoints
CI=true python3 -m unittest -v e2e/test_gui_catchpoints_and_timepoints_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_catchpoints_and_timepoints.py

# Live Caliper Report (.cali) loading, OCR check, and malformed file resilience
CI=true python3 -m unittest -v e2e/test_gui_caliper_reports_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_caliper_reports.py

# Exhaustive 19-suite runner (also available as --suite pyatspi-exhaustive in qa_runner/web_dashboard)
CI=true ./e2e/run_all_gui_tests.py --mode exhaustive --dry-run
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock ./e2e/run_all_gui_tests.py --mode exhaustive
```

## 3. Selenium AT-SPI Scaffold (`e2e/selenium_atspi/`)

Full WebDriver/Appium headless Wayland E2E scaffold for `selenium-webdriver-at-spi` and `kwin_wayland`. See [selenium_atspi/README.md](selenium_atspi/README.md).
