# Zero-Dependency Python QA Orchestrator & Local Web Dashboard (`qa/`)

CLI-first, SQLite-backed QA test orchestrator and local HTTP dashboard built exclusively on the **Python 3 standard library** (`sqlite3`, `http.server.ThreadingHTTPServer`, `subprocess`, `threading`, `json`, `urllib.parse`, `pathlib`, `unittest`, `tempfile`). Zero `pip install`, zero external packages, and zero CDN links are used.

## Architecture & Files

| File | Purpose |
| :--- | :--- |
| `BUILD.bazel` | Bazel targets `//qa:qa_orchestrator_test`, `//qa:qa_runner`, and `//qa:web_dashboard` |
| `db.py` | SQLite storage layer (`runs`, `test_cases`, `artifacts`) with `PRAGMA foreign_keys = ON` and cascade delete |
| `qa_runner.py` | Non-interactive CLI orchestrator executing `validate`, `matrix`, `lua`, `gui`, and `pyatspi*` suites with real-time flushed output |
| `report_gen.py` | Offline SDET triage & team report generator: triage-first HTML, GitHub-flavored Markdown, JUnit XML, JSON, CSV, inline SVG charts, failure clustering, flakiness/slowdown tracking, and portable Gnuplot `.gp`/`.dat`/PNG |
| `web_dashboard.py` | Local dark-mode Web Dashboard (`127.0.0.1:8080`) with KPI cards, inline SVG charts, SSE live log streaming, Stop Run cancellation, report export links, and stdout/stderr + visual failure inspector |
| `test_qa_orchestrator.py` | `unittest` behavioral suite verifying SQLite persistence, CLI dry-run execution, HTTP/SSE contracts, and path confinement |
| `test_report_gen.py` | Offline `unittest` suite verifying run metrics, regression diffs, SVG/HTML/JSON/CSV/Gnuplot exports, XSS escaping, and `/api/metrics` + `/api/report/<id>` routes |

All outputs default to `<workspace>/qa_results/results.db` and `<workspace>/qa_results/artifacts/` (resolved via `BUILD_WORKSPACE_DIRECTORY` under `bazel run` and ignored by `.gitignore`).

## Bazel & CLI Usage

```bash
# 1. Run behavioral unit/contract tests for SQLite, CLI runner, and Web Dashboard
CI=true bazel test //qa:qa_orchestrator_test
# Or directly via Python:
CI=true python3 -m unittest qa/test_qa_orchestrator.py

# 2. Run all QA suites in non-destructive dry-run mode and persist metrics to SQLite
CI=true bazel run //qa:qa_runner -- --dry-run

# 3. Run specific live suites, filter by matrix profile, or specify a GridLock binary
# (Sibling ../Gridlock/bazel-bin/gridlock is auto-detected when --gridlock / GRIDLOCK_BIN is unset)
CI=true bazel run //qa:qa_runner -- --suite validate
CI=true bazel run //qa:qa_runner -- --suite matrix --profile ompi5-pmix
CI=true bazel run //qa:qa_runner -- --suite gui --gridlock ../Gridlock/bazel-bin/gridlock
CI=true bazel run //qa:qa_runner -- --suite pyatspi --dry-run
CI=true bazel run //qa:qa_runner -- --suite pyatspi-full --dry-run
CI=true bazel run //qa:qa_runner -- --suite pyatspi-exhaustive --dry-run

# 4. Launch the local Web Dashboard on http://127.0.0.1:8080
bazel run //qa:web_dashboard
# Custom host/port:
bazel run //qa:web_dashboard -- --host 127.0.0.1 --port 8090

# 5. Generate offline HTML, Markdown, JUnit XML, JSON, CSV, and Gnuplot reports from SQLite
CI=true python3 qa/report_gen.py --db qa_results/results.db --out-dir qa_results/reports --format all
# Export a specific format (html|md|junit|json|csv|gnuplot|all):
CI=true python3 qa/report_gen.py --run-id 26 --format md --out-dir qa_results/reports
CI=true python3 qa/report_gen.py --run-id 26 --format junit --out-dir qa_results/reports
CI=true python3 qa/report_gen.py --run-id 26 --format gnuplot --out-dir qa_results/reports
```

## Reports, Triage & Export API

- **`GET /api/metrics?suite=<optional>&limit=<int>&run_id=<optional>`:** Returns JSON run metrics, build/environment metadata, failure signature clusters, flakiness history (`FLAKY`), moving-average duration slowdowns (`SLOWDOWN`), run-over-run regression diff (`REGRESSION`, `FIXED`), explicit skip reasons, historical pass-rate trend (excluding dry-runs), inline SVG chart markup (`donut`, `duration_bars`, `trend_line`), and `gnuplot_available`.
- **`GET /api/report/<run_id>?format=html|md|junit|json|csv|gnuplot|gnuplot_png`:** Serves a triage-first offline HTML report, GitHub-flavored Markdown summary (`report_run_<id>.md`), standard JUnit XML (`report_run_<id>.xml`), structured JSON, flat CSV, portable Gnuplot script (`.gp`), or rendered Gnuplot multiplot PNG (`pngcairo`). Add `&download=1` to force a file download.
- **CLI Export (`qa/report_gen.py`):** Writes `report_run_<id>.html`, `report_run_<id>.md`, `report_run_<id>.xml`, `report_run_<id>.json`, `report_run_<id>.csv`, `report_run_<id>.gp`, TSV `.dat` files, and (when `gnuplot` is installed) `report_run_<id>_gnuplot.png`.

## Live SSE Streaming API (`GET /api/run/stream`)

- **Query parameters:** `suite` (`all|validate|matrix|lua|gui|pyatspi|pyatspi-full|pyatspi-exhaustive`), optional `profile` (`^[a-zA-Z0-9._-]+$`), optional `gridlock_bin`, optional `dry_run` (`1` or `true`).
- **SSE Events (`text/event-stream`):**
  - `event: start` -> `{ suite, profile, dry_run, gridlock_bin }`
  - `event: log` -> `{ stream: "stdout" | "stderr", chunk }`
  - `event: done` -> `{ ok, exit_code, run_id }`
  - `event: error` -> `{ message }`
- **Cancellation:** Clicking **Stop Run** or closing the `EventSource` terminates the spawned `qa_runner.py` child process cleanly (`terminate()`, followed by `kill()` fallback if still running). `POST /api/run` remains available for single-request JSON automation.

## SQLite Schema (`qa_results/results.db`)

- **`runs`:** `id`, `timestamp`, `git_commit`, `gridlock_bin`, `host_os`, `total_passed`, `total_failed`, `total_skipped`, `duration_ms`.
- **`test_cases`:** `id`, `run_id` (FK -> `runs.id`), `suite` (`validate` | `matrix` | `lua` | `gui_e2e`), `name`, `profile`, `status` (`PASS` | `FAIL` | `SKIP`), `duration_ms`, `stdout`, `stderr`.
- **`artifacts`:** `id`, `test_case_id` (FK -> `test_cases.id`), `kind` (`screenshot` | `video` | `log`), `file_path` (stored relative to `qa_results/artifacts/`).
