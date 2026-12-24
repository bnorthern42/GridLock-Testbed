# Repository Automation Scripts (`scripts/`)

Executable, non-interactive shell scripts (`set -euo pipefail`, zero hardcoded user paths) that drive building, testing, matrix validation, GUI E2E execution, guardrail auditing, and baseline resets.

| Script | Purpose | Key Flags / Modes | Exit Codes |
| :--- | :--- | :--- | :--- |
| `build_all.sh` | Detects available toolchains and builds/tests all core & optional targets into `build/bin/` | `all`, `core`, `optional`, `test` | `0` pass, non-zero on build/test error |
| `run_matrix.sh` | Builds and runs MPI attach-path, OpenMP runtime, and UCX/OFI transport matrix in `build/matrix/<profile>/` | `--dry-run`, `--profile <name>`, `--timeout <sec>`, `--gridlock <path>` | `0` all runnable pass (`SKIP` allowed), `1` failure, `2` bad args |
| `run_gui_e2e.sh` | Runs offline Selenium AT-SPI contract tests and optional headless Qt6 GUI E2E suite | `--dry-run`, `--gridlock <path>`, `--record-video <path.webm>`, `--timeout <sec>` | `0` pass (or clean skip if GUI prereqs absent), non-zero on test error |
| `validate_repo.sh` | Runs unified non-GUI repository guardrail audit scorecard (root agent sync, zero symlinks/em-dashes/paths, DWARF, syntax) | `--fast` (static + existing binary checks) | `0` all non-skipped pass, `1` any check fails |
| `reset_testbed.sh` | Aborts active merges, resets `main` hard to `baseline-v1`, cleans untracked non-ignored files, preserves `test/merge-conflict` | none (`./scripts/reset_testbed.sh`) | `0` clean reset, `1` missing `baseline-v1` tag |
