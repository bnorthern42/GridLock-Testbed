# End-to-End GUI Smoke & Validation Harnesses (`e2e/`)

Black-box Linux AT-SPI2 GUI validation harnesses for **GridLock** (54 exhaustive native `pyatspi` suites + Selenium AT-SPI scaffold).

## Directory Layout (`e2e/` Subpackages)

All suites are organized into category packages (each `.py` module targets `<= 700` lines with a `1,000`-line hard cap; large suites split reusable helpers into `*_helpers.py` / `*_fixtures.py` and extra live test mixins into `*_extra_cases.py` / `*_visualizer_cases.py`):

| Path | Contents |
| --- | --- |
| `e2e/pyatspi_smoke.py`, `e2e/run_all_gui_tests.py` | Top-level smoke and sequential multi-suite GUI test runners |
| `e2e/common/` | Shared AT-SPI2 driver (`pyatspi_harness.py`) and offline smoke/harness unit tests |
| `e2e/chrome/` | Main toolbar, docks, bottom tabs/views, dialogs, multi-resolution/OCR/Terminal, themes, Wayland/HiDPI/a11y/CLI |
| `e2e/editor/` | Modal/multi-cursor, Tree-sitter polyglot, Explorer CRUD & editor safety, C/C++/polyglot/shell/Make refactoring, Search/Palette, Search Everywhere, LSP/clangd |
| `e2e/build/` | GNU Make & Autotools, Meson/CMake/single-file builds, Build Profiles, `BuildSystemRegistry` providers (Bazel/Ninja/FPM/Spack/Xmake/GenericScript), unified `Run / Debug Configurations` hub & Execution Targets, expanded `ProjectWizard` & Launch Options popover, optional compile-time build features (`Capstone`, `libdw`, `Tree-sitter`, host `Lua`, `Plugin Playground`, `hwloc`) |
| `e2e/debugger/` | Edge cases, HPC OpenMP/MPI execution, polyglot serial/parallel matrices, GDB vs LLDB-DAP parity, HPC tools/patching, ECC, catchpoints/timepoints, attach/core/remote, PMPI diagnostics, pthread/OpenMP locks, CUDA/ROCm GPU backends (`rocgdb`/`cuda-gdb`), opt-in experimental SLURM UI gating & `sbatch` script generation |
| `e2e/plugins/` | Plugins/snippets, ABI v2.1/lockfile/Lua sandbox, pure-C99 ABI v2.1 host vtables, ABI v2.2 compat/`plugin_lang_api.h`/trust gate, ABI v2.2 `plugin_ide_api.h` 7-hook probe & `lang_pack_template`, Lua `gl.*` 14-namespace API, workspace trust, MCP server |
| `e2e/vcs/` | Split Git dock layout/hygiene and mutating Git workflows on disposable repos |
| `e2e/profiler/` | Caliper flamegraph/timeline/compare reports, Docs/Tutorials/Theme Importer, `tldr` viewer & 3-mode `man`/`tldr` preferences |
| `e2e/config/` | Config autoreload, sessions/resilience, XDG isolation & cache pruning, headless CLI `--batch` SARIF/JUnit/JSON suite |
| `e2e/selenium_atspi/` | Legacy WebDriver/Appium headless Wayland scaffold |

Run all offline unit tests recursively (no display required):

```bash
PYTHONDONTWRITEBYTECODE=1 CI=true python3 -m unittest discover -s e2e -p '*_offline.py' -v
```

## Python Style

All Python modules under `e2e/` follow the [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html):

- **File size cap:** Every `.py` module under `e2e/` targets `<= 700` lines (with a `1,000`-line hard cap) to leave headroom for docstrings, annotations, and regression tests. Split large suites into sibling `*_helpers.py` / `*_fixtures.py` helper modules and non-`test_*` mixin modules (`*_extra_cases.py`) while keeping existing test class names, method names, and re-exports stable.
- **Docstrings:** Include a module docstring on every file and Google-style `Args:` / `Returns:` / `Raises:` docstrings on public helpers.
- **Imports:** One import per line, grouped and alphabetically sorted (`__future__`, stdlib, third-party, local `e2e.*` / `qa.*`), with zero wildcard imports (`from x import *`).
- **Naming:** `module_name`, `ClassName`, `function_name`, `CONSTANT_NAME`, `_internal_helper`.
- **Layout & line length:** Target 80 columns where practical (allowing long URLs, regexes, embedded fixtures, or assertions when wrapping hurts clarity), 2 blank lines around top-level `def`/`class` definitions, no trailing whitespace, and zero Unicode em-dashes (`U+2014`).
- **Type annotations & error handling:** Annotate shared helpers in `e2e/common/` (with `from __future__ import annotations`); avoid mutable default arguments, bare `except:`, and uncommented silent exception swallowing.
- **Zero extra CI dependencies:** Verification relies only on Python stdlib (`py_compile`, `unittest`) and `scripts/validate_repo.sh`. If a host linter such as `ruff` or `pylint` is installed locally, you can optionally run it ad-hoc without adding required pip dependencies.

## 1. Lightweight Native `pyatspi` Smoke Runner (`e2e/pyatspi_smoke.py`)

Uses system `python3-pyatspi` directly with `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1` (no KDE/Wayland C++ build required):

```bash
# Offline unit tests (mocked AT-SPI tree, no display required)
CI=true python3 -m unittest e2e/common/test_pyatspi_smoke.py

# Dry-run prerequisite & binary check (records to qa_results/results.db)
CI=true ./e2e/pyatspi_smoke.py --dry-run

# Live AT-SPI2 smoke run against sibling ../Gridlock/bazel-bin/gridlock
./e2e/pyatspi_smoke.py --timeout 15 --max-depth 6

# Run via QA orchestrator or launch from the Web Dashboard
CI=true bazel run //qa:qa_runner -- --suite pyatspi --dry-run
bazel run //qa:web_dashboard
```

Dumps the accessible widget hierarchy to `qa_results/artifacts/<run_id>/pyatspi_tree.json`, reports `total_nodes` and `unnamed_nodes`, and always terminates the spawned `GridLock` process in `finally`.

## 2. Reusable Native `pyatspi` Driver Harness (`e2e/common/pyatspi_harness.py`)

Provides `GridLockSession` (PID-matched AT-SPI2 launch/teardown with failure tree + log capture), node lookup/polling (`find_first`, `find_all`, `wait_for`), and safe AT-SPI2 interaction/state helpers (`invoke_action`, `set_text`, `set_spin_value`, `get_state_names`, `is_enabled`, `is_checked`):

```bash
# Offline unit tests for the driver harness (mocked AT-SPI nodes, no display required)
CI=true python3 -m unittest -v e2e/common/test_pyatspi_harness.py

# Core 4-suite runner (chrome, docks, tabs, edge cases)
CI=true ./e2e/run_all_gui_tests.py --dry-run
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock ./e2e/run_all_gui_tests.py

# Exhaustive 54-suite runner (also available as --suite pyatspi-exhaustive in qa_runner/web_dashboard)
CI=true ./e2e/run_all_gui_tests.py --mode exhaustive --dry-run
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock ./e2e/run_all_gui_tests.py --mode exhaustive
```

<details>
<summary><strong>Architecture Flow: Exhaustive 54-Suite Runner &amp; Reporting Pipeline</strong></summary>

```mermaid
flowchart TD
    A["qa/qa_runner.py --suite pyatspi-exhaustive"] --> B["e2e/run_all_gui_tests.py --mode exhaustive"]
    B --> C["Emit live progress: [i/54] Running ..."]
    C --> D["Launch GridLockSession (PID-matched AT-SPI2 + isolated --config-dir)"]
    D --> E["Execute 54 Sequential GUI Test Suites"]
    E --> F["Always Stop Session and Terminate Spawned PID in finally"]
    F --> G["Persist Runs, Cases, Logs and Artifacts to qa_results/results.db"]
    G --> H["qa/report_gen.py --format all"]
    H --> I["Publish Offline Reports (HTML, JSON, CSV, MD, JUnit XML, Gnuplot PNG) to ./reports/"]
```

</details>

## 3. Suite-by-Suite Flow Graphs (51 Exhaustive Suites)

Click any suite dropdown below to inspect what it tests step by step.

### Core UI Chrome, Docks, Tabs & Edge Cases

<details>
<summary><strong>1. <code>test_gui_chrome_and_menus.py</code> - Main Toolbar, Address Space Bar, Chrome &amp; Menu Bar</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/chrome/test_gui_chrome_and_menus_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/chrome/test_gui_chrome_and_menus.py
```

```mermaid
flowchart TD
    S["Start GridLockSession (workspace=repo root)"] --> T1["test_01: Verify Main Toolbar controls, Build and Step Into submenus"]
    T1 --> T2["test_02: Toggle SOURCE/DEBUG/BINARY and Record History; type/clear Go to Address"]
    T2 --> T3["test_03: Verify Address Space Navigation (.plt, .text, .rodata, .data, stack)"]
    T3 --> T4["test_04: Verify top-level window chrome buttons enabled"]
    T4 --> T5["test_05: Verify Menu Bar (File..Help) and key submenus"]
    T5 --> E["Restore defaults and cleanly exit GridLock"]
```

</details>

<details>
<summary><strong>2. <code>test_gui_docks.py</code> - Project/Files, Variables, Watch, Breakpoints &amp; Call Stack Docks</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/chrome/test_gui_docks_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/chrome/test_gui_docks.py
```

```mermaid
flowchart TD
    S["Start GridLockSession"] --> D1["Project / Files: Switch Files, Symbols, Strings and filter input"]
    D1 --> D2["Variables: Verify Scope combo, Filter variables and Name/Value/Type columns"]
    D2 --> D3["Watch: Enter and clear Watch expression; verify watchpoint controls"]
    D3 --> D4["Breakpoints: Enter and clear Function breakpoint symbol; verify Breakpoints list"]
    D4 --> D5["Call Stack: Verify Call stack frames table and mode toggle"]
    D5 --> D6["Dock Headers: Verify Pop Out and Close buttons enabled"]
    D6 --> E["Clean teardown"]
```

</details>

<details>
<summary><strong>3. <code>test_gui_tabs_and_views.py</code> - Bottom Category Rail, 15 Bottom Tabs, DISASM &amp; Status Bar</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/chrome/test_gui_tabs_and_views_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/chrome/test_gui_tabs_and_views.py
```

```mermaid
flowchart TD
    S["Start GridLockSession"] --> C1["Verify 7 Bottom Category Toggles (Build, Debug, MPI, Threading, Terminal, Git, Docs)"]
    C1 --> C2["Verify all 15 Bottom Tabs, Scroll Left/Right and Pop Out"]
    C2 --> C3["select_bottom_tab with QTabBar scroll/category retry: Build -> GDB Console -> Memory View -> Terminal -> Git"]
    C3 --> C4["Restore initial bottom tab"]
    C4 --> C5["Verify DISASM controls; toggle and restore CFG (Space) and Decompile"]
    C5 --> C6["Verify Status Bar (ARCH/MPI RANK telemetry, Errors/Warnings, GIT branch)"]
```

</details>

<details>
<summary><strong>4. <code>test_gui_edge_cases.py</code> - Invalid Inputs, Rapid Switching &amp; Dual-Window PID Isolation</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_edge_cases_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_edge_cases.py
```

```mermaid
flowchart TD
    S["Start GridLockSession"] --> E1["Submit empty Watch, nonexistent breakpoint symbol and invalid 0xdeadbeef_invalid address"]
    E1 --> E2["Assert main window remains responsive (no crash/hang)"]
    E2 --> E3["Rapidly cycle SOURCE -> DEBUG -> BINARY -> SOURCE and 5 bottom tabs"]
    E3 --> E4["Launch Session A + Session B simultaneously"]
    E4 --> E5["Assert pid_A != pid_B and each AT-SPI frame matches its own PID"]
    E5 --> E6["Close Session B; assert Session A still responsive; close Session A"]
```

</details>

### Real Debugging, Polyglot Binaries & HPC Workflows

<details>
<summary><strong>5. <code>test_gui_hpc_execution.py</code> - Live OpenMP &amp; 2-Rank MPI Breakpoints, Stepping, DISASM &amp; Registers</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_hpc_execution_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_hpc_execution.py
```

```mermaid
flowchart TD
    S["Verify Main Toolbar target combo lists OpenMP and MPI fixtures"] --> OMP["Copy hpc_c_omp_parallel to temp ws + isolated --config-dir"]
    OMP --> OMP2["Set MPI Rank Count=1; add bp 'main'; Run until paused"]
    OMP2 --> OMP3["Verify Registers (0x..), DISASM address, Call Stack 'main'"]
    OMP3 --> OMP4["Step Over, Step Instruction (stepi), Step Over Instruction (nexti) and Stop Session"]
    OMP4 --> MPI["Copy hpc_c_mpi_halo (--ranks 2) to temp ws + isolated --config-dir"]
    MPI --> MPI2["Add bp 'main'; Run until paused; verify Watch and Merged Call Stack"]
    MPI2 --> MPI3["Continue and verify Program Output / clean Stop Session in finally"]
```

</details>

<details>
<summary><strong>6. <code>test_gui_polyglot_matrix.py</code> - 7-Language Debug Matrix (C, C++, Fortran, ASM, Odin, Zig, Rust)</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_polyglot_matrix_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_polyglot_matrix.py
```

```mermaid
flowchart TD
    S["Discover compiled ELF demos across build/bin/ and rust/target/debug/"] --> L["For each language family (C, C++, Fortran, ASM, Odin, Zig, Rust)"]
    L --> C["Copy binary to isolated temp ws + --config-dir"]
    C --> BP["Add entry breakpoint (main / MAIN__ / language entry) and click Run"]
    BP --> V["Wait paused; assert DISASM 0x.. address, Registers 0x.. and Call Stack non-empty"]
    V --> ST["Execute Step Over and Stop Session cleanly in finally"]
    ST --> R["Print per-language summary table"]
```

</details>

<details>
<summary><strong>7. <code>test_gui_backend_and_matrix.py</code> - Runtime Matrix (<code>build/matrix/</code>) &amp; GDB/MI vs LLDB-DAP Parity</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_backend_and_matrix_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_backend_and_matrix.py
```

```mermaid
flowchart TD
    S["Discover built build/matrix/* profiles (OpenMP + Open MPI UCX/OFI/PMIx)"] --> M["For each available profile (use --ranks 2 for MPI)"]
    M --> M2["Add bp 'main', Run until paused, verify DISASM and Registers, Stop Session"]
    M2 --> M3["Verify zero leaked mpirun/orted/prted/gdb processes"]
    M3 --> P1["Run baseline c17_demo parity check on GDB/MI backend"]
    P1 --> P2{"lldb-dap / lldb-vscode on PATH?"}
    P2 -- "Yes" --> P3["Run identical c17_demo parity check on LLDB-DAP and print comparison table"]
    P2 -- "No" --> P4["Record explicit SKIP for LLDB-DAP parity"]
```

</details>

<details>
<summary><strong>8. <code>test_gui_hpc_tools_and_patching.py</code> - Memory View, Evaluator, Rank Diff, Patch Safety &amp; MI Trace Export</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_hpc_tools_and_patching_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_hpc_tools_and_patching.py
```

```mermaid
flowchart TD
    S["Launch temp hpc_c_mpi_halo (--ranks 2, --export-mi-trace tmp/trace.log)"] --> P["Add bp 'main'; Run until paused"]
    P --> T1["Inspect Memory View (argc addr), Evaluator (1 + 2), MPI Diagnostics, OpenMP Inspector and OS Threads Locks"]
    T1 --> T2["Open Tools -> Compare Ranks in Memory...; inspect and dismiss"]
    T2 --> T3["Verify DISASM Revert All Patches disabled when unpatched"]
    T3 --> T4["Stop Session and clean File -> Exit to flush sanitized MI trace"]
    T4 --> T5["Verify exported MI trace non-empty and contains zero user home path leaks"]
```

</details>

<details>
<summary><strong>9. <code>test_gui_execution_center.py</code> - Deep Walkthrough of Execution Control Center (15 Sections + Paused MPI)</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_execution_center_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_execution_center.py
```

```mermaid
flowchart TD
    S["Launch temp hpc_c_mpi_halo (--ranks 2, isolated --config-dir)"] --> O1["Open Debug -> Execution Control Center..."]
    O1 --> T1["Cycle all 6 Inspector page tabs (General..Timing Metrics)"]
    T1 --> S1["Cycle all 15 sidebar sections (Breakpoints..Defaults)"]
    S1 --> E1["Exercise safe showing text/spin/checkbox controls; skip destructive/modal buttons with logged reasons"]
    E1 --> CL["Close Execution Control Center"]
    CL --> P1["Add bp 'main'; Run until paused on 2-rank MPI"]
    P1 --> O2["Re-open ECC; verify Breakpoints table shows 'main' and Execution Scope combos enabled"]
    O2 --> END["Close ECC, Stop Session and audit zero leaked child PIDs"]
```

</details>

<details>
<summary><strong>10. <code>test_gui_catchpoints_and_timepoints.py</code> - Signals &amp; Catchpoints, Process Checkpoints &amp; ECC Timepoints</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_catchpoints_and_timepoints_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_catchpoints_and_timepoints.py
```

```mermaid
flowchart TD
    S["Launch temp c17_demo; add bp 'main'; Run until paused"] --> SC["Open Debug -> Signals and Catchpoints..."]
    SC --> SC1["Verify SIGUSR1 in Signal Disposition Matrix and test valid/invalid filters"]
    SC1 --> SC2["Switch to Catchpoints tab; click Add C++ Catchpoint; assert 'C++ throw' row appears"]
    SC2 --> SC3["Toggle/restore mmap syscall checkbox; test invalid syscall input safely"]
    SC3 --> PC["Open Debug -> Process Checkpoints...; verify Create CoW Checkpoint enabled while paused and invoke"]
    PC --> CP["Inspect Command Palette for timepoint/tracepoint/checkpoint (explicit SKIP if absent)"]
    CP --> ECC["Open Execution Control Center -> Timepoints, Tracepoints and Checkpoints sections"]
    ECC --> END["Stop Session and audit zero leaked child PIDs"]
```

</details>

### Search, Editor/LSP, Plugins, Git/VCS, Dialogs & Sessions

<details>
<summary><strong>11. <code>test_gui_search_and_palette.py</code> - Find in Files (Literal/Regex/No-Match) &amp; Command Palette Coverage</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/editor/test_gui_search_and_palette_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/editor/test_gui_search_and_palette.py
```

```mermaid
flowchart TD
    S["Start GridLockSession (workspace=repo root)"] --> F1["select_bottom_tab('Find in Files') and wait until query_edit/Find/tree are showing"]
    F1 --> F2["Ensure Match Case, Whole Word and Regex unchecked; commit and submit 'MPI_Init'"]
    F2 --> F3["Assert non-zero MPI_Init matches in results tree"]
    F3 --> F4["Enable Regex; submit 'int\\s+main'; assert matches; restore Regex"]
    F4 --> F5["Submit unique no-match query; assert 0 results; clear query"]
    F5 --> P1["Open View -> Command Palette...; capture all 195+ commands"]
    P1 --> P2["Filter by 'Breakpoint'; assert 'View: Breakpoints'; restore full list"]
    P2 --> P3["Classify and exercise all safe commands (skip destructive); dismiss dialogs cleanly"]
```

</details>

<details>
<summary><strong>12. <code>test_gui_lsp_and_editor.py</code> - clangd LSP Diagnostics, Editor Navigation, Formatting &amp; View Toggles</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/editor/test_gui_lsp_and_editor_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/editor/test_gui_lsp_and_editor.py
```

```mermaid
flowchart TD
    S["Launch GridLock against testbed workspace"] --> L1["Open c/c17/diagnostics_demo.c and refactor/warnings_sample.cpp"]
    L1 --> L2["Wait for clangd diagnostics in Code Diagnostics tab / status bar count"]
    L2 --> N1["Exercise Edit -> Go to Line... (valid 5 and out-of-range 99999), Find in View and Go to Definition"]
    N1 --> V1["Toggle and restore LSP Inlay Hints, Sticky Scope Headers and Inline Rank Value Lenses"]
    V1 --> E1["Open disposable /tmp copy; exercise Toggle Comment, Format Document, Undo and Redo without saving over repo"]
```

</details>

<details>
<summary><strong>13. <code>test_gui_plugins_and_snippets.py</code> - Isolated Lua <code>init.lua</code> Reload, Malformed Lua Resilience &amp; Snippets UI</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/plugins/test_gui_plugins_and_snippets_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/plugins/test_gui_plugins_and_snippets.py
```

```mermaid
flowchart TD
    S["Create temp workspace with valid init.lua + isolated --config-dir"] --> R1["Launch GridLock; invoke Tools -> Reload init.lua"]
    R1 --> P1["Inspect Tools -> Plugins submenu and Plugin Reports dock"]
    P1 --> B1["Write syntactically malformed Lua to temp init.lua and reload"]
    B1 --> B2["Assert GridLock logs error cleanly without crashing or freezing"]
    B2 --> R2["Restore valid init.lua and reload again"]
    R2 --> SN["Open Edit -> Preferences... -> Snippets UI; inspect controls and dismiss cleanly"]
```

</details>

<details>
<summary><strong>14. <code>test_gui_git_vcs.py</code> - Disposable Temp Git Repo, Git Dock Sub-Views &amp; Safe VCS Dialogs</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/vcs/test_gui_git_vcs_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/vcs/test_gui_git_vcs.py
```

```mermaid
flowchart TD
    S["Create disposable temp Git repo with commit + unstaged edit"] --> SB["Verify Status Bar shows GIT branch"]
    SB --> D1["Open VCS -> Git Dock and cycle Staging, Branches, History, Notes and Worktrees sub-views"]
    D1 --> D2["Open and inspect Config and Aliases, Clean Preview (read-only), GC/Fsck and Add Note dialogs"]
    D2 --> D3["Verify Git plumbing/status controls stay responsive; dismiss all dialogs cleanly"]
```

</details>

<details>
<summary><strong>15. <code>test_gui_all_dialogs.py</code> - Full 17-Dialog Menu Audit &amp; Per-Dialog Control Check</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/chrome/test_gui_all_dialogs_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/chrome/test_gui_all_dialogs.py
```

```mermaid
flowchart TD
    S["Start GridLockSession (isolated --config-dir)"] --> L["Iterate across all 17 menu-launched dialogs (File, Edit, View, Debug, Tools, Help)"]
    L --> O["Open dialog via helper subprocess and wait visible"]
    O --> A["Audit interactive control counts (text, checkbox, combo, spin, button, tabs)"]
    A --> X["Safely exercise harmless inputs (e.g. Calculator 0x10 + 16) and Preference tabs"]
    X --> C["Dismiss via Cancel/Close/OK and verify zero orphan windows"]
```

</details>

<details>
<summary><strong>16. <code>test_gui_sessions_and_resilience.py</code> - Session Snapshots, Layout Recovery &amp; Negative Error Paths</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/config/test_gui_sessions_and_resilience_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/config/test_gui_sessions_and_resilience.py
```

```mermaid
flowchart TD
    S["Phase A: Isolated temp ws + --config-dir; add bp 'main' and watch 'argc'"] --> SV["Save Session As... and File -> Session Snapshots -> Save Named Snapshot..."]
    SV --> LY["Toggle ZEN Editing Mode (on/off), Redock All Floating Panels and Reset Default Layout"]
    LY --> RL["Phase B: Relaunch with --session e2e_snap; verify zero modal hangs and Recent Sessions"]
    RL --> N1["Negative 1: Missing target binary exits non-zero cleanly (no segfault)"]
    N1 --> N2["Negative 2: Corrupt settings.toml recovers cleanly without crash"]
    N2 --> N3["Negative 3: Empty temp workspace loads cleanly; zero leaked child PIDs"]
```

</details>

### Visual, OCR, Theme & Caliper Profiler Audits

<details>
<summary><strong>17. <code>test_gui_resolutions_and_ocr.py</code> - Multi-Resolution Geometry, Per-Dock Matrix &amp; Multi-Tab OCR Sweep</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/chrome/test_gui_resolutions_and_ocr_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/chrome/test_gui_resolutions_and_ocr.py
```

```mermaid
flowchart TD
    S["Test 1: Resize 1280x720 -> 1440x900 -> 1920x1080 -> 2560x1440 (XCB + xdotool)"] --> G1["Audit zero-size and out-of-frame clipped interactive widgets + Tesseract OCR anchors"]
    G1 --> D1["Test 2: Switch to DEBUG perspective; measure all 9 docks + Central Editor/DISASM across all 4 resolutions"]
    D1 --> D2["Classify OK / SQUOOSHED / HIDDEN / CLIPPED; save dock_layout_matrix.json"]
    D2 --> T1["Test 3: Sweep GDB Console, Memory View, Find in Files and Terminal at 1920x1080"]
    T1 --> T2["On Terminal: wait_for_terminal_loaded (6.0s timeout) to catch blank PTY/fallback shells"]
    T2 --> T3["Capture tab_*.png and verify Tesseract OCR legibility"]
```

</details>

<details>
<summary><strong>18. <code>test_gui_themes.py</code> - 21-Theme Sweep with QSS Verification, Contrast Stats &amp; OCR Legibility</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/chrome/test_gui_themes_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/chrome/test_gui_themes.py
```

```mermaid
flowchart TD
    S["Open Edit -> Preferences... and dynamically enumerate all 21 GridLock themes"] --> L["For each discovered theme"]
    L --> C["Write theme_id into isolated temp --config-dir and workspace.toml; launch GridLock (1440x900)"]
    C --> Q["Verify compiled acss/theme_id-*.qss loaded and core AT-SPI chrome visible"]
    Q --> P["Capture theme_slug.png; check grayscale luminance stddev (flag blank/flat screenshots)"]
    P --> O["Run Tesseract OCR; assert all 5 UI anchors (File, Edit, View, Debug, ARCH/GIT/IDLE) legible"]
    O --> R["Print 21-theme summary table"]
```

</details>

<details>
<summary><strong>19. <code>test_gui_caliper_reports.py</code> - Caliper Table, Flamegraph/Icicle, Swimlane Timeline, Run Compare &amp; Resilience</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/profiler/test_gui_caliper_reports_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/profiler/test_gui_caliper_reports.py
```

```mermaid
flowchart TD
    S["Generate synthetic baseline_run.cali, regression_run.cali and malformed_sample.cali in temp dir"] --> L1["Load baseline_run.cali via Tools -> Open Caliper Report (.cali)..."]
    L1 --> TB["Verify Caliper Report Table cells (mpi_halo_exchange, compute_stencil, timings) + OCR"]
    TB --> FG["Open Timeline and Flamegraph sub-tab; pop out window (1400x720); verify Total Time metadata"]
    FG --> TL["Switch to Timeline mode; verify multi-rank swimlanes (Rank 0 / Rank 1) + OCR"]
    TL --> CM["Click Add Compare... to load regression_run.cali; wait for Color by Delta enabled"]
    CM --> CV["Switch to Compare mode; assert delta percentages (+120.7%, +14.6%, +34.5%) + OCR"]
    CV --> DL["Switch to Flamegraph + Color by Delta + Icicle + Fit; verify red delta bars + OCR"]
    DL --> MF["Load malformed_sample.cali; assert zero crash, zero modal hang and responsive UI"]
```

</details>

<details>
<summary><strong>20. <code>test_gui_config_autoreload.py</code> - Global/Workspace Config Launch, Seeding &amp; TOML Autoreload</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/config/test_gui_config_autoreload_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/config/test_gui_config_autoreload.py
```

```mermaid
flowchart TD
    S["Start GridLockSession with empty isolated --config-dir and temp workspace"] --> E1["Verify File menu, Command Palette and Preferences config open actions"]
    E1 --> SD["Trigger Open Global Config and Open Workspace Config; assert template seeding and editor tabs"]
    SD --> R1["Atomic save valid TOML edit to config.toml; wait for 'Reloaded config.toml' status notice"]
    R1 --> B1["Atomic save malformed TOML ([broken = {{{); assert non-blocking error notice, no crash and file preserved"]
    B1 --> RC["Atomic restore valid TOML; wait for 'Reloaded config.toml' recovery"]
    RC --> P1["Save via Edit -> Preferences... OK; assert zero reload error loop and responsive UI"]
```

</details>

<details>
<summary><strong>21. <code>test_gui_modal_and_multicursor.py</code> - Vim Modal, Which-Key, Emacs Chords &amp; Multi-Cursor Atomic Undo</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/editor/test_gui_modal_and_multicursor_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/editor/test_gui_modal_and_multicursor.py
```

```mermaid
flowchart TD
    S["Phase 1: Isolated config.toml (vim_mode=true, leader_key=Space, which_key_delay_ms=150)"] --> WK["Press Space in NORMAL mode; assert Which-Key popup renders and dismisses on Escape"]
    WK --> V1["Vim i -> type VIM_ -> Escape; save and verify buffer; test j/w/x/dd, u undo and Ctrl+R redo"]
    V1 --> EM["Phase 2: Isolated config.toml (emacs_mode=true); test Ctrl+E, Ctrl+A, Ctrl+K kill and Ctrl+Y yank"]
    EM --> MC["Phase 3: Multi-line file in default mode; select 3 occurrences via Ctrl+D and replace with BAR_EDIT"]
    MC --> UN["Verify 3/3 lines updated, single Undo reverts all 3 atomically and single Redo reapplies all 3"]
```

</details>

<details>
<summary><strong>22. <code>test_gui_treesitter_polyglot.py</code> - Tree-sitter Polyglot Highlighting, AST Outline, Folding &amp; Live Config Toggles</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/editor/test_gui_treesitter_polyglot_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/editor/test_gui_treesitter_polyglot.py
```

```mermaid
flowchart TD
    D["Discover & copy C, C++, Fortran, ASM, Odin, Zig, Rust & data_doc sources + Markdown injection sample"] --> O["Open each source in isolated GridLockSession"]
    O --> HL["Verify multi-color syntax highlighting (editor RGB color diversity) + rainbow brackets"]
    HL --> AST["Query Command Palette '@' AST Outline symbols & verify populated entries"]
    AST --> FD["Run Editor: Fold All and Editor: Unfold All; assert responsive UI"]
    FD --> TG["Atomic TOML writes: disable [treesitter.languages.c], toggle on_missing_grammar plain/fallback"]
    TG --> SZ["Set max_file_size_kb=16, open synthetic 36 KB C file & assert zero hang"]
```

</details>

<details>
<summary><strong>23. <code>test_gui_explorer_and_editor_safety.py</code> - Explorer CRUD, Dirty-Tab Safety, Splits &amp; PieceTable 100k-Line File</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/editor/test_gui_explorer_and_editor_safety_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/editor/test_gui_explorer_and_editor_safety.py
```

```mermaid
flowchart TD
    C["Phase 1: Explorer CRUD (context menu create/rename/delete file & folder)"] --> D["Verify exact disk state & tree refresh"]
    D --> DT["Phase 2: Dirty-Tab Safety (edit -> dirty badge -> Close -> Cancel / Discard / Save)"]
    DT --> EX["External atomic disk overwrite -> verify clean reload & zero crash"]
    EX --> SP["Phase 3: Split Editor Right/Down/Close + Navigate Back (<) & Forward (>)"]
    SP --> LG["Open 5.6 MB / 100k-line file -> Go to Line 99995 -> edit & save -> verify sentinels"]
```

</details>

<details>
<summary><strong>24. <code>test_gui_search_everywhere.py</code> - Toolbar Search Everywhere (Files, Symbols, Actions &amp; Size Presets)</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/editor/test_gui_search_everywhere_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/editor/test_gui_search_everywhere.py
```

```mermaid
flowchart TD
    T["Click Main Toolbar 'Search Everywhere' button"] --> F["Query 'se_probe_alpha.c' -> press Return -> assert editor tab opens"]
    F --> S["Reopen popup -> query '@unique_gridlock_se_fn' -> jump cleanly"]
    S --> A["Reopen popup -> query '>Breakpoints' -> verify action hit"]
    A --> NM["Test empty & no-match queries -> dismiss via Escape"]
    NM --> SZ["Compare [ui] search_popup_size 'small' vs 'xlarge' bounds -> assert scaling & in-frame containment"]
```

</details>

<details>
<summary><strong>25. <code>test_gui_lsp_full.py</code> - Full LSP Suite (Completion, Hover, Rename, References, Format-on-Save &amp; Crash Recovery)</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/editor/test_gui_lsp_full_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/editor/test_gui_lsp_full.py
```

```mermaid
flowchart TD
    S1["Phase 1: Isolated C workspace + compile_commands.json"] --> A1["Verify clangd spawns; check @ symbols, / references, Ctrl+Space completion, Signature Help & Alt+Enter actions"]
    A1 --> S2["Phase 2: Refactor -> Rename Symbol... -> Apply preview -> verify 0 stray occurrences on disk"]
    S2 --> FM["Save unformatted C file with format_on_save=true -> verify disk formatting normalized"]
    FM --> OPT["Phase 3: Auto-detect rust-analyzer, zls, ols -> smoke-check installed or explicitly SKIP missing"]
    OPT --> CR["Phase 4: SIGKILL child clangd -> assert new PID restarts cleanly; test nonexistent clangd_path fallback"]
```

</details>

<details>
<summary><strong>26. <code>test_gui_workspace_trust.py</code> - Workspace Plugin SHA-256 Trust Gate &amp; Config-Dir Precedence</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/plugins/test_gui_workspace_trust_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/plugins/test_gui_workspace_trust.py
```

```mermaid
flowchart TD
    B["Compile harmless ELF constructor probe .gridlock/plugins/libtrust_probe.so in temp workspace"] --> U["Untrusted launch (empty trust table) -> assert ELF ctor blocked (0 sentinel)"]
    U --> M["SHA-256 mismatch launch -> assert tampered digest blocked (0 sentinel)"]
    M --> T["Trusted launch (canonical path + exact SHA-256 in [plugins.trusted_workspace_binaries]) -> assert sentinel written"]
    T --> P["Config-dir precedence sweep: --config-dir (small) > GRIDLOCK_CONFIG_DIR (medium) > GRIDLOCK_TEST_CONFIG_DIR (xlarge)"]
```

</details>

<details>
<summary><strong>27. <code>test_gui_polyglot_parallel.py</code> - Odin, Zig &amp; Rust Multi-Threading + Top-Toolbar <code>np</code> MPI Linkage</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_polyglot_parallel_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_polyglot_parallel.py
```

```mermaid
flowchart TD
    T["Threaded (Odin, Zig, Rust): Launch without --ranks, set toolbar np=1"] --> BP["Break at threads_inspect_checkpoint (2 barrier-held workers)"]
    BP --> TH["Assert DISASM 0x.., Registers, >=3 live threads in Call Stack Thread combo, Step Over & THREADS_DONE"]
    TH --> M1["MPI (Odin, Zig, Rust): Launch without --ranks, set toolbar MPI Rank Count=2 via AT-SPI2"]
    M1 --> R1["Break at mpi_inspect_checkpoint -> verify Merged Call Stack ranks 0..1 & POLY_MPI size=2 sum=3"]
    R1 --> M2["Dynamically change toolbar np=2 -> 3 in same session -> re-run -> verify POLY_MPI size=3 sum=6 & 0 orphans"]
```

</details>

<details>
<summary><strong>28. <code>test_gui_plugin_abi_and_lockfile.py</code> - Native Plugin ABI v2.0, Lua Sandbox/Watchdog &amp; Lockfile Lifecycle</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/plugins/test_gui_plugin_abi_and_lockfile_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/plugins/test_gui_plugin_abi_and_lockfile.py
```

```mermaid
flowchart TD
    D["Auto-discover native .so plugins (libgridlock_lua.so, stl_inspector, tetris)"] --> L["Load built .so in isolated --config-dir/plugins -> verify 'Loaded' in Manage Plugins UI (SKIP unbuilt)"]
    L --> ABI["Compile C99 ABI v1.0 descriptor mismatch + legacy symbol .so probes -> verify 'ABI Rejected' without crash"]
    ABI --> LUA["Run untrusted .gridlock/init.lua sandbox escape (os.execute/io.popen) & infinite-loop watchdog -> assert responsive & 0 sentinel"]
    LUA --> LF["Validate plugins.toml & plugins-lock.toml SHA-256 -> disable org.gridlock.lua -> verify disabled_ids persisted & clean unload"]
```

</details>

<details>
<summary><strong>29. <code>test_gui_git_workflows.py</code> - Mutating Git/VCS Workflows on Disposable Temp Repos</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/vcs/test_gui_git_workflows_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/vcs/test_gui_git_workflows.py
```

```mermaid
flowchart TD
    S["Disposable git init repo -> modify app.c"] --> H["Stage/Unstage Hunk & File -> verify git diff --cached + Diff hunk preview"]
    H --> D["Discard via Plumbing Inspector (restore app.c) -> verify clean git status --porcelain"]
    D --> C["Commit & Amend -> verify git log -1 & new HEAD SHA + toggle Show/Hide Git Blame"]
    C --> B["Branches tab: create feat/e2e-tmp -> switch main -> delete feat/e2e-tmp"]
    B --> W["Stash Push/Pop & Worktree Add/Remove -> verify git stash list & git worktree list"]
    W --> M["Seed 2-branch merge conflict -> Resolve Conflict UI (Accept All Ours + Mark Resolved & Stage)"]
    M --> R["Non-git dir & corrupt .git/HEAD -> open Git Dock -> assert responsive & 0 crashes"]
```

</details>

<details>
<summary><strong>30. <code>test_gui_attach_core_and_remote.py</code> - Attach PID, Core Dump, Sidecar Dir, Remote Launch Configs &amp; Build Output Jump</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_attach_core_and_remote_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_attach_core_and_remote.py
```

```mermaid
flowchart TD
    A["Spawn harmless sleep child -> open AttachProcessDialog"] --> F["Filter exact child PID in /proc tree + check Remote Target tab + reap PID in finally"]
    F --> C["Test --core invalid & missing core dump resilience + sidecar directory source_map & file open"]
    C --> L["Run / Debug Configurations -> Add & Save [[launch_config]] to .gridlock/settings.toml -> verify Cancel safety"]
    L --> I["Check build/matrix/ for Intel MPI (verify clean hydra/shm or SKIP explicitly)"]
    I --> B["Trigger CMake compile error on broken_demo.c:8 -> double-click Build Output row -> assert editor opens at line 8"]
```

</details>

<details>
<summary><strong>31. <code>test_gui_debugger_edge_cases.py</code> - Conditional BP, Hardware Watchpoints, DifferentialGrid, Reverse Step, Bulk BP &amp; GDB Crash Recovery</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_debugger_edge_cases_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_debugger_edge_cases.py
```

```mermaid
flowchart TD
    C["c17_demo: Conditional BP (step==3) + dprintf logpoint"] --> S["Step Into hash_double_array & Step Out -> verify IP progression"]
    S --> W["Hardware write watchpoint on watched_counter -> pause on mutation 6 -> 10"]
    W --> D["hpc_c_mpi_halo (--ranks 2): Watch 'rank' in DifferentialGrid -> verify divergent 0 vs 1 & auto_focus_stopped_rank"]
    D --> R["Enable Record Execution History -> Step Over -> Back reverse-step (or explicit SKIP if CPU unsupported)"]
    R --> B["Source 250 bulk breakpoints -> verify UI responsive -> delete all cleanly"]
    B --> K["SIGKILL child gdb mid-session -> assert GridLock alive -> restart fresh gdb session at main"]
```

</details>

<details>
<summary><strong>32. <code>test_gui_docs_tutorial_and_theme_import.py</code> - Docs/Docsets, Interactive Tutorials, About Metadata &amp; Custom Theme Import</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/profiler/test_gui_docs_tutorial_and_theme_import_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/profiler/test_gui_docs_tutorial_and_theme_import.py
```

```mermaid
flowchart TD
    D["Toggle bottom Docs category -> select Reference Manual tab"] --> DS["Exercise docset search/filter + empty-docset resilience"]
    DS --> T["Open Help -> Interactive Tutorials -> step catalog entries & verify preview -> Cancel"]
    T --> A["Open Help -> About GridLock -> verify GridLock name, version & license metadata"]
    A --> TH["Seed converted VS Code theme + malformed JSON/TOML in isolated themes/ -> verify E2E VSCode Midnight in Preferences & zero crash"]
```

</details>

<details>
<summary><strong>33. <code>test_gui_a11y_wayland_and_cli.py</code> - Keyboard/A11y Unnamed-Node Gate, Wayland/HiDPI, <code>reduced_motion</code> &amp; CLI Matrix</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/chrome/test_gui_a11y_wayland_and_cli_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/chrome/test_gui_a11y_wayland_and_cli.py
```

```mermaid
flowchart TD
    A["Audit showing interactive AT-SPI2 unnamed-node ceiling (main window + Preferences)"] --> K["Cycle Tab / Shift+Tab / Escape in Preferences -> verify zero focus traps"]
    K --> W["Launch under QT_QPA_PLATFORM=wayland + [appearance] reduced_motion=true -> assert frame geometry"]
    W --> H["Sweep QT_SCALE_FACTOR=1.5 & 2.0 -> assert positive bounds & responsive chrome"]
    H --> C["Verify CLI matrix: --help, --version, unknown flag rc!=0, --headless --snapshot PNG & positional file/dir args"]
    C --> P["Check optional GRIDLOCK_APPIMAGE / GRIDLOCK_DEB_BIN smoke (or explicit SKIP)"]
```

</details>

<details>
<summary><strong>34. <code>test_gui_xdg_and_cache_pruning.py</code> - XDG State/Cache Separation, Stale Cache Pruning &amp; Zero <code>~/.config</code> Leaks</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/config/test_gui_xdg_and_cache_pruning_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/config/test_gui_xdg_and_cache_pruning.py
```

```mermaid
flowchart TD
    S["Snapshot real ~/.config/ top-level entries"] --> X["Set isolated temp XDG_CONFIG_HOME, XDG_STATE_HOME & XDG_CACHE_HOME"]
    X --> P["Seed stale versioned .qss & duplicate .colorscheme hash files in $XDG_CACHE_HOME/gridlock/"]
    P --> R["Launch GridLock -> debug c17_demo & run GDB cmd -> close via File -> Exit"]
    R --> A["Audit $XDG_STATE_HOME/gridlock/ (state.toml, gdb_history) & $XDG_CACHE_HOME/gridlock/ (acss, clangd_xdg)"]
    A --> L["Verify stale .qss pruned & assert 0 newly leaked entries under real ~/.config/"]
```

</details>

<details>
<summary><strong>35. <code>test_gui_mcp_server.py</code> - Headless <code>--mcp-stdio</code> JSON-RPC 2.0 &amp; Loopback SSE Anti-DNS-Rebinding</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/plugins/test_gui_mcp_server_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/plugins/test_gui_mcp_server.py
```

```mermaid
flowchart TD
    S["Spawn headless gridlock --mcp-stdio (ReadOnly)"] --> I["initialize (2025-03-26) + tools/list (11 tools) + resources/list & read (4 gridlock:// URIs)"]
    I --> RO["Assert ReadOnly rejects set_breakpoint, remove_breakpoint, step_execution & mutating eval (-32003)"]
    RO --> RW["Relaunch --mcp-stdio --mcp-allow-write on c17_demo -> verify write tools succeed & 0 orphan PIDs"]
    RW --> G["Launch GUI -> toggle Tools -> Enable Localhost MCP Server (127.0.0.1 SSE)"]
    G --> H["GET 127.0.0.1:7331 /health & /discover + POST /message -> HTTP 200"]
    H --> D["Spoof Host: evil.example & Origin: http://evil.example -> assert HTTP 403"]
    D --> C["Toggle MCP server off -> verify port 7331 closed & 0 orphan PIDs"]
```

</details>

<details>
<summary><strong>36. <code>test_gui_c99_plugin_abi_v21.py</code> - Pure-C99 ABI v2.1 Host Vtables, <code>libsparse_matrix_viz.so</code> &amp; C++23 PluginInstaller</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/plugins/test_gui_c99_plugin_abi_v21_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/plugins/test_gui_c99_plugin_abi_v21.py
```

```mermaid
flowchart TD
    C["Compile pure-C99 (-std=c99 -Wall -Wextra -Werror) ABI v2.1 probe + --verify-plugin [PASS]"] --> L["Load probe -> exercise all 9 host vtables (core, buf, keymap, autocmd, dbg, ui, marks_regs, diag, mcp)"]
    L --> H["Trigger theme reload, live c17_demo debug stop/end & plugin reload -> verify all 5 lifecycle hooks"]
    H --> T["Record F-019 5 nullptr dbg slots & F-023 ABI contract observations without crashing"]
    T --> S["Load libsparse_matrix_viz.so -> run Matrix Viz command -> verify Sparse Matrix Summary virtual buffer"]
    S --> CPP["Compile single-file C++23 plugin from file:// repo via PluginInstaller Sync -> verify lockfile & Loaded"]
```

</details>

<details>
<summary><strong>37. <code>test_gui_lua_gl_api.py</code> - Lua <code>gl.*</code> 14-Namespace API, Discovery, <code>require()</code> &amp; Reload Cleanup</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/plugins/test_gui_lua_gl_api_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/plugins/test_gui_lua_gl_api.py
```

```mermaid
flowchart TD
    L["Copy libgridlock_lua.so + mpi_workflow_lua/init.lua into isolated --config-dir/plugins"] --> P["Run self-verifying Lua probe across all 14 gl.* namespaces (103 APIs) + aliases (core, mpi, ui.panes)"]
    P --> UI["Assert deferred timer, LUA-GL-14 status segment, MPI Overview tab & zero missing APIs"]
    UI --> D["Verify all 4 init discovery paths (cfg/init.lua, cfg/plugins/*/init.lua, ws/.gridlock/init.lua, ws/.gridlock/plugins/*/init.lua) + offline require()"]
    D --> R["Invoke lua.reload_init ('Reload Lua Configuration') twice -> assert exact 1x menu item, 1x command, 1x status segment (zero duplicates)"]
```

</details>

<details>
<summary><strong>38. <code>test_gui_make_autotools.py</code> - GNU Make &amp; Autotools Static Parse, Recursive Build Jump &amp; Persistence</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/build/test_gui_make_autotools_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/build/test_gui_make_autotools.py
```

```mermaid
flowchart TD
    U["Untrusted PlainMake workspace -> open Tools -> Make & Autotools Project..."] --> S["Verify static Makefile parser populates targets while introspect/build are disabled and 0 sentinel created"]
    S --> T["Trusted PlainMake -> persist [make_autotools] in .gridlock/settings.toml & run make -rRp -n introspection"]
    T --> B["Run recursive make -w -> Entering directory sub/broken.c:5 diagnostic -> click row -> editor jumps to sub/broken.c:5"]
    B --> A["Trusted Autotools -> verify Mode: Autotools (Unconfigured) + configure_args persistence; run autoreconf/configure & bear/compiledb or SKIP explicitly"]
```

</details>

<details>
<summary><strong>39. <code>test_gui_build_systems_and_wizard.py</code> - Meson, CMake, Single-File C/ASM, Build Profiles, ProjectWizard &amp; Launch Options Popover</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/build/test_gui_build_systems_and_wizard_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/build/test_gui_build_systems_and_wizard.py
```

```mermaid
flowchart TD
    M["Disposable Meson project (meson.build + main.c)"] --> MC["Build -> Clean (binary removed) -> Release Reconfigure -> Rebuild"]
    MC --> CM["Disposable CMake project -> Build -> Clean Target -> Rebuild Target -> Release Reconfigure (CMakeCache.txt)"]
    CM --> SF["Standalone single-file solo_c.c & _start solo_asm.s (-nostartfiles) -> verify runnable ELF binaries"]
    SF --> BP["Switch Build Profiles (Debug / Release / Sanitizers / FP-Trap) -> verify compiler flags in Build log"]
    BP --> PW["File -> New Project... (ProjectWizard) -> scaffold CMake project in temp dir -> compile via Tools -> Build Target"]
    PW --> LP["Toolbar Config popover (#toolbarLaunchOptionsBtn) -> set --args, CWD, Stop at main() -> pause at main() -> Continue -> verify exact argv & CWD"]
```

</details>

<details>
<summary><strong>40. <code>test_gui_mpi_diagnostics.py</code> - PMPI Sidecar, 6 MpiDiagnosticsWidget Subviews, DifferentialGrid &amp; ServerRackView/Cartesian Topology</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_mpi_diagnostics_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_mpi_diagnostics.py
```

```mermaid
flowchart TD
    P["Discover libgridlock_pmpi.so (SKIP explicitly if absent); compile 4-rank PMPI probe"] --> R["Set Replay: Record -> run 4 ranks to pmpi_checkpoint_active -> inspect Deadlock, Network Log, Collectives, Message Queues & RMA & Requests"]
    R --> E["Continue to flush .gridlock/mpi_replay_rank_*.bin -> switch to Replay: Enforce & verify replay pass"]
    E --> D["Run 4-rank hpc_c_mpi_halo --nan -> open Differential Grid -> assert divergent rank values + NaN & Inf markers"]
    D --> S["Open Server Rack -> click Rank 1 tile -> verify focused rank switches to Rank 1 -> select 2x2 Cartesian comm -> verify MpiCartesianGridWidget"]
```

</details>

<details>
<summary><strong>41. <code>test_gui_threading_and_locks.py</code> - OpenMP Inspector (.omp_data_* Unpacking &amp; Affinity) + <code>libgridlock_pthread.so</code> AB-BA Lock Tracing</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_threading_and_locks_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_threading_and_locks.py
```

```mermaid
flowchart TD
    O["Pause temp copy of hpc_c_omp_parallel (OMP_NUM_THREADS=4) inside #pragma omp parallel"] --> OI["OpenMP Inspector: assert active region, >=2 worker threads & CPU/NUMA affinity table"]
    OI --> OV["Variables dock: assert shared/private OpenMP variables unpacked (not hidden in opaque .omp_data_*)"]
    OV --> H["Pause 2-rank x 4-thread hpc_c_hybrid_stencil inside #pragma omp parallel for -> assert region, affinity & unpacked vars"]
    H --> P["Discover libgridlock_pthread.so -> compile disposable AB-BA C pthread helper -> toggle LD_PRELOAD tracing via Command Palette"]
    P --> L["Pause at pthread_abba_checkpoint -> verify OS Threads & Locks live threads, >=2 Mutex rows & AB-BA Lock-Order Inversion banner"]
```

</details>

<details>
<summary><strong>42. <code>test_gui_refactoring.py</code> - C/C++ Refactoring Engines (Extract, Constructor, Rule of 5, Comparison, Move Header/Source) &amp; Polyglot Comment/Refusal Checks</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/editor/test_gui_refactoring_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/editor/test_gui_refactoring.py
```

```mermaid
flowchart TD
    E["Disposable C++ flux_solver.cpp & pure C17 c_calc.c -> select loop block -> Refactor -> Extract Function / Method..."] --> EP["ExtractDialog -> RefactorPreviewDialog diff -> Cancel (disk unchanged) -> Apply + Save -> g++ -std=c++20 / gcc -std=c17 compile + C // Toggle Comment"]
    EP --> G["Disposable particle_model.hpp/.cpp -> Generate Constructor, Rule of 5, Comparison Operators (Cancel no-op -> Apply + g++ compile)"]
    G --> M["Move Definition to Source (.hpp -> .cpp) -> 2-file RefactorPreviewDialog Cancel -> Apply + Save All -> g++ compile + C++ // Toggle Comment"]
    M --> P["Polyglot fixtures (Fortran .f90, NASM .nasm, x86_64/AArch64 .s, Odin .odin, Rust .rs, Zig .zig) -> verify 5 C++ Refactor actions disabled safely & toolchain syntax checks"]
    P --> C["Edit -> Toggle Comment roundtrip across C/C++ (//), Fortran (!), NASM (;), Odin/Rust/Zig (//), and x86_64/AArch64 GAS ASM (# / //)"]
```

</details>

<details>
<summary><strong>43. <code>test_gui_plugin_abi_v22.py</code> - ABI v2.1->v2.2 Compatibility, <code>plugin_lang_api.h</code> Hooks, Pre-<code>dlclose</code> Safe Unload &amp; Untrusted Workspace Gate</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/plugins/test_gui_plugin_abi_v22_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/plugins/test_gui_plugin_abi_v22.py
```

```mermaid
flowchart TD
    C["Compile pure-C99 (-std=c99 -Werror) v2.1, v1.0, struct_size=16, v2.2 .foo & untrusted sentinel .so"] --> V["--verify-plugin CLI & GUI: v2.1 loads on 0x00020002 host; v1.0 & undersized struct_size rejected"]
    V --> U["Unload v2.2 .foo provider via Preferences -> Hot-Reload: assert destroy_user_data + shutdown, cleared outline & crash-free post-unload edit"]
    U --> L["Open demo.foo & demo_cpp_only.foo: verify semantic spans across dark/light/solarized_dark, nested cpp TreeSitterLexer injection, folds & @ outline click-to-jump (line 12)"]
    L --> M["Verify malformed/out-of-bounds spans & 4 cyclic/past-EOF outline entries dropped cleanly"]
    M --> T["Untrusted workspace: assert pre-dlopen block (0 sentinel, 0 providers) + workspace plugins.toml sync refused until trusted"]
```

</details>

<details>
<summary><strong>44. <code>test_gui_plugin_ide_abi_v22.py</code> - ABI v2.2 <code>plugin_ide_api.h</code> 7-Hook Probe &amp; <code>lang_pack_template</code> Validation</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/plugins/test_gui_plugin_ide_abi_v22_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/plugins/test_gui_plugin_ide_abi_v22.py
```

```mermaid
flowchart TD
    P["Compile pure-C99 (-std=c99 -Werror) 7-hook plugin_ide_api.h probe & --verify-plugin abi=2.2"] --> R["Verify all 7 register_* hooks return rc=0 with non-zero handles (build, refactor, lsp, formatter, file_icon, lang_metadata, diag_parser)"]
    R --> U["Exercise live UI side effects on Barfile + demo.bar: BAR Explorer icon, ## Toggle Comment, Format Document, Refactor -> BarLang: Insert Banner, Tools -> Build Target -> demo.bar:4 Build Diagnostics row"]
    U --> D["Disable + Hot-Reload plugin: assert shutdown + 4/4 destroy_user_data, removed Refactor item & crash-free post-unload Format"]
    D --> T["Copy ../Gridlock/plugins/examples/lang_pack_template/ into temp dir -> compile -Wpedantic -Werror -> load ToyLang -> verify @toy_compute outline, trailing-space formatter & clean unload"]
```

</details>

<details>
<summary><strong>45. <code>test_gui_polyglot_refactoring.py</code> - Offline Structural AST/ScopeGraph/CFG Refactoring (Rust, Zig, Odin, NASM &amp; GAS x86-64/AArch64/ARM32)</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/editor/test_gui_polyglot_refactoring_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/editor/test_gui_polyglot_refactoring.py
```

```mermaid
flowchart TD
    R["Disposable Rust/Zig/Odin fixtures -> verify @ outline, breadcrumb & Fold/Unfold"] --> P["Exercise Organize Imports, Invert if & Rename Symbol (AST): Preview diff -> Cancel (unchanged) -> Apply (deterministic) -> Undo (restored)"]
    P --> A["Disposable NASM & GAS (x86-64, AArch64, ARM32) fixtures -> verify outline/breadcrumb/fold + Inline Equate Cancel/Apply/Undo"]
    A --> M["Ambiguous .s dialect fixture -> assert dialect-sensitive Assembly actions disabled & disk untouched"]
    M --> T["Opt-in external compiler checks (rustc/zig/odin/nasm/as) gated behind GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1"]
```

</details>

<details>
<summary><strong>46. <code>test_gui_polyglot_build_providers.py</code> - <code>BuildSystemRegistry</code> Providers, Unified Hub Toolchain Panels, <code>GenericScriptBuildProvider</code> Trust Gates &amp; Expanded <code>ProjectWizard</code></strong></summary>

```bash
CI=true python3 -m unittest -v e2e/build/test_gui_polyglot_build_providers_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/build/test_gui_polyglot_build_providers.py
```

```mermaid
flowchart TD
    R["Tools -> Build & Project Tools -> Rust, Odin & Zig Project... opens unified Run / Debug Configurations hub: untrusted Odin custom tool probe blocked + sentinel absent"] --> D["Trusted Cargo, Odin (ols.json + settings.toml odin_vet persistence) & Zig (build.zig.zon) embedded Build panels"]
    D --> B["BuildSystemRegistry hermetic stub PATH verification across Bazel, Ninja, FPM, Spack & Xmake"]
    B --> G["GenericScriptBuildProvider ([build.generic]): untrusted Workspace Untrusted block vs trusted execution & stdout capture"]
    G --> W["Expanded ProjectWizard (C++23, Fortran/FPM, Rust/Cargo, Odin, Zig): filtered build systems, MPI control hiding & optional spack.yaml scaffolding"]
    W --> T["Opt-in external builds (cargo/odin/zig/fpm/xmake/spack/bazel) gated behind GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1"]
```

</details>

<details>
<summary><strong>47. <code>test_gui_run_debug_hub.py</code> - Unified <code>Run / Debug Configurations</code> Hub, <code>Before Launch</code> Pipeline &amp; Native Execution Targets</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/build/test_gui_run_debug_hub_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/build/test_gui_run_debug_hub.py
```

```mermaid
flowchart TD
    L["Legacy Default Target settings.toml -> open Debug -> Attach & Launch -> Run / Debug Configurations... -> verify migration & 7 dynamic + Template providers"] --> P["Instrumentation & Before Launch tab: verify default Build step, + / Up / Down / - ordering & persistence across dialog reopen"]
    P --> U["Run On swapping (Local Host / Container / LXD-LXC / Remote SSH): verify Local Host hides Execution Target tab & untrusted workspace disables all probes (0 sentinel executions)"]
    U --> S["Trust workspace inline -> verify -oProxyCommand=x rejected on SSH host/user without running ssh, LXD/LXC hints & guards, and zero plaintext passwords in settings.toml"]
    S --> T["Opt-in live docker/podman/lxc/lxc-attach probes gated behind GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1"]
```

</details>

<details>
<summary><strong>48. <code>test_gui_git_advanced.py</code> - Deep Git/VCS Tabs, Bisect, Bare-Remote Sync, Worktrees, Maintenance, Notes, Modal Dialogs &amp; Editor Git Gutter</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/vcs/test_gui_git_advanced_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/vcs/test_gui_git_advanced.py
```

```mermaid
flowchart TD
    S["Disposable 4-commit repo + local bare remote -> Changes Sign-off commit (Signed-off-by:) -> Stashes Apply, Drop & Branch from Stash"] --> G["Graph search filter + Commit unified diff inspector -> Reflog Recover Branch & Commit History Revert"]
    G --> B["Bisect Start -> Good/Bad step -> Graph 'Bisect active' chip visible -> Reset clears chip -> Tags CRUD, Push/Fetch/Pull & Inspect git grep"]
    B --> W["Worktrees Add... via UI -> Maintenance (Bundle + Archive + Clean Preview -nd + GC + Fsck) -> Notes Add/Show/Remove verified via git notes list"]
    W --> D["GitSetupConfigDialog (Local Config, Init, Clone from bare remote) & GitPatchEmailDialog (format-patch, apply --check, send-email --dry-run)"]
    D --> E["Editor Git Gutter on 2-hunk modified file: Alt+B blame toggle, ]c/[c hunk navigation, Alt+G GitHunkPopover & Revert Hunk verified on disk"]
```

</details>

<details>
<summary><strong>49. <code>test_gui_optional_build_features.py</code> - Optional Compile-Time Build Features (Capstone, libdw, Tree-sitter, Host Lua, Playground, hwloc)</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/build/test_gui_optional_build_features_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/build/test_gui_optional_build_features.py
CI=true GRIDLOCK_OPTIONAL_BIN=../Gridlock/build-cmake/gridlock python3 -m unittest -v e2e/build/test_gui_optional_build_features.py
```

```mermaid
flowchart TD
    B["Resolve binary: GRIDLOCK_OPTIONAL_BIN -> GRIDLOCK_CMAKE_BIN -> GRIDLOCK_BIN"] --> A["test_01: Open Help -> About GridLock + run ldd -> merge feature matrix & assert badge consistency"]
    A --> C["test_02 (GRIDLOCK_HAS_CAPSTONE): Compile temp C binary -> verify Disassembly view parity vs objdump -d (or explicit SKIP)"]
    C --> D["test_03 (GRIDLOCK_HAS_LIBDW): Pause on OptionalDwarfProbe -> open StructLayoutDialog -> assert sizeof=24, padding=8, packed=16 & field rows (or explicit SKIP)"]
    D --> T["test_04 (GRIDLOCK_HAS_TREESITTER): Assert Tree-sitter badge & external grammar readiness (or explicit SKIP)"]
    T --> L["test_05 (GRIDLOCK_HAS_LUA): Probe all 9 gridlock.* symbols in temp init.lua + optional libgridlock_lua.so coexistence + Reload init.lua + Open / Create init.lua... (or explicit SKIP)"]
    L --> P["test_06 (GRIDLOCK_ENABLE_PLUGIN_PLAYGROUND): Verify PLAYGROUND explorer mode & live controls (or explicit SKIP)"]
    P --> H["test_07 (GRIDLOCK_HAS_HWLOC): Verify OpenMP Inspector CPU & NUMA topology display (or explicit SKIP)"]
```

</details>

<details>
<summary><strong>50. <code>test_gui_gpu_backends.py</code> - CUDA &amp; ROCm/HIP Kernel Fixtures, Editor Isolation &amp; Hardware-Gated <code>rocgdb</code>/<code>cuda-gdb</code> Smoke</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_gpu_backends_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_gpu_backends.py
```

```mermaid
flowchart TD
    E["test_01 (Unconditional): Generate disposable vec_add.cu and vec_add.hip -> open in GridLock -> verify clean load and zero bogus clangd C++ header errors"] --> R["test_02 (ROCm/HIP): Auto-detect gfx target via rocminfo / KFD sysfs (e.g. gfx1101) + hipcc/headers/rocgdb -> compile -g -O0 --offload-arch=<gfx> -> pause in vec_add_kernel -> 0 orphan PIDs (or explicit SKIP)"]
    R --> C["test_03 (CUDA): Detect nvcc/cuda-gdb/nvidia-smi -> compile -g -G -> pause in vec_add_kernel -> 0 orphan PIDs (or explicit SKIP)"]
```

</details>

<details>
<summary><strong>51. <code>test_gui_slurm_experimental.py</code> - Opt-In Experimental SLURM Menu Gating, HPC Integration Config &amp; Staged <code>sbatch</code> Script Verification</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/debugger/test_gui_slurm_experimental_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/debugger/test_gui_slurm_experimental.py
```

```mermaid
flowchart TD
    G["test_01: Isolated --config-dir -> verify Debug -> Attach & Launch -> Submit Slurm Job... hidden by default -> toggle Preferences -> HPC / Cluster opt-in -> verify menu visible & debugger.conf hpc/enable_slurm_menu=true"] --> H["test_02: Click Configure Slurm Script & Paths... -> set Nodes=2, Tasks/Node=4 -> Sync Fields -> verify preview + explicit #SBATCH --ntasks=8 / --nodes=2 persisted to debugger.conf"]
    H --> S["test_03: Cancel Submit Slurm Job... target picker (0 submissions) -> load temp executable + dry-run sbatch stub -> assert staged gridlock_job_*.sbatch has exact #SBATCH --ntasks=8, #SBATCH --nodes=2, target path & gdbserver wrapper (0 real SLURM contact)"]
```

</details>

<details>
<summary><strong>52. <code>test_gui_shell_and_make_refactoring.py</code> - Shell Script Syntax, <code>#</code> Comment Toggle &amp; Refactoring Across <code>sh</code>/<code>bash</code>/<code>fish</code>/<code>zsh</code>/<code>csh</code></strong></summary>

```bash
CI=true python3 -m unittest -v e2e/editor/test_gui_shell_and_make_refactoring_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/editor/test_gui_shell_and_make_refactoring.py
```

```mermaid
flowchart TD
    S1["test_01: Open disposable .sh, .bash, .fish, .zsh, .csh -> assert chromatic syntax diversity (>=2), zero clangd descendants, outline & Fold/Unfold All, and Edit -> Toggle Comment (#) exact round-trip"] --> S2["test_02: With always_show_preview=true -> verify Refactor menu enables Toggle Line Comment and disables unsupported [LSP] actions -> verify RefactorPreviewDialog diff, Cancel no-op, Apply deterministic output & Edit -> Undo restore"]
    S2 --> S3["test_03: Opt-in sh/bash/fish/zsh -n & shellcheck syntax checks gated behind GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1 (explicit SKIP when unset)"]
```

</details>

<details>
<summary><strong>53. <code>test_gui_tldr_viewer.py</code> - <code>tldr</code> Viewer, 3-Mode <code>man</code>/<code>tldr</code> Preferences, XSS Escaping &amp; Async CLI Fallback</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/profiler/test_gui_tldr_viewer_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/profiler/test_gui_tldr_viewer.py
```

```mermaid
flowchart TD
    T1["test_01: Fake XDG tldr cache (pages/linux + pages/common, git-commit.md, xss-cmd.md) -> Preferences -> Docsets across tldr Only, tldr (Fallback to man), and man -> verify Linux priority, {{placeholder}} + escaped braces, [Copy] clipboard, <script> XSS escaping & inline man/tldr switch"] --> T2["test_02: Empty cache + 0.6s slow tldr CLI stub -> reject ../etc/passwd, -h, ls;id with zero CLI execution -> verify UI remains responsive via AT-SPI2 during async CLI fallback for stubdemo"]
```

</details>

<details>
<summary><strong>54. <code>test_gui_build_colors_and_wizard.py</code> - Build/GDB ANSI Color Toggles &amp; Redesigned 3-Step New Project Wizard</strong></summary>

```bash
CI=true python3 -m unittest -v e2e/build/test_gui_build_colors_and_wizard_offline.py
CI=true GRIDLOCK_BIN=../Gridlock/bazel-bin/gridlock python3 -m unittest -v e2e/build/test_gui_build_colors_and_wizard.py
```

```mermaid
flowchart TD
    B1["test_01: ANSI -fdiagnostics-color=always CMake error project -> Preferences -> Appearance Build Raw & Table toggles ON vs OFF -> zero raw ESC & identical bad.c:3 + Error parser extraction"] --> B2["test_02: Live GDB session on c17_demo in Dark (ON) & Light (OFF) themes -> zero raw ESC & BP/Step Over $pc advance intact"]
    B2 --> B3["test_03: Redesigned 3-step New Project wizard -> 4 headers/9 types, live search, 14pt title, 1280x720 + 860x560 fit, collapsed Advanced Options, inline Error: validation & C++/MPI/OpenMP/Hybrid/Zig disk scaffolds"]
```

</details>

## 4. Selenium AT-SPI Scaffold (`e2e/selenium_atspi/`)

Full WebDriver/Appium headless Wayland E2E scaffold for `selenium-webdriver-at-spi` and `kwin_wayland`. See [selenium_atspi/README.md](selenium_atspi/README.md).
