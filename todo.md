# GridLock Testbed Actionable Backlog (`todo.md`)

Standalone prioritized backlog of remaining open items derived from `audit.md` (initial baseline: `../Gridlock/FEATURE_AUDIT.md` at `../Gridlock` commit `e5a3e044` vs `gridlock-testbed` `3dd44fa`), refreshed against `../Gridlock` `master`. Completed and committed items (`63` items total: `T-001`..`T-029`, `T-031`..`T-033`, `T-035`..`T-055`, `T-057`..`T-062`, `T-066`..`T-069`) have been pruned cleanly, and external plugin item `T-056` (`gridlock-org`) has been removed as out of core scope.

> **Upstream Audit & Toolchain Policy:** GridLock has completed major interface refactors (`IBackendCoordinator`, `IBuildSystemProvider` / `BuildSystemRegistry`, `ILspClient` / `LspClientRegistry`, `IRefactorAction`, `IProcessRunner`, declarative `TreeSitterLexer` / `FileIconProvider` registries), pure-C99 Plugin ABI v2.2 (`0x00020002u`) with `plugin_lang_api.h` + `plugin_ide_api.h`, built-in Bazel/Ninja/FPM/Spack/Xmake/Cargo/Odin/Zig/Generic build providers, opening projects from main build files, and offline AST/CFG refactoring for Rust/Zig/Odin/Assembly/Shell/Makefile. For polyglot refactoring/build/LSP suites, default runs verify pure-AST/UI/trust-gate contracts while live external toolchain execution (`cargo`/`rustc`, `zig`, `odin`, `fortls`, `fprettify`, `rustfmt`, `zig fmt`, `odinfmt`, `fpm`, `xmake`, `spack`) is opt-in via `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` (explicitly `SKIP` when unset or missing). All `Target:` paths below use the reorganized `e2e/<category>/` subpackage layout (`<= 700`-line target per `.py` file).

## Summary Counts

| Priority Bucket | Open `- [ ]` Items | Focus |
| :--- | :---: | :--- |
| **`P0` - Interface Re-Checks & Broken / Stale Suites** | `0` | All `P0` post-refactor re-checks completed (`T-059` verified 10/10 PASS) |
| **`P1` - Missing Core Feature Suites & Deep Upgrades** | `5` | Fortran LSP/HPC (`T-030`), Polyglot Tree-sitter syntax WIP (`T-034`), trust-gated polyglot LSP/formatters (`T-063`), workspace security hardening (`T-064`), live EventPoint `ActionPipeline` & DAP parity (`T-065`) |
| **`P2` - Conditional, Dual-Build, Wayland, HiDPI & Packaging** | `0` | All `P2` items completed and pruned (`T-035`..`T-045`, `T-069`) |
| **`P3` - Long-Tail Menus, Palette, Config Keys & Polish** | `0` | All `P3` items completed and pruned (`T-046`..`T-053`) |
| **Total Open TODO Items** | **`5`** | `63` completed items pruned; `1` out-of-scope item removed (`T-056`) |

| Mode Tag | Open `- [ ]` Tagged Items (items may carry multiple tags) |
| :--- | :---: |
| **`[Fix-Stale]`** | `0` |
| **`[E2E]`** | `5` |
| **`[Headless]`** | `1` |
| **`[Batch]`** | `0` |
| **`[CI-Env]`** | `0` |
| **`[Security]`** | `2` |

---

## P1 - Missing Core Feature Suites & Deep Side-Effect Upgrades

- [ ] **[T-030]** `[E2E]` `[Headless]` **Add Fortran LSP (`FortlsLspClient`), `fprettify`, FPM build, and Fortran HPC debugging suite** *(Re-Check: `fortls` trust-gated in `10284b0c`/`94a7658d`; FPM added in `8a9a7a0c`/`e768fd3b`)* (`audit.md`: `F-107`, `F-147`; `FEATURE_AUDIT.md` Sec 3, 4.4)
  - **Target:** New `e2e/debugger/test_gui_fortran_lsp_and_hpc.py` + `e2e/debugger/test_gui_fortran_lsp_and_hpc_offline.py`
  - **Acceptance Criteria:** Open `fortran/stencil_mod.f90` and `refactor/warnings_sample.f90`, verify untrusted workspace blocks `fortls` launch with deduplicated warning (`94a7658d`) and trusted workspace exercises `FortlsLspClient` (built-in offline Fortran fallback by default; live `fortls`/`fprettify`/`fpm` opt-in under `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` or explicit `SKIP`), and debug `hpc_fortran_omp_parallel` & `hpc_fortran_mpi_halo` verifying `MAIN__` guard, 1-based column-major array expression slicing, and clean stop.
  - **Prerequisites:** `gfortran`, `mpifort`, `gdb`, `pyatspi`, `GRIDLOCK_BIN`; optional `fortls`/`fprettify`/`fpm` (`GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`).

- [ ] **[T-034]** `[E2E]` **Deepen `e2e/editor/test_gui_treesitter_polyglot.py` (Lua, `.nasm`, chromatic syntax, rainbow brackets, `data_doc`, live toggle delta, explorer icons)** *(In progress: uncommitted local edits in working tree; keep open until verified and committed. Re-Check: declarative `TreeSitterLexer` `8fd5f595`, `FileIconProvider` `7005bc4b`, `.nasm` + `.rs`/`.zig`/`.zon` icons `0a622bf7`, `rainbow_brackets`/`data_doc` wired `ca610f8b`)* (`audit.md`: `F-115`, `F-116`, `F-117`, `F-121`, `F-123`, `F-140`, `F-141`; `FEATURE_AUDIT.md` Sec 3, 4.3, 5)
  - **Target:** `e2e/editor/test_gui_treesitter_polyglot.py`, `e2e/editor/test_gui_treesitter_polyglot_offline.py`
  - **Acceptance Criteria:** Add `.lua` (syntax + `@` AST `function` + Lua snippet), `.nasm`, `.py`, and `.sh` (Search Everywhere indexing); assert `chromatic_fg_buckets >= 2` (proving real non-gray syntax colors, not anti-aliasing) across all built-in lexer languages; verify `[editor.highlighting] rainbow_brackets` and `data_doc` highlighting (`ca610f8b`); verify toggling `[treesitter.languages.c] highlight = false` and exceeding `max_file_size_kb` actually drops chromatic syntax buckets/AST on an open editor tab (not just reload toast); add unit tests for `analyze_editor_color_diversity`; verify Explorer folder-first starter templates (`ols.json`, `build.zig`, `Cargo.toml`, `fpm.toml`) and dedicated `.rs`/`.zig`/`.zon`/`.nasm` file-tree icons.
  - **Prerequisites:** `Pillow`, ImageMagick `import`, `xdotool`, `pyatspi`, `GRIDLOCK_BIN`.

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

---

## Remaining Prompt Batches (`P1` Execution Plan)

1. **Polyglot LSP, Formatters & Tree-sitter Syntax Completion:** `[T-063]`, `[T-034]`
   - Completes trust-gated polyglot LSP / `WorkspaceEdit` / formatters (with `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` opt-in) and finalizes/commits the in-progress Tree-sitter polyglot syntax/icon deepening.
2. **Security Hardening, Live EventPoints & Fortran HPC/LSP:** `[T-064]`, `[T-065]`, `[T-030]`
   - Covers debugger safe-init/FIFOs, shell-injection prevention, Git flag-ref rejection, process-group reaping, live EventPoint `ActionPipeline` / ECC presets / DAP parity, and Fortran LSP/FPM/HPC debugging.
