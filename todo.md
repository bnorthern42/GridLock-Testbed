# GridLock Testbed Actionable Backlog (`todo.md`)

Standalone prioritized backlog of remaining open items derived from `audit.md` (initial baseline: `../Gridlock/FEATURE_AUDIT.md` at `../Gridlock` commit `e5a3e044` vs `gridlock-testbed` `3dd44fa`, plus ABI v2.2 / `gridlock-org` additions). Completed and committed items (`T-001`..`T-029`, `T-031`, `T-058` - 31 items total) have been pruned cleanly.

> **Upstream Architecture Note:** GridLock is moving refactoring, build systems, and debugger backends behind interfaces (with an ABI update); a follow-up `../Gridlock` diff audit will add re-check items once triggered.

## Summary Counts

| Priority Bucket | Open `- [ ]` Items | Focus |
| :--- | :---: | :--- |
| **`P0` - Broken / Stale Tests, Security & Core Gaps** | `0` | All 17 P0 items completed and pruned (`T-001`..`T-017`) |
| **`P1` - Missing Core Feature Suites & Deep Upgrades** | `8` | Fortran LSP/HPC, deep Git/Editor/Polyglot Syntax, ABI v2.2 hooks, `gridlock-org` |
| **`P2` - Conditional, Dual-Build, Wayland, HiDPI & Packaging** | `11` | Dual CMake/Meson/Bazel builds (`HAVE_QTERMWIDGET6`, `CAPSTONE`, `LIBDW`, `LUA`, `HWLOC`, `PLAYGROUND`), live Caliper, Docsets/Man, MPI matrix, Wayland/HiDPI, `.deb`/AppImage/Nix, full CLI, GPU/SLURM |
| **`P3` - Long-Tail Menus, Palette, Config Keys & Polish** | `8` | `Window` menu (37 actions), Vim/Emacs/Keybindings depth, remaining Command Palette & `config.toml` keys, Status Bar telemetry, offline runner integration |
| **Total Open TODO Items** | **`27`** | `31` completed and committed items pruned (`58` original items) |

| Mode Tag | Open `- [ ]` Tagged Items (items may carry multiple tags) |
| :--- | :---: |
| **`[Fix-Stale]`** | `0` |
| **`[E2E]`** | `25` |
| **`[Headless]`** | `7` |
| **`[Batch]`** | `4` |
| **`[CI-Env]`** | `8` |
| **`[Security]`** | `1` |

---

## P1 - Missing Core Feature Suites & Deep Side-Effect Upgrades

- [ ] **[T-030]** `[E2E]` `[Headless]` **Add Fortran LSP (`FortlsLspClient`), `fprettify`, and Fortran HPC debugging suite** (`audit.md`: `F-107`, `F-147`; `FEATURE_AUDIT.md` Sec 3, 4.4)
  - **Target:** New `e2e/test_gui_fortran_lsp_and_hpc.py` + `e2e/test_gui_fortran_lsp_and_hpc_offline.py`
  - **Acceptance Criteria:** Open `fortran/stencil_mod.f90` and `refactor/warnings_sample.f90`, verify `FortlsLspClient` (live `fortls` when installed, or built-in offline Fortran fallback) diagnostics/completion/outline, verify `fprettify` formatting (skip gracefully if absent), and debug `hpc_fortran_omp_parallel` & `hpc_fortran_mpi_halo` verifying `MAIN__` guard, 1-based column-major array expression slicing, and clean stop.
  - **Prerequisites:** `gfortran`, `mpifort`, optional `fortls`/`fprettify`, `gdb`, `pyatspi`, `GRIDLOCK_BIN`.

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

- **Remaining Appendix Consolidation:** Open appendix coverage items map to the remaining entries above:
  - Appendix A (remaining unexercised leaf menu actions) -> `[T-032]`, `[T-039]`, `[T-045]`, `[T-046]`, `[T-052]`.
  - Appendix B (remaining Command Palette commands & dynamic sources) -> `[T-048]`.
  - Appendix C (host `GRIDLOCK_HAS_LUA=1` `gridlock.*` entries) -> `[T-036]`.
  - Appendix D (Playground exports on CMake/Meson builds) -> `[T-036]`.
  - Appendix E (remaining `config.toml` / `state.toml` keys) -> `[T-046]`, `[T-047]`, `[T-049]`.
  - Appendix F (remaining CLI flags & `--tutorial-mode`) -> `[T-039]`, `[T-043]`.

---

## Remaining Prompt Batches (`P1` Execution Plan)

1. **Batch 8 (remaining - Fortran HPC/LSP):** `[T-030]`
   - Adds `FortlsLspClient`, `fprettify`, and Fortran OpenMP/MPI HPC debugging coverage.
2. **Batch 9 (Deep Git Workflows, Editor Engine Safety & Polyglot Syntax):** `[T-032]`, `[T-033]`, `[T-034]`
   - Completes all 8 Git tabs + 4 dialogs + Editor Git Gutter, `CsvTablePreviewWidget` + crash recovery + folding + `InlineFindBar` + multi-tabstop snippets, and real chromatic syntax / `[treesitter]` visual toggle verification.
3. **ABI v2.2 Provider Hooks & `gridlock-org` Validation:** `[T-054]`, `[T-055]`, `[T-056]`, `[T-057]`
   - Verifies ABI v2.1 -> v2.2 compatibility, generic highlight/injection/fold/outline hooks, untrusted workspace gating, and standalone `gridlock-org`.
