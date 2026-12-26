#!/usr/bin/env python3
"""Offline QA Report Generator with Inline SVG & Gnuplot Charts (qa/report_gen.py).

Strictly Python 3 standard library plus optional system `gnuplot` CLI invocation
(shell=False). Generates self-contained dark-mode HTML reports, structured JSON,
flat CSV, and portable Gnuplot scripts/data/PNG charts directly from SQLite
(qa_results/results.db) with zero external JS/CSS/CDN dependencies.
"""

from __future__ import annotations

import argparse
import csv
import html
import io
import json
import math
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Sequence


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.db import QaDatabase, open_qa_db  # noqa: E402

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


def normalize_error_signature(text: str) -> str:
    """Extract and normalize a root error signature for failure clustering.

    Args:
        text: Combined error stdout/stderr text.

    Returns:
        Normalized error signature with PIDs, hex addresses, and timestamps
        stripped.
    """
    raw = str(text or "").strip()
    if not raw:
        return "(no error output)"

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    chosen = ""
    for line in reversed(lines):
        if ERROR_LINE_RE.search(line):
            chosen = line
            break
    if not chosen:
        for line in reversed(lines):
            if not set(line) <= set("-= _"):
                chosen = line
                break
    if not chosen:
        chosen = lines[-1]

    sig = ISO_TS_RE.sub("<TS>", chosen)
    sig = HEX_ADDR_RE.sub("<HEX>", sig)
    sig = PID_KV_RE.sub(r"\1<PID>", sig)
    sig = PID_SPACE_RE.sub(r"\1<PID>", sig)
    sig = TMP_PATH_RE.sub("/tmp/<TMP>", sig)
    sig = USER_HOME_RE.sub("<HOME>", sig)
    sig = re.sub(r"\s+", " ", sig).strip()
    if len(sig) > 180:
        sig = sig[:177] + "..."
    return sig


def build_repro_command(
    suite: str,
    case_name: str,
    gridlock_bin: str = "",
    *,
    profile: str = "",
) -> str:
    """Build a portable copy-pasteable shell repro command.

    Args:
        suite: Suite identifier (``gui_e2e``, ``validate``, ``matrix``,
            ``lua``).
        case_name: Specific test case or suite filename stem.
        gridlock_bin: GridLock binary path recorded in the run.
        profile: Optional matrix profile name.

    Returns:
        Portable shell command string free of user-home paths.
    """
    raw_gl = str(gridlock_bin or "").strip()
    if (
        not raw_gl
        or raw_gl == "(auto/unset)"
        or USER_HOME_RE.search(raw_gl)
        or ".cache/bazel" in raw_gl
    ):
        gl_ref = "../Gridlock/bazel-bin/gridlock"
    else:
        gl_ref = raw_gl

    s = str(suite or "").strip()
    name = str(case_name or "").strip()
    prof = str(profile or "").strip()

    if s == "gui_e2e":
        if re.fullmatch(r"test_gui_[A-Za-z0-9_]+", name):
            rel_path = f"e2e/{name}.py"
            try:
                from e2e.run_all_gui_tests import EXHAUSTIVE_GUI_SUITES

                rel_path = dict(EXHAUSTIVE_GUI_SUITES).get(name, rel_path)
            except ImportError:
                # Fall back to flat path if e2e runner module is unavailable.
                pass
            return f"CI=true GRIDLOCK_BIN={gl_ref} python3 -m unittest -v {rel_path}"
        if name == "pyatspi_smoke":
            return f"CI=true GRIDLOCK_BIN={gl_ref} ./e2e/pyatspi_smoke.py"
        return f"CI=true GRIDLOCK_BIN={gl_ref} ./scripts/run_gui_e2e.sh"
    if s == "validate":
        return "CI=true ./scripts/validate_repo.sh"
    if s == "matrix":
        if prof and re.fullmatch(r"[A-Za-z0-9._-]+", prof):
            return f"CI=true GRIDLOCK_BIN={gl_ref} ./scripts/run_matrix.sh --profile {prof}"
        return f"CI=true GRIDLOCK_BIN={gl_ref} ./scripts/run_matrix.sh"
    if s == "lua":
        return f"CI=true GRIDLOCK_BIN={gl_ref} python3 qa/qa_runner.py --suite lua"
    return f"CI=true GRIDLOCK_BIN={gl_ref} python3 qa/qa_runner.py --suite {s or 'all'}"


def extract_skip_reason(tc: dict[str, Any]) -> str:
    """Extract a concise human-readable skip reason from a skipped test case.

    Args:
        tc: Test case record dictionary with ``profile``, ``stdout``, and
            ``stderr``.

    Returns:
        Concise human-readable skip reason string.
    """
    prof = str(tc.get("profile") or "")
    combined = f"{tc.get('stdout') or ''}\n{tc.get('stderr') or ''}"
    if "dry-run" in prof.lower() or "dry-run" in combined.lower():
        return "dry-run mode"
    m = re.search(r"SKIP\s*\(([^)\n]{1,100})\)", combined)
    if m:
        return _strip_user_home_paths(m.group(1).strip())
    for line in combined.splitlines():
        clean = line.strip()
        if not clean:
            continue
        low = clean.lower()
        if any(
            kw in low
            for kw in ("not installed", "not built", "not found", "missing", "skip", "unavailable", "hidden")
        ):
            out = _strip_user_home_paths(clean)
            return out[:117] + "..." if len(out) > 120 else out
    return "skipped (no explicit reason logged)"


def cluster_failures(
    test_cases: Sequence[dict[str, Any]],
    *,
    gridlock_bin: str = "",
) -> list[dict[str, Any]]:
    """Group failing test cases sharing the same normalized error signature.

    Args:
        test_cases: Sequence of test case dictionaries for a run.
        gridlock_bin: GridLock binary path used for repro commands.

    Returns:
        List of failure-cluster dictionaries sorted by frequency descending.
    """
    buckets: dict[str, list[dict[str, Any]]] = {}
    for tc in test_cases:
        if str(tc.get("status", "")) != "FAIL":
            continue
        source_err = str(tc.get("stderr") or "").strip() or str(tc.get("stdout") or "").strip()
        sig = normalize_error_signature(source_err or str(tc.get("name", "")))
        buckets.setdefault(sig, []).append(dict(tc))

    clusters: list[dict[str, Any]] = []
    for sig, items in buckets.items():
        names = [str(it.get("name", "")) for it in items]
        suites = sorted({str(it.get("suite", "")) for it in items if it.get("suite")})
        repros = [
            build_repro_command(
                str(it.get("suite", "")),
                str(it.get("name", "")),
                gridlock_bin,
                profile=str(it.get("profile", "")),
            )
            for it in items
        ]
        sample = items[0]
        snippet = _strip_user_home_paths(
            (str(sample.get("stderr") or "") or str(sample.get("stdout") or ""))[-600:]
        ).strip()
        clusters.append(
            {
                "signature": sig,
                "count": len(items),
                "cases": names,
                "suites": suites,
                "sample_case": str(sample.get("name", "")),
                "repro_command": repros[0] if repros else "",
                "repro_commands": repros,
                "snippet": snippet,
            }
        )

    clusters.sort(key=lambda c: (-int(c["count"]), str(c["signature"])))
    return clusters


def _identify_dry_run_ids(history_rows: Sequence[dict[str, Any]]) -> set[int]:
    by_run: dict[int, list[str]] = {}
    for row in history_rows:
        rid = int(row.get("run_id", 0) or 0)
        by_run.setdefault(rid, []).append(str(row.get("status", "")))
    dry_ids: set[int] = set()
    for rid, statuses in by_run.items():
        if statuses and all(s == "SKIP" for s in statuses):
            dry_ids.add(rid)
    return dry_ids


def _case_key(tc: dict[str, Any]) -> str:
    suite = str(tc.get("suite", "")).strip()
    name = str(tc.get("name", "")).strip()
    return f"{suite}:{name}" if suite else name


def compute_test_stability(
    history_rows: Sequence[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Compute per-test stability and flake metrics across executed runs.

    Args:
        history_rows: Historical test case rows ordered chronologically.

    Returns:
        Mapping from ``(suite, name, profile)`` key string to pass/fail/flip
        counts and flake rate.
    """
    dry_run_ids = _identify_dry_run_ids(history_rows)
    per_key: dict[str, list[tuple[int, str, str, str]]] = {}
    for row in history_rows:
        rid = int(row.get("run_id", 0) or 0)
        if rid in dry_run_ids:
            continue
        st = str(row.get("status", ""))
        if st not in ("PASS", "FAIL"):
            continue
        key = _case_key(row)
        per_key.setdefault(key, []).append((rid, st, str(row.get("suite", "")), str(row.get("name", ""))))

    result: dict[str, dict[str, Any]] = {}
    for key, entries in per_key.items():
        entries.sort(key=lambda item: item[0])
        statuses = [e[1] for e in entries]
        pass_cnt = sum(1 for s in statuses if s == "PASS")
        fail_cnt = sum(1 for s in statuses if s == "FAIL")
        flips = sum(1 for i in range(1, len(statuses)) if statuses[i] != statuses[i - 1])
        transitions = max(1, len(statuses) - 1)
        flake_rate = round((flips / transitions) * 100.0, 1) if len(statuses) >= 2 else 0.0
        is_flaky = flips > 0
        result[key] = {
            "key": key,
            "suite": entries[-1][2],
            "name": entries[-1][3],
            "pass_count": pass_cnt,
            "fail_count": fail_cnt,
            "executed_runs": len(statuses),
            "flip_count": flips,
            "flake_rate": flake_rate,
            "is_flaky": is_flaky,
            "badge": "FLAKY" if is_flaky else "STABLE",
        }
    return result


def compute_duration_deltas(
    curr_cases: Sequence[dict[str, Any]],
    history_rows: Sequence[dict[str, Any]],
    *,
    window: int = 10,
) -> dict[str, dict[str, Any]]:
    """Compare each current test case duration against its moving average.

    Args:
        curr_cases: Test cases from the current run.
        history_rows: Historical test case rows across prior runs.
        window: Maximum number of recent prior durations per case.

    Returns:
        Mapping from case key to baseline average, delta, and regression flag.
    """
    dry_run_ids = _identify_dry_run_ids(history_rows)
    curr_run_ids = {int(tc["run_id"]) for tc in curr_cases if tc.get("run_id") is not None}

    hist_by_key: dict[str, list[tuple[int, int]]] = {}
    for row in history_rows:
        rid = int(row.get("run_id", 0) or 0)
        if rid in dry_run_ids or rid in curr_run_ids:
            continue
        if str(row.get("status", "")) not in ("PASS", "FAIL"):
            continue
        key = _case_key(row)
        hist_by_key.setdefault(key, []).append((rid, max(0, int(row.get("duration_ms", 0) or 0))))

    out: dict[str, dict[str, Any]] = {}
    for tc in curr_cases:
        key = _case_key(tc)
        curr_ms = max(0, int(tc.get("duration_ms", 0) or 0))
        samples = sorted(hist_by_key.get(key, []), key=lambda item: item[0])[-max(1, int(window)) :]
        if not samples:
            out[key] = {
                "key": key,
                "suite": str(tc.get("suite", "")),
                "name": str(tc.get("name", "")),
                "curr_ms": curr_ms,
                "baseline_avg_ms": None,
                "sample_count": 0,
                "delta_ms": None,
                "delta_pct": None,
                "is_slowdown": False,
            }
            continue
        avg_ms = round(sum(d for _, d in samples) / len(samples))
        delta_ms = curr_ms - avg_ms
        delta_pct = round((delta_ms / avg_ms) * 100.0, 1) if avg_ms > 0 else 0.0
        is_slowdown = bool(
            str(tc.get("status", "")) in ("PASS", "FAIL")
            and avg_ms > 0
            and delta_ms > 1000
            and delta_pct > 50.0
        )
        out[key] = {
            "key": key,
            "suite": str(tc.get("suite", "")),
            "name": str(tc.get("name", "")),
            "curr_ms": curr_ms,
            "baseline_avg_ms": avg_ms,
            "sample_count": len(samples),
            "delta_ms": delta_ms,
            "delta_pct": delta_pct,
            "is_slowdown": is_slowdown,
        }
    return out


def _git_cmd(repo_dir: Path, args: list[str]) -> str | None:
    if not repo_dir.is_dir():
        return None
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo_dir),
            env={**os.environ, "GIT_PAGER": "cat"},
            capture_output=True,
            text=True,
            shell=False,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode == 0:
        val = (proc.stdout or "").strip()
        return val or None
    return None


def collect_environment_metadata(
    repo_root: Path | None = None,
    gridlock_bin: str = "",
) -> dict[str, str]:
    """Collect build and host environment metadata using ``shell=False``.

    Args:
        repo_root: Optional repository root directory.
        gridlock_bin: Optional GridLock binary path for sibling SHA lookup.

    Returns:
        Dictionary of sanitized host OS, Python, Qt, and Git commit metadata.
    """
    root = repo_root or resolve_workspace_root()
    tb_commit = _git_cmd(root, ["rev-parse", "--short", "HEAD"]) or "unknown"
    tb_branch = _git_cmd(root, ["rev-parse", "--abbrev-ref", "HEAD"]) or "unknown"

    gl_commit = "unknown"
    candidates: list[Path] = [root.parent / "Gridlock", root.parent / "GridLock"]
    if gridlock_bin:
        gb_path = Path(gridlock_bin)
        if not gb_path.is_absolute():
            gb_path = (root / gb_path).resolve()
        for parent in gb_path.parents:
            if (parent / ".git").exists():
                candidates.insert(0, parent)
                break
    for cand in candidates:
        sha = _git_cmd(cand, ["rev-parse", "--short", "HEAD"])
        if sha:
            gl_commit = sha
            break

    compositor = (
        os.environ.get("XDG_CURRENT_DESKTOP", "").strip()
        or os.environ.get("WAYLAND_DISPLAY", "").strip()
        or os.environ.get("DISPLAY", "").strip()
        or "headless"
    )
    return {
        "testbed_commit": tb_commit,
        "testbed_branch": tb_branch,
        "gridlock_commit": gl_commit,
        "os_info": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python_version": platform.python_version(),
        "qt_qpa_platform": os.environ.get("QT_QPA_PLATFORM", "").strip() or "(default)",
        "compositor": compositor,
    }


def resolve_workspace_root() -> Path:
    """Resolve the repository root path for report generation.

    Returns:
        Resolved workspace ``Path`` honoring ``BUILD_WORKSPACE_DIRECTORY``.
    """
    ws = os.environ.get("BUILD_WORKSPACE_DIRECTORY", "").strip()
    if ws:
        return Path(ws).resolve()
    return FALLBACK_REPO_ROOT.resolve()


def _as_connection(
    conn_or_db: sqlite3.Connection | QaDatabase,
) -> sqlite3.Connection:
    if isinstance(conn_or_db, QaDatabase):
        conn = conn_or_db.conn
    else:
        conn = conn_or_db
    conn.row_factory = sqlite3.Row
    return conn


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


def _parse_pipe_tables(
    test_cases: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Extract structured polyglot and dialog summary tables from test stdout when
    present.
    """
    polyglot_rows: list[dict[str, str]] = []
    dialog_rows: list[dict[str, str]] = []

    for tc in test_cases:
        stdout = str(tc.get("stdout") or "")
        if "|" not in stdout:
            continue
        lines = [ln.strip() for ln in stdout.splitlines()]
        mode: str | None = None
        headers: list[str] = []

        for line in lines:
            if not line or "|" not in line:
                mode = None
                headers = []
                continue
            parts = [p.strip() for p in line.strip("|").split("|")]
            if all(re.fullmatch(r"[-:\s]+", p or "-") for p in parts):
                continue
            lower_parts = [p.lower() for p in parts]

            if {"language", "target", "status"}.issubset(set(lower_parts)):
                mode = "polyglot"
                headers = lower_parts
                continue
            if ("dialog_name" in lower_parts or "dialog" in lower_parts) and {
                "opened",
                "controls",
                "closed",
            }.issubset(set(lower_parts)):
                mode = "dialog"
                headers = ["dialog_name" if h == "dialog" else h for h in lower_parts]
                continue

            if mode == "polyglot" and len(parts) >= len(headers):
                row = {headers[i]: parts[i] for i in range(len(headers))}
                polyglot_rows.append(row)
            elif mode == "dialog" and len(parts) >= len(headers):
                row = {headers[i]: parts[i] for i in range(len(headers))}
                dialog_rows.append(row)

    return polyglot_rows, dialog_rows


def compute_regression_diff(
    prev_cases: Sequence[dict[str, Any]],
    curr_cases: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Compare previous and current test cases for regressions and fixes.

    Args:
        prev_cases: Test cases from the previous comparable run.
        curr_cases: Test cases from the current run.

    Returns:
        Dictionary classifying ``new_failures``, ``fixed``,
        ``persistent_failures``, and ``duration_deltas``.
    """
    prev_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    for tc in prev_cases:
        key = (str(tc.get("suite", "")), str(tc.get("name", "")), str(tc.get("profile", "")))
        prev_map[key] = dict(tc)

    regressions: list[dict[str, Any]] = []
    fixed: list[dict[str, Any]] = []
    new_cases: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    unchanged_count = 0
    seen_keys: set[tuple[str, str, str]] = set()
    total_duration_delta_ms = 0

    for tc in curr_cases:
        key = (str(tc.get("suite", "")), str(tc.get("name", "")), str(tc.get("profile", "")))
        seen_keys.add(key)
        curr_status = str(tc.get("status", ""))
        curr_ms = int(tc.get("duration_ms", 0) or 0)
        prev = prev_map.get(key)

        if prev is None:
            entry = {
                "suite": key[0],
                "name": key[1],
                "profile": key[2],
                "prev_status": None,
                "curr_status": curr_status,
                "classification": "NEW",
                "duration_delta_ms": None,
            }
            new_cases.append(entry)
            entries.append(entry)
            continue

        prev_status = str(prev.get("status", ""))
        prev_ms = int(prev.get("duration_ms", 0) or 0)
        delta_ms = curr_ms - prev_ms
        total_duration_delta_ms += delta_ms

        if prev_status == "PASS" and curr_status == "FAIL":
            classification = "REGRESSION"
        elif prev_status == "FAIL" and curr_status == "PASS":
            classification = "FIXED"
        elif prev_status == curr_status:
            classification = "UNCHANGED"
            unchanged_count += 1
        else:
            classification = "CHANGED"

        entry = {
            "suite": key[0],
            "name": key[1],
            "profile": key[2],
            "prev_status": prev_status,
            "curr_status": curr_status,
            "classification": classification,
            "duration_delta_ms": delta_ms,
        }
        entries.append(entry)
        if classification == "REGRESSION":
            regressions.append(entry)
        elif classification == "FIXED":
            fixed.append(entry)
        elif classification == "CHANGED":
            changed.append(entry)

    removed_cases: list[dict[str, Any]] = []
    for key, prev in prev_map.items():
        if key not in seen_keys:
            removed_cases.append(
                {
                    "suite": key[0],
                    "name": key[1],
                    "profile": key[2],
                    "prev_status": str(prev.get("status", "")),
                    "curr_status": None,
                    "classification": "REMOVED",
                    "duration_delta_ms": None,
                }
            )

    return {
        "regressions": regressions,
        "fixed": fixed,
        "changed": changed,
        "new_cases": new_cases,
        "removed_cases": removed_cases,
        "unchanged_count": unchanged_count,
        "total_duration_delta_ms": total_duration_delta_ms,
        "entries": entries,
    }


def _fetch_cases_with_artifacts(
    conn: sqlite3.Connection,
    run_id: int,
    suite: str | None = None,
) -> list[dict[str, Any]]:
    if suite:
        tc_rows = conn.execute(
            "SELECT * FROM test_cases WHERE run_id = ? AND suite = ? ORDER BY id ASC",
            (int(run_id), suite),
        ).fetchall()
    else:
        tc_rows = conn.execute(
            "SELECT * FROM test_cases WHERE run_id = ? ORDER BY id ASC",
            (int(run_id),),
        ).fetchall()

    art_rows = conn.execute(
        """
        SELECT a.*
        FROM artifacts a
        JOIN test_cases tc ON tc.id = a.test_case_id
        WHERE tc.run_id = ?
        ORDER BY a.id ASC
        """,
        (int(run_id),),
    ).fetchall()

    by_case: dict[int, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for row in tc_rows:
        item = dict(row)
        item["artifacts"] = []
        by_case[int(item["id"])] = item
        ordered.append(item)

    for art in art_rows:
        parent = by_case.get(int(art["test_case_id"]))
        if parent is not None:
            parent["artifacts"].append(dict(art))

    return ordered


def _find_previous_run_id(
    conn: sqlite3.Connection,
    run_id: int,
    curr_suites: set[str],
    suite_filter: str | None = None,
) -> int | None:
    prev_rows = conn.execute(
        "SELECT id FROM runs WHERE id < ? ORDER BY id DESC LIMIT 30",
        (int(run_id),),
    ).fetchall()
    if not prev_rows:
        return None

    if suite_filter:
        for row in prev_rows:
            pid = int(row["id"])
            cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM test_cases WHERE run_id = ? AND suite = ?",
                (pid, suite_filter),
            ).fetchone()
            if cnt and int(cnt["c"]) > 0:
                return pid
        return None

    if curr_suites:
        for row in prev_rows:
            pid = int(row["id"])
            s_rows = conn.execute(
                "SELECT DISTINCT suite FROM test_cases WHERE run_id = ?",
                (pid,),
            ).fetchall()
            prev_suites = {str(r["suite"]) for r in s_rows}
            if prev_suites == curr_suites or (prev_suites & curr_suites):
                return pid

    return int(prev_rows[0]["id"])


def build_run_metrics(
    conn: sqlite3.Connection | QaDatabase,
    run_id: int | None = None,
    *,
    suite: str | None = None,
    trend_limit: int = 20,
) -> dict[str, Any]:
    """Compute run metrics, trend series, regression diff, and parsed tables.

    Args:
        conn: Open ``sqlite3.Connection`` or ``QaDatabase`` instance.
        run_id: Optional target run ID (defaults to latest run).
        suite: Optional suite filter name.
        trend_limit: Maximum number of historical runs in trend charts.

    Returns:
        Comprehensive metrics dictionary consumed by all report renderers.

    Raises:
        LookupError: If the requested run (or any run) does not exist.
    """
    db_conn = _as_connection(conn)
    suite_filter = (suite or "").strip() or None
    clamped_limit = max(1, min(200, int(trend_limit)))

    if run_id is None:
        latest = db_conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        if latest is None:
            return {
                "run_id": None,
                "run": None,
                "previous_run_id": None,
                "suite_filter": suite_filter,
                "suite_label": suite_filter or "all",
                "pass_count": 0,
                "fail_count": 0,
                "skip_count": 0,
                "total_count": 0,
                "total_duration_ms": 0,
                "pass_rate": 0.0,
                "excluded_dry_runs": 0,
                "environment": collect_environment_metadata(),
                "failure_clusters": [],
                "stability": {},
                "flaky_tests": [],
                "duration_deltas": {},
                "slowdowns": [],
                "skipped_details": [],
                "test_cases": [],
                "trend": [],
                "regression_diff": compute_regression_diff([], []),
                "polyglot_summary": [],
                "dialog_summary": [],
            }
        run_row = dict(latest)
        resolved_id = int(run_row["id"])
    else:
        found = db_conn.execute("SELECT * FROM runs WHERE id = ?", (int(run_id),)).fetchone()
        if found is None:
            raise LookupError(f"Run {run_id} not found")
        run_row = dict(found)
        resolved_id = int(run_row["id"])

    curr_cases = _fetch_cases_with_artifacts(db_conn, resolved_id, suite=suite_filter)
    pass_count = sum(1 for tc in curr_cases if tc["status"] == "PASS")
    fail_count = sum(1 for tc in curr_cases if tc["status"] == "FAIL")
    skip_count = sum(1 for tc in curr_cases if tc["status"] == "SKIP")
    total_count = len(curr_cases)

    executed = pass_count + fail_count
    if executed > 0:
        pass_rate: float | None = round((pass_count / executed) * 100.0, 1)
    elif skip_count > 0:
        pass_rate = None
    else:
        pass_rate = 0.0

    case_duration_sum = sum(int(tc.get("duration_ms", 0) or 0) for tc in curr_cases)
    if suite_filter is not None:
        total_duration_ms = case_duration_sum
    else:
        run_dur = int(run_row.get("duration_ms", 0) or 0)
        total_duration_ms = run_dur if run_dur > 0 else case_duration_sum

    curr_suites = {str(tc["suite"]) for tc in curr_cases}
    if suite_filter:
        suite_label = suite_filter
    elif len(curr_suites) == 1:
        suite_label = next(iter(curr_suites))
    elif curr_suites:
        suite_label = ", ".join(sorted(curr_suites))
    else:
        suite_label = "all"

    prev_run_id = _find_previous_run_id(db_conn, resolved_id, curr_suites, suite_filter=suite_filter)
    prev_cases = (
        _fetch_cases_with_artifacts(db_conn, prev_run_id, suite=suite_filter)
        if prev_run_id is not None
        else []
    )
    reg_diff = compute_regression_diff(prev_cases, curr_cases)

    # Annotate test cases with regression classification for table/CSV
    # convenience
    diff_lookup = {
        (e["suite"], e["name"], e["profile"]): e for e in reg_diff["entries"]
    }
    for tc in curr_cases:
        d_entry = diff_lookup.get((str(tc["suite"]), str(tc["name"]), str(tc["profile"])))
        tc["regression_status"] = d_entry["classification"] if d_entry else "NEW"
        tc["duration_delta_ms"] = d_entry["duration_delta_ms"] if d_entry else None

    # Historical trend across last N executed runs (oldest -> newest),
    # excluding SKIP-only dry-runs
    fetch_window = max(clamped_limit * 4, 80)
    if suite_filter:
        trend_rows = db_conn.execute(
            """
            SELECT
                r.id AS run_id,
                r.timestamp,
                r.git_commit,
                SUM(CASE WHEN tc.status = 'PASS' THEN 1 ELSE 0 END) AS pass_count,
                SUM(CASE WHEN tc.status = 'FAIL' THEN 1 ELSE 0 END) AS fail_count,
                SUM(CASE WHEN tc.status = 'SKIP' THEN 1 ELSE 0 END) AS skip_count,
                COALESCE(SUM(tc.duration_ms), 0) AS duration_ms
            FROM runs r
            JOIN test_cases tc ON tc.run_id = r.id
            WHERE tc.suite = ?
            GROUP BY r.id
            ORDER BY r.id DESC
            LIMIT ?
            """,
            (suite_filter, fetch_window),
        ).fetchall()
    else:
        trend_rows = db_conn.execute(
            """
            SELECT
                id AS run_id,
                timestamp,
                git_commit,
                total_passed AS pass_count,
                total_failed AS fail_count,
                total_skipped AS skip_count,
                duration_ms
            FROM runs
            ORDER BY id DESC
            LIMIT ?
            """,
            (fetch_window,),
        ).fetchall()

    executed_trend_desc: list[dict[str, Any]] = []
    excluded_dry_runs = 0
    for row in trend_rows:
        p_cnt = int(row["pass_count"] or 0)
        f_cnt = int(row["fail_count"] or 0)
        s_cnt = int(row["skip_count"] or 0)
        ex = p_cnt + f_cnt
        if ex == 0:
            if s_cnt > 0:
                excluded_dry_runs += 1
            continue
        if len(executed_trend_desc) < clamped_limit:
            rate = round((p_cnt / ex) * 100.0, 1)
            executed_trend_desc.append(
                {
                    "run_id": int(row["run_id"]),
                    "timestamp": str(row["timestamp"]),
                    "git_commit": str(row["git_commit"]),
                    "pass_count": p_cnt,
                    "fail_count": f_cnt,
                    "skip_count": s_cnt,
                    "pass_rate": rate,
                    "duration_ms": int(row["duration_ms"] or 0),
                }
            )

    trend = list(reversed(executed_trend_desc))
    polyglot_summary, dialog_summary = _parse_pipe_tables(curr_cases)

    # Fetch historical test cases for stability/flakiness & duration
    # moving-average baselines
    hist_run_ids = [int(r["run_id"]) for r in trend_rows]
    if resolved_id not in hist_run_ids:
        hist_run_ids.append(resolved_id)
    history_rows: list[dict[str, Any]] = []
    if hist_run_ids:
        placeholders = ",".join("?" for _ in hist_run_ids)
        if suite_filter:
            h_rows = db_conn.execute(
                f"SELECT run_id, suite, name, profile, status, duration_ms FROM test_cases "
                f"WHERE run_id IN ({placeholders}) AND suite = ? ORDER BY run_id ASC, id ASC",
                (*hist_run_ids, suite_filter),
            ).fetchall()
        else:
            h_rows = db_conn.execute(
                f"SELECT run_id, suite, name, profile, status, duration_ms FROM test_cases "
                f"WHERE run_id IN ({placeholders}) ORDER BY run_id ASC, id ASC",
                tuple(hist_run_ids),
            ).fetchall()
        history_rows = [dict(r) for r in h_rows]

    recorded_gl_bin = str(run_row.get("gridlock_bin") or "")
    env_meta = collect_environment_metadata(gridlock_bin=recorded_gl_bin)
    if run_row.get("git_commit") and str(run_row["git_commit"]) != "unknown":
        env_meta["testbed_commit"] = str(run_row["git_commit"])

    failure_clusters = cluster_failures(curr_cases, gridlock_bin=recorded_gl_bin)
    stability = compute_test_stability(history_rows)
    flaky_tests = sorted(
        (v for v in stability.values() if v["is_flaky"]),
        key=lambda v: (-float(v["flake_rate"]), -int(v["flip_count"]), str(v["key"])),
    )
    duration_deltas = compute_duration_deltas(curr_cases, history_rows, window=10)
    slowdowns = sorted(
        (v for v in duration_deltas.values() if v["is_slowdown"]),
        key=lambda v: (-int(v["delta_ms"] or 0), str(v["key"])),
    )

    skipped_details: list[dict[str, Any]] = []
    for tc in curr_cases:
        key = _case_key(tc)
        repro = build_repro_command(
            str(tc.get("suite", "")),
            str(tc.get("name", "")),
            recorded_gl_bin,
            profile=str(tc.get("profile", "")),
        )
        tc["repro_command"] = repro
        st_info = stability.get(key)
        tc["is_flaky"] = bool(st_info["is_flaky"]) if st_info else False
        tc["flake_rate"] = float(st_info["flake_rate"]) if st_info else 0.0
        tc["flip_count"] = int(st_info["flip_count"]) if st_info else 0

        d_info = duration_deltas.get(key)
        tc["baseline_avg_ms"] = d_info["baseline_avg_ms"] if d_info else None
        tc["baseline_delta_ms"] = d_info["delta_ms"] if d_info else None
        tc["baseline_delta_pct"] = d_info["delta_pct"] if d_info else None
        tc["is_slowdown"] = bool(d_info["is_slowdown"]) if d_info else False

        if str(tc.get("status", "")) == "SKIP":
            reason = extract_skip_reason(tc)
            tc["skip_reason"] = reason
            skipped_details.append(
                {
                    "suite": str(tc.get("suite", "")),
                    "name": str(tc.get("name", "")),
                    "profile": str(tc.get("profile", "")),
                    "reason": reason,
                    "repro_command": repro,
                }
            )
        else:
            tc["skip_reason"] = ""

    return {
        "run_id": resolved_id,
        "run": run_row,
        "previous_run_id": prev_run_id,
        "suite_filter": suite_filter,
        "suite_label": suite_label,
        "pass_count": pass_count,
        "fail_count": fail_count,
        "skip_count": skip_count,
        "total_count": total_count,
        "total_duration_ms": total_duration_ms,
        "pass_rate": pass_rate,
        "excluded_dry_runs": excluded_dry_runs,
        "environment": env_meta,
        "failure_clusters": failure_clusters,
        "stability": stability,
        "flaky_tests": flaky_tests,
        "duration_deltas": duration_deltas,
        "slowdowns": slowdowns,
        "skipped_details": skipped_details,
        "test_cases": curr_cases,
        "trend": trend,
        "regression_diff": reg_diff,
        "polyglot_summary": polyglot_summary,
        "dialog_summary": dialog_summary,
    }


def render_svg_donut(
    pass_count: int,
    fail_count: int,
    skip_count: int,
    *,
    title: str = "Pass / Fail / Skip Breakdown",
) -> str:
    """Render an offline inline SVG donut chart for test status counts.

    Args:
        pass_count: Number of passing test cases.
        fail_count: Number of failing test cases.
        skip_count: Number of skipped test cases.
        title: Chart title text.

    Returns:
        Inline ``<svg>...</svg>`` markup string.
    """
    p = max(0, int(pass_count))
    f = max(0, int(fail_count))
    s = max(0, int(skip_count))
    total = p + f + s
    executed = p + f
    pass_rate = round((p / executed) * 100.0, 1) if executed > 0 else 0.0

    cx, cy, r = 92.0, 108.0, 56.0
    circ = 2.0 * math.pi * r
    segments: list[str] = []

    if total == 0:
        segments.append(
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#334155" stroke-width="20"/>'
        )
        center_main = "0%"
        center_sub = "No tests"
    else:
        offset = 0.0
        for label, count, color in (
            ("PASS", p, STATUS_COLORS["PASS"]),
            ("FAIL", f, STATUS_COLORS["FAIL"]),
            ("SKIP", s, STATUS_COLORS["SKIP"]),
        ):
            if count <= 0:
                continue
            seg_len = (count / total) * circ
            segments.append(
                f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{color}" '
                f'stroke-width="20" stroke-dasharray="{seg_len:.2f} {circ:.2f}" '
                f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {cx} {cy})">'
                f"<title>{label}: {count}</title></circle>"
            )
            offset += seg_len
        if executed == 0 and s > 0:
            center_main = "DRY-RUN"
            center_sub = f"{s} skipped"
        else:
            center_main = f"{pass_rate:.1f}%"
            center_sub = f"{total} total"

    safe_title = _safe_esc(title)
    return (
        f'<svg viewBox="0 0 340 200" width="100%" height="200" role="img" aria-label="{safe_title}">'
        f'<rect x="0" y="0" width="340" height="200" rx="10" fill="#0f172a"/>'
        f'<text x="16" y="26" fill="#e2e8f0" font-size="13" font-weight="700">{safe_title}</text>'
        + "".join(segments)
        + f'<text x="{cx}" y="{cy + 4}" text-anchor="middle" fill="#f8fafc" font-size="19" font-weight="700">{_safe_esc(center_main)}</text>'
        + f'<text x="{cx}" y="{cy + 22}" text-anchor="middle" fill="#94a3b8" font-size="11">{_safe_esc(center_sub)}</text>'
        + f'<rect x="186" y="64" width="12" height="12" rx="3" fill="{STATUS_COLORS["PASS"]}"/>'
        + f'<text x="206" y="74" fill="#cbd5e1" font-size="12">PASS: {p}</text>'
        + f'<rect x="186" y="96" width="12" height="12" rx="3" fill="{STATUS_COLORS["FAIL"]}"/>'
        + f'<text x="206" y="106" fill="#cbd5e1" font-size="12">FAIL: {f}</text>'
        + f'<rect x="186" y="128" width="12" height="12" rx="3" fill="{STATUS_COLORS["SKIP"]}"/>'
        + f'<text x="206" y="138" fill="#cbd5e1" font-size="12">SKIP: {s}</text>'
        + "</svg>"
    )


def render_svg_duration_bars(
    test_cases: Sequence[dict[str, Any]],
    *,
    max_bars: int = 12,
    title: str = "Test Duration (seconds, slowest first)",
) -> str:
    """Render an offline horizontal SVG duration bar chart (slowest first).

    Args:
        test_cases: Sequence of test case dictionaries with ``duration_ms``.
        max_bars: Maximum number of slowest bars to render.
        title: Chart title text.

    Returns:
        Inline ``<svg>...</svg>`` markup string.
    """
    sorted_cases = sorted(
        test_cases,
        key=lambda tc: (-int(tc.get("duration_ms", 0) or 0), str(tc.get("name", ""))),
    )[: max(1, int(max_bars))]

    safe_title = _safe_esc(title)
    if not sorted_cases:
        return (
            f'<svg viewBox="0 0 540 120" width="100%" height="120" role="img" aria-label="{safe_title}">'
            f'<rect x="0" y="0" width="540" height="120" rx="10" fill="#0f172a"/>'
            f'<text x="16" y="26" fill="#e2e8f0" font-size="13" font-weight="700">{safe_title}</text>'
            f'<text x="270" y="72" text-anchor="middle" fill="#94a3b8" font-size="12">No test cases recorded.</text>'
            "</svg>"
        )

    row_h = 24
    top_pad = 40
    height = top_pad + len(sorted_cases) * row_h + 16
    label_x = 16
    bar_x = 200
    bar_max_w = 265
    max_ms = max(1, max(int(tc.get("duration_ms", 0) or 0) for tc in sorted_cases))

    parts = [
        f'<svg viewBox="0 0 540 {height}" width="100%" height="{height}" role="img" aria-label="{safe_title}">',
        f'<rect x="0" y="0" width="540" height="{height}" rx="10" fill="#0f172a"/>',
        f'<text x="16" y="25" fill="#e2e8f0" font-size="13" font-weight="700">{safe_title}</text>',
    ]

    for idx, tc in enumerate(sorted_cases):
        y = top_pad + idx * row_h
        ms = max(0, int(tc.get("duration_ms", 0) or 0))
        secs = ms / 1000.0
        full_label = f"{tc.get('suite', '')}:{tc.get('name', '')}".strip(":")
        short_label = format_short_case_label(full_label, max_len=26)
        color = STATUS_COLORS.get(str(tc.get("status", "")), "#38bdf8")
        bar_w = max(3.0, (ms / max_ms) * bar_max_w) if ms > 0 else 3.0

        parts.append(
            f'<text x="{label_x}" y="{y + 13}" fill="#cbd5e1" font-size="11">{_safe_esc(short_label)}</text>'
        )
        parts.append(
            f'<rect x="{bar_x}" y="{y + 2}" width="{bar_w:.1f}" height="14" rx="3" fill="{color}">'
            f"<title>{_safe_esc(full_label)}: {secs:.3f}s ({_safe_esc(tc.get('status', ''))})</title></rect>"
        )
        parts.append(
            f'<text x="{bar_x + bar_max_w + 10}" y="{y + 13}" fill="#94a3b8" font-size="11">{secs:.2f}s</text>'
        )

    parts.append("</svg>")
    return "".join(parts)


def render_svg_trend_line(
    trend: Sequence[dict[str, Any]],
    *,
    title: str = "Historical Pass-Rate Trend (%)",
    excluded_dry_runs: int = 0,
) -> str:
    """Render an offline inline SVG polyline chart for historical pass rates.

    Args:
        trend: Sequence of historical run trend dictionaries.
        title: Chart title text.
        excluded_dry_runs: Count of dry-run entries excluded from the trend.

    Returns:
        Inline ``<svg>...</svg>`` markup string.
    """
    valid_trend = [item for item in trend if item.get("pass_rate") is not None]
    dry_note = ""
    if excluded_dry_runs > 0:
        noun = "dry-run" if excluded_dry_runs == 1 else "dry-runs"
        dry_note = f" ({excluded_dry_runs} {noun} excluded)"
    safe_title = _safe_esc(title)
    safe_note = _safe_esc(dry_note)
    w, h = 540, 200
    if not valid_trend:
        empty_msg = (
            f"No executed runs in history{dry_note}."
            if excluded_dry_runs > 0
            else "No run history available."
        )
        return (
            f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}" role="img" aria-label="{safe_title}">'
            f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#0f172a"/>'
            f'<text x="16" y="25" fill="#e2e8f0" font-size="13" font-weight="700">{safe_title}</text>'
            f'<text x="{w // 2}" y="{h // 2 + 6}" text-anchor="middle" fill="#94a3b8" font-size="12">{_safe_esc(empty_msg)}</text>'
            "</svg>"
        )

    left, right, top, bottom = 46.0, 22.0, 42.0, 32.0
    plot_w = w - left - right
    plot_h = h - top - bottom

    parts = [
        f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}" role="img" aria-label="{safe_title}">',
        f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#0f172a"/>',
        f'<text x="16" y="25" fill="#e2e8f0" font-size="13" font-weight="700">{safe_title}</text>',
    ]
    if safe_note:
        parts.append(
            f'<text x="{w - 16}" y="25" text-anchor="end" fill="#94a3b8" font-size="10">{safe_note.strip()}</text>'
        )

    for pct in (0, 50, 100):
        gy = top + plot_h * (1.0 - pct / 100.0)
        parts.append(
            f'<line x1="{left:.1f}" y1="{gy:.1f}" x2="{w - right:.1f}" y2="{gy:.1f}" '
            'stroke="#1e293b" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{left - 8:.1f}" y="{gy + 4:.1f}" text-anchor="end" fill="#64748b" font-size="10">{pct}%</text>'
        )

    n = len(valid_trend)
    coords: list[tuple[float, float, dict[str, Any]]] = []
    for idx, item in enumerate(valid_trend):
        rate = max(0.0, min(100.0, float(item.get("pass_rate", 0.0) or 0.0)))
        x = left + (plot_w * 0.5 if n == 1 else (idx / (n - 1)) * plot_w)
        y = top + plot_h * (1.0 - rate / 100.0)
        coords.append((x, y, item))

    poly_points = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in coords)
    parts.append(
        f'<polyline fill="none" stroke="#22d3ee" stroke-width="2.5" points="{poly_points}"/>'
    )

    label_step = max(1, math.ceil(n / 8))
    for idx, (x, y, item) in enumerate(coords):
        rate = float(item.get("pass_rate", 0.0) or 0.0)
        dot_color = "#22c55e" if rate >= 99.9 else ("#f59e0b" if rate >= 50.0 else "#ef4444")
        rid = item.get("run_id", idx + 1)
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{dot_color}" stroke="#0f172a" stroke-width="1.5">'
            f"<title>Run #{_safe_esc(rid)}: {rate:.1f}%</title></circle>"
        )
        if idx % label_step == 0 or idx == n - 1:
            parts.append(
                f'<text x="{x:.1f}" y="{h - 10}" text-anchor="middle" fill="#94a3b8" font-size="10">#{_safe_esc(rid)}</text>'
            )

    parts.append("</svg>")
    return "".join(parts)


def generate_gnuplot_script(
    metrics: dict[str, Any],
    *,
    output_prefix: str = "report_run_latest",
    terminal: str = "pngcairo",
) -> str:
    """Build a self-contained dark-mode Gnuplot script using inline datablocks.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.
        output_prefix: Output filename stem for generated charts.
        terminal: Gnuplot terminal name (e.g., ``pngcairo`` or ``svg``).

    Returns:
        Complete Gnuplot script source string.
    """
    run_id = metrics.get("run_id")
    run_label = f"Run #{run_id}" if run_id is not None else "No Runs"
    suite_label = _sanitize_gnuplot_str(metrics.get("suite_label") or "all", 36)
    safe_prefix = re.sub(r"[^a-zA-Z0-9._-]", "_", output_prefix)

    term_lower = terminal.lower()
    if term_lower == "svg":
        term_line = "set terminal svg size 1600,950 noenhanced font 'Sans,11' background rgb '#0b1120'"
        out_file = f"{safe_prefix}_gnuplot.svg"
    elif term_lower == "dumb":
        term_line = "set terminal dumb size 100,34"
        out_file = ""
    else:
        term_line = "set terminal pngcairo size 1600,950 noenhanced font 'Sans,11' background rgb '#0b1120'"
        out_file = f"{safe_prefix}_gnuplot.png"

    pass_cnt = int(metrics.get("pass_count", 0) or 0)
    fail_cnt = int(metrics.get("fail_count", 0) or 0)
    skip_cnt = int(metrics.get("skip_count", 0) or 0)
    total_cnt = pass_cnt + fail_cnt + skip_cnt
    status_max = max(1, pass_cnt, fail_cnt, skip_cnt)

    def _pct_str(cnt: int) -> str:
        pct = (cnt / total_cnt * 100.0) if total_cnt > 0 else 0.0
        return f"{cnt} ({pct:.0f}%)"

    # Horizontal status bars (top -> bottom: PASS, FAIL, SKIP)
    status_lines = [
        f'2 "PASS" {pass_cnt} 0x22c55e "{_pct_str(pass_cnt)}"',
        f'1 "FAIL" {fail_cnt} 0xef4444 "{_pct_str(fail_cnt)}"',
        f'0 "SKIP" {skip_cnt} 0xf59e0b "{_pct_str(skip_cnt)}"',
    ]

    # Top 12 slowest test cases plotted horizontally with slowest at top
    sorted_cases = sorted(
        metrics.get("test_cases") or [],
        key=lambda tc: (-int(tc.get("duration_ms", 0) or 0), str(tc.get("name", ""))),
    )[:12]
    dur_lines: list[str] = []
    max_dur_s = 0.1
    if sorted_cases:
        n_cases = len(sorted_cases)
        for idx, tc in enumerate(sorted_cases):
            y_pos = n_cases - 1 - idx
            secs = max(0.0, int(tc.get("duration_ms", 0) or 0) / 1000.0)
            max_dur_s = max(max_dur_s, secs)
            raw_lbl = f"{tc.get('suite', '')}:{tc.get('name', '')}".strip(":")
            short_lbl = _sanitize_gnuplot_str(format_short_case_label(raw_lbl, max_len=28), 28)
            color_hex = STATUS_COLORS.get(str(tc.get("status", "")), "#38bdf8").lstrip("#")
            dur_lines.append(f'{y_pos} "{short_lbl}" {secs:.4f} 0x{color_hex}')
    else:
        n_cases = 1
        dur_lines.append('0 "(no tests)" 0.0000 0x64748b')

    # Historical trend (executed runs only; SKIP-only dry-runs already excluded)
    valid_trend = [
        item for item in (metrics.get("trend") or []) if item.get("pass_rate") is not None
    ]
    excluded_dry_runs = int(metrics.get("excluded_dry_runs", 0) or 0)
    dry_note = ""
    if excluded_dry_runs > 0:
        noun = "dry-run" if excluded_dry_runs == 1 else "dry-runs"
        dry_note = f"({excluded_dry_runs} {noun} excluded)"

    trend_lines: list[str] = []
    has_trend = len(valid_trend) > 0
    if has_trend:
        for idx, item in enumerate(valid_trend):
            rid = _sanitize_gnuplot_str(f"#{item.get('run_id', idx + 1)}", 12)
            rate = max(0.0, min(100.0, float(item.get("pass_rate", 0.0) or 0.0)))
            trend_lines.append(f'{idx} "{rid}" {rate:.1f}')
    else:
        trend_lines.append('0 "(none)" 0.0')

    reg = metrics.get("regression_diff") or {}
    reg_cnt = len(reg.get("regressions") or [])
    fix_cnt = len(reg.get("fixed") or [])
    raw_pass_rate = metrics.get("pass_rate")
    rate_str = "N/A (dry-run)" if raw_pass_rate is None else f"{float(raw_pass_rate):.1f}%"
    dur_s = (int(metrics.get("total_duration_ms", 0) or 0)) / 1000.0

    header_title = _sanitize_gnuplot_str(
        f"GridLock QA Report - {run_label} | Suite: {suite_label}",
        120,
    )
    subtitle_parts = [
        f"Pass Rate: {rate_str}",
        f"PASS: {pass_cnt}  FAIL: {fail_cnt}  SKIP: {skip_cnt}",
        f"Duration: {dur_s:.2f}s",
        f"Regressions: {reg_cnt}",
        f"Fixed: {fix_cnt}",
    ]
    if dry_note:
        subtitle_parts.append(dry_note)
    header_subtitle = _sanitize_gnuplot_str(" | ".join(subtitle_parts), 150)

    trend_title = "Historical Pass-Rate Trend (%)"
    if dry_note:
        trend_title = f"{trend_title}  {dry_note}"

    out_stmt = f"set output '{out_file}'" if out_file else "# stdout terminal"
    lines = [
        "# Auto-generated offline Gnuplot report script by qa/report_gen.py",
        term_line,
        out_stmt,
        "set border 3 lc rgb '#475569'",
        "set key textcolor rgb '#e2e8f0'",
        "set tics nomirror tc rgb '#cbd5e1' font 'Sans,9.5'",
        "set title tc rgb '#f8fafc' font 'Sans,11.5'",
        "set xlabel tc rgb '#cbd5e1' font 'Sans,10'",
        "set ylabel tc rgb '#cbd5e1' font 'Sans,10'",
        "",
        "$STATUS << EOD",
        *status_lines,
        "EOD",
        "",
        "$DURATIONS << EOD",
        *dur_lines,
        "EOD",
        "",
        "$TREND << EOD",
        *trend_lines,
        "EOD",
        "",
        "set multiplot",
        f'set label 901 "{header_title}" at screen 0.50, 0.968 center tc rgb "#f8fafc" font "Sans,15"',
        f'set label 902 "{header_subtitle}" at screen 0.50, 0.934 center tc rgb "#94a3b8" font "Sans,10"',
        "",
        "# Panel 1 (Top-Left): Horizontal Status Breakdown",
        "set origin 0.02, 0.49",
        "set size 0.43, 0.40",
        "set lmargin 10",
        "set rmargin 6",
        "set tmargin 3",
        "set bmargin 4",
        'set title "Status Breakdown (Count & Share)" tc rgb "#f8fafc" font "Sans,11.5"',
        "set style fill solid 0.88 border lc rgb '#0f172a'",
        "unset grid",
        "set grid xtics lc rgb '#1e293b' lw 1 dt 2",
        f"set xrange [0:{status_max * 1.42:.2f}]",
        "set yrange [-0.65:2.65]",
        "set xlabel 'Test Cases' tc rgb '#cbd5e1' font 'Sans,10'",
        "unset ylabel",
        "set xtics tc rgb '#cbd5e1' font 'Sans,9.5'",
        "set ytics tc rgb '#e2e8f0' font 'Sans,10'",
        "unset key",
        "plot $STATUS using ($3/2.0):1:($3/2.0):(0.30):4:ytic(2) with boxxyerror lc rgb variable notitle, \\",
        "     $STATUS using ($3):1:(sprintf(' %s', stringcolumn(5))) with labels left offset 0.5,0 tc rgb '#e2e8f0' font 'Sans,10' notitle",
        "unset label 901",
        "unset label 902",
        "",
        "# Panel 2 (Top-Right): Horizontal Duration Bars (slowest at top)",
        "set origin 0.47, 0.49",
        "set size 0.51, 0.40",
        "set lmargin 24",
        "set rmargin 6",
        "set tmargin 3",
        "set bmargin 4",
        'set title "Test Case Duration (seconds, slowest first)" tc rgb "#f8fafc" font "Sans,11.5"',
        "set grid xtics lc rgb '#1e293b' lw 1 dt 2",
        f"set xrange [0:{max_dur_s * 1.26:.4f}]",
        f"set yrange [-0.65:{max(0, n_cases - 1) + 0.65:.2f}]",
        "set xlabel 'Duration (seconds)' tc rgb '#cbd5e1' font 'Sans,10'",
        "unset ylabel",
        "set xtics tc rgb '#cbd5e1' font 'Sans,9.5'",
        "set ytics tc rgb '#e2e8f0' font 'Sans,9.5'",
        "plot $DURATIONS using ($3/2.0):1:($3/2.0):(0.32):4:ytic(2) with boxxyerror lc rgb variable notitle, \\",
        "     $DURATIONS using ($3):1:(sprintf(' %.2fs', $3)) with labels left offset 0.5,0 tc rgb '#e2e8f0' font 'Sans,9.5' notitle",
        "",
        "# Panel 3 (Bottom Full-Width): Historical Pass-Rate Trend",
        "set origin 0.02, 0.03",
        "set size 0.96, 0.42",
        "set lmargin 10",
        "set rmargin 4",
        "set tmargin 3",
        "set bmargin 4.5",
        f'set title "{_sanitize_gnuplot_str(trend_title, 110)}" tc rgb "#f8fafc" font "Sans,11.5"',
        "unset grid",
        "set grid ytics lc rgb '#1e293b' lw 1 dt 2",
        "set xlabel 'Run ID' tc rgb '#cbd5e1' font 'Sans,10'",
        "set ylabel 'Pass Rate (%)' tc rgb '#cbd5e1' font 'Sans,10'",
        "set xtics norotate center tc rgb '#cbd5e1' font 'Sans,9.5'",
        "set ytics 0,25,100 tc rgb '#cbd5e1' font 'Sans,9.5'",
        f"set xrange [-0.5:{max(0, len(trend_lines) - 1) + 0.5:.1f}]",
        "set yrange [0:115]",
    ]
    if has_trend:
        lines.extend(
            [
                "plot $TREND using 1:3:xtic(2) with linespoints lw 2.5 pt 7 ps 1.4 lc rgb '#38bdf8' notitle, \\",
                "     $TREND using 1:3:(sprintf('%.0f%%', $3)) with labels offset 0,1.0 tc rgb '#e2e8f0' font 'Sans,9.5' notitle",
            ]
        )
    else:
        lines.extend(
            [
                'set label 903 "No executed runs in history (dry-runs excluded)" at graph 0.5, 0.5 center tc rgb "#94a3b8" font "Sans,11"',
                "plot $TREND using 1:(NaN):xtic(2) with points notitle",
                "unset label 903",
            ]
        )

    lines.extend(
        [
            "",
            "unset multiplot",
            "unset output",
            "",
        ]
    )
    return "\n".join(lines)


def _write_gnuplot_data_files(
    metrics: dict[str, Any],
    out_dir: Path,
    prefix: str,
) -> list[Path]:
    """Write TSV .dat files alongside the .gp script for ad-hoc gnuplot
    exploration.
    """
    durations_path = out_dir / f"{prefix}_durations.dat"
    trend_path = out_dir / f"{prefix}_trend.dat"

    sorted_cases = sorted(
        metrics.get("test_cases") or [],
        key=lambda tc: (-int(tc.get("duration_ms", 0) or 0), str(tc.get("name", ""))),
    )
    dur_rows = ["# index\tsuite\tname\tstatus\tduration_s"]
    for idx, tc in enumerate(sorted_cases):
        secs = max(0.0, int(tc.get("duration_ms", 0) or 0) / 1000.0)
        s_name = _sanitize_gnuplot_str(tc.get("suite", ""), 32)
        t_name = _sanitize_gnuplot_str(tc.get("name", ""), 64)
        st = _sanitize_gnuplot_str(tc.get("status", ""), 12)
        dur_rows.append(f"{idx}\t{s_name}\t{t_name}\t{st}\t{secs:.4f}")
    durations_path.write_text("\n".join(dur_rows) + "\n", encoding="utf-8")

    trend_rows = ["# index\trun_id\tpass_rate_pct\tduration_s"]
    for idx, item in enumerate(metrics.get("trend") or []):
        rid = int(item.get("run_id", idx + 1) or 0)
        rate = float(item.get("pass_rate", 0.0) or 0.0)
        secs = max(0.0, int(item.get("duration_ms", 0) or 0) / 1000.0)
        trend_rows.append(f"{idx}\t{rid}\t{rate:.1f}\t{secs:.4f}")
    trend_path.write_text("\n".join(trend_rows) + "\n", encoding="utf-8")

    return [durations_path, trend_path]


def render_gnuplot_reports(
    metrics: dict[str, Any],
    out_dir: str | Path,
    *,
    gnuplot_bin: str | None = None,
    terminal: str = "pngcairo",
) -> dict[str, Any]:
    """Write ``.gp``/``.dat`` files and render Gnuplot charts if installed.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.
        out_dir: Destination directory for script, data, and chart files.
        gnuplot_bin: Optional explicit path to the ``gnuplot`` executable.
        terminal: Gnuplot terminal name (``pngcairo`` or ``svg``).

    Returns:
        Metadata dictionary describing written files and render status.
    """
    target_dir = Path(out_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    run_id = metrics.get("run_id")
    prefix = f"report_run_{run_id}" if run_id is not None else "report_run_latest"

    script_text = generate_gnuplot_script(metrics, output_prefix=prefix, terminal=terminal)
    script_path = target_dir / f"{prefix}.gp"
    script_path.write_text(script_text, encoding="utf-8")
    data_files = _write_gnuplot_data_files(metrics, target_dir, prefix)

    resolved_gp = gnuplot_bin if gnuplot_bin is not None else shutil.which("gnuplot")
    result: dict[str, Any] = {
        "script_path": str(script_path),
        "data_files": [str(p) for p in data_files],
        "png_path": None,
        "svg_path": None,
        "rendered": False,
        "gnuplot_bin": resolved_gp,
        "error": None,
    }
    if not resolved_gp or not Path(resolved_gp).is_file():
        result["error"] = "gnuplot binary not found"
        return result

    try:
        proc = subprocess.run(
            [str(resolved_gp), str(script_path)],
            cwd=str(target_dir),
            capture_output=True,
            text=True,
            shell=False,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        result["error"] = str(exc)
        return result

    if proc.returncode != 0:
        result["error"] = (proc.stderr or proc.stdout or f"gnuplot exited {proc.returncode}").strip()
        return result

    if terminal.lower() == "svg":
        svg_path = target_dir / f"{prefix}_gnuplot.svg"
        if svg_path.is_file():
            result["svg_path"] = str(svg_path)
            result["rendered"] = True
    else:
        png_path = target_dir / f"{prefix}_gnuplot.png"
        if png_path.is_file():
            result["png_path"] = str(png_path)
            result["rendered"] = True
    return result


def render_gnuplot_png_bytes(
    metrics: dict[str, Any],
    *,
    gnuplot_bin: str | None = None,
) -> bytes | None:
    """Render a Gnuplot multiplot PNG in a temp directory and return bytes.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.
        gnuplot_bin: Optional explicit path to the ``gnuplot`` executable.

    Returns:
        Raw PNG byte payload, or ``None`` if ``gnuplot`` is unavailable or
        rendering fails.
    """
    resolved_gp = gnuplot_bin if gnuplot_bin is not None else shutil.which("gnuplot")
    if not resolved_gp:
        return None
    with tempfile.TemporaryDirectory(prefix="gridlock-gnuplot-") as tmp:
        res = render_gnuplot_reports(metrics, Path(tmp), gnuplot_bin=resolved_gp, terminal="pngcairo")
        if res["rendered"] and res["png_path"]:
            return Path(res["png_path"]).read_bytes()
    return None


def _render_summary_table_html(
    title: str,
    rows: Sequence[dict[str, str]],
) -> str:
    if not rows:
        return ""
    cols = list(rows[0].keys())
    head = "".join(f"<th>{_safe_esc(c)}</th>" for c in cols)
    body_rows = []
    for row in rows:
        cells = "".join(f"<td>{_safe_esc(row.get(c, ''))}</td>" for c in cols)
        body_rows.append(f"<tr>{cells}</tr>")
    return (
        f'<section class="panel"><h2>{_safe_esc(title)}</h2>'
        f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead>'
        f'<tbody>{"".join(body_rows)}</tbody></table></div></section>'
    )


def generate_html_report(metrics: dict[str, Any]) -> str:
    """Generate a standalone, offline-safe dark-mode HTML QA report.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.

    Returns:
        Complete HTML document string with embedded SVG charts.
    """
    run_id = metrics.get("run_id")
    run_info = metrics.get("run") or {}
    env_meta = metrics.get("environment") or {}
    run_title = f"Run #{run_id}" if run_id is not None else "No Runs"
    pass_cnt = int(metrics.get("pass_count", 0) or 0)
    fail_cnt = int(metrics.get("fail_count", 0) or 0)
    skip_cnt = int(metrics.get("skip_count", 0) or 0)
    raw_pass_rate = metrics.get("pass_rate")
    pass_rate_display = "N/A (dry-run)" if raw_pass_rate is None else f"{float(raw_pass_rate):.1f}%"
    dur_ms = int(metrics.get("total_duration_ms", 0) or 0)
    excluded_dry = int(metrics.get("excluded_dry_runs", 0) or 0)

    donut_svg = render_svg_donut(pass_cnt, fail_cnt, skip_cnt)
    bars_svg = render_svg_duration_bars(metrics.get("test_cases") or [])
    trend_svg = render_svg_trend_line(
        metrics.get("trend") or [],
        excluded_dry_runs=excluded_dry,
    )

    reg_diff = metrics.get("regression_diff") or {}
    regressions = reg_diff.get("regressions") or []
    fixed = reg_diff.get("fixed") or []
    flaky_tests = metrics.get("flaky_tests") or []
    slowdowns = metrics.get("slowdowns") or []
    clusters = metrics.get("failure_clusters") or []
    skipped_details = metrics.get("skipped_details") or []
    prev_id = metrics.get("previous_run_id")

    alert_items: list[str] = []
    for item in regressions:
        delta = item.get("duration_delta_ms")
        delta_txt = f" ({delta:+d} ms)" if isinstance(delta, int) else ""
        alert_items.append(
            f'<li><span class="badge FAIL">REGRESSION</span> '
            f'<strong>{_safe_esc(item.get("suite"))} / {_safe_esc(item.get("name"))}</strong>'
            f'{_safe_esc(delta_txt)}</li>'
        )
    for item in flaky_tests:
        alert_items.append(
            f'<li><span class="badge SKIP">FLAKY</span> '
            f'<strong>{_safe_esc(item.get("suite"))} / {_safe_esc(item.get("name"))}</strong> '
            f'<span class="muted">({int(item.get("flip_count", 0))} flips, '
            f'{float(item.get("flake_rate", 0.0)):.1f}% flake rate across '
            f'{int(item.get("executed_runs", 0))} runs)</span></li>'
        )
    for item in slowdowns:
        alert_items.append(
            f'<li><span class="badge SKIP">SLOWDOWN</span> '
            f'<strong>{_safe_esc(item.get("suite"))} / {_safe_esc(item.get("name"))}</strong> '
            f'<span class="muted">({int(item.get("curr_ms", 0)) / 1000.0:.2f}s vs '
            f'{int(item.get("baseline_avg_ms") or 0) / 1000.0:.2f}s avg, '
            f'+{float(item.get("delta_pct") or 0.0):.1f}%)</span></li>'
        )
    for item in fixed:
        delta = item.get("duration_delta_ms")
        delta_txt = f" ({delta:+d} ms)" if isinstance(delta, int) else ""
        alert_items.append(
            f'<li><span class="badge PASS">FIXED</span> '
            f'<strong>{_safe_esc(item.get("suite"))} / {_safe_esc(item.get("name"))}</strong>'
            f'{_safe_esc(delta_txt)}</li>'
        )

    if prev_id is None and not alert_items:
        triage_alerts_html = '<p class="muted">No regressions, flakes, or slowdowns detected.</p>'
    elif not alert_items:
        triage_alerts_html = (
            f'<p class="muted">Compared against Run #{_safe_esc(prev_id)}: '
            f'0 regressions, 0 flaky tests, 0 slowdowns, {int(reg_diff.get("unchanged_count", 0))} unchanged.</p>'
        )
    else:
        cmp_prefix = f"Compared against Run #{_safe_esc(prev_id)}: " if prev_id is not None else ""
        triage_alerts_html = (
            f'<p class="muted">{cmp_prefix}{len(regressions)} regression(s), '
            f'{len(flaky_tests)} flaky, {len(slowdowns)} slowdown(s), {len(fixed)} fixed.</p>'
            f'<ul class="diff-list">{"".join(alert_items)}</ul>'
        )

    # Failure Signature Clusters section (triage-first!)
    cluster_cards: list[str] = []
    for cl in clusters:
        affected = ", ".join(f"<code>{_safe_esc(c)}</code>" for c in (cl.get("cases") or []))
        repro = _safe_esc(cl.get("repro_command", ""))
        cluster_cards.append(
            '<div class="triage-card">'
            f'<div><span class="badge FAIL">{int(cl.get("count", 0))} failure(s)</span> '
            f'<code>{_safe_esc(cl.get("signature", ""))}</code></div>'
            f'<div class="muted" style="margin-top:0.35rem;">Affected: {affected}</div>'
            f'<div class="repro-box"><span>Repro:</span> <code>{repro}</code></div>'
            "</div>"
        )
    clusters_html = (
        '<section class="panel"><h2>Failure Signature Clusters</h2>'
        + ("".join(cluster_cards) if cluster_cards else '<p class="muted">Zero failures in this run.</p>')
        + "</section>"
    )

    # Failing Test Cards (inline logs + repro commands, placed before passing
    # table)
    fail_cards: list[str] = []
    for tc in metrics.get("test_cases") or []:
        if str(tc.get("status", "")) != "FAIL":
            continue
        arts = tc.get("artifacts") or []
        art_html = (
            " | Artifacts: " + ", ".join(f"<code>{_safe_esc(a.get('file_path', ''))}</code>" for a in arts)
            if arts
            else ""
        )
        fail_cards.append(
            '<div class="triage-card fail-card">'
            f'<div><span class="badge FAIL">FAIL</span> '
            f'<strong>{_safe_esc(tc.get("suite", ""))} / {_safe_esc(tc.get("name", ""))}</strong> '
            f'<span class="muted">({int(tc.get("duration_ms", 0) or 0) / 1000.0:.2f}s){art_html}</span></div>'
            f'<div class="repro-box"><span>Repro:</span> <code>{_safe_esc(tc.get("repro_command", ""))}</code></div>'
            f'<div class="log-label">STDERR</div><pre class="console stderr">{_safe_esc(tc.get("stderr") or "(empty)")}</pre>'
            f'<div class="log-label">STDOUT</div><pre class="console">{_safe_esc(tc.get("stdout") or "(empty)")}</pre>'
            "</div>"
        )
    failing_section_html = (
        f'<section class="panel"><h2>Failing Test Details ({len(fail_cards)})</h2>{"".join(fail_cards)}</section>'
        if fail_cards
        else ""
    )

    # Explicit Skip Reasons section
    skip_section_html = ""
    if skipped_details:
        skip_rows = "".join(
            "<tr>"
            f"<td>{_safe_esc(s['suite'])}</td>"
            f"<td><code>{_safe_esc(s['name'])}</code></td>"
            f"<td>{_safe_esc(s['reason'])}</td>"
            f"<td><code>{_safe_esc(s['repro_command'])}</code></td>"
            "</tr>"
            for s in skipped_details
        )
        skip_section_html = (
            f'<section class="panel"><h2>Explicit Skip Reasons ({len(skipped_details)})</h2>'
            '<div class="table-wrap"><table><thead>'
            '<tr><th>Suite</th><th>Test Case</th><th>Reason</th><th>Repro</th></tr>'
            f"</thead><tbody>{skip_rows}</tbody></table></div></section>"
        )

    polyglot_html = _render_summary_table_html(
        "Polyglot Language Summary", metrics.get("polyglot_summary") or []
    )
    dialog_html = _render_summary_table_html(
        "Dialog Audit Summary", metrics.get("dialog_summary") or []
    )

    # Test Coverage Breakdown section (per-suite summary, assertions, and
    # parsed unittest sub-tests)
    cov_rows_html: list[str] = []
    seen_categories: set[str] = set()
    for tc in metrics.get("test_cases") or []:
        tc_name = str(tc.get("name", ""))
        tc_suite = str(tc.get("suite", ""))
        st = str(tc.get("status", ""))
        secs = (int(tc.get("duration_ms", 0) or 0)) / 1000.0
        cov = get_suite_coverage_info(tc_name)
        cat = str(cov["category"])
        seen_categories.add(cat)
        subtests = extract_subtests(str(tc.get("stderr") or ""))

        assertions_li = "".join(
            f"<li>{_safe_esc(a)}</li>" for a in (cov.get("assertions") or [])
        )
        assertions_block = (
            f'<div class="cov-subhead">Key Verified Behaviors</div><ul class="cov-list">{assertions_li}</ul>'
            if assertions_li
            else ""
        )

        if subtests:
            sub_li = "".join(
                f'<li><span class="badge {_safe_esc("PASS" if s["status"] == "ok" else ("FAIL" if s["status"] in ("FAIL", "ERROR") else "SKIP"))}">'
                f'{_safe_esc(s["status"])}</span> <code>{_safe_esc(s["name"])}</code></li>'
                for s in subtests
            )
            sub_block = (
                f'<div class="cov-subhead">Parsed Sub-Tests ({len(subtests)})</div>'
                f'<ul class="cov-subtests">{sub_li}</ul>'
            )
            details_label = f"Details ({len(cov.get('assertions') or [])} checks, {len(subtests)} sub-test(s))"
        else:
            sub_block = '<div class="muted" style="margin-top:0.35rem;">No unittest -v sub-tests detected in stderr.</div>'
            details_label = f"Details ({len(cov.get('assertions') or [])} checks)"

        search_blob = " ".join(
            [tc_suite, tc_name, cat, str(cov["summary"])] + [s["name"] for s in subtests]
        ).lower()
        cov_rows_html.append(
            f'<tr class="cov-row" data-category="{_safe_esc(cat)}" data-search="{_safe_esc(search_blob)}">'
            f'<td><code>{_safe_esc(tc_name)}</code><div class="muted">{_safe_esc(tc_suite)}</div></td>'
            f'<td><span class="cat-badge">{_safe_esc(cat)}</span></td>'
            f'<td><span class="badge {_safe_esc(st)}">{_safe_esc(st)}</span></td>'
            f"<td>{secs:.2f}s</td>"
            f'<td><div>{_safe_esc(cov["summary"])}</div>'
            f'<details style="margin-top:0.35rem;"><summary>{_safe_esc(details_label)}</summary>'
            f"{assertions_block}{sub_block}</details></td>"
            "</tr>"
        )

    if not cov_rows_html:
        cov_rows_html.append('<tr><td colspan="5" class="muted">No test cases recorded.</td></tr>')

    cat_options = "".join(
        f'<option value="{_safe_esc(c)}">{_safe_esc(c)}</option>' for c in sorted(seen_categories)
    )
    gaps_li = "".join(
        f'<li><strong>{_safe_esc(g["area"])}:</strong> <span class="muted">{_safe_esc(g["detail"])}</span></li>'
        for g in KNOWN_COVERAGE_GAPS
    )
    coverage_section_html = (
        '<section class="panel">'
        f'<h2>Test Coverage Breakdown ({len(metrics.get("test_cases") or [])} suites)</h2>'
        '<div class="cov-controls">'
        '<input id="covSearch" type="search" placeholder="Filter suites, descriptions, or sub-tests..." aria-label="Filter coverage breakdown">'
        f'<select id="covCat" aria-label="Filter by category"><option value="">All Categories</option>{cat_options}</select>'
        "</div>"
        '<div class="table-wrap"><table id="covTable"><thead>'
        '<tr><th>Suite</th><th>Category</th><th>Status</th><th>Duration</th><th>What It Tests &amp; Sub-Tests</th></tr>'
        f'</thead><tbody>{"".join(cov_rows_html)}</tbody></table></div>'
        '<div class="gaps-box"><h3>Known Coverage Gaps</h3>'
        f'<ul class="cov-list">{gaps_li}</ul></div>'
        "</section>"
    )

    tc_rows_html: list[str] = []
    for tc in metrics.get("test_cases") or []:
        st = str(tc.get("status", ""))
        badges = [f'<span class="badge {_safe_esc(st)}">{_safe_esc(st)}</span>']
        reg_st = str(tc.get("regression_status", ""))
        if reg_st == "REGRESSION":
            badges.append('<span class="badge FAIL">REGRESSION</span>')
        elif reg_st == "FIXED":
            badges.append('<span class="badge PASS">FIXED</span>')
        if tc.get("is_flaky"):
            badges.append('<span class="badge SKIP">FLAKY</span>')
        if tc.get("is_slowdown"):
            badges.append('<span class="badge SKIP">SLOWDOWN</span>')

        arts = tc.get("artifacts") or []
        art_links = (
            ", ".join(f"<code>{_safe_esc(a.get('file_path', ''))}</code>" for a in arts)
            if arts
            else "-"
        )
        secs = (int(tc.get("duration_ms", 0) or 0)) / 1000.0
        base_avg = tc.get("baseline_avg_ms")
        delta_pct = tc.get("baseline_delta_pct")
        dur_sub = (
            f'<div class="muted">avg {base_avg / 1000.0:.2f}s ({delta_pct:+.0f}%)</div>'
            if base_avg is not None and delta_pct is not None
            else ""
        )
        stdout_esc = _safe_esc(tc.get("stdout") or "(empty)")
        stderr_esc = _safe_esc(tc.get("stderr") or "(empty)")
        repro_esc = _safe_esc(tc.get("repro_command") or "")

        tc_rows_html.append(
            "<tr>"
            f"<td>{' '.join(badges)}</td>"
            f"<td>{_safe_esc(tc.get('suite', ''))}</td>"
            f"<td><strong>{_safe_esc(tc.get('name', ''))}</strong>"
            f"<div class=\"muted\">{_safe_esc(tc.get('profile', ''))}</div></td>"
            f"<td>{secs:.2f}s{dur_sub}</td>"
            f"<td>{art_links}</td>"
            "<td>"
            "<details><summary>Inspect Repro / STDOUT / STDERR</summary>"
            f'<div class="repro-box"><span>Repro:</span> <code>{repro_esc}</code></div>'
            f"<div class=\"log-label\">STDOUT</div><pre class=\"console\">{stdout_esc}</pre>"
            f"<div class=\"log-label\">STDERR</div><pre class=\"console stderr\">{stderr_esc}</pre>"
            "</details>"
            "</td>"
            "</tr>"
        )

    if not tc_rows_html:
        tc_rows_html.append('<tr><td colspan="6" class="muted">No test cases recorded.</td></tr>')

    meta_line = (
        f"Suite: {_safe_esc(metrics.get('suite_label', 'all'))} | "
        f"Testbed: {_safe_esc(env_meta.get('testbed_commit', run_info.get('git_commit', 'unknown')))} "
        f"({_safe_esc(env_meta.get('testbed_branch', 'unknown'))}) | "
        f"GridLock: {_safe_esc(env_meta.get('gridlock_commit', 'unknown'))} | "
        f"OS: {_safe_esc(env_meta.get('os_info', run_info.get('host_os', '-')))} | "
        f"Python: {_safe_esc(env_meta.get('python_version', '-'))} | "
        f"QT_QPA_PLATFORM: {_safe_esc(env_meta.get('qt_qpa_platform', '(default)'))} | "
        f"Compositor: {_safe_esc(env_meta.get('compositor', '-'))} | "
        f"Timestamp: {_safe_esc(run_info.get('timestamp', '-'))} | "
        f"Dry-Runs Excluded: {excluded_dry}"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GridLock QA Report - {_safe_esc(run_title)}</title>
<style>
  :root {{
    --bg: #0b1120; --surface: #111827; --surface-2: #1e293b; --border: #2c3a4f;
    --text: #f1f5f9; --muted: #94a3b8; --pass: #22c55e; --fail: #ef4444; --skip: #f59e0b;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }}
  header {{ background: var(--surface); border-bottom: 1px solid var(--border); padding: 1.1rem 1.5rem; }}
  header h1 {{ margin: 0 0 0.25rem 0; font-size: 1.25rem; }}
  main {{ max-width: 1440px; margin: 0 auto; padding: 1.25rem 1.5rem 2.5rem; display: grid; gap: 1.2rem; }}
  .muted {{ color: var(--muted); font-size: 0.85rem; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 0.9rem; }}
  .kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 0.9rem 1.1rem; }}
  .kpi .label {{ color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; }}
  .kpi .val {{ font-size: 1.55rem; font-weight: 700; margin-top: 0.2rem; }}
  .charts-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 1rem; }}
  .panel {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 1rem 1.15rem; }}
  .panel h2 {{ margin: 0 0 0.75rem 0; font-size: 1rem; }}
  .triage-card {{ background: #0d1526; border: 1px solid var(--border); border-left: 4px solid var(--fail); border-radius: 8px; padding: 0.75rem 0.9rem; margin-bottom: 0.75rem; }}
  .repro-box {{ margin-top: 0.45rem; background: #050a14; border: 1px solid var(--border); border-radius: 6px; padding: 0.45rem 0.65rem; font-family: var(--mono); font-size: 0.78rem; overflow-x: auto; }}
  .repro-box span {{ color: var(--muted); font-weight: 700; margin-right: 0.35rem; }}
  .table-wrap {{ overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.87rem; }}
  th, td {{ text-align: left; padding: 0.55rem 0.65rem; border-bottom: 1px solid var(--border); vertical-align: top; }}
  th {{ background: var(--surface-2); color: var(--muted); font-weight: 600; }}
  .badge {{ display: inline-block; padding: 0.1rem 0.5rem; border-radius: 999px; font-size: 0.74rem; font-weight: 700; }}
  .badge.PASS {{ background: rgba(34, 197, 94, 0.18); color: var(--pass); }}
  .badge.FAIL {{ background: rgba(239, 68, 68, 0.2); color: var(--fail); }}
  .badge.SKIP {{ background: rgba(245, 158, 11, 0.2); color: var(--skip); }}
  .cat-badge {{ display: inline-block; padding: 0.12rem 0.5rem; border-radius: 6px; font-size: 0.75rem; font-weight: 600; background: rgba(56, 189, 248, 0.14); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.25); white-space: nowrap; }}
  .cov-controls {{ display: flex; flex-wrap: wrap; gap: 0.65rem; margin-bottom: 0.75rem; }}
  .cov-controls input, .cov-controls select {{ background: #050a14; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 0.42rem 0.65rem; font-size: 0.85rem; }}
  .cov-controls input {{ flex: 1 1 260px; }}
  .cov-subhead {{ font-size: 0.76rem; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: 0.03em; margin-top: 0.45rem; }}
  .cov-list, .cov-subtests {{ margin: 0.3rem 0 0 1.1rem; padding: 0; display: grid; gap: 0.25rem; font-size: 0.83rem; }}
  .cov-subtests {{ list-style: none; margin-left: 0; }}
  .gaps-box {{ margin-top: 1rem; background: #0d1526; border: 1px solid var(--border); border-left: 4px solid var(--skip); border-radius: 8px; padding: 0.75rem 0.95rem; }}
  .gaps-box h3 {{ margin: 0 0 0.4rem 0; font-size: 0.92rem; color: #fcd34d; }}
  .diff-list {{ list-style: none; padding: 0; margin: 0.5rem 0 0 0; display: grid; gap: 0.4rem; }}
  details summary {{ cursor: pointer; color: #38bdf8; font-weight: 600; }}
  .log-label {{ font-size: 0.74rem; color: var(--muted); margin-top: 0.45rem; font-weight: 700; }}
  pre.console {{ margin: 0.25rem 0 0 0; background: #050a14; border: 1px solid var(--border); border-radius: 6px; padding: 0.6rem; font-family: var(--mono); font-size: 0.78rem; max-height: 220px; overflow: auto; white-space: pre-wrap; word-break: break-word; }}
  pre.stderr {{ color: #fca5a5; }}
</style>
</head>
<body>
<header>
  <h1>GridLock QA Report - {_safe_esc(run_title)}</h1>
  <div class="muted">{meta_line}</div>
</header>
<main>
  <section class="kpi-grid">
    <div class="kpi"><div class="label">Pass Rate</div><div class="val">{_safe_esc(pass_rate_display)}</div></div>
    <div class="kpi"><div class="label">Passed</div><div class="val" style="color:var(--pass)">{pass_cnt}</div></div>
    <div class="kpi"><div class="label">Failed</div><div class="val" style="color:var(--fail)">{fail_cnt}</div></div>
    <div class="kpi"><div class="label">Skipped</div><div class="val" style="color:var(--skip)">{skip_cnt}</div></div>
    <div class="kpi"><div class="label">Duration</div><div class="val">{dur_ms / 1000.0:.2f}s</div></div>
    <div class="kpi"><div class="label">Flaky Tests</div><div class="val" style="color:var(--skip)">{len(flaky_tests)}</div></div>
    <div class="kpi"><div class="label">Slowdowns</div><div class="val" style="color:var(--skip)">{len(slowdowns)}</div></div>
  </section>

  <section class="panel">
    <h2>SDET Triage Alerts (Regressions, Flakes &amp; Slowdowns)</h2>
    {triage_alerts_html}
  </section>

  {clusters_html}
  {failing_section_html}
  {skip_section_html}

  <section class="charts-grid">
    <div class="panel">{donut_svg}</div>
    <div class="panel">{trend_svg}</div>
  </section>

  <section class="panel">{bars_svg}</section>

  {polyglot_html}
  {dialog_html}
  {coverage_section_html}

  <section class="panel">
    <h2>Test Cases ({len(metrics.get("test_cases") or [])})</h2>
    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>Status</th><th>Suite</th><th>Test Case</th><th>Duration</th><th>Artifacts</th><th>Logs</th></tr>
        </thead>
        <tbody>
          {"".join(tc_rows_html)}
        </tbody>
      </table>
    </div>
  </section>
</main>
<script>
(function () {{
  var searchEl = document.getElementById('covSearch');
  var catEl = document.getElementById('covCat');
  if (!searchEl || !catEl) return;
  function filterCov() {{
    var q = (searchEl.value || '').trim().toLowerCase();
    var cat = catEl.value || '';
    var rows = document.querySelectorAll('#covTable tbody tr.cov-row');
    for (var i = 0; i < rows.length; i++) {{
      var r = rows[i];
      var rCat = r.getAttribute('data-category') || '';
      var rTxt = r.getAttribute('data-search') || '';
      var show = (!cat || rCat === cat) && (!q || rTxt.indexOf(q) !== -1);
      r.style.display = show ? '' : 'none';
    }}
  }}
  searchEl.addEventListener('input', filterCov);
  catEl.addEventListener('change', filterCov);
}})();
</script>
</body>
</html>
"""


def generate_markdown_report(metrics: dict[str, Any]) -> str:
    """Generate a GitHub-flavored Markdown summary for PRs or job summaries.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.

    Returns:
        Formatted Markdown report string.
    """
    run_id = metrics.get("run_id")
    run_info = metrics.get("run") or {}
    env_meta = metrics.get("environment") or {}
    run_title = f"Run #{run_id}" if run_id is not None else "No Runs"
    pass_cnt = int(metrics.get("pass_count", 0) or 0)
    fail_cnt = int(metrics.get("fail_count", 0) or 0)
    skip_cnt = int(metrics.get("skip_count", 0) or 0)
    raw_rate = metrics.get("pass_rate")
    rate_str = "N/A (dry-run)" if raw_rate is None else f"{float(raw_rate):.1f}%"
    dur_s = int(metrics.get("total_duration_ms", 0) or 0) / 1000.0
    status_badge = "PASS" if fail_cnt == 0 and pass_cnt > 0 else ("FAIL" if fail_cnt > 0 else "SKIP")

    lines = [
        f"# GridLock QA Report - {run_title} [{status_badge}]",
        "",
        f"**Summary:** `{status_badge}` | **Pass Rate:** `{rate_str}` | "
        f"**PASS:** `{pass_cnt}` | **FAIL:** `{fail_cnt}` | **SKIP:** `{skip_cnt}` | "
        f"**Duration:** `{dur_s:.2f}s` | **Dry-Runs Excluded:** `{int(metrics.get('excluded_dry_runs', 0) or 0)}`",
        "",
        "## Build & Environment",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| Suite | `{metrics.get('suite_label', 'all')}` |",
        f"| Testbed Commit | `{env_meta.get('testbed_commit', run_info.get('git_commit', 'unknown'))}` (`{env_meta.get('testbed_branch', 'unknown')}`) |",
        f"| GridLock Commit | `{env_meta.get('gridlock_commit', 'unknown')}` |",
        f"| Host OS / Kernel | `{env_meta.get('os_info', run_info.get('host_os', '-'))}` |",
        f"| Python | `{env_meta.get('python_version', '-')}` |",
        f"| Qt Platform / Compositor | `{env_meta.get('qt_qpa_platform', '(default)')}` / `{env_meta.get('compositor', '-')}` |",
        f"| Timestamp | `{run_info.get('timestamp', '-')}` |",
        "",
        "## Regressions, Flakes & Fixed",
        "",
    ]

    reg_diff = metrics.get("regression_diff") or {}
    regressions = reg_diff.get("regressions") or []
    fixed = reg_diff.get("fixed") or []
    flaky_tests = metrics.get("flaky_tests") or []
    slowdowns = metrics.get("slowdowns") or []

    if regressions or flaky_tests or fixed or slowdowns:
        lines.extend(
            [
                "| Signal | Suite | Test Case | Details |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        for item in regressions:
            delta = item.get("duration_delta_ms")
            det = f"PASS -> FAIL ({delta:+d} ms)" if isinstance(delta, int) else "PASS -> FAIL"
            lines.append(f"| `REGRESSION` | `{item.get('suite', '')}` | `{item.get('name', '')}` | {det} |")
        for item in flaky_tests:
            lines.append(
                f"| `FLAKY` | `{item.get('suite', '')}` | `{item.get('name', '')}` | "
                f"{int(item.get('flip_count', 0))} flips ({float(item.get('flake_rate', 0.0)):.1f}%) |"
            )
        for item in slowdowns:
            lines.append(
                f"| `SLOWDOWN` | `{item.get('suite', '')}` | `{item.get('name', '')}` | "
                f"{int(item.get('curr_ms', 0)) / 1000.0:.2f}s vs {int(item.get('baseline_avg_ms') or 0) / 1000.0:.2f}s avg "
                f"(+{float(item.get('delta_pct') or 0.0):.1f}%) |"
            )
        for item in fixed:
            lines.append(f"| `FIXED` | `{item.get('suite', '')}` | `{item.get('name', '')}` | FAIL -> PASS |")
    else:
        lines.append("No regressions, flaky tests, slowdowns, or newly fixed cases.")

    lines.extend(["", "## Failure Clusters", ""])
    clusters = metrics.get("failure_clusters") or []
    if clusters:
        for cl in clusters:
            sig = _strip_user_home_paths(str(cl.get("signature", "")))
            affected = ", ".join(f"`{c}`" for c in (cl.get("cases") or []))
            repro = _strip_user_home_paths(str(cl.get("repro_command", "")))
            snippet = _strip_user_home_paths(str(cl.get("snippet", "")))
            lines.extend(
                [
                    "<details>",
                    f"<summary><strong>[{int(cl.get('count', 0))} failure(s)]</strong> <code>{_safe_esc(sig)}</code></summary>",
                    "",
                    f"- **Affected tests:** {affected}",
                    f"- **Repro command:** `{repro}`",
                    "",
                    "```text",
                    snippet or "(no error output)",
                    "```",
                    "</details>",
                    "",
                ]
            )
    else:
        lines.append("Zero failure clusters in this run.")

    skipped_details = metrics.get("skipped_details") or []
    if skipped_details:
        lines.extend(
            [
                "",
                "## Skipped Tests",
                "",
                "| Suite | Test Case | Reason |",
                "| :--- | :--- | :--- |",
            ]
        )
        for item in skipped_details:
            lines.append(
                f"| `{item['suite']}` | `{item['name']}` | {_strip_user_home_paths(item['reason'])} |"
            )

    sorted_cases = sorted(
        metrics.get("test_cases") or [],
        key=lambda tc: (-int(tc.get("duration_ms", 0) or 0), str(tc.get("name", ""))),
    )[:10]
    if sorted_cases:
        lines.extend(
            [
                "",
                "## Slowest Tests",
                "",
                "| Suite | Test Case | Status | Duration | Baseline Avg |",
                "| :--- | :--- | :--- | ---: | ---: |",
            ]
        )
        for tc in sorted_cases:
            secs = int(tc.get("duration_ms", 0) or 0) / 1000.0
            base = tc.get("baseline_avg_ms")
            base_str = f"{base / 1000.0:.2f}s" if isinstance(base, int) else "-"
            lines.append(
                f"| `{tc.get('suite', '')}` | `{tc.get('name', '')}` | `{tc.get('status', '')}` | {secs:.2f}s | {base_str} |"
            )

    for sec_title, rows in (
        ("Polyglot Coverage Matrix", metrics.get("polyglot_summary") or []),
        ("Dialog Coverage Summary", metrics.get("dialog_summary") or []),
    ):
        if not rows:
            continue
        cols = list(rows[0].keys())
        lines.extend(
            [
                "",
                f"## {sec_title}",
                "",
                "| " + " | ".join(cols) + " |",
                "| " + " | ".join(":---" for _ in cols) + " |",
            ]
        )
        for row in rows:
            lines.append("| " + " | ".join(_strip_user_home_paths(str(row.get(c, ""))) for c in cols) + " |")

    return _strip_user_home_paths("\n".join(lines).rstrip() + "\n")


def generate_junit_xml(metrics: dict[str, Any]) -> str:
    """Serialize run results as standard JUnit XML.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.

    Returns:
        UTF-8 JUnit XML document string.
    """
    cases = list(metrics.get("test_cases") or [])
    by_suite: dict[str, list[dict[str, Any]]] = {}
    for tc in cases:
        s_name = str(tc.get("suite") or "default")
        by_suite.setdefault(s_name, []).append(tc)

    total_time_s = int(metrics.get("total_duration_ms", 0) or 0) / 1000.0
    root = ET.Element(
        "testsuites",
        {
            "name": "GridLock QA",
            "tests": str(len(cases)),
            "failures": str(int(metrics.get("fail_count", 0) or 0)),
            "skipped": str(int(metrics.get("skip_count", 0) or 0)),
            "time": f"{total_time_s:.3f}",
        },
    )

    for suite_name, suite_cases in sorted(by_suite.items()):
        s_fail = sum(1 for tc in suite_cases if tc.get("status") == "FAIL")
        s_skip = sum(1 for tc in suite_cases if tc.get("status") == "SKIP")
        s_time = sum(int(tc.get("duration_ms", 0) or 0) for tc in suite_cases) / 1000.0
        ts_el = ET.SubElement(
            root,
            "testsuite",
            {
                "name": suite_name,
                "tests": str(len(suite_cases)),
                "failures": str(s_fail),
                "skipped": str(s_skip),
                "time": f"{s_time:.3f}",
            },
        )
        for tc in suite_cases:
            c_time = int(tc.get("duration_ms", 0) or 0) / 1000.0
            tc_el = ET.SubElement(
                ts_el,
                "testcase",
                {
                    "classname": f"gridlock.{suite_name}",
                    "name": _xml_safe_text(str(tc.get("name", ""))),
                    "time": f"{c_time:.3f}",
                },
            )
            st = str(tc.get("status", ""))
            if st == "FAIL":
                sig = normalize_error_signature(
                    str(tc.get("stderr") or "") or str(tc.get("stdout") or "") or str(tc.get("name", ""))
                )
                fail_el = ET.SubElement(
                    tc_el,
                    "failure",
                    {"message": _xml_safe_text(sig), "type": "Failure"},
                )
                repro = str(tc.get("repro_command") or "")
                body_parts = []
                if repro:
                    body_parts.append(f"Repro: {repro}")
                if tc.get("stderr"):
                    body_parts.append(str(tc["stderr"]))
                fail_el.text = _xml_safe_text(_strip_user_home_paths("\n\n".join(body_parts)))
            elif st == "SKIP":
                reason = str(tc.get("skip_reason") or extract_skip_reason(tc))
                ET.SubElement(tc_el, "skipped", {"message": _xml_safe_text(reason)})

            if tc.get("stdout"):
                so = ET.SubElement(tc_el, "system-out")
                so.text = _xml_safe_text(_strip_user_home_paths(str(tc["stdout"])))
            if tc.get("stderr"):
                se = ET.SubElement(tc_el, "system-err")
                se.text = _xml_safe_text(_strip_user_home_paths(str(tc["stderr"])))

    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def generate_json_report(metrics: dict[str, Any]) -> str:
    """Serialize structured run metrics, regression diff, and cases as JSON.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.

    Returns:
        Pretty-printed JSON document string.
    """
    return json.dumps(metrics, indent=2, sort_keys=False) + "\n"


def generate_csv_report(metrics: dict[str, Any]) -> str:
    """Serialize test cases for a run as a flat CSV document.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.

    Returns:
        CSV document string with header row.
    """
    run_info = metrics.get("run") or {}
    run_id = metrics.get("run_id")
    buf = io.StringIO()
    fieldnames = [
        "run_id",
        "timestamp",
        "git_commit",
        "suite",
        "name",
        "profile",
        "status",
        "duration_ms",
        "duration_s",
        "artifacts",
        "regression_status",
        "duration_delta_ms",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for tc in metrics.get("test_cases") or []:
        ms = int(tc.get("duration_ms", 0) or 0)
        arts = ";".join(str(a.get("file_path", "")) for a in (tc.get("artifacts") or []))
        delta = tc.get("duration_delta_ms")
        writer.writerow(
            {
                "run_id": run_id if run_id is not None else "",
                "timestamp": run_info.get("timestamp", ""),
                "git_commit": run_info.get("git_commit", ""),
                "suite": tc.get("suite", ""),
                "name": tc.get("name", ""),
                "profile": tc.get("profile", ""),
                "status": tc.get("status", ""),
                "duration_ms": ms,
                "duration_s": f"{ms / 1000.0:.3f}",
                "artifacts": arts,
                "regression_status": tc.get("regression_status", ""),
                "duration_delta_ms": "" if delta is None else str(delta),
            }
        )
    return buf.getvalue()


def export_reports(
    db_path: str | Path,
    out_dir: str | Path,
    *,
    run_id: int | None = None,
    fmt: str = "all",
    suite: str | None = None,
    trend_limit: int = 20,
    gnuplot_bin: str | None = None,
) -> dict[str, Any]:
    """Generate requested report formats from SQLite and write them to disk.

    Args:
        db_path: Path to the SQLite results database.
        out_dir: Output directory where reports are written.
        run_id: Optional run ID (defaults to latest run).
        fmt: Output format selector (``html``, ``json``, ``csv``, ``gnuplot``,
            ``md``, ``junit``, or ``all``).
        suite: Optional suite filter name.
        trend_limit: Maximum historical runs included in trend series.
        gnuplot_bin: Optional explicit path to the ``gnuplot`` binary.

    Returns:
        Export summary dictionary with ``run_id``, ``written`` paths,
        ``gnuplot`` metadata, and computed ``metrics``.
    """
    target_dir = Path(out_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    with open_qa_db(db_path) as db:
        metrics = build_run_metrics(db.conn, run_id, suite=suite, trend_limit=trend_limit)

    resolved_id = metrics["run_id"]
    prefix = f"report_run_{resolved_id}" if resolved_id is not None else "report_run_latest"
    written: list[str] = []
    gnuplot_info: dict[str, Any] | None = None

    formats = {"html", "json", "csv", "gnuplot", "md", "junit"} if fmt == "all" else {fmt}
    if "html" in formats:
        p = target_dir / f"{prefix}.html"
        p.write_text(generate_html_report(metrics), encoding="utf-8")
        written.append(str(p))
    if "json" in formats:
        p = target_dir / f"{prefix}.json"
        p.write_text(generate_json_report(metrics), encoding="utf-8")
        written.append(str(p))
    if "csv" in formats:
        p = target_dir / f"{prefix}.csv"
        p.write_text(generate_csv_report(metrics), encoding="utf-8")
        written.append(str(p))
    if "md" in formats:
        p = target_dir / f"{prefix}.md"
        p.write_text(generate_markdown_report(metrics), encoding="utf-8")
        written.append(str(p))
    if "junit" in formats:
        p = target_dir / f"{prefix}.xml"
        p.write_text(generate_junit_xml(metrics), encoding="utf-8")
        written.append(str(p))
    if "gnuplot" in formats:
        gnuplot_info = render_gnuplot_reports(metrics, target_dir, gnuplot_bin=gnuplot_bin)
        written.append(gnuplot_info["script_path"])
        written.extend(gnuplot_info["data_files"])
        if gnuplot_info["png_path"]:
            written.append(gnuplot_info["png_path"])

    return {
        "run_id": resolved_id,
        "written": written,
        "gnuplot": gnuplot_info,
        "metrics": metrics,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for exporting offline QA reports from SQLite.

    Args:
        argv: Optional CLI argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Exit code ``0`` on success or ``1`` if no matching run is found.
    """
    parser = argparse.ArgumentParser(
        description="Generate offline HTML, JSON, CSV, and Gnuplot QA reports from SQLite."
    )
    parser.add_argument("--run-id", type=int, default=None, help="Run ID to export (default: latest)")
    parser.add_argument(
        "--db",
        default="qa_results/results.db",
        help="Path to SQLite DB (default: qa_results/results.db)",
    )
    parser.add_argument(
        "--out-dir",
        default="qa_results/reports",
        help="Output directory (default: qa_results/reports)",
    )
    parser.add_argument(
        "--format",
        choices=("html", "json", "csv", "gnuplot", "md", "junit", "all"),
        default="all",
        help="Report format(s) to generate (default: all)",
    )
    parser.add_argument("--suite", default=None, help="Optional suite filter")
    parser.add_argument("--trend-limit", type=int, default=20, help="Number of historical runs in trend")
    args = parser.parse_args(argv)

    root = resolve_workspace_root()
    db_path = Path(args.db)
    if not db_path.is_absolute():
        db_path = (root / db_path).resolve()
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = (root / out_dir).resolve()

    try:
        res = export_reports(
            db_path=db_path,
            out_dir=out_dir,
            run_id=args.run_id,
            fmt=args.format,
            suite=args.suite,
            trend_limit=args.trend_limit,
        )
    except LookupError as exc:
        print(f"[report_gen] ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"[report_gen] Run ID: {res['run_id']}")
    for path in res["written"]:
        print(f"[report_gen] Wrote : {path}")
    gp = res.get("gnuplot")
    if gp and not gp.get("rendered") and gp.get("error"):
        print(f"[report_gen] Gnuplot note: {gp['error']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
