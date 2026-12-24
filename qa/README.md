# Zero-Dependency QA Orchestrator & Local Web Dashboard (`qa/`)

CLI-first, SQLite-backed QA test orchestrator and local HTTP dashboard built exclusively on Node.js standard library modules (`node:sqlite` with `sqlite3` CLI fallback, `node:http`, `node:child_process`, `node:fs`, `node:path`, `node:url`, `node:test`, `node:assert`). Zero `npm install`, `package.json`, `node_modules`, or external CDN dependencies are used.

## Architecture & Files

| File | Purpose |
| :--- | :--- |
| `BUILD.bazel` | Bazel targets `//qa:qa_orchestrator_test`, `//qa:qa_runner`, and `//qa:web_dashboard` |
| `db.mjs` | SQLite storage engine (`runs`, `test_cases`, `artifacts`) with `PRAGMA foreign_keys = ON` and cascade delete |
| `qa_runner.mjs` | Non-interactive CLI orchestrator executing `validate`, `matrix`, `lua`, and `gui` suites |
| `web_dashboard.mjs` | Local Web Dashboard (`127.0.0.1:8080`) with run metrics, Visual Failure Inspector, and safe suite trigger |
| `test_qa_orchestrator.mjs` | Behavioral test suite verifying SQLite persistence, CLI dry-run execution, HTTP endpoints, and path confinement |

All outputs default to `<workspace>/qa_results/results.db` and `<workspace>/qa_results/artifacts/` (resolved via `BUILD_WORKSPACE_DIRECTORY` under `bazel run` and ignored by `.gitignore`).

## Bazel & CLI Usage

```bash
# 1. Run behavioral unit/contract tests for SQLite, CLI runner, and Web Dashboard
CI=true bazel test //qa:qa_orchestrator_test

# 2. Run all QA suites in non-destructive dry-run mode and persist metrics to SQLite
CI=true bazel run //qa:qa_runner -- --dry-run

# 3. Run specific live suites, filter by matrix profile, or specify a GridLock binary
# (Sibling ../Gridlock/bazel-bin/gridlock is auto-detected when --gridlock / GRIDLOCK_BIN is unset)
CI=true bazel run //qa:qa_runner -- --suite validate
CI=true bazel run //qa:qa_runner -- --suite matrix --profile ompi5-pmix
CI=true bazel run //qa:qa_runner -- --suite matrix --gridlock ../Gridlock/bazel-bin/gridlock
CI=true bazel run //qa:qa_runner -- --suite gui --gridlock ../Gridlock/bazel-bin/gridlock

# 4. Launch the local Web Dashboard on http://127.0.0.1:8080
bazel run //qa:web_dashboard
# Custom port or DB path:
bazel run //qa:web_dashboard -- --host 127.0.0.1 --port 8090
```

In the Web Dashboard, `GRIDLOCK_BIN` is pre-populated automatically via `GET /api/config` when the sibling `../Gridlock/bazel-bin/gridlock` binary is present. Select any suite (and optional Matrix Profile), click **Run Suite** to stream live `stdout`/`stderr` line-by-line via Server-Sent Events (`GET /api/run/stream`), click **Stop Run** to cancel an in-progress suite cleanly (`SIGTERM` with `SIGKILL` fallback), or click any `PASS`, `FAIL`, or `SKIP` row in the Test Cases table to inspect full logs and captured PNG/WebM artifacts.

## Live SSE Streaming API (`GET /api/run/stream`)

- **Query parameters:** `suite` (`all|validate|matrix|lua|gui`), optional `profile` (`^[a-zA-Z0-9._-]+$`), optional `gridlock_bin`, optional `dry_run` (`1` or `true`).
- **SSE Events (`text/event-stream`):**
  - `event: start` -> `{ suite, profile, dry_run, gridlock_bin }`
  - `event: log` -> `{ stream: "stdout" | "stderr", chunk }`
  - `event: done` -> `{ ok, exit_code, signal, run_id }`
  - `event: error` -> `{ message }`
- **Cancellation:** Closing the `EventSource` (via **Stop Run** or client disconnect) sends `SIGTERM` to the spawned `qa_runner.mjs` process and escalates to `SIGKILL` after 2 seconds if still alive. `POST /api/run` remains available for single-request JSON automation.

You can also invoke `./qa/qa_runner.mjs` and `./qa/web_dashboard.mjs` directly with `node` (Node.js 22.5+ / 24+).

## SQLite Schema (`qa_results/results.db`)

- **`runs`:** `id`, `timestamp`, `git_commit`, `gridlock_bin`, `host_os`, `total_passed`, `total_failed`, `total_skipped`, `duration_ms`.
- **`test_cases`:** `id`, `run_id` (FK -> `runs.id`), `suite` (`validate` | `matrix` | `lua` | `gui_e2e`), `name`, `profile`, `status` (`PASS` | `FAIL` | `SKIP`), `duration_ms`, `stdout`, `stderr`.
- **`artifacts`:** `id`, `test_case_id` (FK -> `test_cases.id`), `kind` (`screenshot` | `video` | `log`), `file_path` (stored relative to `qa_results/artifacts/`).

## Automatic GUI Failure Screenshots

When `--suite gui` runs live Selenium AT-SPI tests, `qa_runner.mjs` exports `GRIDLOCK_ARTIFACT_DIR=qa_results/artifacts/run_<id>`. On any failed test call in `e2e/selenium_atspi/conftest.py`, the `pytest_runtest_makereport` hook captures a PNG screenshot via `driver.save_screenshot(...)` and appends an entry to `manifest.json`, which `qa_runner.mjs` automatically links to the failed `test_cases` record for inline inspection in the Web Dashboard.
