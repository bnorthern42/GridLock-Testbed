# GridLock Testbed Actionable Backlog (`todo.md`)

Standalone prioritized backlog derived strictly from `audit.md` (auditing `../Gridlock/FEATURE_AUDIT.md` at `../Gridlock` commit `e5a3e044` against `gridlock-testbed` commit `3dd44fa` on `2026-12-25`). Every `BROKEN_OR_STALE`, `MISSING`, `COVERED_SHALLOW`, and `FLAG_GATED_OR_SKIPPED` item in `audit.md` (`143` actionable feature rows plus Appendix A-G gaps) maps to at least one `- [ ]` item below.

## Summary Counts

| Priority Bucket | Open `- [ ]` Items | Done `- [x]` Items | Focus |
| :--- | :---: | :---: | :--- |
| **`P0` - Broken / Stale Tests, Security & Core Gaps** | `0` | `17` | Immediate hard failures, v0 config/path drift, silent false-greens, security boundaries, MCP server, QA runner drift |
| **`P1` - Missing Core Feature Suites & Deep Upgrades** | `20` | `2` | Make/Autotools, C99 ABI v2.1 & v2.2 hooks, `gridlock-org`, all 99 Lua `gl.*` APIs, PMPI/pthread sidecars, C/C++ & Polyglot Refactoring, Fortran LSP, Meson/Wizard, deep Git/LSP/ECC/Editor |
| **`P2` - Conditional, Dual-Build, Wayland, HiDPI & Packaging** | `11` | `0` | Dual CMake/Meson/Bazel builds (`HAVE_QTERMWIDGET6`, `CAPSTONE`, `LIBDW`, `LUA`, `HWLOC`, `PLAYGROUND`), live Caliper, Docsets/Man, MPI matrix, Wayland/HiDPI, `.deb`/AppImage/Nix, full CLI, GPU/SLURM |
| **`P3` - Long-Tail Menus, Palette, Config Keys & Polish** | `8` | `0` | `Window` menu (37 actions), Vim/Emacs/Keybindings depth, remaining Command Palette & `config.toml` keys, Status Bar telemetry, offline runner integration |
| **Total Actionable TODO Items** | **`39`** | **`19`** | Covers `143 / 143` (`100%`) actionable `F-xxx` rows + Appendix A-G rollups + ABI v2.2 / `gridlock-org` + polyglot refactoring (`58` total) |

| Mode Tag | Open `- [ ]` Tagged Items (items may carry multiple tags) | Total Tagged |
| :--- | :---: | :---: |
| **`[Fix-Stale]`** | `0` | `15` |
| **`[E2E]`** | `37` | `54` |
| **`[Headless]`** | `12` | `19` |
| **`[Batch]`** | `4` | `7` |
| **`[CI-Env]`** | `8` | `9` |
| **`[Security]`** | `1` | `1` |

---

## P0 - Broken / Stale Tests, Security & Core Infrastructure Gaps

- [x] **[T-001]** `[Fix-Stale]` `[E2E]` **Repair `test_gui_git_workflows.py` for split 8-tab Git dock** (done: `ac7eb2d`) (`audit.md`: `F-166`, `F-167`, `F-174`, `App A`; `FEATURE_AUDIT.md` Sec 6)
  - **Target:** `e2e/test_gui_git_workflows.py`
  - **Acceptance Criteria:** Replace all 3 calls to removed `VCS -> Open Staging & Hunks` (`L383`, `L690`, `L804`) with `VCS -> Open Changes & Hunks`; switch explicitly to the dedicated `Stashes` tab in `test_03` (`L690-716`) before stashing/popping; update `_pop_out_git_dock` (`L195`) to match per-pane `"Pop Out Git Changes"` (or verify docked); replace Plumbing Inspector Discard (`L478`) with the Changes tab Discard button; confirm `git status --porcelain`, `git diff --cached`, `git stash list`, and resolved `conflict.c` match on disk.
  - **Prerequisites:** `git`, `pyatspi`, `xdotool`, `GRIDLOCK_BIN`.

- [x] **[T-002]** `[Fix-Stale]` `[E2E]` `[CI-Env]` **Fix LLDB-DAP engine selection (drop ignored `init.lua` on Bazel) & assert real backend parity** (done: `8730662`) (`audit.md`: `F-046`, `F-008`, `F-032`, `App C.2`, `App E`; `FEATURE_AUDIT.md` Sec 0, 1.3, 2.1)
  - **Target:** `e2e/test_gui_backend_and_matrix.py`, `e2e/test_gui_backend_and_matrix_offline.py`
  - **Acceptance Criteria:** Replace `_write_backend_init_lua` (`L330-336`, silently ignored when `GRIDLOCK_HAS_LUA=0` in Bazel) with `schema_version = 1` `config.toml` / `debugger.conf` / Preferences `Debugger` combo selection; assert actual spawned debugger process name in `/proc` is `lldb-dap`/`lldb-vscode` during the DAP pass (preventing silent GDB fallback); wait for `Breakpoints list` commit before clicking `Run` (`L409`); assert `$pc` changes on `Step Over` (`L447`); honor `check_threads` on `hpc_c_omp_parallel` and verify C++23 STL variable values; fail cleanly when `GRIDLOCK_REQUIRE_LLDB_DAP=1` and `lldb-dap` is absent.
  - **Prerequisites:** `gdb`, `lldb-dap` (optional unless `GRIDLOCK_REQUIRE_LLDB_DAP=1`), built `c17_demo`, `cpp23_demo`, `hpc_c_omp_parallel`.

- [x] **[T-003]** `[Fix-Stale]` `[E2E]` **Fix v0 `config.toml` key & deepen XDG cache pruning / `~/.config/` leak assertions** (done: `5943e25`) (`audit.md`: `F-196`, `F-199`, `App E`; `FEATURE_AUDIT.md` Sec 8)
  - **Target:** `e2e/test_gui_xdg_and_cache_pruning.py`, `e2e/test_gui_xdg_and_cache_pruning_offline.py`
  - **Acceptance Criteria:** Replace flat top-level `theme = "dark_teal"` (`L212`) with `schema_version = 1\n\n[appearance]\ntheme = "dark_teal"\n`; assert both stale `.qss` and duplicate `.colorscheme` hash files are actually pruned (upgrade `L333` from `INFO` to assertion when terminal theme is generated); assert `state.toml`, `gdb_history`, `clangd_xdg/`, and `plugin_cache*` exist under `$XDG_STATE_HOME`/`$XDG_CACHE_HOME`; snapshot mtime/file-list inside any pre-existing `~/.config/gridlock/` (not just top-level `~/.config/` names) and assert zero writes and zero `workstation.conf` creation.
  - **Prerequisites:** `pyatspi`, built `c17_demo`, `GRIDLOCK_BIN`.

- [x] **[T-004]** `[Fix-Stale]` `[E2E]` `[Batch]` **Purge legacy `workstation.conf`/`theme_id`/`acss/` from `test_gui_themes.py` & cover hidden themes + aliases** (done: `0482471`) (`audit.md`: `F-189`, `F-199`, `App E`, `App G`; `FEATURE_AUDIT.md` Sec 7, 8, App G)
  - **Target:** `e2e/test_gui_themes.py`, `e2e/test_gui_themes_offline.py`
  - **Acceptance Criteria:** Remove deleted `workstation.conf`, `debugger.conf`, and v0 `workspace.toml` `theme_id` writes from `_write_theme_config` (`L426-437`), leaving only canonical `schema_version = 1` `config.toml`; assert `workstation.conf` and legacy `<cfg>/acss/` are never created; add a sweep covering all 7 hidden built-in themes (`gridlock_obsidian`, `gridlock_cobalt`, `monokai_pro`, `solarized_dark`, `terminal_amber`, `github_light`, `paper_nord`) and all 4 legacy aliases (`obsidian_teal`, `dracula`, `bluloco`, `adwaita`) verifying compiled QSS WCAG AA `>= 4.5:1`; test mismatched `color_scheme_mode` overrides; fail (or explicitly `SKIP`) instead of silently passing when Pillow is missing in `test_02`.
  - **Prerequisites:** `pyatspi`, `tesseract`, `Pillow`, screenshot capture tool (`import`/`grim`), `GRIDLOCK_BIN`.
  - **Status Note:** All 4 tests pass standalone; in Run 29 (`qa_runner.py` 120s per-suite timeout), `test_02`/`test_03`/`test_04` passed while the combined 21+11 theme sweep hit the 120s per-suite cap.

- [x] **[T-005]** `[Fix-Stale]` `[E2E]` **Replace fabricated VS Code JSON theme import with real `ThemeImporter` UI flows** (done: `eb4791a`) (`audit.md`: `F-190`, `App E`; `FEATURE_AUDIT.md` Sec 7)
  - **Target:** `e2e/test_gui_docs_tutorial_and_theme_import.py`, `e2e/test_gui_docs_tutorial_and_theme_import_offline.py`
  - **Acceptance Criteria:** Generate disposable valid and malformed **Base16 YAML**, **Vim `.vim`**, and **Emacs `*-theme.el`** theme files (matching `ThemeImporter.hpp:21-26`); actually click `Preferences -> Appearance -> Import Theme...` to import each valid format; fix `[ui] theme` (`L388`) to `[appearance] theme`; assert imported theme `.toml` is generated in `<cfg>/themes/`, compiled QSS is produced under `<cfg>/cache/acss/`, selected combo text equals the imported theme name, and malformed theme files show clean error handling without crashing.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [x] **[T-006]** `[Fix-Stale]` `[E2E]` **Fix `[debugger.source_map]` workspace target, offline schema keys, and `LaunchConfig` `envVars` runtime test** (done: `05a350c`) (`audit.md`: `F-079`, `F-091`; `FEATURE_AUDIT.md` Sec 2.2, 2.5)
  - **Target:** `e2e/test_gui_attach_core_and_remote.py`, `e2e/test_gui_attach_core_and_remote_offline.py`
  - **Acceptance Criteria:** Move `[debugger.source_map]` write (`L464-469`) from global `config.toml` to `<ws>/.gridlock/workspace.toml`, compile a temp helper with `-fdebug-prefix-map=<src>=/opt/external_build`, pause in debugger, and assert GridLock opens the remapped sidecar source file (not via positional arg); update offline test (`_offline.py:83-87`) from `args`/`mpi_ranks` to camelCase `programArgs`/`mpiRanks`; remove duplicate `BROKEN_C_ERROR_LINE` (`L48,L62`); add a launch-config test setting `E2E_ENV_VAR=hello_world` in `LaunchConfigDialog` and asserting the launched process observes it under GDB, DAP, and `Ctrl+F5` (tracking upstream GDB drop / DAP space-split bugs honestly).
  - **Prerequisites:** `gcc`/`cc`, `gdb`, `pyatspi`, `GRIDLOCK_BIN`.

- [x] **[T-007]** `[Fix-Stale]` `[E2E]` `[Headless]` **Fix fictional plugin discovery names, ABI v2.1 check, and `--verify-plugin` CLI** (done: `a70b93f`) (`audit.md`: `F-039`, `F-212`, `F-020`, `App D`, `App F`; `FEATURE_AUDIT.md` Sec 1.1, 1.4, 11.2)
  - **Target:** `e2e/test_gui_plugin_abi_and_lockfile.py`, `e2e/test_gui_plugin_abi_and_lockfile_offline.py`
  - **Acceptance Criteria:** Remove fictional `libgridlock_stl_inspector.so` and `gridlock-tetris` `.so` (`L46-55` & `_offline.py:37-51`); discover real in-tree `libgridlock_lua.so` and `libsparse_matrix_viz.so` (building/checking sibling `bazel-bin`/`build-cmake`); update ABI comments/tests from v2.0 to v2.1 (`0x00020001u`); add headless CLI checks running `gridlock --verify-plugin <valid_v21.so>` (`rc=0`) and `--verify-plugin <bad_abi.so>` (`rc != 0`), plus `reserved_flags != 0` and duplicate ID rejection; remove silent direct-TOML fallback in `test_04` (`L680-686`).
  - **Prerequisites:** `cc`, built sibling `libgridlock_lua.so` / `libsparse_matrix_viz.so`, `pyatspi`, `GRIDLOCK_BIN`.

- [x] **[T-008]** `[Fix-Stale]` `[E2E]` **Fix legacy LSP v0 config keys & remove false-green autocomplete / `format_on_save` masks** (done: `f2f7b41`) (`audit.md`: `F-143`, `F-133`, `App E`; `FEATURE_AUDIT.md` Sec 4.1, 4.4)
  - **Target:** `e2e/test_gui_lsp_full.py`, `e2e/test_gui_lsp_full_offline.py`
  - **Acceptance Criteria:** Replace `[editor] completion_preview_mode` and `lsp_completion_min_chars` (`L101-103` & `_offline.py:69-84`) with canonical `[editor.completion] preview_mode` and `min_chars`; remove `except TimeoutError` silent pass in autocomplete (`L510-537`) so completion popup items and accepted text `"helper_lsp_unique_token"` on disk are strictly asserted; verify `min_chars` & `preview_mode` actually affect popup behavior; remove the `Edit -> Format Document` fallback in `test_02` (`L704-723`) so `format_on_save = true` is genuinely verified on `Ctrl+S` alone; remove dead `_go_to_line` helper (`L270`).
  - **Prerequisites:** `clangd`, `clang-format`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [x] **[T-009]** `[Fix-Stale]` `[E2E]` **Clean remaining v0/wrong-section TOML keys across autoreload, modal, treesitter, and resilience suites** (done: `6d093d5`) (`audit.md`: `F-137`, `F-138`, `F-124`, `F-141`, `F-198`, `App E`; `FEATURE_AUDIT.md` Sec 4, 8)
  - **Target:** `e2e/test_gui_config_autoreload.py`, `e2e/test_gui_modal_and_multicursor.py`, `e2e/test_gui_modal_and_multicursor_offline.py`, `e2e/test_gui_treesitter_polyglot.py`, `e2e/test_gui_sessions_and_resilience.py`, `e2e/test_gui_sessions_and_resilience_offline.py`
  - **Acceptance Criteria:** Change `[editor]` -> `[editor.gutter]` in `test_gui_config_autoreload.py:528`; remove legacy `vim_mode`, `emacs_mode`, `what_key_delay_ms` from `test_gui_modal_and_multicursor.py:75-79` (& `_offline.py`) and save/assert `w`/`x` before `dd` (`L431`) while keeping real Emacs `Ctrl+A`/`Ctrl+K` regression assertion intact; remove unwired `[highlighting] rainbow_brackets`/`data_doc` stub writes from `test_gui_treesitter_polyglot.py:136-138` (moving any future tests behind `[editor.highlighting]` only when wired upstream); retire legacy corrupt `settings.toml` fixture in `test_gui_sessions_and_resilience.py:47-52` in favor of `config.toml` + `state/state.toml` + `<ws>/.gridlock/settings.toml`.
  - **Prerequisites:** `pyatspi`, `xdotool`, `GRIDLOCK_BIN`.

- [x] **[T-010]** `[Fix-Stale]` `[E2E]` **Remove deprecated `Plugin Reports` dock hardcoding & isolate `--config-dir` across all early suites** (done: `74fbfd8`) (`audit.md`: `F-037`, `F-195`; `FEATURE_AUDIT.md` Sec 1.4, 8)
  - **Target:** `e2e/test_gui_chrome_and_menus.py`, `e2e/test_gui_docks.py`, `e2e/test_gui_docks_offline.py`, `e2e/test_gui_tabs_and_views.py`, `e2e/test_gui_edge_cases.py`, `e2e/test_gui_hpc_execution.py`, `e2e/test_gui_search_and_palette.py`, `e2e/test_gui_lsp_and_editor.py`, `e2e/test_gui_plugins_and_snippets.py`, `e2e/test_gui_plugins_and_snippets_offline.py`, `e2e/test_gui_resolutions_and_ocr.py`, `e2e/pyatspi_smoke.py`
  - **Acceptance Criteria:** Remove `Deprecated/Legacy` `Plugin Reports` (`PluginReportDockWidget`) from required dock lists in `test_gui_docks.py:45`, `test_gui_plugins_and_snippets.py:92-114`, and `test_gui_resolutions_and_ocr.py:122` (plus paired offline mocks); pass an isolated temporary `--config-dir` in all 7 early live suites + `pyatspi_smoke.py` (or default to an auto-temp `--config-dir` inside `GridLockSession` unless opted out) so zero tests ever mutate `~/.config/gridlock/`.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [x] **[T-011]** `[Fix-Stale]` `[E2E]` **Fix broken Command Palette `Toggle` no-op & Escape fallback masking** (done: `ce23329`) (`audit.md`: `F-154`, `App B`; `FEATURE_AUDIT.md` Sec 4.6, App B)
  - **Target:** `e2e/test_gui_search_and_palette.py`, `e2e/test_gui_search_everywhere.py`
  - **Acceptance Criteria:** Replace `invoke_action(item, "Toggle")` (`test_gui_search_and_palette.py:467-475`, which highlights without executing) with actual `Return` execution on a curated set of safe palette commands (perspectives, docks, dialogs) asserting each command's observable UI side effect; make `_trigger_and_dismiss_menu_action` (`L279-284`) assert the expected window/panel opened and fail if menu item is missing; remove silent `ESC` button fallback in `_dismiss_search_everywhere(use_escape_key=True)` (`test_gui_search_everywhere.py:223-238`) and fix `frame_bounds` capture (`L484`) so `small` is checked against its own session frame.
  - **Prerequisites:** `pyatspi`, `xdotool`, `GRIDLOCK_BIN`.

- [x] **[T-012]** `[Fix-Stale]` `[E2E]` **Fix over-broad reverse-step skip & tautological external disk reload check** (done: `7a23b53`) (`audit.md`: `F-057`, `F-129`, `F-130`; `FEATURE_AUDIT.md` Sec 2.1, 4.1)
  - **Target:** `e2e/test_gui_debugger_edge_cases.py`, `e2e/test_gui_explorer_and_editor_safety.py`
  - **Acceptance Criteria:** Narrow `test_03` skip condition (`test_gui_debugger_edge_cases.py:563-567`) to genuine unsupported-hardware/target errors (never matching `"record"` alone) and add `Reverse Continue` (`Rev`) verification; replace tautological disk assertion (`test_gui_explorer_and_editor_safety.py:694-708`) with verifying the editor buffer contents (via copy/save-as/AT-SPI text) after invoking external reload / `syncFilesFromDisk`, and keep real `Ctrl+O` jump-back tracking (`L792`) while adding `View -> Navigate Back` / `EditorBreadcrumbBar` assertions.
  - **Prerequisites:** `gdb`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [x] **[T-013]** `[Fix-Stale]` `[Batch]` `[Headless]` **Rewrite `.gridlock/batch_smoke.lua` for `batch.*`/`ctx.*` & add real `--batch` CLI report suite** (done: `1e1f4ed`) (`audit.md`: `F-103`, `F-008`, `App F`; `FEATURE_AUDIT.md` Sec 2.7, App F)
  - **Target:** `.gridlock/batch_smoke.lua`, `qa/qa_runner.py`, new `e2e/test_cli_batch_mode.py`
  - **Acceptance Criteria:** Rewrite `.gridlock/batch_smoke.lua` to call actual `BatchLuaRunner` `batch.*`/`ctx.*` APIs (failing explicitly if `batch` table is absent instead of printing false-green `PASS` on `file_exists()`); add headless tests invoking `gridlock --batch --target build/bin/c17_demo --pipeline .gridlock/eventpoints.toml --checks all --format <sarif|junit|json> --output <path> --timeout 30` and validating SARIF 2.1.0 JSON, JUnit XML, and GridLock JSON 1.0 schemas + non-empty check/eventpoint results on disk; test `--batch-script` on `GRIDLOCK_HAS_LUA=1` builds and explicit `SKIP` on `GRIDLOCK_HAS_LUA=0`.
  - **Prerequisites:** Built `c17_demo`/`hpc_c_mpi_halo`, `gdb`, `GRIDLOCK_BIN` (+ CMake/Meson `GRIDLOCK_HAS_LUA=1` binary for `--batch-script`).
  - **Status Note:** Verified live on both Bazel (`GRIDLOCK_HAS_LUA=0`, clean skip for `--batch-script`) and CMake (`GRIDLOCK_HAS_LUA=1`, live PASS); tracked `.gridlock/eventpoints.toml` still uses legacy `[[eventpoints]]` header (`test_01` validates canonical `[[event_points]]` `rc=0`, `test_02` validates all 3 emitted report schemas).

- [x] **[T-014]** `[Fix-Stale]` `[Batch]` `[Headless]` **Reconcile QA runner timeouts, matrix profiles, report registry, Bazel tests, validator, and stale `results.db`** (done: `c8f439c`) (`audit.md`: `F-211`; `FEATURE_AUDIT.md` Sec 9.2)
  - **Target:** `qa/qa_runner.py`, `qa/report_gen.py`, `qa/BUILD.bazel`, `scripts/validate_repo.sh`
  - **Acceptance Criteria:** Compute `suite_mult = len(EXHAUSTIVE_GUI_SUITES)` dynamically in `qa/qa_runner.py:633` (instead of hardcoded `15`); add missing `ompi4-mpir`, `mpich-ofi-local`, `mpich-ucx-local` to `MATRIX_PROFILES` (`L40-49`); register all 14 missing suites in `qa/report_gen.py` `SUITE_COVERAGE_DESCRIPTIONS` (`L58-247`) and update stale `KNOWN_COVERAGE_GAPS` (`L249-270`, removing resolved live-patch/Plugin-Reports claims); register `qa/test_report_gen.py` as a `cc_test` in `qa/BUILD.bazel`; extend `scripts/validate_repo.sh:181-198` `py_compile` to all `e2e/*.py` and `qa/*.py`; execute a fresh `pyatspi-exhaustive` run so `qa_results/results.db` records all 34 suites.
  - **Prerequisites:** `python3`, `bazel`, `GRIDLOCK_BIN`.
  - **Status Note:** Registered `qa_report_gen_test` as `sh_test` (matching `qa/BUILD.bazel` convention; `bazel test //qa/...` passes 2/2) and recorded all 34 suites in Run 29 (`29 PASS, 2 FAIL, 3 SKIP`); follow-up: register suite #35 `test_gui_mcp_server` (from `T-016`) in `SUITE_COVERAGE_DESCRIPTIONS` on next QA report sync.

- [x] **[T-015]** `[E2E]` `[Headless]` **Close workspace trust, Lua sandbox `gl.*` escape, and filesystem hardening security gaps** (done: `bbc1b6a`) (`audit.md`: `F-030`, `F-042`, `F-043`, `F-200`; `FEATURE_AUDIT.md` Sec 1.5, 8)
  - **Target:** `e2e/test_gui_workspace_trust.py`, `e2e/test_gui_plugin_abi_and_lockfile.py`
  - **Acceptance Criteria:** Add a positive canary proving untrusted `.gridlock/init.lua` actually executes under `libgridlock_lua.so` before verifying `os`/`io` blocks; add an explicit security regression test probing `gl.git.*`, `gl.dbg.send_mi_async`, and `gl.mcp.register_tool` from an untrusted workspace script (tracking the upstream `LuaVmRuntime.cpp:295` escape gap); assert world-writable (`chmod 0777`) plugin dirs/files and symlink escapes outside plugin roots are rejected; test `SafeFileLoader` `> 4 MiB` file refusal and verify `programArgs` are never written into global `config.toml`; assert `trusted_workspaces` and `.gridlock/init.lua` SHA-256 pinning (`cbIsWorkspaceTrusted`).
  - **Prerequisites:** Built `libgridlock_lua.so`, `cc`, `pyatspi`, `GRIDLOCK_BIN`.

- [x] **[T-016]** `[E2E]` `[Headless]` **Add full MCP Server E2E & headless security suite (`--mcp-stdio` + loopback SSE)** (done: `c0be1a9`) (`audit.md`: `F-102`, `App A`, `App F`; `FEATURE_AUDIT.md` Sec 2.7, 8)
  - **Target:** New `e2e/test_gui_mcp_server.py` + `e2e/test_gui_mcp_server_offline.py`
  - **Acceptance Criteria:** Spawn `gridlock --mcp-stdio` (headless) and test JSON-RPC 2.0 (`2025-03-26`) `initialize`, `tools/list` (asserting all 11 built-in tools), `resources/list` + `resources/read` (all 4 `gridlock://` resources), ReadOnly blocking of write tools (`set_breakpoint`, `remove_breakpoint`, `step_execution`) and mutating `evaluate_expression`, and successful execution with `--mcp-allow-write`; launch GUI, toggle `Tools -> Enable Localhost MCP Server (127.0.0.1 SSE)`, query `127.0.0.1:7331` `/health` & `/discover` (`200`), and assert anti-DNS-rebinding rejects spoofed `Host: evil.example` and `Origin: http://evil.example` with HTTP `403`.
  - **Prerequisites:** `python3`, `pyatspi`, `gdb`, built `c17_demo`, `GRIDLOCK_BIN`.

- [x] **[T-017]** `[Fix-Stale]` `[E2E]` **Reconcile or deprecate stale Selenium AT-SPI scaffold** (done: `6caff0b`) (`audit.md`: `F-211`, Sec 3.3, Sec 6 #15)
  - **Target:** `e2e/selenium_atspi/selectors.py`, `e2e/selenium_atspi/test_smoke_gui.py`, `e2e/selenium_atspi/test_harness_contract.py`
  - **Acceptance Criteria:** Either align every `objectName` in `selectors.py` with real verified GridLock `objectName`s and assert real side effects in `test_smoke_gui.py` (verifying contract against actual `../Gridlock` names), OR mark the Selenium scaffold deprecated in `qa_runner.py` / `run_gui_e2e.sh` so `offline-contract-tests PASS` does not mask stale selectors.
  - **Prerequisites:** Read-only verification against GridLock `objectName`s (and `selenium-webdriver-at-spi-run` if kept live).

---

## P1 - Missing Core Feature Suites & Deep Side-Effect Upgrades

- [ ] **[T-018]** `[E2E]` `[Headless]` **Add GNU Make & Autotools end-to-end suite** (`audit.md`: `F-119`, `F-158`, `F-042`, `App A`; `FEATURE_AUDIT.md` Sec 3, 5)
  - **Target:** New `e2e/test_gui_make_autotools.py` + `e2e/test_gui_make_autotools_offline.py`
  - **Acceptance Criteria:** On disposable PlainMake and Autotools (`configure.ac` + `Makefile.am`) projects in `tempfile.TemporaryDirectory`: open `Tools -> Make & Autotools Project...`; verify untrusted workspace uses safe static Makefile parser without executing `make -rRp -n`; add workspace to `trusted_workspaces`, verify target introspection, `autoreconf --install` + `./configure` (skip gracefully if `autoconf`/`automake` absent), `make -w` build + recursive `make[N]: Entering directory` diagnostic click-to-jump, `bear`/`compiledb` `compile_commands.json` generation (skip gracefully if both absent), and `[make_autotools]` key persistence in `<ws>/.gridlock/settings.toml`.
  - **Prerequisites:** `make`, `cc`, optional `autoconf`/`automake`/`bear`/`compiledb`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-019]** `[E2E]` `[Headless]` **Add pure-C99 Plugin ABI v2.1 live host-vtable & `libsparse_matrix_viz.so` suite** (`audit.md`: `F-017`, `F-018`, `F-019`, `F-023`, `F-025`, `App D`; `FEATURE_AUDIT.md` Sec 1.1, 1.2, 1.4, App D)
  - **Target:** New `e2e/test_gui_c99_plugin_abi_v21.py` + `e2e/test_gui_c99_plugin_abi_v21_offline.py`
  - **Acceptance Criteria:** Compile a pure-C99 (`-std=c99 -Wall -Wextra -Werror`) ABI v2.1 (`0x00020001u`) probe plugin in temp dir that exercises all 5 lifecycle callbacks (`on_session_start`, `on_rank_stopped`, `on_session_end`, `on_theme_changed`, `shutdown`) and representative calls across all 9 host vtables (`core`, `buf`, `keymap`, `autocmd`, `dbg` incl. v2.1 `register_launch_hook`/`focus_rank`, `ui` incl. panel/canvas/status/toast/profile, `marks_regs`, `diag` incl. v2.1 `set_file_diagnostics`, `mcp`), asserting observable UI & file-log side effects; load real `libsparse_matrix_viz.so` and verify its command/virtual buffer; test single-file `.cpp` plugin compilation via `PluginInstaller`; record/track the 5 `nullptr` `dbg` slots and 4 ABI spec mismatches (`F-023`).
  - **Prerequisites:** `cc`/`c++`, read-only access to `../Gridlock/include/gridlock/*.h`, built `libsparse_matrix_viz.so`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-020]** `[E2E]` `[Headless]` **Add comprehensive Lua `gl.*` (14 namespaces / 99 APIs) & `mpi_workflow_lua` suite** (`audit.md`: `F-027`, `F-028`, `F-029`, `F-031`, `F-033`, `F-040`, `App C.1`; `FEATURE_AUDIT.md` Sec 1.3, 1.4, App C.1)
  - **Target:** New `e2e/test_gui_lua_gl_api.py` + `e2e/test_gui_lua_gl_api_offline.py`
  - **Acceptance Criteria:** Copy `libgridlock_lua.so` into isolated `--config-dir/plugins`, load `plugins/examples/mpi_workflow_lua/init.lua` plus a self-verifying Lua script exercising every `gl.*` namespace (`gl.api`/`core`, `gl.keymap`, `gl.autocmd` events, `gl.buf`, `gl.regs`, `gl.diag`, `gl.marks`, `gl.editor`, `gl.dbg`/`mpi`, `gl.ui` panels/canvas/status/menu, `gl.mcp`, `gl.git`, `gl.colors`, `gl.layout`/`ui.panes`) and recording structured pass/fail assertions; verify all 4 init script discovery locations, offline `<config_dir>/lua/?.lua` `require()`, and `lua.reload_init` ("Reload Lua Configuration") full registration cleanup without duplicate menus/commands.
  - **Prerequisites:** Built `libgridlock_lua.so`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-021]** `[E2E]` **Deepen Plugin Installer, lockfile enforcement, hot-reload & UI surface tests** (`audit.md`: `F-021`, `F-034`, `F-035`, `F-036`, `App A`; `FEATURE_AUDIT.md` Sec 1.1, 1.4)
  - **Target:** `e2e/test_gui_plugin_abi_and_lockfile.py`, `e2e/test_gui_plugins_and_snippets.py`
  - **Acceptance Criteria:** Install a disposable raw `.lua` and local `file://` Git C99 plugin via `PluginSettingsPage`, verifying `plugins.toml` and `plugins-lock.toml` SHA-256 written by GridLock; tamper `binary_sha256` in `plugins-lock.toml` and assert rejection/warning; exercise `Tools -> Plugins -> Reload Plugins` (hot-reload without restart) and verify `shutdown` runs; test `STB_GNU_UNIQUE` plugin restart banner; assert declarative plugin Bottom/Right/Popup panel, 2D canvas, status segment, and `Tools -> Plugins -> <command>` actually render and execute.
  - **Prerequisites:** `git`, `cc`, `libgridlock_lua.so`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-022]** `[E2E]` `[Headless]` **Add deep MPI PMPI sidecar (`libgridlock_pmpi.so`), 6 `MpiDiagnosticsWidget` subviews, `DifferentialGrid` & `ServerRackView` suite** (`audit.md`: `F-011`, `F-069`, `F-071`, `F-074`, `F-075`, `F-076`; `FEATURE_AUDIT.md` Sec 0, 2.2)
  - **Target:** New `e2e/test_gui_mpi_diagnostics.py` (or extend `e2e/test_gui_hpc_tools_and_patching.py`) + `_offline.py`
  - **Acceptance Criteria:** Debug a 2-4 rank MPI fixture with `libgridlock_pmpi.so` active and assert populated data across all 6 `MpiDiagnosticsWidget` subviews (Deadlock, Network Log, Collectives, Message Queues, RMA & Requests, Deterministic Replay Record/Enforce); tighten `Compare Ranks in Memory` (`test_gui_hpc_tools_and_patching.py:695`) to strictly require `parse_mem_diff_has_divergence(txt)` (removing `or "0x" in txt`) plus Thread-scope diff; open `View: Differential Grid` asserting divergent rank highlight & FP NaN/Inf detection; verify live rank tiles in `Server Rack` (clicking rank 1 focuses rank 1) and `MpiCartesianGridWidget` topology view.
  - **Prerequisites:** `mpirun`, built `libgridlock_pmpi.so` & `hpc_c_mpi_halo`, `gdb`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-023]** `[E2E]` **Deepen live OpenMP Inspector & `libgridlock_pthread.so` OS Threads / Deadlock testing** (`audit.md`: `F-012`, `F-080`, `F-081`; `FEATURE_AUDIT.md` Sec 0, 2.3)
  - **Target:** `e2e/test_gui_hpc_tools_and_patching.py` (or new `e2e/test_gui_threading_and_locks.py`) + `_offline.py`
  - **Acceptance Criteria:** Pause `hpc_c_omp_parallel` (and `hpc_c_hybrid_stencil`) inside `#pragma omp parallel`, assert `OpenMP Inspector` populates active region/worker threads, `.omp_data_*` variables unpack in `Variables` dock, and affinity/CPU info displays; compile a disposable pthread lock-contention / AB-BA order-inversion helper, enable `Tools: Toggle Pthread Contention Tracing (LD_PRELOAD)` (`libgridlock_pthread.so`), run under debugger, and assert `OS Threads & Locks` populates live threads, mutex rows, and AB-BA warning.
  - **Prerequisites:** `gcc -fopenmp`, `pthreads`, built `libgridlock_pthread.so`, `gdb`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-024]** `[E2E]` **Deepen live `AttachProcessDialog` attach/detach & local `gdbserver` remote debugging** (`audit.md`: `F-048`, `F-064`, `App A`; `FEATURE_AUDIT.md` Sec 2.1, 2.5)
  - **Target:** `e2e/test_gui_attach_core_and_remote.py`
  - **Acceptance Criteria:** When `/proc/sys/kernel/yama/ptrace_scope == 0` (else explicit `SKIP` with scope reason), actually attach to a spawned helper process via `Attach to Process...`, assert Call Stack & Registers populate, and detach cleanly without killing target; when `gdbserver` is on `PATH` (else explicit `SKIP`), spawn `gdbserver 127.0.0.1:<ephemeral_port> c17_demo`, connect via `Remote Target` tab (and test `EXPORT`/`IMPORT REMOTE.TOML`), hit `main`, inspect registers, and stop cleanly with 0 orphan `gdbserver` processes.
  - **Prerequisites:** `gdb`, `gdbserver` (optional), `ptrace_scope=0` (optional), `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-025]** `[E2E]` **Deepen debugger BP dialogs, UI signal matrix, stepping variants, and `auto_focus_stopped_rank`** (`audit.md`: `F-050`, `F-052`, `F-053`, `F-056`, `F-059`, `F-073`, `App A`; `FEATURE_AUDIT.md` Sec 2.1, 2.2)
  - **Target:** `e2e/test_gui_debugger_edge_cases.py`, `e2e/test_gui_catchpoints_and_timepoints.py`, `e2e/test_gui_hpc_execution.py`
  - **Acceptance Criteria:** Create conditional BP, hit-count BP, logpoint (asserting `LP_STEP=` printed), temporary BP (asserting auto-delete after 1 hit), `rbreak` regex BP, and `*0x...` address BP through GridLock dialogs (not raw GDB Console); toggle `SIGUSR1` Stop/Print/Pass directly in `Signals & Catchpoints` UI matrix and assert GDB `info handle SIGUSR1` updates; assert `$pc` changes on `Step Over`, `stepi`, `nexti`, `Run to Cursor`, `Set Next Statement / Jump...`, and `Force Early Return...`; verify `auto_focus_stopped_rank` (`true` switches focus to stopped rank 1; `false` keeps rank 0); replace screen-space CoW click offset (`test_gui_catchpoints_and_timepoints.py:765`) with relative AT-SPI cell extents.
  - **Prerequisites:** `gdb`, `mpirun`, `g++`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-026]** `[E2E]` **Deepen `Execution Control Center` live GDB sync, Timepoints/Tracepoints, Scope & Hit History** (`audit.md`: `F-082`, `F-083`, `F-084`, `F-085`, `F-086`, `F-087`, `F-088`; `FEATURE_AUDIT.md` Sec 2.4)
  - **Target:** `e2e/test_gui_execution_center.py`
  - **Acceptance Criteria:** Call `parse_gdb_breakpoint_enabled` and `parse_gdb_signal_disposition` against live GDB Console output after mutating ECC Breakpoints & Signal Disposition controls; create a paired Timepoint (start/end) and verify elapsed timing metrics populate after hits; switch `Execution Scope` to `Focused Rank` on 2-rank MPI and assert stepping advances only rank 0; verify `Hit History` and `Snapshots` tables populate after breakpoint stops and filter cleanly; exercise `Caliper Profiler` ECC preset selection.
  - **Prerequisites:** `gdb`, `mpirun`, `hpc_c_mpi_halo`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-027]** `[E2E]` **Deepen Binary/HPC analysis tools (MemView, Array Plotter, Pointer Graph, Struct Layout, Xref, Calculator, SIMD/FP)** (`audit.md`: `F-065`, `F-077`, `F-078`, `F-096`, `F-098`, `F-099`, `App A`; `FEATURE_AUDIT.md` Sec 2.1, 2.2, 2.6)
  - **Target:** `e2e/test_gui_hpc_tools_and_patching.py`, `e2e/test_gui_all_dialogs.py`, `e2e/test_gui_docks.py`
  - **Acceptance Criteria:** Assert `Memory View` `Read` renders actual hex bytes matching GDB `x/16xb`, verify Library Memory Map tab & `MemoryProfilerWidget` (`/proc/smaps`), and test CSV/binary dump export; while paused on `c17_demo`/`cpp23_demo`, plot a real array in `Array & Field Plotter...` (assert non-empty canvas + CSV export), graph a real pointer struct in `Pointer & Struct Graph Visualizer...`, inspect a padded struct in `Struct Layout & Cache-Line Inspector...` (asserting padding/cache-line bytes), exercise `XrefInspectorDialog`, assert `Programmer's Calculator` `"0x10 + 16"` yields `32`, expand `RegisterViewSimdTree` (AVX/SSE lanes + `SIGFPE` trap toggle), and remove PIE-fragile `"0x0040"` filter in `test_gui_docks.py:518`.
  - **Prerequisites:** `gdb`, `c17_demo`, `cpp23_demo`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [x] **[T-028]** `[E2E]` `[Headless]` **Add native C/C++ Refactoring Engines suite (`Extract`, `Constructor`, `Rule of 5`, `Comparison`, `Move Header/Source`)** (done: `510c6e5`) (`audit.md`: `F-135`, `App A`, `App B`; `FEATURE_AUDIT.md` Sec 4.1)
  - **Target:** New `e2e/test_gui_refactoring.py` + `e2e/test_gui_refactoring_offline.py`
  - **Acceptance Criteria:** Against disposable C++ `.hpp`/`.cpp` copies (e.g., `refactor/flux_solver.cpp`): exercise all 5 `Refactor` menu actions (`Extract Function / Method...`, `Generate Constructor...`, `Generate Special Members (Rule of 5)...`, `Generate Comparison Operators...`, `Move Definition to Source/Header`), verify `RefactorPreviewDialog` displays diff preview, test `Cancel` leaves disk unchanged and `Apply` writes valid updated C++ that compiles cleanly; assert `Edit -> Toggle Comment` actually toggles `//` / `!` / `#` on C++, Fortran, and Assembly files.
  - **Prerequisites:** `g++`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-029]** `[E2E]` **Deepen `clangd` LSP workflows (Hover, Signature Help, Definition, Header/Source, Code Actions, References, Call/Type Hierarchy)** (`audit.md`: `F-144`, `F-145`, `F-148`, `App A`, `App B`; `FEATURE_AUDIT.md` Sec 4.4)
  - **Target:** `e2e/test_gui_lsp_full.py`, `e2e/test_gui_lsp_and_editor.py`
  - **Acceptance Criteria:** Strictly require `Code Diagnostics` table row count > 0 (not status bar fallback alone); assert real Hover tooltip renders symbol type/doc; open `(` on multi-arg call asserting Signature Help parameter label appears; trigger `F12` (`Go to Definition`) asserting cursor jumps to target definition line; invoke `File -> Switch Header / Source` asserting `.hpp` <-> `.cpp` tab switch; apply an `LSP Code Action` quick fix and verify disk edit; invoke LSP References & `Navigate: Show Call Hierarchy` / `Type Hierarchy` asserting `HierarchyExplorerWidget` populates nodes; verify `test_03` non-C/C++ LSP test explicitly checks whether `clangd` wrongly emits C++ errors on `.rs`/`.zig`/`.odin`.
  - **Prerequisites:** `clangd`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-030]** `[E2E]` `[Headless]` **Add Fortran LSP (`FortlsLspClient`), `fprettify`, and Fortran HPC debugging suite** (`audit.md`: `F-107`, `F-147`; `FEATURE_AUDIT.md` Sec 3, 4.4)
  - **Target:** New `e2e/test_gui_fortran_lsp_and_hpc.py` + `e2e/test_gui_fortran_lsp_and_hpc_offline.py`
  - **Acceptance Criteria:** Open `fortran/stencil_mod.f90` and `refactor/warnings_sample.f90`, verify `FortlsLspClient` (live `fortls` when installed, or built-in offline Fortran fallback) diagnostics/completion/outline, verify `fprettify` formatting (skip gracefully if absent), and debug `hpc_fortran_omp_parallel` & `hpc_fortran_mpi_halo` verifying `MAIN__` guard, 1-based column-major array expression slicing, and clean stop.
  - **Prerequisites:** `gfortran`, `mpifort`, optional `fortls`/`fprettify`, `gdb`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-031]** `[E2E]` `[Headless]` **Add Meson, Single-File, Build Profiles, Project Wizard & Launch Options Popover suite** (`audit.md`: `F-155`, `F-156`, `F-159`, `F-163`, `F-164`, `App A`; `FEATURE_AUDIT.md` Sec 5)
  - **Target:** New `e2e/test_gui_build_systems_and_wizard.py` + `e2e/test_gui_build_systems_and_wizard_offline.py`
  - **Acceptance Criteria:** Build, clean, and reconfigure a disposable Meson project (`meson` + `ninja`, skip if missing) and CMake project (`Clean Target`, `Rebuild Target`, `Reconfigure Build Directory`); compile a standalone single-file `.c` and `.s` (`_start` -> `-nostartfiles`); switch Build Profiles (`Debug`/`Release`/`Sanitizers`/`FP-Trap`) verifying build output flags; create a real project via `File -> New Project...` (`ProjectWizard`) asserting scaffolded files exist on disk and compile; configure `--args` / CWD / `Stop at main()` via toolbar `Config` popover (`#toolbarLaunchOptionsBtn`) and verify launched target receives `--args`.
  - **Prerequisites:** `cmake`, `meson`, `ninja`, `gcc`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-032]** `[E2E]` **Deepen Git/VCS coverage across all 8 split tabs, 4 modal dialogs & Editor Git Gutter** (`audit.md`: `F-168`, `F-169`, `F-170`, `F-172`, `F-173`, `F-175`, `F-176`, `F-178`, `App A`; `FEATURE_AUDIT.md` Sec 6)
  - **Target:** `e2e/test_gui_git_workflows.py` (or new `e2e/test_gui_git_advanced.py`) + `e2e/test_gui_git_vcs.py`
  - **Acceptance Criteria:** Against disposable temp Git repos (+ local bare remote): stage/unstage individual hunks; test Commit `Amend`/`Sign-off`; Stash `Apply`/`Drop`/`Branch from Stash`; Graph search & commit inspector diff; Reflog `Recover Branch` & `Revert`; live `Bisect` (`Start` -> `Good` -> `Bad` -> `Reset` + Graph bisect chip); Tags CRUD + local-remote `Fetch`/`Pull`/`Push` + `Inspect -> git grep`; Worktree Add via UI + Maintenance (`Bundle`/`Archive`/`Clean Preview`/`GC`/`Fsck`); Notes Add/Show/Remove verified via `git notes list`; `GitSetupConfigDialog` Init/Clone/Config; `GitPatchEmailDialog` `format-patch` + `apply` + dry-run `send-email`; Editor Git Gutter on an open modified file (`Alt+B` real blame, `Alt+G` hunk diff popover, Revert Hunk verified on disk, `]c`/`[c`).
  - **Prerequisites:** `git`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-033]** `[E2E]` **Deepen Editor Engine, CsvTablePreview, Crash Recovery, Folding, InlineFindBar & Multi-Tabstop Snippets** (`audit.md`: `F-125`, `F-128`, `F-131`, `F-132`, `F-150`, `F-152`, `F-153`; `FEATURE_AUDIT.md` Sec 3, 4.1, 4.5, 4.6)
  - **Target:** `e2e/test_gui_explorer_and_editor_safety.py`, `e2e/test_gui_lsp_and_editor.py`, `e2e/test_gui_plugins_and_snippets.py`, `e2e/test_gui_chrome_and_menus.py`
  - **Acceptance Criteria:** Open a `>= 256 KB` `.csv` asserting `CsvTablePreviewWidget` renders and `clangd` is not launched; edit a file, wait > 1s, `SIGKILL` GridLock, relaunch and verify `BufferRecoveryJournal` restores unsaved edit; verify 100k-line file large-file guard; verify `Fold All` actually collapses lines and hitting a breakpoint inside a folded function auto-unfolds; test `InlineFindBar` (`Ctrl+F`/`H`) search/replace/`Select All Matches`; submit a real symbol/hex address in `Go to Address or Symbol` (`Ctrl+G` + `Return`) verifying jump (and invalid `0xdeadbeef_invalid` + `Return` clean error); test multi-tabstop (`$1`/`$2`/`$0`, `${1:default}`) snippet expansion + `snippets.d/` layering; verify rendered Sticky Scope / Inline Variable Values / Trojan Source bidi warning.
  - **Prerequisites:** `xdotool`, `pyatspi`, `gdb`, `GRIDLOCK_BIN`.

- [ ] **[T-034]** `[E2E]` **Deepen `test_gui_treesitter_polyglot.py` (Lua, chromatic syntax, live toggle visual delta, polyglot New File)** (`audit.md`: `F-115`, `F-116`, `F-117`, `F-121`, `F-123`, `F-140`, `F-141`; `FEATURE_AUDIT.md` Sec 3, 4.3, 5)
  - **Target:** `e2e/test_gui_treesitter_polyglot.py`, `e2e/test_gui_treesitter_polyglot_offline.py`
  - **Acceptance Criteria:** Add `.lua` (syntax + `@` AST `function` + Lua snippet), `.py`, and `.sh` (Search Everywhere indexing); assert `chromatic_fg_buckets >= 2` (proving real non-gray syntax colors, not anti-aliasing) across all 9 built-in lexer languages; verify toggling `[treesitter.languages.c] highlight = false` and exceeding `max_file_size_kb` actually drops chromatic syntax buckets/AST on an open editor tab (not just reload toast); add unit tests for `analyze_editor_color_diversity`; verify Explorer folder-first starter templates for `ols.json` (`.odin`), `build.zig` (`.zig`), `Cargo.toml` (`.rs`), and `fpm.toml` (`.f90`).
  - **Prerequisites:** `Pillow`, ImageMagick `import`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

> **ABI v2.2 & Org-mode Context:** `clangd` extension gating is already fixed in GridLock (Prompt 626), and Phase 1 Org-mode support lives in the separate `gridlock-org` repository built against GridLock's additive ABI v2.2 (`0x00020002u`) language provider hooks.

- [ ] **[T-054]** `[E2E]` `[Headless]` **ABI v2.1 -> v2.2 backward compatibility & safe unload**
  - **Ref:** GridLock Prompt 641 (plugin ABI `0x00020002u`)
  - **Target:** `e2e/test_gui_plugins.py` (or new `e2e/test_gui_plugin_abi_v22.py` + `*_offline.py`)
  - **Acceptance Criteria:** Existing ABI v2.1 (`0x00020001u`) C99 plugin loads and runs unmodified on the v2.2 host; v1.0 plugin is still rejected; unloading a v2.2 provider plugin clears cached spans/outline and causes zero crash on subsequent edits/repaints.
  - **Prerequisites:** Compiled v2.1 and v2.2 test `.so` fixtures inside temp config dir (never mutate `~/.config/gridlock/`).

- [ ] **[T-055]** `[E2E]` `[Headless]` **Generic ABI v2.2 highlight, injection, fold & AST Outline hook**
  - **Ref:** GridLock Prompt 641
  - **Target:** `e2e/test_gui_plugin_abi_v22.py` (+ `*_offline.py`)
  - **Acceptance Criteria:** Minimal synthetic `.foo` ABI v2.2 plugin registers semantic highlight spans, a nested `"cpp"` injection block, fold ranges, and hierarchical outline entries. Verify: colored spans change cleanly across dark and `solarized_dark`/light themes; embedded `"cpp"` block receives `TreeSitterLexer` highlighting under `GRIDLOCK_HAS_TREESITTER=0`; AST Outline populates and clicking an entry jumps to the expected line; malformed/out-of-bounds spans and cyclic outline `parent_index` entries are dropped cleanly without crash.
  - **Prerequisites:** Minimal synthetic C99 v2.2 test plugin `.so` pinned/trusted in temp `--config-dir`.

- [ ] **[T-056]** `[E2E]` **Standalone `gridlock-org` C++23 plugin validation (once built)**
  - **Ref:** External `gridlock-org` repo (Phase 1 Org-mode support over ABI v2.2)
  - **Target:** New `e2e/test_gui_org_plugin.py` (skip gracefully with explicit message if `libgridlock_org.so` is not provided via env var / fixture)
  - **Acceptance Criteria:** Load `libgridlock_org.so` with an isolated `--config-dir`, open a fixture `.org` file, verify: zero `clangd` routing/errors on `.org`; headings/TODO/priority/tags/emphasis/drawers/tables highlighted; `#+BEGIN_SRC cpp` and `#+BEGIN_SRC python` receive nested syntax injection; `#+STARTUP:` and `TAB`/`S-TAB` fold cycling work; `AST Outline` lists headings and jumps accurately; `C-c C-t` cycles TODO, `C-c C-c` toggles checkboxes and updates `[/]`/`[%]` cookies, pipe table aligns cleanly; security check confirms `shell:`, `elisp:`, `#+BEGIN_SRC` execution, and `#+TBLFM:` formulas never spawn subprocesses or execute code and display a safe refusal message.
  - **Prerequisites:** Built `libgridlock_org.so` + `.org` fixture (incl. unclosed block/drawer EOF stress case).

- [ ] **[T-057]** `[Headless]` `[Security]` **Untrusted workspace gate for native ABI v2.2 plugins**
  - **Ref:** GridLock Prompt 641 + Prompt 632
  - **Target:** `e2e/test_gui_plugin_abi_v22.py`
  - **Acceptance Criteria:** Unpinned/untrusted workspace plugin `.so` is blocked prior to `dlopen()` and cannot register highlight, injection, fold, or outline providers.
  - **Prerequisites:** Temp workspace with untrusted `.so` manifest.

- [x] **[T-058]** `[E2E]` `[Headless]` **Extend Refactoring E2E coverage to Assembly (ARM/x86), Odin, Rust, Zig, and Fortran** (done: `510c6e5`)
  - **Ref:** Batch 8 extension of `[T-028]`
  - **Target:** `e2e/test_gui_refactoring.py`, `e2e/test_gui_refactoring_offline.py`
  - **Acceptance Criteria:** Against disposable temp copies for x86_64 `.s`/`.asm`, ARM/AArch64 `.s`, Odin `.odin`, Rust `.rs`, Zig `.zig`, and Fortran `.f90`: verify `Edit -> Toggle Comment` uses each language's exact comment syntax (`//`, `!`, `#` / `;` as supported); verify applicable `Refactor` menu actions (e.g., Extract Function/Routine, Rename, or safe unsupported-language refusal without corrupting source/crashing); verify `Cancel` leaves disk unchanged and `Apply` preserves compilable/valid syntax when the language toolchain is installed (explicitly `SKIP` missing cross-assemblers or optional compilers).
  - **Prerequisites:** `xdotool`, `pyatspi`, `GRIDLOCK_BIN`, optional `gfortran`/`rustc`/`zig`/`odin`/`aarch64-linux-gnu-as`.

---

## P2 - Conditional, Dual-Build, Flag-Gated, Wayland, HiDPI & Packaging Coverage

- [ ] **[T-035]** `[Batch]` `[CI-Env]` `[E2E]` **Add dual-build Terminal lane (`HAVE_QTERMWIDGET6=1` CMake/Meson vs `0` Bazel) & deepen PTY checks** (`audit.md`: `F-002`, `F-179`, `F-202`; `FEATURE_AUDIT.md` Sec 0, 7, 9.1)
  - **Target:** `qa/qa_runner.py`, `e2e/test_gui_resolutions_and_ocr.py`
  - **Acceptance Criteria:** Support running `test_gui_resolutions_and_ocr.py` against both Bazel (`HAVE_QTERMWIDGET6=0`) and CMake/Meson (`HAVE_QTERMWIDGET6=1`, e.g., `GRIDLOCK_CMAKE_BIN`) in `qa_runner.py`; verify QTermWidget6 multi-tab creation/rename/close, `Ctrl+Shift+C`/`V`, and `TerminalThemeBridge` `.colorscheme` generation under `$XDG_CACHE_HOME/gridlock/terminal_themes/`; tighten QTermWidget6 echo OCR (`L1615`) to check unique command token (not `"gridlock"` window title).
  - **Prerequisites:** Built `../Gridlock/build-cmake/gridlock` (`libqtermwidget6`), `xdotool`, `tesseract`, `pyatspi`.

- [ ] **[T-036]** `[Batch]` `[CI-Env]` `[E2E]` **Add CMake/Meson optional-feature build suite (`CAPSTONE`, `LIBDW`, `TREESITTER`, host `LUA`, `PLAYGROUND`, `HWLOC`)** (`audit.md`: `F-005`, `F-006`, `F-007`, `F-008`, `F-009`, `F-010`, `F-032`, `F-038`, `F-202`, `F-203`, `App C.2`, `App D.10`; `FEATURE_AUDIT.md` Sec 0, 1.3, 1.4, 2.2, 9.1)
  - **Target:** New `e2e/test_gui_optional_build_features.py` + `e2e/test_gui_optional_build_features_offline.py`
  - **Acceptance Criteria:** Against a CMake (`build-cmake/gridlock`) or Meson (`build-meson/gridlock`) binary (explicitly skipping unavailable compile-time branches based on `AboutDialog` badges / `ldd`): verify `GRIDLOCK_HAS_CAPSTONE=1` disassembly vs `objdump` parity, `GRIDLOCK_HAS_LIBDW=1` DWARF line/struct inspection, `GRIDLOCK_HAS_TREESITTER=1` badge, host `GRIDLOCK_HAS_LUA=1` exercising all 9 `gridlock.*` symbols (`config_dir`, `set`, `settings`, `theme`, `import_theme`, `snippets`, `plugin`, `keymap`, `log`) + dual-runtime `gridlock`/`gl` coexistence + `Tools -> Open / Create init.lua...`, `GRIDLOCK_ENABLE_PLUGIN_PLAYGROUND=1` live Lua/C99 Playground eval, and Meson `GRIDLOCK_HAS_HWLOC=1` NUMA/CPU topology display.
  - **Prerequisites:** CMake/Meson GridLock binary built with optional deps enabled, `pyatspi`.

- [ ] **[T-037]** `[E2E]` `[CI-Env]` **Enable live `CALI_CONFIG` ingestion & SVG export in Caliper suite and tighten malformed/hover checks** (`audit.md`: `F-003`, `F-100`; `FEATURE_AUDIT.md` Sec 0, 2.7)
  - **Target:** `scripts/build_all.sh`, `CMakeLists.txt`, `e2e/test_gui_caliper_reports.py`
  - **Acceptance Criteria:** Auto-detect `pkg-config caliper` (or `libcaliper.so`) in `scripts/build_all.sh` to build `hpc_c_caliper_matmul` with `-DENABLE_CALIPER=ON` so `test_02_live_caliper_capture_ingestion_or_explicit_skip` runs live end-to-end; verify `SVG` export (`GRIDLOCK_HAS_QT_SVG`) writes valid `<svg` output in Caliper/PointerGraph/TimingPlotter; assert `malformed_handled` (`L964`); scope hover Inspector check (`L847`) strictly to Inspector cells; convert missing `cali-query` (`L542`) to explicit `skipTest` instead of silently skipping 90% of `test_01`.
  - **Prerequisites:** `libcaliper`, `cali-query`, `Qt6::Svg`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-038]** `[E2E]` `[CI-Env]` **Deepen Reference Manual, `ManPageViewerWidget` & SQLite `DocsetViewerWidget` coverage** (`audit.md`: `F-004`, `F-181`, `F-182`, `F-183`; `FEATURE_AUDIT.md` Sec 0, 7)
  - **Target:** `e2e/test_gui_docs_tutorial_and_theme_import.py`
  - **Acceptance Criteria:** Open `Reference Manual`, assert bundled offline manuals (`C`, `CPP`, `MPI`, `GDB`, `Slurm`) render non-empty text, test Quick Topics + `Ctrl+F` + zoom; switch to `ManPageViewerWidget` and query `printf` (skipping if `man` absent) asserting rendered manpage content; build a tiny disposable Zeal/Dash SQLite `.docset` (`docSet.dsidx`) in temp dir, index & search it in `DocsetViewerWidget` (skipping if `GRIDLOCK_HAS_QT_SQL=0`), and verify empty-docset state renders cleanly.
  - **Prerequisites:** `man`, `sqlite3` (stdlib), `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-039]** `[E2E]` **Deepen `TutorialDialog` live launch & `AboutDialog` system-info verification** (`audit.md`: `F-184`, `App A`, `App F`; `FEATURE_AUDIT.md` Sec 7, App F)
  - **Target:** `e2e/test_gui_docs_tutorial_and_theme_import.py`
  - **Acceptance Criteria:** Select a built-in tutorial in `Help -> Interactive Tutorials...` and click `Launch Tutorial`, asserting the tutorial source file opens in the editor and auto-injected breakpoints populate the `Breakpoints` dock; test `--tutorial-mode` CLI flag; assert `AboutDialog` displays ABI v2.1, compiled feature badges, and `Copy System Info` populates clipboard/Markdown text cleanly.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-040]** `[Batch]` `[CI-Env]` `[E2E]` **Expand MPI/OpenMP runtime matrix toolchains & replace Intel MPI stub test** (`audit.md`: `F-066`; `FEATURE_AUDIT.md` Sec 2.2)
  - **Target:** `scripts/run_matrix.sh`, `e2e/test_gui_attach_core_and_remote.py`, `e2e/test_gui_backend_and_matrix.py`
  - **Acceptance Criteria:** Replace stub `test_04_intel_mpi_runtime_cleanup_or_skip` (`test_gui_attach_core_and_remote.py:620-644`) with a real GridLock launch+stop test when `intel-mpi` is built, asserting zero leftover `hydra_pmi_proxy` processes and zero stale `/dev/shm/psm3_shm.*` segments; document/enable optional MPICH (`mpich-hydra`, `mpich-ofi-local`, `mpich-ucx-local`), Open MPI UCX (`ompi-ucx-local`), and Intel oneAPI (`intel-mpi`, `omp-libiomp`) CI matrix profiles.
  - **Prerequisites:** Optional MPICH / Open MPI UCX / Intel oneAPI toolchains, `GRIDLOCK_BIN`.

- [ ] **[T-041]** `[E2E]` **Tighten keyboard a11y traversal, Wayland/HiDPI geometry & fail on missing X11 resize `wid`** (`audit.md`: `F-192`, `F-193`; `FEATURE_AUDIT.md` Sec 7)
  - **Target:** `e2e/test_gui_a11y_wayland_and_cli.py`, `e2e/test_gui_resolutions_and_ocr.py`, `e2e/test_gui_git_vcs.py`
  - **Acceptance Criteria:** In `test_gui_a11y_wayland_and_cli.py:246-270`, strictly assert `len(seen_focus) >= 2` across `Tab`/`Shift+Tab` and assert `Escape` dismisses Preferences without relying on `finally`; tighten `GRIDLOCK_MAX_UNNAMED_NODES` default ceiling to observed baseline (`<= 10`); verify `reduced_motion = true` in Preferences UI; run dock/widget clipping + OCR checks at `QT_SCALE_FACTOR=1.5` and `2.0` (not just `w > 0, h > 0`); in `test_gui_resolutions_and_ocr.py:1079` and `test_gui_git_vcs.py:1058`, explicitly skip or fail when `wid` is `None` instead of silently testing an un-resized frame.
  - **Prerequisites:** `xdotool`, `WAYLAND_DISPLAY` (for Wayland branch), `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-042]** `[Headless]` `[E2E]` `[CI-Env]` **Upgrade packaged `.deb`, AppImage & Nix `#full`/`#lite` smoke checks beyond `--version`** (`audit.md`: `F-016`, `F-204`, `F-205`, `F-206`; `FEATURE_AUDIT.md` Sec 0, 9.1)
  - **Target:** `e2e/test_gui_a11y_wayland_and_cli.py`
  - **Acceptance Criteria:** When `GRIDLOCK_APPIMAGE`, `GRIDLOCK_DEB_BIN`, or `GRIDLOCK_NIX_BIN` (`#full`/`#lite`) is set, run `--version`, `--headless --snapshot <png>` (asserting valid non-empty PNG and `rc=0`), and `--verify-plugin` smoke check; skip with exact env var name when unset.
  - **Prerequisites:** Built `.deb`, `.AppImage`, or Nix package binary.

- [ ] **[T-043]** `[Headless]` `[E2E]` **Complete CLI flag matrix & `.gridlock.toml` workspace input-mode test** (`audit.md`: `F-049`, `F-093`, `F-197`, `App F`; `FEATURE_AUDIT.md` Sec 2.5, 8, App F)
  - **Target:** `e2e/test_gui_a11y_wayland_and_cli.py`, `e2e/test_gui_attach_core_and_remote.py`
  - **Acceptance Criteria:** Exercise `-np <N>` / `-np=<N>`, `-- <program_args...>` / `--args`, `--verbose`, `--log-level off|warn|info|trace`, `--perf-hud` / `--capture-perf-hud` / `--perf-log <path>`, `--no-init-lua` (proving suppression of a canary `init.lua` on `GRIDLOCK_HAS_LUA=1`), `--attach <pid>` / `--remote <host:port>` exit/toast handling, unset `DISPLAY`+`WAYLAND_DISPLAY` automatic `offscreen` fallback, and `<ws>/.gridlock.toml` editor `input_mode` override.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-044]** `[E2E]` `[CI-Env]` **Add hardware-gated CUDA (`cuda-gdb`) and HIP/ROCm (`rocgdb`) fixtures & smoke tests** (`audit.md`: `F-047`, `F-112`, `F-113`; `FEATURE_AUDIT.md` Sec 2.1, 3)
  - **Target:** New `e2e/test_gui_gpu_backends.py` + `e2e/test_gui_gpu_backends_offline.py`
  - **Acceptance Criteria:** Add minimal `.cu` and `.hip` fixtures; verify syntax/editor opening unconditionally; when `cuda-gdb`/`nvcc` or `rocgdb`/`hipcc` + compatible GPU exist, launch debug session verifying engine probe, kernel stop, and wave/lane thread inspection (otherwise explicit `SKIP` citing missing GPU toolchain).
  - **Prerequisites:** NVIDIA CUDA (`nvcc`, `cuda-gdb`) or AMD ROCm (`hipcc`, `rocgdb`) + GPU hardware.

- [ ] **[T-045]** `[E2E]` `[CI-Env]` **Add opt-in experimental SLURM (`LocalSlurmBackend` / `SlurmScriptBuilder`) UI & script-generation test** (`audit.md`: `F-092`, `App A`; `FEATURE_AUDIT.md` Sec 2.5)
  - **Target:** `e2e/test_gui_attach_core_and_remote.py` (or new `e2e/test_gui_slurm_experimental.py`)
  - **Acceptance Criteria:** Enable the experimental SLURM opt-in in Preferences (`HPC / Cluster`), assert `Debug -> Submit Slurm Job...` becomes visible, open the dialog, verify generated `sbatch` script contains configured `--ntasks`, `--nodes`, and target binary, and dismiss cleanly without requiring a live SLURM controller.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

---

## P3 - Long-Tail Menu Bar, Command Palette, Config Keys & Polish Gaps

- [ ] **[T-046]** `[E2E]` **Cover all 37 `Window` menu actions, 5 `View Mode:` modes, real `ZEN` mode & `[layout_profiles]`** (`audit.md`: `F-186`, `F-187`, `App A`, `App E`; `FEATURE_AUDIT.md` Sec 7, 8, App A)
  - **Target:** `e2e/test_gui_chrome_and_menus.py`, `e2e/test_gui_sessions_and_resilience.py`
  - **Acceptance Criteria:** Exercise `Window -> Move Current Pane To -> Bottom/Left/Right`, `Pop Out / Float Current Pane`, `Redock Current Pane`, `Panels & Tool Windows` sidebar/bottom toggles, all 5 `View -> View Mode:*` radio actions + sourceless-frame auto-switch, and `View -> Toolbars -> Reset Toolbars`; assert `ZEN Editing Mode` actually hides side/bottom docks and restores them; save/switch/restore a custom `[layout_profiles]` entry and parse `<state_dir>/state.toml` verifying `recent_sessions`, `active_layout_profile`, `layout_profile_states.<id>`, and `user_gutter_width_px`.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-047]** `[E2E]` **Expand Vim/Emacs advanced editing & `KeybindingsSettingsPage` custom shortcuts** (`audit.md`: `F-136`, `F-138`, `App E`; `FEATURE_AUDIT.md` Sec 4.2, App E)
  - **Target:** `e2e/test_gui_modal_and_multicursor.py`
  - **Acceptance Criteria:** Test Vim Visual / VisualLine / VisualBlock (`Ctrl+V`) edits, AST text objects (`if`/`af`), named register yank/put, `.` repeat, `q`/`@` macro, and Ex commands (`:w`, `:s///g`, `:vsp`); test Emacs `M-f`/`M-b`, kill-ring `M-y`, `C-s`, and `C-x` prefix chords; bind a custom shortcut in `Preferences -> Keybindings` verifying `[keybindings]` persistence and conflict warning; record status of the 7 unwired default `KeyChordTrie` chords.
  - **Prerequisites:** `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-048]** `[E2E]` **Expand Command Palette & Search Everywhere modes (`#` Ranks, `theme:`, Plugin commands, remaining static commands)** (`audit.md`: `F-154`, `App B`; `FEATURE_AUDIT.md` Sec 4.6, App B)
  - **Target:** `e2e/test_gui_search_and_palette.py`, `e2e/test_gui_search_everywhere.py`
  - **Acceptance Criteria:** During a paused 2-rank MPI session, query `#1` in Search Everywhere and assert active rank switches to Rank 1; query `theme:solarized` and assert theme switches; register a Lua plugin command and invoke it via Command Palette; verify `@` symbol jump moves editor cursor to the exact target definition line; exercise `Debug: Create Event Point...` and `Git: Grep Repository`.
  - **Prerequisites:** `mpirun`, `gdb`, `libgridlock_lua.so`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-049]** `[E2E]` **Cover remaining 11 Preferences pages, untested `config.toml` keys & 7 `restartRequired` keys** (`audit.md`: `F-185`, `F-198`, `App E`; `FEATURE_AUDIT.md` Sec 7, 8, App E)
  - **Target:** `e2e/test_gui_config_autoreload.py`, `e2e/test_gui_all_dialogs.py`
  - **Acceptance Criteria:** Navigate and exercise settings across the remaining 11 Preferences pages (`Toolbar`, `Docks & Panels`, `Refactor`, `Git`, `Behavior`, `Keybindings`, `Debugger`, `HPC / Cluster`, `HPC Integration`, `Terminal`, `Docsets`); verify side effects for untested `config.toml` keys (`[toolbar]` `show_execution_button_labels`/`execution_button_size`, `[appearance] memory_map_color_scheme`, `[theme.source]`/`[theme.assembly]`, `[debugger]` `default_ranks`/`gdb_path`/`mpi_launch_args`, `[ui]` `preferred_monitor`/`open_unfocused`/`show_menubar_window_controls`, `[terminal]` `shell_path`/`font_family`/`font_size`/`color_scheme`, `[workspace] show_hidden_files`, `[logging] terminal_log_level`, `[editor.highlighting]` `inline_variable_values`/`semantic`, `[editor.inlay_hints]` 5 keys, `[editor.gutter]` `show_git_blame`/`min_width_px`/`max_width_px`, `[editor.guides]` `show_edge_column`/`edge_column_shadow_color`, `[caliper]` 4 keys, `[plugins.workspaces] workspace_disabled_ids`); mutate a `restartRequired` key (`gdb_path` / `clangd_path` / `disabled_ids`) and assert the restart-required indicator appears cleanly.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-050]** `[E2E]` **Add dynamic Status Bar telemetry assertions (target arch & active symbol)** (`audit.md`: `F-188`; `FEATURE_AUDIT.md` Sec 7)
  - **Target:** `e2e/test_gui_tabs_and_views.py`
  - **Acceptance Criteria:** Pause inside a non-`main` helper function (e.g., `compute_step`) on host arch (`x86_64` or `aarch64`) and assert `#cutterStatusTelemetry` displays the actual paused symbol and host arch (tracking upstream `MainWindowPerspectives.cpp:503,506` hardcode `"ARCH: x86_64"` / `"sym.main @ %3"`).
  - **Prerequisites:** `gdb`, `c17_demo`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-051]** `[E2E]` **Tighten DISASM / CFG Zoom / Decompiler widget scoping / Address Nav pane checks** (`audit.md`: `F-094`, `F-095`, `F-097`; `FEATURE_AUDIT.md` Sec 2.6)
  - **Target:** `e2e/test_gui_tabs_and_views.py`, `e2e/test_gui_chrome_and_menus.py`
  - **Acceptance Criteria:** Assert `CFG` `Zoom In`/`Zoom Out`/`Reset Zoom` actually change zoom indicator/transform; scope `find_decompiler_text` (`test_gui_tabs_and_views.py:101`) strictly to the decompiler pane (never matching a C source editor tab); test clicking the disassembly gutter to toggle an address breakpoint; verify Address Space Navigation pills (`.plt`, `.text`, `.rodata`, `.data`, `.bss`, `stack`) update DISASM view text in addition to status bar `PC/SEEK`.
  - **Prerequisites:** `gdb`, `c17_demo`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-052]** `[E2E]` **Cover remaining secondary Menu Bar, Assembly HPC & Project Explorer actions** (`audit.md`: `F-108`, `F-162`, `F-198`, `App A`; `FEATURE_AUDIT.md` Sec 3, 5, App A)
  - **Target:** `e2e/test_gui_chrome_and_menus.py`, `e2e/test_gui_explorer_and_editor_safety.py`, `e2e/test_gui_hpc_tools_and_patching.py`
  - **Acceptance Criteria:** Exercise `File -> Open Workspace...`, `Save All`, `Save Session`, `Clear Recent Sessions`, clicking a saved snapshot from `Session Snapshots` submenu, `Edit -> Cut/Copy/Paste`, `Edit -> Revert All Binary Patches`, `Tools -> Export Sanitized GDB/MI Trace...` dialog, `Tools -> Clean Stale HPC Shared Memory...`, `hpc_asm_parallel` debugging, and Project Explorer hidden-files toggle, per-file color highlights, and `registerSourceInBuildFile()` (`CMakeLists.txt`/`meson.build`).
  - **Prerequisites:** `gdb`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-053]** `[Headless]` `[Batch]` **Wire all 36 offline Python test suites (`e2e/*_offline.py` + `test_pyatspi_*.py`) into `qa_runner.py` / Bazel** (`audit.md`: `F-211`, Sec 3.2, Sec 3.3)
  - **Target:** `qa/qa_runner.py`, `e2e/BUILD.bazel` (or `qa/BUILD.bazel`)
  - **Acceptance Criteria:** Add `--suite offline` (and include in `--suite all` / `bazel test //...`) running all 34 `e2e/test_gui_*_offline.py` + `e2e/test_pyatspi_harness.py` + `e2e/test_pyatspi_smoke.py` + `qa/test_report_gen.py` cleanly in `< 5s` with SQLite result persistence.
  - **Prerequisites:** `python3`, `bazel`.

---

## Traceability & Aggregation Notes

- **100% Feature Gap Reconciliation:** All **143** actionable gap rows in `audit.md` (`24` `BROKEN_OR_STALE` + `41` `MISSING` + `67` `COVERED_SHALLOW` + `11` `FLAG_GATED_OR_SKIPPED`) are explicitly cross-referenced above. All `30` `OUT_OF_SCOPE` rows and `43` `COVERED_DEEP` rows (except targeted secondary polish items) are intentionally excluded from open gaps.
- **Intentional Appendix Consolidation:** High-cardinality appendix lists are consolidated into cohesive thematic suites rather than 300+ micro-items:
  - Appendix A (`106` unexercised leaf menu actions) -> consolidated across `[T-001]`, `[T-016]`, `[T-018]`, `[T-021]`, `[T-024]`, `[T-025]`, `[T-027]`, `[T-028]`, `[T-029]`, `[T-031]`, `[T-032]`, `[T-039]`, `[T-045]`, `[T-046]`, `[T-052]`.
  - Appendix B (`62` unexecuted static Command Palette commands + `3` missing dynamic sources) -> consolidated across `[T-011]`, `[T-028]`, `[T-029]`, `[T-048]`.
  - Appendix C (`99` untested `gl.*` entries + `9` `gridlock.*` entries) -> consolidated into `[T-020]` (`gl.*`) and `[T-002]` / `[T-036]` (`gridlock.*`).
  - Appendix D (`108` untested C99 ABI v2.1 vtable slots + `5` lifecycle callbacks + `2` playground exports) -> consolidated into `[T-007]`, `[T-019]`, and `[T-036]`.
  - Appendix E (`34` untested + `7` stale/wrong-section + `10` toast-only `config.toml` keys + `4` `state.toml` keys) -> consolidated across `[T-002]`..`[T-009]`, `[T-046]`, `[T-047]`, `[T-049]`.
  - Appendix F (`16` missing + `3` flag-gated + `1` broken CLI flags) -> consolidated across `[T-007]`, `[T-013]`, `[T-016]`, `[T-039]`, `[T-043]`.
  - Appendix G (`7` hidden built-in themes + `4` legacy aliases) -> consolidated into `[T-004]`.

---

## Recommended Prompt Batches (`P0` & `P1` Sequential Execution Plan)

Execute these 9 cohesive batches sequentially (each 3-5 items, low blast radius, Red-Green-Refactor TDD):

1. **Batch 1 (Immediate Breakages & Split Git / Backend Parity) [DONE]:** `[T-001]` (`ac7eb2d`), `[T-002]` (`8730662`), `[T-011]` (`ce23329`), `[T-012]` (`7a23b53`)
   - Fixes the hard-failing `test_gui_git_workflows.py`, the silently-ignored `lldb-dap` `init.lua` selector, the broken Command Palette `Toggle` loop, and false-green reverse-step / disk-reload checks.
2. **Batch 2 (`schema_version = 1`, XDG, Legacy Config & Theme Hygiene) [DONE]:** `[T-003]` (`5943e25`), `[T-004]` (`0482471`), `[T-005]` (`eb4791a`), `[T-009]` (`6d093d5`), `[T-010]` (`74fbfd8`)
   - Eliminates every v0 TOML key, `workstation.conf`, deprecated `Plugin Reports` hardcode, fabricated VS Code JSON importer, and unisolated `~/.config/gridlock/` touch; adds hidden themes + aliases.
3. **Batch 3 (LSP / SourceMap / Plugin Discovery Stale Fixes & QA Infrastructure) [DONE]:** `[T-006]` (`05a350c`), `[T-007]` (`a70b93f`), `[T-008]` (`f2f7b41`), `[T-014]` (`c8f439c`), `[T-017]` (`6caff0b`)
   - Fixes `[debugger.source_map]`, fictional `.so` names, legacy LSP completion keys & masked fallbacks, and reconciles `qa_runner.py` / `report_gen.py` / `validate_repo.sh` / `results.db`.
4. **Batch 4 (Security Boundaries, Headless `--batch` & MCP Server) [DONE]:** `[T-013]` (`1e1f4ed`), `[T-015]` (`bbc1b6a`), `[T-016]` (`c0be1a9`)
   - Closes critical security & headless automation blind spots: real `--batch` SARIF/JUnit/JSON + `batch.*`/`ctx.*`, Lua `gl.*` untrusted sandbox & filesystem hardening, and full `--mcp-stdio` + loopback SSE `403` suite.
5. **Batch 5 (Plugin Ecosystem Deep Coverage: C99 ABI v2.1 & Lua `gl.*`):** `[T-019]`, `[T-020]`, `[T-021]`
   - Compiles and tests a real pure-C99 ABI v2.1 probe + `libsparse_matrix_viz.so`, exercises all 14 Lua `gl.*` namespaces + `mpi_workflow_lua`, and tests `PluginInstaller` + `plugins-lock.toml` tampering.
6. **Batch 6 (Build Systems: GNU Make/Autotools, Meson, Single-File & Project Wizard):** `[T-018]`, `[T-031]`
   - Closes the entire Build Systems blind spot (PlainMake, Autotools, `bear`/`compiledb`, Meson, Single-File, Build Profiles, `ProjectWizard`, Launch Options popover).
7. **Batch 7 (HPC Sidecars & Deep Debugger Flows):** `[T-022]`, `[T-023]`, `[T-024]`, `[T-025]`, `[T-026]`, `[T-027]`
   - Deepens `libgridlock_pmpi.so` + 6 MPI subviews, `libgridlock_pthread.so` + OpenMP Inspector, live attach & `gdbserver`, UI BP/Signal/Step dialogs, ECC live GDB sync, and Binary/HPC visualizers (MemView, Array Plotter, Pointer Graph, Struct Layout, SIMD).
8. **Batch 8 (Native Refactoring, Deep LSP & Fortran HPC/LSP):** `[T-028]` (`510c6e5`), `[T-058]` (`510c6e5`), `[T-029]`, `[T-030]`
   - Adds all 5 C/C++ Refactoring engines, deep `clangd` Hover/SigHelp/Definition/CodeActions/Hierarchy, and `FortlsLspClient` + Fortran HPC debugging.
9. **Batch 9 (Deep Git Workflows, Editor Engine Safety & Polyglot Syntax):** `[T-032]`, `[T-033]`, `[T-034]`
   - Completes all 8 Git tabs + 4 dialogs + Editor Git Gutter, `CsvTablePreviewWidget` + crash recovery + folding + `InlineFindBar` + multi-tabstop snippets, and real chromatic syntax / `[treesitter]` visual toggle verification.
