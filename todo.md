# GridLock Testbed Actionable Backlog (`todo.md`)

Standalone prioritized backlog of remaining open items derived from `audit.md` (initial baseline: `../Gridlock/FEATURE_AUDIT.md` at `../Gridlock` commit `e5a3e044` vs `gridlock-testbed` `3dd44fa`), refreshed against `../Gridlock` `master` commit `b1efbe0f`. Completed and committed items (`T-001`..`T-029`, `T-031`, `T-058`, `T-059` - `32` items total) have been pruned cleanly, and external plugin item `T-056` (`gridlock-org`) has been removed as out of core scope.

> **Upstream Audit & Toolchain Policy (`../Gridlock` `b1efbe0f`):** GridLock has completed major interface refactors (`IBackendCoordinator`, `IBuildSystemProvider` / `BuildSystemRegistry`, `ILspClient` / `LspClientRegistry`, `IRefactorAction`, `IProcessRunner`, declarative `TreeSitterLexer` / `FileIconProvider` registries), expanded pure-C99 Plugin ABI v2.2 (`0x00020002u`) with `plugin_lang_api.h` + `plugin_ide_api.h`, added built-in Bazel/Ninja/FPM/Spack/Xmake/Cargo/Odin/Zig/Generic build providers and offline AST/CFG refactoring for Rust/Zig/Odin/Assembly, and fixed all previously tracked regressions verified by `[T-059]` (`f85dee6`, including `e2c8bec7` GDB system auto-load preservation and `b1efbe0f` console/Ctrl+F5/DAP-reap fixes). For polyglot refactoring/build/LSP suites, default runs verify pure-AST/UI/trust-gate contracts while live external toolchain execution (`cargo`/`rustc`, `zig`, `odin`, `fortls`, `fprettify`, `rustfmt`, `zig fmt`, `odinfmt`, `fpm`, `xmake`, `spack`) is opt-in via `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` (explicitly `SKIP` when unset or missing). All `Target:` paths below use the reorganized `e2e/<category>/` subpackage layout (`<= 700`-line target per `.py` file).

## Summary Counts

| Priority Bucket | Open `- [ ]` Items | Focus |
| :--- | :---: | :--- |
| **`P0` - Interface Re-Checks & Broken / Stale Suites** | `0` | All `P0` post-refactor re-checks completed (`T-059` verified 10/10 PASS against `../Gridlock` `b1efbe0f`) |
| **`P1` - Missing Core Feature Suites & Deep Upgrades** | `16` | Fortran LSP/HPC, deep Git/Editor/Polyglot Syntax, ABI v2.2 lang+IDE hooks, polyglot/shell/Make AST refactoring, new build providers, build-file open & ProjectWizard, polyglot LSP/formatters, security hardening, live EventPoint `ActionPipeline` & DAP parity |
| **`P2` - Conditional, Dual-Build, Wayland, HiDPI & Packaging** | `12` | Dual CMake/Meson/Bazel builds (`HAVE_QTERMWIDGET6`, `CAPSTONE`, `LIBDW`, `TREESITTER`, `LUA`, `HWLOC`, `PLAYGROUND`), live Caliper, Docsets/Man, MPI matrix, Wayland/HiDPI, `.deb`/AppImage/Nix, full CLI, GPU/SLURM, decluttered SIMD register view |
| **`P3` - Long-Tail Menus, Palette, Config Keys & Polish** | `8` | `Window` menu (37 actions), Vim/Emacs/Keybindings depth, remaining Command Palette & `config.toml` keys, Status Bar telemetry, offline runner integration |
| **Total Open TODO Items** | **`36`** | `32` completed items pruned (`T-059` completed); `1` out-of-scope item removed (`T-056`) |

| Mode Tag | Open `- [ ]` Tagged Items (items may carry multiple tags) |
| :--- | :---: |
| **`[Fix-Stale]`** | `0` |
| **`[E2E]`** | `34` |
| **`[Headless]`** | `12` |
| **`[Batch]`** | `4` |
| **`[CI-Env]`** | `8` |
| **`[Security]`** | `4` |

---

## P1 - Missing Core Feature Suites & Deep Side-Effect Upgrades

- [ ] **[T-030]** `[E2E]` `[Headless]` **Add Fortran LSP (`FortlsLspClient`), `fprettify`, FPM build, and Fortran HPC debugging suite** *(Re-Check: `fortls` trust-gated in `10284b0c`/`94a7658d`; FPM added in `8a9a7a0c`/`e768fd3b`)* (`audit.md`: `F-107`, `F-147`; `FEATURE_AUDIT.md` Sec 3, 4.4)
  - **Target:** New `e2e/debugger/test_gui_fortran_lsp_and_hpc.py` + `e2e/debugger/test_gui_fortran_lsp_and_hpc_offline.py`
  - **Acceptance Criteria:** Open `fortran/stencil_mod.f90` and `refactor/warnings_sample.f90`, verify untrusted workspace blocks `fortls` launch with deduplicated warning (`94a7658d`) and trusted workspace exercises `FortlsLspClient` (built-in offline Fortran fallback by default; live `fortls`/`fprettify`/`fpm` opt-in under `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` or explicit `SKIP`), and debug `hpc_fortran_omp_parallel` & `hpc_fortran_mpi_halo` verifying `MAIN__` guard, 1-based column-major array expression slicing, and clean stop.
  - **Prerequisites:** `gfortran`, `mpifort`, `gdb`, `pyatspi`, `GRIDLOCK_BIN`; optional `fortls`/`fprettify`/`fpm` (`GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`).

- [ ] **[T-032]** `[E2E]` **Deepen Git/VCS coverage across all 8 split tabs, 4 modal dialogs & Editor Git Gutter** *(Re-Check: hardened Git prefix args & ref validation in `9d3df971`, `IProcessRunner` cancel cleanup in `f684f691`)* (`audit.md`: `F-168`, `F-169`, `F-170`, `F-172`, `F-173`, `F-175`, `F-176`, `F-178`, `App A`; `FEATURE_AUDIT.md` Sec 6)
  - **Target:** `e2e/vcs/test_gui_git_workflows.py` (or new `e2e/vcs/test_gui_git_advanced.py`) + `e2e/vcs/test_gui_git_vcs.py`
  - **Acceptance Criteria:** Against disposable temp Git repos (+ local bare remote): stage/unstage individual hunks; test Commit `Amend`/`Sign-off`; Stash `Apply`/`Drop`/`Branch from Stash`; Graph search & commit inspector diff; Reflog `Recover Branch` & `Revert`; live `Bisect` (`Start` -> `Good` -> `Bad` -> `Reset` + Graph bisect chip); Tags CRUD + local-remote `Fetch`/`Pull`/`Push` + `Inspect -> git grep`; Worktree Add via UI + Maintenance (`Bundle`/`Archive`/`Clean Preview`/`GC`/`Fsck`); Notes Add/Show/Remove verified via `git notes list`; `GitSetupConfigDialog` Init/Clone/Config; `GitPatchEmailDialog` `format-patch` + `apply` + dry-run `send-email`; Editor Git Gutter on an open modified file (`Alt+B` real blame, `Alt+G` hunk diff popover, Revert Hunk verified on disk, `]c`/`[c`).
  - **Prerequisites:** `git`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-033]** `[E2E]` **Deepen Editor Engine, CsvTablePreview, Crash Recovery, Folding, InlineFindBar & Multi-Tabstop Snippets** *(Re-Check: `Ctrl+O` / `Alt+Left`/`Alt+Right` jump history & `Show Whitespace` fixed/wired in `ca610f8b`)* (`audit.md`: `F-125`, `F-128`, `F-131`, `F-132`, `F-150`, `F-152`, `F-153`; `FEATURE_AUDIT.md` Sec 3, 4.1, 4.5, 4.6)
  - **Target:** `e2e/editor/test_gui_explorer_and_editor_safety.py`, `e2e/editor/test_gui_lsp_and_editor.py`, `e2e/plugins/test_gui_plugins_and_snippets.py`, `e2e/chrome/test_gui_chrome_and_menus.py`
  - **Acceptance Criteria:** Open a `>= 256 KB` `.csv` asserting `CsvTablePreviewWidget` renders and `clangd` is not launched; edit a file, wait > 1s, `SIGKILL` GridLock, relaunch and verify `BufferRecoveryJournal` restores unsaved edit; verify 100k-line file large-file guard; verify `Fold All` actually collapses lines and hitting a breakpoint inside a folded function auto-unfolds; test `InlineFindBar` (`Ctrl+F`/`H`) search/replace/`Select All Matches`; submit a real symbol/hex address in `Go to Address or Symbol` (`Ctrl+G` + `Return`) verifying jump (and invalid `0xdeadbeef_invalid` + `Return` clean error); test multi-tabstop (`$1`/`$2`/`$0`, `${1:default}`) snippet expansion + `snippets.d/` layering; verify rendered Sticky Scope / Inline Variable Values / Show Whitespace / Trojan Source bidi warning.
  - **Prerequisites:** `xdotool`, `pyatspi`, `gdb`, `GRIDLOCK_BIN`.

- [ ] **[T-034]** `[E2E]` **Deepen `test_gui_treesitter_polyglot.py` (Lua, `.nasm`, chromatic syntax, rainbow brackets, `data_doc`, live toggle delta, explorer icons)** *(Re-Check: declarative `TreeSitterLexer` `8fd5f595`, `FileIconProvider` `7005bc4b`, `.nasm` + `.rs`/`.zig`/`.zon` icons `0a622bf7`, `rainbow_brackets`/`data_doc` wired `ca610f8b`)* (`audit.md`: `F-115`, `F-116`, `F-117`, `F-121`, `F-123`, `F-140`, `F-141`; `FEATURE_AUDIT.md` Sec 3, 4.3, 5)
  - **Target:** `e2e/editor/test_gui_treesitter_polyglot.py`, `e2e/editor/test_gui_treesitter_polyglot_offline.py`
  - **Acceptance Criteria:** Add `.lua` (syntax + `@` AST `function` + Lua snippet), `.nasm`, `.py`, and `.sh` (Search Everywhere indexing); assert `chromatic_fg_buckets >= 2` (proving real non-gray syntax colors, not anti-aliasing) across all built-in lexer languages; verify `[editor.highlighting] rainbow_brackets` and `data_doc` highlighting (`ca610f8b`); verify toggling `[treesitter.languages.c] highlight = false` and exceeding `max_file_size_kb` actually drops chromatic syntax buckets/AST on an open editor tab (not just reload toast); add unit tests for `analyze_editor_color_diversity`; verify Explorer folder-first starter templates (`ols.json`, `build.zig`, `Cargo.toml`, `fpm.toml`) and dedicated `.rs`/`.zig`/`.zon`/`.nasm` file-tree icons.
  - **Prerequisites:** `Pillow`, ImageMagick `import`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

> **ABI v2.2 Context (`0x00020002u`):** GridLock has landed both `include/gridlock/plugin_lang_api.h` (`b0d4de5b`) and `include/gridlock/plugin_ide_api.h` (`516e9a50`, `1c50b2aa`, `803590e0`, `911813e3`) plus the pure-C99 `plugins/examples/lang_pack_template/` starter.

- [ ] **[T-054]** `[E2E]` `[Headless]` **ABI v2.1 -> v2.2 backward compatibility & safe unload**
  - **Ref:** GridLock Prompt 641 + `1c50b2aa` (plugin ABI `0x00020002u`, pre-`dlclose` teardown)
  - **Target:** New `e2e/plugins/test_gui_plugin_abi_v22.py` + `e2e/plugins/test_gui_plugin_abi_v22_offline.py`
  - **Acceptance Criteria:** Existing ABI v2.1 (`0x00020001u`) C99 plugin loads and runs unmodified on the v2.2 host; v1.0 plugin and undersized `struct_size` descriptors are rejected cleanly; unloading a v2.2 provider plugin invokes pre-`dlclose` teardown, clears cached spans/outline/IDE providers, and causes zero crash on subsequent edits/repaints.
  - **Prerequisites:** Compiled v2.1 and v2.2 test `.so` fixtures inside temp config dir (never mutate `~/.config/gridlock/`).

- [ ] **[T-055]** `[E2E]` `[Headless]` **Generic ABI v2.2 highlight, injection, fold & AST Outline hook (`plugin_lang_api.h`)**
  - **Ref:** GridLock Prompt 641 (`b0d4de5b`)
  - **Target:** `e2e/plugins/test_gui_plugin_abi_v22.py` (+ `_offline.py`)
  - **Acceptance Criteria:** Minimal synthetic `.foo` ABI v2.2 plugin registers semantic highlight spans, a nested `"cpp"` injection block, fold ranges, and hierarchical outline entries. Verify: colored spans change cleanly across dark and `solarized_dark`/light themes; embedded `"cpp"` block receives `TreeSitterLexer` highlighting under `GRIDLOCK_HAS_TREESITTER=0`; AST Outline populates and clicking an entry jumps to the expected line; malformed/out-of-bounds spans and cyclic outline `parent_index` entries are dropped cleanly without crash.
  - **Prerequisites:** Minimal synthetic C99 v2.2 test plugin `.so` pinned/trusted in temp `--config-dir`.

- [ ] **[T-057]** `[Headless]` `[Security]` **Untrusted workspace gate for native ABI v2.2 plugins**
  - **Ref:** GridLock Prompt 641 + Prompt 632 + `10284b0c`
  - **Target:** `e2e/plugins/test_gui_plugin_abi_v22.py`
  - **Acceptance Criteria:** Unpinned/untrusted workspace plugin `.so` is blocked prior to `dlopen()` and cannot register highlight, injection, fold, outline, or IDE providers; manifest-driven plugin sync/recompile is also blocked until workspace trust is granted.
  - **Prerequisites:** Temp workspace with untrusted `.so` manifest.

- [ ] **[T-060]** `[E2E]` `[Headless]` **ABI v2.2 IDE provider hooks (`plugin_ide_api.h`) & `lang_pack_template` validation**
  - **Ref:** GridLock `516e9a50`, `1c50b2aa`, `803590e0`, `911813e3`
  - **Target:** New `e2e/plugins/test_gui_plugin_ide_abi_v22.py` + `e2e/plugins/test_gui_plugin_ide_abi_v22_offline.py`
  - **Acceptance Criteria:** Compile a pure-C99 ABI v2.2 IDE provider probe (and build/load `../Gridlock/plugins/examples/lang_pack_template/` in temp dir) exercising all 7 `gridlock_ide_api_t` hook pairs: `register_build_provider`, `register_refactor_provider`, `register_lsp_server_profile`, `register_formatter`, `register_file_icon`, `register_language_metadata`, and `register_diagnostic_parser`; assert registered language metadata, file icon, custom refactor action, formatter output, build target, and diagnostic parser rows render cleanly in the live GUI, and unloading tears down all 7 adapters without dangling entries or crashes.
  - **Prerequisites:** `gcc` (`-std=c99 -Wall -Wextra -Werror`), read-only `../Gridlock/include/gridlock/*.h`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-061]** `[E2E]` `[Headless]` **Offline structural AST/CFG refactoring for Rust, Zig, Odin & Assembly (NASM/GAS x86-64/AArch64/ARM32)**
  - **Ref:** GridLock `2fbad04e`, `bf6a9436`, `5087b8a7`, `6342694c`, `2ea71d65`, `0dea2944`, `0dd9d179`, `279a8eb7`, `452c0817`, `edc02b4b`
  - **Target:** `e2e/editor/test_gui_refactoring.py` (or new `e2e/editor/test_gui_polyglot_refactoring.py` + `_offline.py`)
  - **Acceptance Criteria:** Update/expand polyglot refactoring tests (removing stale assumptions that Refactor menu actions are disabled on Rust/Zig/Odin/Assembly) to exercise GridLock's new offline structural AST/ScopeGraph/CFG refactorings (Rename, Extract/Inline Variable & Function, Change Signature, Organize Imports, control-flow rewrites, and Assembly equate/data/directive/move-routine planners) plus outline/breadcrumb/folding across disposable `.rs`, `.zig`, `.odin`, `.nasm`, and GAS `.s` (x86-64, AArch64, ARM32) fixtures. Verify `RefactorPreviewDialog` diff, `Cancel` no-op, and `Apply` deterministic disk output by default (pure-AST/UI mode with zero external compiler requirement); run live external compiler verification (`rustc`, `zig`, `odin`, `nasm`, `as`) only when `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` is set (else explicit `SKIP` for toolchain compile subchecks).
  - **Prerequisites:** `xdotool`, `pyatspi`, `GRIDLOCK_BIN`; optional external compilers under `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`.

- [ ] **[T-062]** `[E2E]` `[Security]` **New Build System Providers (`BuildSystemRegistry`), `RustOdinZigDialog` & Expanded `ProjectWizard`**
  - **Ref:** GridLock `d9798e95`, `d5fa3db5`, `8da3dffd`, `8a9a7a0c`, `5dd07733`, `f484a224`, `26b7798f`, `7a332d2c`, `e768fd3b`, `5bec057a`
  - **Target:** `e2e/build/test_gui_build_systems_and_wizard.py` and new `e2e/build/test_gui_polyglot_build_providers.py` + `_offline.py`
  - **Acceptance Criteria:** Exercise `Tools -> Rust, Odin & Zig Project...` (`RustOdinZigDialog`) verifying untrusted tool-probe blocking (`26b7798f`), Odin settings persistence, and Cargo/Odin/Zig target detection; verify `BuildSystemRegistry` detection for **Bazel**, **Ninja**, **FPM**, **Spack**, **Xmake**, and opt-in **`GenericScriptBuildProvider`** (`[build.generic]` in `.gridlock/workspace.toml`, blocked in untrusted workspaces and runnable in trusted workspaces); exercise the expanded **ProjectWizard** templates (**C++23**, **Fortran/FPM**, **Rust/Cargo**, **Odin**, **Zig**), verify template-filtered build system choices, optional `spack.yaml` generation, and hidden MPI-only execution controls for non-MPI templates. Default verifies detection/scaffolding/UI/trust gates; live builds with external toolchains (`cargo`, `odin`, `zig`, `fpm`, `xmake`, `spack`, `bazel`) opt in via `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` (explicit `SKIP` when unset/missing).
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`; optional external build toolchains under `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`.

- [ ] **[T-063]** `[E2E]` `[Security]` **Trust-gated Polyglot LSP (`rust-analyzer`, `zls`, `ols`), `WorkspaceEdit` Resource Ops & External Formatters**
  - **Ref:** GridLock `df93a5ad`, `0fffc360`, `b6719620`, `10284b0c`, `94a7658d`
  - **Target:** `e2e/editor/test_gui_lsp_full.py` (or new `e2e/editor/test_gui_polyglot_lsp.py` + `_offline.py`)
  - **Acceptance Criteria:** Verify `ILspClient` / `LspClientRegistry` blocks `clangd`, `fortls`, `rust-analyzer`, `zls`, `ols`, and format-on-save in untrusted workspaces while emitting each untrusted-folder warning only once (`94a7658d`); in trusted disposable workspaces, verify `WorkspaceEditApplier` multi-file edit previews including file create/rename/delete (`df93a5ad`) and `CodeFormatterService` routing (`clang-format` by default; `rustfmt`, `zig fmt`, `odinfmt` and live `rust-analyzer`/`zls`/`ols` opt-in via `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`, explicit `SKIP` when unset/absent).
  - **Prerequisites:** `clangd`, `clang-format`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`; optional `rust-analyzer`/`zls`/`ols`/`rustfmt`/`zig`/`odinfmt` (`GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`).

- [ ] **[T-064]** `[E2E]` `[Security]` **Workspace Security Hardening Sweep (Debugger Safe-Init & Private FIFOs, Build Injection, Git Flag-Refs & Process-Group Reaping)**
  - **Ref:** GridLock `e9148b9b`, `f484a224`, `9d3df971`, `b776fefc`, `f684f691`
  - **Target:** `e2e/plugins/test_gui_workspace_trust.py` and new `e2e/plugins/test_gui_security_hardening.py` + `_offline.py`
  - **Acceptance Criteria:** Verify (1) launching GDB/LLDB-DAP in an untrusted temp workspace skips a sentinel project-local `.gdbinit`/`.lldbinit` and creates debug pipes inside a `0700` owner-only directory (`O_NOFOLLOW`, `e9148b9b`); (2) build directories/arguments containing shell metacharacters (`; touch sentinel`, `$(...)`, spaces) execute directly without `/bin/sh` injection and never create a sentinel (`f484a224`); (3) Git UI/services reject flag-like branch/ref names (`--upload-pack=...`, `-c ...`) and ignore untrusted repo hooks/ext-diff/credential helpers (`9d3df971`); (4) canceling a long-running build or Git/formatter command terminates spawned child process groups cleanly via `TrustedProcessRunner` with zero orphan PIDs (`b776fefc`, `f684f691`).
  - **Prerequisites:** `gdb`, `git`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-065]** `[E2E]` **Live EventPoint `ActionPipeline`, ECC `Groups & Presets`, Scheduler Locking & LLDB-DAP EventPoint Parity**
  - **Ref:** GridLock `ef9d48c7`, `48bd63ed`, `1b417329`
  - **Target:** `e2e/debugger/test_gui_execution_center.py`, `e2e/debugger/test_gui_backend_and_matrix.py`
  - **Acceptance Criteria:** Exercise interactive EventPoint action rules (`ActionPipeline`, including checkpoint creation actions) during live debugging; verify ECC **Groups & Presets** and GDB scheduler-locking controls (`ef9d48c7`); assert a single stop hit increments hit count by exactly `1` (no duplicate hits) and gutter clicks preserve rich breakpoint conditions/rank filters (`48bd63ed`); under `lldb-dap`, assert EventPoints and timepoints fire cleanly and DAP-unsupported EventPoint options are disabled in the dialog (`48bd63ed`, `1b417329`).
  - **Prerequisites:** `gdb`, `lldb-dap`, `mpirun`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-066]** `[E2E]` `[Headless]` **Open Project by selecting a main build file**
  - **Target:** `e2e/build/test_gui_build_systems_and_wizard.py` (or `e2e/build/test_gui_polyglot_build_providers.py`)
  - **Acceptance Criteria:** Selecting a main build file (`CMakeLists.txt`, `meson.build`, `BUILD.bazel`, `Makefile`, `Cargo.toml`, `fpm.toml`, `build.zig`, `xmake.lua`) via `File -> Open Workspace...` / `Open Source File...` opens its parent directory as the active project workspace, detects the matching `BuildSystemRegistry` provider, and keeps untrusted-workspace guardrails active without executing build scripts or tool probes.
  - **Prerequisites:** Disposable temp project directories, isolated `--config-dir`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-067]** `[E2E]` `[Headless]` **Shell script refactoring actions (`sh`, `bash`, `fish`, `zsh`, `csh`)**
  - **Target:** `e2e/editor/test_gui_refactoring.py` (or new `e2e/editor/test_gui_shell_and_make_refactoring.py` + `_offline.py`)
  - **Acceptance Criteria:** Against disposable temp shell scripts (`.sh`, `.bash`, `.fish`, `.zsh`, `.csh`), verify syntax highlighting, comment toggle (`#`), outline/folding, and applicable offline refactoring actions (`RefactorPreviewDialog` diff preview, `Cancel` leaves disk unchanged, `Apply` produces deterministic output, `Undo` restores original content). Gate live `bash -n`/`sh -n`/`shellcheck`/`fish -n`/`zsh -n` validation behind `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` (explicit `SKIP` when unset or missing).
  - **Prerequisites:** Isolated `--config-dir`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-068]** `[E2E]` `[Headless]` **Makefile / GNU Make refactoring actions**
  - **Target:** `e2e/editor/test_gui_shell_and_make_refactoring.py` (or `e2e/build/test_gui_make_autotools.py`)
  - **Acceptance Criteria:** Against a disposable temp `Makefile` (never add a `Makefile` to `gridlock-testbed` repo root), verify syntax highlighting, comment toggle (`#`), outline/target navigation, and applicable Makefile refactoring actions (e.g., rename variable/target, extract variable, or clean unsupported refusal with zero corruption). Verify `RefactorPreviewDialog` preview, `Cancel` no-op, `Apply` deterministic output, `Undo` restore, and that untrusted workspaces never execute `make`.
  - **Prerequisites:** Disposable temp `Makefile` fixture, isolated `--config-dir`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

---

## P2 - Conditional, Dual-Build, Flag-Gated, Wayland, HiDPI & Packaging Coverage

- [ ] **[T-035]** `[Batch]` `[CI-Env]` `[E2E]` **Add dual-build Terminal lane (`HAVE_QTERMWIDGET6=1` CMake/Meson/Bazel-flag vs `0` default Bazel) & deepen PTY checks** *(Re-Check: Bazel optional flags parameterized in `509d8e7f`)* (`audit.md`: `F-002`, `F-179`, `F-202`; `FEATURE_AUDIT.md` Sec 0, 7, 9.1)
  - **Target:** `qa/qa_runner.py`, `e2e/chrome/test_gui_resolutions_and_ocr.py`, `e2e/chrome/resolutions_terminal_cases.py`
  - **Acceptance Criteria:** Support running `e2e/chrome/test_gui_resolutions_and_ocr.py` against both default Bazel (`HAVE_QTERMWIDGET6=0`) and CMake/Meson/Bazel-flag (`HAVE_QTERMWIDGET6=1`, e.g., `GRIDLOCK_CMAKE_BIN`) in `qa/qa_runner.py`; verify QTermWidget6 multi-tab creation/rename/close, `Ctrl+Shift+C`/`V`, and `TerminalThemeBridge` `.colorscheme` generation under `$XDG_CACHE_HOME/gridlock/terminal_themes/`; tighten QTermWidget6 echo OCR to check unique command token (not `"gridlock"` window title).
  - **Prerequisites:** Built `../Gridlock/build-cmake/gridlock` (or Bazel flag build with `libqtermwidget6`), `xdotool`, `tesseract`, `pyatspi`.

- [ ] **[T-036]** `[Batch]` `[CI-Env]` `[E2E]` **Add optional-feature build suite (`CAPSTONE`, `LIBDW`, `TREESITTER`, host `LUA`, `PLAYGROUND`, `HWLOC`)** *(Re-Check: Bazel parameterized flags in `509d8e7f`, optional `libtree-sitter` backend in `a9a1eb38`)* (`audit.md`: `F-005`, `F-006`, `F-007`, `F-008`, `F-009`, `F-010`, `F-032`, `F-038`, `F-202`, `F-203`, `App C.2`, `App D.10`; `FEATURE_AUDIT.md` Sec 0, 1.3, 1.4, 2.2, 9.1)
  - **Target:** New `e2e/build/test_gui_optional_build_features.py` + `e2e/build/test_gui_optional_build_features_offline.py`
  - **Acceptance Criteria:** Against a CMake (`build-cmake/gridlock`), Meson (`build-meson/gridlock`), or parameterized Bazel binary (explicitly skipping unavailable compile-time branches based on `AboutDialog` badges / `ldd`): verify `GRIDLOCK_HAS_CAPSTONE=1` disassembly vs `objdump` parity, `GRIDLOCK_HAS_LIBDW=1` DWARF line/struct inspection, `GRIDLOCK_HAS_TREESITTER=1` badge and external `libtree-sitter` grammar loading (`a9a1eb38`), host `GRIDLOCK_HAS_LUA=1` exercising all 9 `gridlock.*` symbols (`config_dir`, `set`, `settings`, `theme`, `import_theme`, `snippets`, `plugin`, `keymap`, `log`) + dual-runtime `gridlock`/`gl` coexistence + `Tools -> Open / Create init.lua...`, `GRIDLOCK_ENABLE_PLUGIN_PLAYGROUND=1` live Lua/C99 Playground eval, and `GRIDLOCK_HAS_HWLOC=1` NUMA/CPU topology display.
  - **Prerequisites:** CMake/Meson/Bazel GridLock binary built with optional deps enabled, `pyatspi`.

- [ ] **[T-037]** `[E2E]` `[CI-Env]` **Enable live `CALI_CONFIG` ingestion & SVG export in Caliper suite and tighten malformed/hover checks** (`audit.md`: `F-003`, `F-100`; `FEATURE_AUDIT.md` Sec 0, 2.7)
  - **Target:** `scripts/build_all.sh`, `CMakeLists.txt`, `e2e/profiler/test_gui_caliper_reports.py`
  - **Acceptance Criteria:** Auto-detect `pkg-config caliper` (or `libcaliper.so`) in `scripts/build_all.sh` to build `hpc_c_caliper_matmul` with `-DENABLE_CALIPER=ON` so `test_02_live_caliper_capture_ingestion_or_explicit_skip` runs live end-to-end; verify `SVG` export (`GRIDLOCK_HAS_QT_SVG`) writes valid `<svg` output in Caliper/PointerGraph/TimingPlotter; assert `malformed_handled`; scope hover Inspector check strictly to Inspector cells; convert missing `cali-query` to explicit `skipTest` instead of silently skipping 90% of `test_01`.
  - **Prerequisites:** `libcaliper`, `cali-query`, `Qt6::Svg`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-038]** `[E2E]` `[CI-Env]` **Deepen Reference Manual, `ManPageViewerWidget` & SQLite `DocsetViewerWidget` coverage** (`audit.md`: `F-004`, `F-181`, `F-182`, `F-183`; `FEATURE_AUDIT.md` Sec 0, 7)
  - **Target:** `e2e/profiler/test_gui_docs_tutorial_and_theme_import.py`
  - **Acceptance Criteria:** Open `Reference Manual`, assert bundled offline manuals (`C`, `CPP`, `MPI`, `GDB`, `Slurm`) render non-empty text, test Quick Topics + `Ctrl+F` + zoom; switch to `ManPageViewerWidget` and query `printf` (skipping if `man` absent) asserting rendered manpage content; build a tiny disposable Zeal/Dash SQLite `.docset` (`docSet.dsidx`) in temp dir, index & search it in `DocsetViewerWidget` (skipping if `GRIDLOCK_HAS_QT_SQL=0`), and verify empty-docset state renders cleanly.
  - **Prerequisites:** `man`, `sqlite3` (stdlib), `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-039]** `[E2E]` **Deepen `TutorialDialog` live launch & `AboutDialog` system-info verification** *(Re-Check: `AboutDialog` now reports ABI v2.2)* (`audit.md`: `F-184`, `App A`, `App F`; `FEATURE_AUDIT.md` Sec 7, App F)
  - **Target:** `e2e/profiler/test_gui_docs_tutorial_and_theme_import.py`
  - **Acceptance Criteria:** Select a built-in tutorial in `Help -> Interactive Tutorials...` and click `Launch Tutorial`, asserting the tutorial source file opens in the editor and auto-injected breakpoints populate the `Breakpoints` dock; test `--tutorial-mode` CLI flag; assert `AboutDialog` displays ABI v2.2 (`0x00020002u`), compiled feature badges, and `Copy System Info` populates clipboard/Markdown text cleanly.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-040]** `[Batch]` `[CI-Env]` `[E2E]` **Expand MPI/OpenMP runtime matrix toolchains & replace Intel MPI stub test** (`audit.md`: `F-066`; `FEATURE_AUDIT.md` Sec 2.2)
  - **Target:** `scripts/run_matrix.sh`, `e2e/debugger/attach_core_remote_launch_cases.py`, `e2e/debugger/test_gui_backend_and_matrix.py`
  - **Acceptance Criteria:** Replace stub `test_04_intel_mpi_runtime_cleanup_or_skip` in `e2e/debugger/attach_core_remote_launch_cases.py` with a real GridLock launch+stop test when `intel-mpi` is built, asserting zero leftover `hydra_pmi_proxy` processes and zero stale `/dev/shm/psm3_shm.*` segments; document/enable optional MPICH (`mpich-hydra`, `mpich-ofi-local`, `mpich-ucx-local`), Open MPI UCX (`ompi-ucx-local`), and Intel oneAPI (`intel-mpi`, `omp-libiomp`) CI matrix profiles.
  - **Prerequisites:** Optional MPICH / Open MPI UCX / Intel oneAPI toolchains, `GRIDLOCK_BIN`.

- [ ] **[T-041]** `[E2E]` **Tighten keyboard a11y traversal, Wayland/HiDPI geometry & fail on missing X11 resize `wid`** *(Re-Check: 20 new accessible labels + desktopFileName ordering in `94a7658d`)* (`audit.md`: `F-192`, `F-193`; `FEATURE_AUDIT.md` Sec 7)
  - **Target:** `e2e/chrome/test_gui_a11y_wayland_and_cli.py`, `e2e/chrome/test_gui_resolutions_and_ocr.py`, `e2e/vcs/test_gui_git_vcs.py`
  - **Acceptance Criteria:** In `e2e/chrome/test_gui_a11y_wayland_and_cli.py`, strictly assert `len(seen_focus) >= 2` across `Tab`/`Shift+Tab` and assert `Escape` dismisses Preferences without relying on `finally`; tighten `GRIDLOCK_MAX_UNNAMED_NODES` default ceiling to observed baseline (`<= 10`); verify `reduced_motion = true` in Preferences UI; run dock/widget clipping + OCR checks at `QT_SCALE_FACTOR=1.5` and `2.0` (not just `w > 0, h > 0`); in `e2e/chrome/test_gui_resolutions_and_ocr.py` and `e2e/vcs/git_vcs_extra_cases.py`, explicitly skip or fail when `wid` is `None` instead of silently testing an un-resized frame.
  - **Prerequisites:** `xdotool`, `WAYLAND_DISPLAY` (for Wayland branch), `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-042]** `[Headless]` `[E2E]` `[CI-Env]` **Upgrade packaged `.deb`, AppImage & Nix `#full`/`#lite` smoke checks beyond `--version`** (`audit.md`: `F-016`, `F-204`, `F-205`, `F-206`; `FEATURE_AUDIT.md` Sec 0, 9.1)
  - **Target:** `e2e/chrome/test_gui_a11y_wayland_and_cli.py`
  - **Acceptance Criteria:** When `GRIDLOCK_APPIMAGE`, `GRIDLOCK_DEB_BIN`, or `GRIDLOCK_NIX_BIN` (`#full`/`#lite`) is set, run `--version`, `--headless --snapshot <png>` (asserting valid non-empty PNG and `rc=0`), and `--verify-plugin` smoke check; skip with exact env var name when unset.
  - **Prerequisites:** Built `.deb`, `.AppImage`, or Nix package binary.

- [ ] **[T-043]** `[Headless]` `[E2E]` **Complete CLI flag matrix & `.gridlock.toml` workspace input-mode test** *(Re-Check: `--attach`, `--remote`, `--core` now wired to full launch workflows in `ef9d48c7`)* (`audit.md`: `F-049`, `F-093`, `F-197`, `App F`; `FEATURE_AUDIT.md` Sec 2.5, 8, App F)
  - **Target:** `e2e/chrome/test_gui_a11y_wayland_and_cli.py`, `e2e/debugger/test_gui_attach_core_and_remote.py`
  - **Acceptance Criteria:** Exercise `-np <N>` / `-np=<N>`, `-- <program_args...>` / `--args`, `--verbose`, `--log-level off|warn|info|trace`, `--perf-hud` / `--capture-perf-hud` / `--perf-log <path>`, `--no-init-lua` (proving suppression of a canary `init.lua` on `GRIDLOCK_HAS_LUA=1`), full `--attach <pid>` / `--remote <host:port>` / `--core <file>` CLI debugger launch workflows (`ef9d48c7`), unset `DISPLAY`+`WAYLAND_DISPLAY` automatic `offscreen` fallback, and `<ws>/.gridlock.toml` editor `input_mode` override.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-044]** `[E2E]` `[CI-Env]` **Add hardware-gated CUDA (`cuda-gdb`) and HIP/ROCm (`rocgdb`) fixtures & smoke tests** (`audit.md`: `F-047`, `F-112`, `F-113`; `FEATURE_AUDIT.md` Sec 2.1, 3)
  - **Target:** New `e2e/debugger/test_gui_gpu_backends.py` + `e2e/debugger/test_gui_gpu_backends_offline.py`
  - **Acceptance Criteria:** Add minimal `.cu` and `.hip` fixtures; verify syntax/editor opening unconditionally; when `cuda-gdb`/`nvcc` or `rocgdb`/`hipcc` + compatible GPU exist, launch debug session verifying engine probe, kernel stop, and wave/lane thread inspection (otherwise explicit `SKIP` citing missing GPU toolchain).
  - **Prerequisites:** NVIDIA CUDA (`nvcc`, `cuda-gdb`) or AMD ROCm (`hipcc`, `rocgdb`) + GPU hardware.

- [ ] **[T-045]** `[E2E]` `[CI-Env]` **Add opt-in experimental SLURM (`LocalSlurmBackend` / `SlurmScriptBuilder`) UI & script-generation test** *(Re-Check: `LocalSlurmBackend` migrated to `IProcessRunner` in `f684f691`)* (`audit.md`: `F-092`, `App A`; `FEATURE_AUDIT.md` Sec 2.5)
  - **Target:** `e2e/debugger/test_gui_attach_core_and_remote.py` (or new `e2e/debugger/test_gui_slurm_experimental.py`)
  - **Acceptance Criteria:** Enable the experimental SLURM opt-in in Preferences (`HPC / Cluster`), assert `Debug -> Submit Slurm Job...` becomes visible, open the dialog, verify generated `sbatch` script contains configured `--ntasks`, `--nodes`, and target binary, and dismiss cleanly without requiring a live SLURM controller.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-069]** `[E2E]` **Decluttered SIMD Register View (including small-resolution layout)**
  - **Target:** `e2e/debugger/test_gui_hpc_tools_and_patching.py` (or `e2e/chrome/test_gui_resolutions_and_ocr.py`)
  - **Acceptance Criteria:** During a paused debug session on `c17_demo` / `cpp23_demo`, inspect the decluttered `RegisterViewSimdTree`: verify reduced visual clutter / clean column layout, lane expansion (SSE/AVX/NEON as available on host arch), value updates after stepping, and zero overlapping/truncated controls or clipping at standard and small resolutions (e.g., `1024x768` / `1280x720`).
  - **Prerequisites:** `gdb`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

---

## P3 - Long-Tail Menu Bar, Command Palette, Config Keys & Polish Gaps

- [ ] **[T-046]** `[E2E]` **Cover all 37 `Window` menu actions, 5 `View Mode:` modes, real `ZEN` mode & `[layout_profiles]`** *(Re-Check: `ViewMenu` UAF & lazy-pane fixes in `d2565d3c`/`2e4cc3e2`)* (`audit.md`: `F-186`, `F-187`, `App A`, `App E`; `FEATURE_AUDIT.md` Sec 7, 8, App A)
  - **Target:** `e2e/chrome/test_gui_chrome_and_menus.py`, `e2e/config/test_gui_sessions_and_resilience.py`
  - **Acceptance Criteria:** Exercise `Window -> Move Current Pane To -> Bottom/Left/Right`, `Pop Out / Float Current Pane`, `Redock Current Pane`, `Panels & Tool Windows` sidebar/bottom toggles, all 5 `View -> View Mode:*` radio actions + sourceless-frame auto-switch, and `View -> Toolbars -> Reset Toolbars`; assert `ZEN Editing Mode` actually hides side/bottom docks and restores them; save/switch/restore a custom `[layout_profiles]` entry and parse `<state_dir>/state.toml` verifying `recent_sessions`, `active_layout_profile`, `layout_profile_states.<id>`, and `user_gutter_width_px`.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-047]** `[E2E]` **Expand Vim/Emacs advanced editing & `KeybindingsSettingsPage` custom shortcuts** *(Re-Check: Emacs `Ctrl+A`/`Ctrl+K`/`Ctrl+Y` and 7 previously inactive default `KeyChordTrie` chords fixed/wired in `ca610f8b`)* (`audit.md`: `F-136`, `F-138`, `App E`; `FEATURE_AUDIT.md` Sec 4.2, App E)
  - **Target:** `e2e/editor/test_gui_modal_and_multicursor.py`
  - **Acceptance Criteria:** Test Vim Visual / VisualLine / VisualBlock (`Ctrl+V`) edits, AST text objects (`if`/`af`), named register yank/put, `.` repeat, `q`/`@` macro, and Ex commands (`:w`, `:s///g`, `:vsp`); test Emacs `M-f`/`M-b`, kill-ring `M-y`, `C-s`, and `C-x` prefix chords; bind a custom shortcut in `Preferences -> Keybindings` verifying `[keybindings]` persistence and conflict warning; verify the 7 newly wired default `KeyChordTrie` chords (`ca610f8b`).
  - **Prerequisites:** `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-048]** `[E2E]` **Expand Command Palette & Search Everywhere modes (`#` Ranks, `theme:`, Plugin commands, remaining static commands)** (`audit.md`: `F-154`, `App B`; `FEATURE_AUDIT.md` Sec 4.6, App B)
  - **Target:** `e2e/editor/test_gui_search_and_palette.py`, `e2e/editor/test_gui_search_everywhere.py`
  - **Acceptance Criteria:** During a paused 2-rank MPI session, query `#1` in Search Everywhere and assert active rank switches to Rank 1; query `theme:solarized` and assert theme switches; register a Lua plugin command and invoke it via Command Palette; verify `@` symbol jump moves editor cursor to the exact target definition line; exercise `Debug: Create Event Point...` and `Git: Grep Repository`.
  - **Prerequisites:** `mpirun`, `gdb`, `libgridlock_lua.so`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-049]** `[E2E]` **Cover remaining 11 Preferences pages, untested `config.toml` keys & 7 `restartRequired` keys** (`audit.md`: `F-185`, `F-198`, `App E`; `FEATURE_AUDIT.md` Sec 7, 8, App E)
  - **Target:** `e2e/config/test_gui_config_autoreload.py`, `e2e/chrome/test_gui_all_dialogs.py`
  - **Acceptance Criteria:** Navigate and exercise settings across the remaining 11 Preferences pages (`Toolbar`, `Docks & Panels`, `Refactor`, `Git`, `Behavior`, `Keybindings`, `Debugger`, `HPC / Cluster`, `HPC Integration`, `Terminal`, `Docsets`); verify side effects for untested `config.toml` keys (`[toolbar]` `show_execution_button_labels`/`execution_button_size`, `[appearance] memory_map_color_scheme`, `[theme.source]`/`[theme.assembly]`, `[debugger]` `default_ranks`/`gdb_path`/`mpi_launch_args`, `[ui]` `preferred_monitor`/`open_unfocused`/`show_menubar_window_controls`, `[terminal]` `shell_path`/`font_family`/`font_size`/`color_scheme`, `[workspace] show_hidden_files`, `[logging] terminal_log_level`, `[editor.highlighting]` `inline_variable_values`/`semantic`, `[editor.inlay_hints]` 5 keys, `[editor.gutter]` `show_git_blame`/`min_width_px`/`max_width_px`, `[editor.guides]` `show_edge_column`/`edge_column_shadow_color`, `[caliper]` 4 keys, `[plugins.workspaces] workspace_disabled_ids`); mutate a `restartRequired` key (`gdb_path` / `clangd_path` / `disabled_ids`) and assert the restart-required indicator appears cleanly.
  - **Prerequisites:** `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-050]** `[E2E]` **Add dynamic Status Bar telemetry assertions (target arch & active symbol)** (`audit.md`: `F-188`; `FEATURE_AUDIT.md` Sec 7)
  - **Target:** `e2e/chrome/test_gui_tabs_and_views.py`
  - **Acceptance Criteria:** Pause inside a non-`main` helper function (e.g., `compute_step`) on host arch (`x86_64` or `aarch64`) and assert `#cutterStatusTelemetry` displays the actual paused symbol and host arch (tracking still-open upstream `MainWindowPerspectives.cpp:504,507` hardcode `"ARCH: x86_64"` / `"sym.main @ %3"`).
  - **Prerequisites:** `gdb`, `c17_demo`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-051]** `[E2E]` **Tighten DISASM / CFG Zoom / Decompiler pseudo-C / Address Nav pane checks** *(Re-Check: heuristic pseudo-C decompiler added in `a9a1eb38`; lazy disasm BP fixed in `c6e1187b`)* (`audit.md`: `F-094`, `F-095`, `F-097`; `FEATURE_AUDIT.md` Sec 2.6)
  - **Target:** `e2e/chrome/test_gui_tabs_and_views.py`, `e2e/chrome/test_gui_chrome_and_menus.py`
  - **Acceptance Criteria:** Assert `CFG` `Zoom In`/`Zoom Out`/`Reset Zoom` actually change zoom indicator/transform; scope `find_decompiler_text` strictly to the decompiler pane (never matching a C source editor tab) and verify real disassembly/CFG-derived heuristic pseudo-C (`a9a1eb38`); test clicking the disassembly gutter to toggle an address breakpoint; verify Address Space Navigation pills (`.plt`, `.text`, `.rodata`, `.data`, `.bss`, `stack`) update DISASM view text in addition to status bar `PC/SEEK`.
  - **Prerequisites:** `gdb`, `c17_demo`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-052]** `[E2E]` **Cover remaining secondary Menu Bar, Assembly HPC & Project Explorer actions** (`audit.md`: `F-108`, `F-162`, `F-198`, `App A`; `FEATURE_AUDIT.md` Sec 3, 5, App A)
  - **Target:** `e2e/chrome/test_gui_chrome_and_menus.py`, `e2e/editor/test_gui_explorer_and_editor_safety.py`, `e2e/debugger/test_gui_hpc_tools_and_patching.py`
  - **Acceptance Criteria:** Exercise `File -> Open Workspace...`, `Save All`, `Save Session`, `Clear Recent Sessions`, clicking a saved snapshot from `Session Snapshots` submenu, `Edit -> Cut/Copy/Paste`, `Edit -> Revert All Binary Patches`, `Tools -> Export Sanitized GDB/MI Trace...` dialog, `Tools -> Clean Stale HPC Shared Memory...`, `hpc_asm_parallel` debugging, and Project Explorer hidden-files toggle, per-file color highlights, and `registerSourceInBuildFile()` (`CMakeLists.txt`/`meson.build`).
  - **Prerequisites:** `gdb`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

- [ ] **[T-053]** `[Headless]` `[Batch]` **Wire all offline Python test suites (`e2e/**/*_offline.py` + `e2e/common/test_pyatspi_*.py`) into `qa_runner.py` / Bazel** (`audit.md`: `F-211`, Sec 3.2, Sec 3.3)
  - **Target:** `qa/qa_runner.py`, `qa/qa_suites.py`, `qa/BUILD.bazel` (or new `e2e/BUILD.bazel`)
  - **Acceptance Criteria:** Add `--suite offline` (and include in `--suite all` / `bazel test //...`) running recursive `unittest discover -s e2e -p '*_offline.py'` (`42` suites, `239` tests) + `e2e/common/test_pyatspi_harness.py` + `e2e/common/test_pyatspi_smoke.py` + `qa/test_report_gen.py` + `qa/test_qa_orchestrator.py` cleanly in `< 10s` with SQLite result persistence.
  - **Prerequisites:** `python3`, `bazel`.

---

## Traceability & Aggregation Notes

- **Remaining Appendix Consolidation:** Open appendix coverage items map to the remaining entries above:
  - Appendix A (remaining unexercised leaf menu actions) -> `[T-032]`, `[T-039]`, `[T-045]`, `[T-046]`, `[T-052]`, `[T-062]`.
  - Appendix B (remaining Command Palette commands & dynamic sources) -> `[T-048]`.
  - Appendix C (host `GRIDLOCK_HAS_LUA=1` `gridlock.*` entries) -> `[T-036]`.
  - Appendix D (Playground exports on CMake/Meson/Bazel-flag builds) -> `[T-036]`.
  - Appendix E (remaining `config.toml` / `state.toml` keys) -> `[T-046]`, `[T-047]`, `[T-049]`.
  - Appendix F (remaining CLI flags & `--tutorial-mode`) -> `[T-039]`, `[T-043]`.

---

## Remaining Prompt Batches (`P1` Execution Plan)

1. **Batch 11 (ABI v2.2 Lang + IDE Provider Hooks):** `[T-054]`, `[T-055]`, `[T-057]`, `[T-060]`
   - Verifies ABI v2.1 -> v2.2 compatibility, `plugin_lang_api.h` highlight/injection/fold/outline hooks, `plugin_ide_api.h` 7 IDE provider hooks + `lang_pack_template`, and untrusted workspace gating.
2. **Batch 12 (Polyglot AST Refactoring, New Build Providers & Polyglot LSP):** `[T-061]`, `[T-062]`, `[T-063]`
   - Covers Rust/Zig/Odin/Assembly offline AST/CFG refactoring, `BuildSystemRegistry` (Bazel/Ninja/FPM/Spack/Xmake/Generic) + `RustOdinZigDialog` + expanded `ProjectWizard`, and trust-gated polyglot LSP / `WorkspaceEdit` / formatters (with `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` opt-in).
3. **Batch 13 (Security Hardening, Live EventPoints & Fortran HPC/LSP):** `[T-064]`, `[T-065]`, `[T-030]`
   - Covers debugger safe-init/FIFOs, shell-injection prevention, Git flag-ref rejection, process-group reaping, live EventPoint `ActionPipeline` / ECC presets / DAP parity, and Fortran LSP/FPM/HPC debugging.
4. **Batch 14 (Deep Git Workflows, Editor Engine Safety & Polyglot Syntax):** `[T-032]`, `[T-033]`, `[T-034]`
   - Completes all 8 Git tabs + 4 dialogs + Editor Git Gutter, `CsvTablePreviewWidget` + crash recovery + folding + `InlineFindBar` + multi-tabstop snippets, and real chromatic syntax / `[treesitter]` / `rainbow_brackets` / `data_doc` verification.
