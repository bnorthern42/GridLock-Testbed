# GridLock QA Report - Run #28 [FAIL]

**Summary:** `FAIL` | **Pass Rate:** `94.7%` | **PASS:** `18` | **FAIL:** `1` | **SKIP:** `0` | **Duration:** `483.58s` | **Dry-Runs Excluded:** `10`

## Build & Environment

| Field | Value |
| :--- | :--- |
| Suite | `gui_e2e` |
| Testbed Commit | `a5768c7` (`main`) |
| GridLock Commit | `208f4fcd` |
| Host OS / Kernel | `Linux 7.3.8-200.fc44.x86_64 (x86_64)` |
| Python | `3.14.11` |
| Qt Platform / Compositor | `(default)` / `KDE` |
| Timestamp | `2026-12-24T15:31:46Z` |

## Regressions, Flakes & Fixed

| Signal | Suite | Test Case | Details |
| :--- | :--- | :--- | :--- |
| `REGRESSION` | `gui_e2e` | `test_gui_resolutions_and_ocr` | PASS -> FAIL (+16155 ms) |
| `FLAKY` | `gui_e2e` | `test_gui_resolutions_and_ocr` | 1 flips (100.0%) |
| `FLAKY` | `gui_e2e` | `pyatspi-smoke` | 2 flips (66.7%) |
| `FLAKY` | `gui_e2e` | `test_gui_polyglot_matrix` | 3 flips (60.0%) |
| `FLAKY` | `gui_e2e` | `test_gui_hpc_execution` | 2 flips (40.0%) |
| `FLAKY` | `gui_e2e` | `test_gui_search_and_palette` | 2 flips (40.0%) |
| `FLAKY` | `gui_e2e` | `test_gui_sessions_and_resilience` | 2 flips (40.0%) |
| `FLAKY` | `gui_e2e` | `test_gui_tabs_and_views` | 2 flips (33.3%) |
| `SLOWDOWN` | `gui_e2e` | `test_gui_resolutions_and_ocr` | 42.64s vs 26.48s avg (+61.0%) |
| `FIXED` | `gui_e2e` | `test_gui_tabs_and_views` | FAIL -> PASS |
| `FIXED` | `gui_e2e` | `test_gui_search_and_palette` | FAIL -> PASS |
| `FIXED` | `gui_e2e` | `test_gui_sessions_and_resilience` | FAIL -> PASS |

## Failure Clusters

<details>
<summary><strong>[1 failure(s)]</strong> <code>AssertionError: False is not true : Multi-tab OCR sweep failed: {&#x27;tab&#x27;: &#x27;Terminal&#x27;, &#x27;screenshot&#x27;: &#x27;tab_terminal.png&#x27;, &#x27;ocr_hits&#x27;: &#x27;3/3 (100%)&#x27;, &#x27;missing&#x27;: &quot;Terminal stayed blank...</code></summary>

- **Affected tests:** `test_gui_resolutions_and_ocr`
- **Repro command:** `CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/test_gui_resolutions_and_ocr.py`

```text
status"]).startswith("PASS"),
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
        f"Multi-tab OCR sweep failed: {r}",
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    )
    ^
AssertionError: False is not true : Multi-tab OCR sweep failed: {'tab': 'Terminal', 'screenshot': 'tab_terminal.png', 'ocr_hits': '3/3 (100%)', 'missing': "Terminal stayed blank (0 chars rendered) after 6.0s timeout despite running child shell(s): ['/usr/bin/zsh']", 'status': 'FAIL (terminal load timeout)'}

----------------------------------------------------------------------
Ran 3 tests in 42.541s

FAILED (failures=1)
```
</details>


## Slowest Tests

| Suite | Test Case | Status | Duration | Baseline Avg |
| :--- | :--- | :--- | ---: | ---: |
| `gui_e2e` | `test_gui_themes` | `PASS` | 115.60s | - |
| `gui_e2e` | `test_gui_polyglot_matrix` | `PASS` | 54.26s | 49.62s |
| `gui_e2e` | `test_gui_backend_and_matrix` | `PASS` | 52.06s | 52.72s |
| `gui_e2e` | `test_gui_resolutions_and_ocr` | `FAIL` | 42.64s | 26.48s |
| `gui_e2e` | `test_gui_sessions_and_resilience` | `PASS` | 25.15s | 21.64s |
| `gui_e2e` | `test_gui_lsp_and_editor` | `PASS` | 24.28s | 24.13s |
| `gui_e2e` | `test_gui_hpc_execution` | `PASS` | 22.55s | 26.99s |
| `gui_e2e` | `test_gui_hpc_tools_and_patching` | `PASS` | 20.11s | 20.64s |
| `gui_e2e` | `test_gui_all_dialogs` | `PASS` | 15.93s | 15.89s |
| `gui_e2e` | `test_gui_git_vcs` | `PASS` | 15.86s | 15.53s |
