"""Static coverage registries, sanitization, and subtest parsers for QA reports."""

from __future__ import annotations

import html
import re
from typing import Any


STATUS_COLORS: dict[str, str] = {
    "PASS": "#22c55e",
    "FAIL": "#ef4444",
    "SKIP": "#f59e0b",
}


USER_HOME_RE = re.compile("/".join(["", "home", r"[A-Za-z0-9._-]+"]))


ISO_TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b")


HEX_ADDR_RE = re.compile(r"\b0x[0-9a-fA-F]+\b")


PID_KV_RE = re.compile(r"\b(pid\s*[:=]\s*)\d+\b", re.IGNORECASE)


PID_SPACE_RE = re.compile(r"\b(PID\s+)\d+\b")


TMP_PATH_RE = re.compile(r"/tmp/[A-Za-z0-9_.-]+")


XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


ERROR_LINE_RE = re.compile(
    r"(TimeoutError|AssertionError|RuntimeError|ValueError|TypeError|KeyError|OSError|"
    r"LookupError|ModuleNotFoundError|ImportError|Exception|SIGSEGV|Segmentation fault|"
    r"Timed out|ERROR:|FAIL:)",
    re.IGNORECASE,
)


MAX_XML_LOG_CHARS = 65536


SUITE_COVERAGE_DESCRIPTIONS: dict[str, dict[str, Any]] = {
    "test_gui_chrome_and_menus": {
        "category": "Chrome & UI",
        "summary": "Verifies Main Toolbar controls, Address Space bar, top-level window chrome, and Menu Bar submenus.",
        "assertions": [
            "All Main Toolbar debug/run controls, Build dropdown, and Step Into submenus exist and are enabled",
            "SOURCE/DEBUG/BINARY perspective toggles, Record Execution History, and Go to Address input respond cleanly",
            "Address Space Navigation sections (.plt, .text, .rodata, .data, stack) and Menu Bar entries are present",
        ],
    },
    "test_gui_docks": {
        "category": "Chrome & UI",
        "summary": "Exercises Project/Files, Variables, Watch, Breakpoints, and Call Stack docks plus Pop Out/Close headers.",
        "assertions": [
            "Project/Files switches across Files, Symbols, and Strings tabs and filters cleanly",
            "Variables, Watch, Breakpoints, and Call Stack inputs/columns accept input without crashing",
            "Dock header Pop Out and Close buttons remain enabled",
        ],
    },
    "test_gui_tabs_and_views": {
        "category": "Chrome & UI",
        "summary": "Verifies the 7 bottom category toggles, all 15 bottom tabs with QTabBar retry, DISASM controls, and Status Bar.",
        "assertions": [
            "All 7 bottom category checkboxes and all 15 bottom tabs exist with Scroll Left/Right and Pop Out",
            "Switching Build -> GDB Console -> Memory View -> Terminal -> Git selects each target reliably",
            "DISASM CFG (Space) and Decompile toggles flip/restore and Status Bar shows ARCH/MPI/Errors/GIT",
        ],
    },
    "test_gui_edge_cases": {
        "category": "Resilience",
        "summary": "Stress-tests invalid inputs, rapid mode/tab switching, and concurrent dual-window PID isolation.",
        "assertions": [
            "Empty Watch, nonexistent breakpoint symbols, and invalid 0xdeadbeef_invalid addresses never crash",
            "Rapid SOURCE/DEBUG/BINARY perspective and 5-tab cycling keeps the UI responsive",
            "Two simultaneous GridLockSession instances isolate cleanly by distinct PID",
        ],
    },
    "test_gui_hpc_execution": {
        "category": "HPC & MPI",
        "summary": "Runs live OpenMP and 2-rank MPI debugging sessions with breakpoints, stepping, DISASM, Registers, and Call Stack.",
        "assertions": [
            "Target combo lists OpenMP and MPI fixtures; OpenMP pauses at main with 0x.. Registers and DISASM",
            "Step Over, stepi, and nexti advance execution and Stop Session terminates cleanly",
            "2-rank MPI session verifies Watch expressions, Merged Call Stack, and Program Output",
        ],
    },
    "test_gui_search_and_palette": {
        "category": "Editor & Search",
        "summary": "Validates Find in Files (literal, regex, no-match) and audits safe vs. destructive Command Palette actions.",
        "assertions": [
            "Find in Files tab readiness check commits MPI_Init literal, regex int\\s+main, and zero-match queries",
            "Command Palette discovers 195+ commands and filters case-insensitively on Breakpoint",
            "Exercises all safe commands and non-modal dialogs while skipping destructive actions with reasons",
        ],
    },
    "test_gui_lsp_and_editor": {
        "category": "Editor & Search",
        "summary": "Tests live clangd LSP diagnostics, editor navigation, LSP View toggles, and formatting on disposable temp copies.",
        "assertions": [
            "clangd populates Code Diagnostics and status counts for C17 and C++ warning fixtures",
            "Go to Line (valid and out-of-range), Find in View, Go to Definition, and LSP toggles stay responsive",
            "Toggle Comment, Format Document, Undo, and Redo execute safely on temp copies without touching repo files",
        ],
    },
    "test_gui_plugins_and_snippets": {
        "category": "Plugins & Config",
        "summary": "Verifies isolated Lua init.lua hot-reload, malformed Lua resilience, Plugins menu, and live Preferences Snippets expansion.",
        "assertions": [
            "Valid temp init.lua reloads cleanly via Tools -> Reload init.lua and Tools -> Plugins stays accessible",
            "Malformed Lua syntax logs cleanly without crashing or freezing and recovers when restored",
            "Creates, saves, triggers/expands, and deletes a live snippet in Preferences -> Snippets on a temp file",
        ],
    },
    "test_gui_git_vcs": {
        "category": "Git & VCS",
        "summary": "Exercises all split Git dock tabs, docked overlap/clipping geometry, Changes diff refresh, and read-only VCS dialogs.",
        "assertions": [
            "Status Bar reports active branch and Git dock cycles Changes, Stashes, Graph, Reflog, Bisect, Branches, Worktrees, Notes, and Maintenance",
            "Docked overlap/clipping checks pass at 1920x1080 and 1280x720 with Changes selection preserved across status refresh",
            "Config & Aliases, Clean Preview, GC/Fsck, and Add Note dialogs open and dismiss safely on a disposable temp repo",
        ],
    },
    "test_gui_all_dialogs": {
        "category": "Chrome & UI",
        "summary": "Opens, audits interactive control counts, exercises safe inputs, and dismisses all 17 menu-launched dialogs.",
        "assertions": [
            "All 17 File/Edit/View/Debug/Tools/Help dialogs open without modal hangs",
            "Safe interactive inputs (including Programmer's Calculator and Preferences sections) respond cleanly",
            "Every dialog dismisses leaving zero orphan windows",
        ],
    },
    "test_gui_polyglot_matrix": {
        "category": "Matrix & Backends",
        "summary": "Runs live breakpoint, DISASM, Registers, Call Stack, and Step Over smoke checks across 7 compiled languages.",
        "assertions": [
            "Auto-discovers compiled ELF demos for C, C++, Fortran, ASM, Odin, Zig, and Rust",
            "Each target pauses at entry, populates 0x.. DISASM/Registers and Call Stack, and steps cleanly",
            "Uses isolated temp workspaces so breakpoints never cross-contaminate build/bin/",
        ],
    },
    "test_gui_backend_and_matrix": {
        "category": "Matrix & Backends",
        "summary": "Tests built build/matrix/ OpenMP/MPI runtime binaries and strict GDB/MI vs. LLDB-DAP debugger backend parity.",
        "assertions": [
            "Discovers and debugs available build/matrix/* OpenMP and Open MPI (UCX/OFI/PMIx) binaries with zero orphan PIDs",
            "Verifies spawned lldb-dap/lldb-vscode child PID via /proc to prevent silent GDB fallback",
            "Compares GDB/MI vs. LLDB-DAP parity across c17_demo, cpp23_demo (STL vars), and hpc_c_omp_parallel (threads + $pc step)",
        ],
    },
    "test_gui_hpc_tools_and_patching": {
        "category": "HPC & MPI",
        "summary": "Validates Memory View, mutating Evaluator, Compare Ranks divergence, live ELF instruction patch/revert, and redacted MI trace export.",
        "assertions": [
            "Paused 2-rank MPI session exercises Memory View, mutating Evaluator, MPI Diagnostics, OpenMP, and OS Threads tabs",
            "Applies a real instruction byte patch on a temp ELF copy, verifies bytes changed, then reverts and restores original bytes",
            "Verifies divergent rank memory in Compare Ranks and confirms exported GDB/MI trace redacts secrets and home paths",
        ],
    },
    "test_gui_sessions_and_resilience": {
        "category": "Resilience",
        "summary": "Tests session snapshot save/reload with restored breakpoint & watch state, layout recovery, and corrupt TOML/missing-target resilience.",
        "assertions": [
            "Saves session + named snapshot in isolated temp workspace, reloads via --session, and verifies restored main breakpoint & argc watch",
            "ZEN Editing Mode, Redock All Floating Panels, and Reset Default Window Layout recover cleanly",
            "Missing target exits non-zero cleanly; corrupt config.toml, state.toml, and .gridlock/settings.toml launch without crashing",
        ],
    },
    "test_gui_resolutions_and_ocr": {
        "category": "Visual & OCR",
        "summary": "Audits widget clipping across 4 resolutions, per-dock squooshing, multi-tab bottom-dock OCR, and interactive Terminal checks.",
        "assertions": [
            "Checks zero-size/clipped interactive widgets and Tesseract OCR at 1280x720, 1440x900, 1920x1080, 2560x1440",
            "Measures all 8 active docks + Central Editor/DISASM geometry in DEBUG perspective (dock_layout_matrix.json)",
            "Sweeps GDB Console, Memory View, Find in Files, and interactive Terminal (echo, Ctrl+C, SIGWINCH reflow, exit/respawn)",
        ],
    },
    "test_gui_themes": {
        "category": "Visual & OCR",
        "summary": "Sweeps all 21 catalog themes, 7 hidden built-in themes, and 4 legacy aliases for QSS WCAG AA contrast, color_scheme_mode, and OCR legibility.",
        "assertions": [
            "Enumerates every catalog theme plus all 7 hidden built-ins and 4 legacy aliases using canonical schema v1 config.toml",
            "Verifies compiled QSS WCAG AA >= 4.5:1 across inputs, selected rows, tables, badges, palette_overrides, and mismatched color_scheme_mode",
            "Asserts zero workstation.conf or legacy <cfg>/acss/ leaks and verifies grayscale contrast plus Tesseract OCR UI anchors",
        ],
    },
    "test_gui_execution_center": {
        "category": "HPC & MPI",
        "summary": "Walks all 6 inspector tabs and 15 sidebar sections in Execution Control Center both idle and paused on 2-rank MPI.",
        "assertions": [
            "Cycles all 6 detail page tabs and all 15 sidebar sections (Breakpoints through Defaults)",
            "Safely exercises showing text, spin, and checkbox controls while skipping destructive/modal actions",
            "Paused 2-rank MPI check verifies live main breakpoint row and enabled Execution Scope combos",
        ],
    },
    "test_gui_catchpoints_and_timepoints": {
        "category": "HPC & MPI",
        "summary": "Validates Signals & Catchpoints (live C++ throw add), Process Checkpoints, and ECC Timepoints/Tracepoints.",
        "assertions": [
            "Verifies SIGUSR1 matrix filtering, live Add C++ Catchpoint ('C++ throw' row), and mmap syscall toggle",
            "Verifies Process Checkpoints Create CoW Checkpoint enables while paused at main and invokes cleanly",
            "Audits Command Palette and Execution Control Center Timepoints/Tracepoints/Checkpoints sections",
        ],
    },
    "test_gui_caliper_reports": {
        "category": "Profiler",
        "summary": "Tests synthetic Spot .cali loading across Table, Swimlane Timeline, Run Comparison deltas, Flamegraph/Icicle, and malformed resilience.",
        "assertions": [
            "Loads timestamped Spot .cali capture via cali-query and verifies Table cells + OCR",
            "Pop-out Timeline & Flamegraph verifies multi-rank swimlanes, Add Compare... (+120.7% delta), and red delta bars",
            "Loads malformed .cali without crashing, hanging, or leaving stuck modal dialogs",
        ],
    },
    "test_gui_config_autoreload": {
        "category": "Plugins & Config",
        "summary": "Tests config editor entry points, missing-file TOML seeding, atomic debounced autoreload, and live UI reflection of reloaded keys.",
        "assertions": [
            "Verifies File menu, Command Palette, and Preferences config open actions and editor tab creation",
            "Atomic valid TOML save triggers 'Reloaded config.toml' and updates gutter, edge_column, toolbar, reduced_motion, theme, and treesitter",
            "Malformed TOML preserves user file without crash/modal hang, recovers cleanly, and Preferences OK avoids loops",
        ],
    },
    "test_gui_modal_and_multicursor": {
        "category": "Editor & Search",
        "summary": "Tests Vim modal motions/edits, Emacs chords, leader/which-key popup dismissal, and multi-cursor batch edits with atomic undo/redo.",
        "assertions": [
            "Canonical keymap_profile='vim' exercises Normal/Insert, j/w/x/dd edits, and undo/redo on a temp file",
            "Canonical keymap_profile='emacs' verifies Ctrl+A, Ctrl+E, Ctrl+K, and Ctrl+Y chords",
            "Leader Space triggers which-key popup + Escape dismissal; multi-cursor batch edit updates all lines and reverts in one Undo",
        ],
    },
    "test_gui_treesitter_polyglot": {
        "category": "Editor & Search",
        "summary": "Opens C, C++, Fortran, ASM, Odin, Zig, Rust, and TOML/JSON files to verify Tree-sitter highlighting, AST Outline, folding, and config toggles.",
        "assertions": [
            "Verifies syntax highlighting color variance, AST Outline population, and code folding toggle across 7 languages + data docs",
            "Tests live [treesitter] and [treesitter.languages.<id>] atomic TOML toggles and on_missing_grammar fallback vs. plain",
            "Confirms max_file_size_kb threshold keeps the editor responsive on oversized synthetic source files",
        ],
    },
    "test_gui_explorer_and_editor_safety": {
        "category": "Editor & Search",
        "summary": "Verifies Explorer file/folder CRUD, dirty-tab Cancel/Discard/Save prompts, external disk reload, split panes, jump history, and 100k-line PieceTable.",
        "assertions": [
            "Explorer creates, renames, and deletes files and folders with real filesystem side effects and tree refresh",
            "Dirty-tab close prompts enforce Cancel (keep dirty), Discard (leave disk unchanged), and Save (persist content); external reload updates buffer",
            "Split panes, jump history navigation, and 100k-line multi-MB PieceTable scrolling/editing remain responsive",
        ],
    },
    "test_gui_search_everywhere": {
        "category": "Editor & Search",
        "summary": "Exercises toolbar Search Everywhere across files, symbols, and actions, strict Escape dismissal, and search_popup_size geometry variants.",
        "assertions": [
            "Searches workspace files, C symbols, and GridLock actions and verifies Enter opens/jumps cleanly",
            "Handles empty/no-match queries without hang and dismisses strictly via Escape key",
            "Verifies compact vs. large search_popup_size config variants scale cleanly within each session frame",
        ],
    },
    "test_gui_lsp_full": {
        "category": "Editor & Search",
        "summary": "Validates full clangd LSP autocomplete (min_chars & preview_mode), rename, format_on_save on Ctrl+S, optional LSPs, and SIGKILL restart.",
        "assertions": [
            "Canonical [editor.completion] min_chars and preview_mode ('always' vs 'hover_only') gate popup and preview drawer before accepting token on disk",
            "LSP Rename updates all references cleanly and format_on_save normalizes unformatted C via Ctrl+S alone",
            "Verifies optional rust-analyzer/zls/ols attachment, clangd SIGKILL auto-restart, and nonexistent clangd_path resilience",
        ],
    },
    "test_gui_workspace_trust": {
        "category": "Plugins & Config",
        "summary": "Verifies untrusted workspace plugin execution blocking, trusted_workspaces approval, and exact config-dir override precedence.",
        "assertions": [
            "Untrusted temp workspace blocks workspace plugin execution so sentinel file is never created",
            "Adding workspace/binary to trusted_workspaces permits loading without blocking",
            "Verifies exact precedence: --config-dir > GRIDLOCK_CONFIG_DIR > GRIDLOCK_TEST_CONFIG_DIR across all pairs/triples",
        ],
    },
    "test_gui_polyglot_parallel": {
        "category": "HPC & MPI",
        "summary": "Tests Odin, Zig, and Rust multi-threaded debugging and MPI FFI execution driven by the Main Toolbar np rank spinbox.",
        "assertions": [
            "Verifies worker threads appear in debugger views with stepping and zero orphan processes for Odin, Zig, and Rust",
            "Links Main Toolbar MPI Rank Count (np=2) directly to launched MPI rank count without CLI --ranks bypass",
            "Confirms clean Stop Session teardown across all compiled parallel polyglot binaries",
        ],
    },
    "test_gui_plugin_abi_and_lockfile": {
        "category": "Plugins & Config",
        "summary": "Tests real in-tree native plugins, C ABI v2.1 --verify-plugin CLI & GUI rejection, Lua watchdog/sandbox, and Preferences UI disable/unload.",
        "assertions": [
            "Loads real in-tree libgridlock_lua.so and libsparse_matrix_viz.so in isolated --config-dir",
            "Runs headless --verify-plugin CLI and GUI checks for ABI v2.1 (0x00020001u), v1.0 mismatch, reserved_flags != 0, and duplicate plugin ID rejection",
            "Enforces Lua infinite-loop watchdog, sandbox escape blocking, and Preferences UI Global checkbox disable/unload into config.toml",
        ],
    },
    "test_gui_git_workflows": {
        "category": "Git & VCS",
        "summary": "Exercises full Git staging, hunk/file discard, commit/amend, branch lifecycle, diff/blame, stash, worktrees, and merge-conflict resolution.",
        "assertions": [
            "Verifies stage/unstage, Changes Discard, commit, and amend against git status/diff/log on disposable temp repos",
            "Tests branch create/switch/delete, inline/side-by-side diff, git blame gutter, Stashes push/pop, and Worktrees add/remove",
            "Resolves a seeded deterministic merge conflict via UI and asserts clean conflict-free file and git status on disk",
        ],
    },
    "test_gui_attach_core_and_remote": {
        "category": "HPC & MPI",
        "summary": "Tests AttachProcessDialog PID filtering, --core resilience, workspace.toml source_map remapping, LaunchConfigDialog envVars, and Build Output jump.",
        "assertions": [
            "Filters live child PID in AttachProcessDialog, checks Remote tab IMPORT/EXPORT, and verifies --core invalid/missing resilience",
            "Compiles -fdebug-prefix-map helper, maps via <ws>/.gridlock/workspace.toml [debugger.source_map], and verifies remapped source opens on pause",
            "Sets E2E_ENV_VAR=hello_world in LaunchConfigDialog and asserts runtime observation under Ctrl+F5, GDB, and DAP plus Build Output click-to-jump",
        ],
    },
    "test_gui_debugger_edge_cases": {
        "category": "HPC & MPI",
        "summary": "Exercises conditional breakpoints, hit counts/logpoints, hardware watchpoints, MPI DifferentialGrid, reverse stepping, and high-volume breakpoints.",
        "assertions": [
            "Verifies conditional breakpoint, hit count, logpoint, and hardware write watchpoint mutation pauses",
            "Tests rank-divergent DifferentialGrid values, auto_focus_stopped_rank, Step Into/Out, and Run to Cursor",
            "Verifies Record History reverse stepping (Step Back & Reverse Continue) and 200+ batch breakpoints + Clear All responsiveness",
        ],
    },
    "test_gui_docs_tutorial_and_theme_import": {
        "category": "Chrome & UI",
        "summary": "Validates Docs/Docset browser, Interactive Tutorials, AboutGridLock metadata, and real Base16 YAML, Vim, and Emacs ThemeImporter UI flows.",
        "assertions": [
            "Switches to Docs bottom tab, verifies Docset browser/empty state, walks Help -> Interactive Tutorials, and checks About dialog metadata",
            "Imports valid Base16 YAML, Vim .vim, and Emacs *-theme.el files via Preferences -> Appearance -> Import Theme...",
            "Asserts imported .toml + compiled QSS output, active theme selection, and clean error handling for malformed themes",
        ],
    },
    "test_gui_a11y_wayland_and_cli": {
        "category": "Visual & OCR",
        "summary": "Tests keyboard focus traversal, AT-SPI2 unnamed_nodes regression gate, Wayland/HiDPI/reduced_motion geometry, and CLI flag matrix.",
        "assertions": [
            "Cycles Tab/Shift+Tab and Escape across docks/dialogs without focus traps and enforces GRIDLOCK_MAX_UNNAMED_NODES ceiling",
            "Verifies native Wayland, QT_SCALE_FACTOR 1.5/2.0, and reduced_motion=true frame/dock geometry",
            "Exercises --help, --version, positional file/dir args, unknown-flag exit code, and optional AppImage/.deb smoke",
        ],
    },
    "test_gui_xdg_and_cache_pruning": {
        "category": "Plugins & Config",
        "summary": "Audits isolated XDG_CONFIG_HOME/STATE/CACHE separation, stale QSS/colorscheme cache pruning, and zero writes to real ~/.config/gridlock/.",
        "assertions": [
            "Runs full session + File -> Exit under temp XDG dirs and asserts state.toml, gdb_history, clangd_xdg/, and plugin_cache* placement",
            "Asserts seeded stale versioned .qss and duplicate .colorscheme hash files are pruned",
            "Snapshots pre-existing ~/.config/gridlock/ mtimes/file list and enforces zero writes and zero workstation.conf creation",
        ],
    },
    "pyatspi_smoke": {
        "category": "Chrome & UI",
        "summary": "Lightweight AT-SPI2 smoke launch verifying PID-matched window discovery and accessible widget tree dump.",
        "assertions": [
            "Spawns GridLock with QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 and attaches strictly by proc.pid",
            "Verifies main frame is non-empty, counts unnamed widgets, and terminates cleanly in finally",
        ],
    },
}


KNOWN_COVERAGE_GAPS: tuple[dict[str, str], ...] = (
    {
        "area": "Optional MPI / OpenMP Toolchains",
        "detail": "ompi4-mpir, mpich-hydra, mpich-ofi-local, mpich-ucx-local, intel-mpi, and omp-libiomp matrix profiles are skipped when those toolchains are not installed on the host.",
    },
    {
        "area": "Skipped Destructive Command Palette Actions",
        "detail": "Destructive or native-portal Command Palette entries (Exit, Restart, Push/Pull, Clean/Rebuild, native file portals) are intentionally skipped during automated batch sweeps.",
    },
    {
        "area": "Fallback Terminal & Narrow-Height Docked Layouts",
        "detail": "Bazel builds with HAVE_QTERMWIDGET6 == 0 use the fallback terminal path; narrow-height docked bottom panels can still clip visually outside split-tab overlap checks.",
    },
    {
        "area": "Optional Packaged Artifacts & Remote Cluster Hosts",
        "detail": "AppImage/.deb packaged binary smoke checks and live multi-node SSH/Slurm cluster launches require external host/cluster fixtures outside local single-node runs.",
    },
)


UNITTEST_SUBTEST_START_RE = re.compile(r"^(test_\S+)\s+\([^)]+\)\s+\.\.\.\s*(.*)$")


UNITTEST_STATUS_ONLY_RE = re.compile(
    r"^(ok|FAIL|ERROR|skipped(?:\s+.*)?|expected failure|unexpected success)\s*$"
)


def _normalize_subtest_status(raw_status: str) -> str | None:
    tok = str(raw_status or "").strip()
    if not tok:
        return None
    if tok == "ok" or tok == "expected failure":
        return "ok"
    if tok == "FAIL" or tok == "unexpected success":
        return "FAIL"
    if tok == "ERROR":
        return "ERROR"
    if tok.startswith("skipped"):
        return "SKIP"
    return None


def extract_subtests(stderr_text: str) -> list[dict[str, str]]:
    """Parse Python ``unittest -v`` stderr lines into subtest records.

    Args:
        stderr_text: Raw stderr output captured from a unittest invocation.

    Returns:
        List of ``{"name": ..., "status": ...}`` subtest dictionaries.
    """
    raw = str(stderr_text or "")
    if not raw.strip():
        return []

    subtests: list[dict[str, str]] = []
    pending_name: str | None = None

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("====", "----", "Traceback (", "Ran ", "FAILED (", "OK")):
            pending_name = None
            continue

        m = UNITTEST_SUBTEST_START_RE.match(stripped)
        if m:
            name = m.group(1)
            tail = m.group(2).strip()
            norm = _normalize_subtest_status(tail)
            if norm is not None:
                subtests.append({"name": name, "status": norm})
                pending_name = None
            else:
                # Intervening warning/output appeared after '...' before final
                # status line
                pending_name = name
            continue

        if pending_name is not None:
            m_st = UNITTEST_STATUS_ONLY_RE.match(stripped)
            if m_st:
                norm = _normalize_subtest_status(m_st.group(1))
                if norm is not None:
                    subtests.append({"name": pending_name, "status": norm})
                pending_name = None

    return subtests


def get_suite_coverage_info(name: str) -> dict[str, Any]:
    """Return structured coverage metadata for a suite name.

    Args:
        name: Logical test suite or case name.

    Returns:
        Dictionary containing ``category``, ``summary``, and ``assertions``.
    """
    key = str(name or "").strip()
    if ":" in key:
        _, key = key.split(":", 1)
        key = key.strip()
    if key.endswith(".py"):
        key = key[:-3]
    entry = SUITE_COVERAGE_DESCRIPTIONS.get(key)
    if entry is not None:
        return {
            "category": str(entry["category"]),
            "summary": str(entry["summary"]),
            "assertions": list(entry["assertions"]),
        }
    return {
        "category": "Custom / Other",
        "summary": "No coverage description registered",
        "assertions": [],
    }


def _strip_user_home_paths(text: str) -> str:
    return USER_HOME_RE.sub("<HOME>", str(text or ""))


def _xml_safe_text(text: str, *, max_chars: int = MAX_XML_LOG_CHARS) -> str:
    cleaned = XML_ILLEGAL_RE.sub("", str(text or ""))
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "\n... [truncated for JUnit XML]"
    return cleaned


def _safe_esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _sanitize_gnuplot_str(value: Any, max_len: int = 36) -> str:
    """Strip control/shell-sensitive characters before writing to a gnuplot
    script.
    """
    text = str(value if value is not None else "")
    text = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", text)
    for ch in ("`", '"', "'", "\\", "$", ";"):
        text = text.replace(ch, "_")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 3] + "..."
    return text or "(unnamed)"


def format_short_case_label(name: str, *, max_len: int = 32) -> str:
    """Strip redundant suite/test prefixes while preserving the unique suffix.

    Args:
        name: Full test case or suite name.
        max_len: Maximum character width of the shortened label.

    Returns:
        Shortened display label suitable for chart axes.
    """
    text = str(name or "").strip()
    if not text:
        return "(unnamed)"

    # Strip leading suite prefix like 'gui_e2e:', 'matrix:', 'validate:', 'lua:'
    if ":" in text:
        prefix, remainder = text.split(":", 1)
        if remainder.strip() and re.fullmatch(r"[a-zA-Z0-9_-]+", prefix.strip()):
            text = remainder.strip()

    # Strip redundant test prefixes only if a non-empty suffix remains
    for pref in ("test_gui_", "test_", "qa_"):
        if text.startswith(pref) and len(text) > len(pref):
            text = text[len(pref) :]
            break

    if text.endswith(".py") and len(text) > 3:
        text = text[:-3]

    if len(text) > max_len and max_len >= 8:
        tail_len = max(4, (max_len - 3) // 2 + 2)
        head_len = max_len - 3 - tail_len
        if head_len >= 2:
            text = text[:head_len] + "..." + text[-tail_len:]
        else:
            text = "..." + text[-(max_len - 3) :]
    return text
