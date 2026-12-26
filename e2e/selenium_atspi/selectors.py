"""Centralized Qt6 AT-SPI2 (objectName / ACCESSIBILITY_ID) selector registry for
GridLock.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict


MAIN_WINDOW: Dict[str, str] = {
    "main_toolbar": "MainToolbar",
    "file_menu": "menuFile",
    "status_bar": "cutterStatusBar",
    "central_editor": "EditorTabManager",
    "bottom_tabs": "BottomConsoleTabs",
    "project_explorer": "ProjectExplorerDock",
}

RUN_DEBUG_CONTROLS: Dict[str, str] = {
    "run_button": "toolbarRunTargetBtn",
    "stop_button": "toolbarStopBtn",
    "pause_all_button": "toolbarPauseAllRanksBtn",
    "step_over_button": "toolbarStepOverBtn",
    "step_into_button": "toolbarStepIntoBtn",
    "build_button": "toolbarBuildSplitBtn",
}

SERVER_RACK: Dict[str, str] = {
    "dock": "ServerRackDock",
    "rank_list": "ServerRackViewWidget",
    "scope_combo": "toolbarExecutionScopeCombo",
    "rank_spin": "toolbarRankSpin",
    "comm_filter": "serverRackCommFilterCombo",
}

INSPECTOR_DOCKS: Dict[str, str] = {
    "variables_dock": "VariablesDock",
    "watches_dock": "WatchExpressionsDock",
    "registers_dock": "RegisterViewDock",
    "call_stack_dock": "CallStackDock",
    "memory_dock": "MemViewDock",
    "mpi_diagnostics_dock": "MpiDiagnosticsWidget",
    "openmp_dock": "OpenMpInspectorWidget",
}

GIT_DOCK: Dict[str, str] = {
    "dock": "GitDockWidget",
    "tabs": "gitDockTabs",
    "changes_table": "gitStagingFilesTable",
    "diff_viewer": "gitHunkPreviewEdit",
    "branch_label": "cutterStatusGitBranch",
}

COMMAND_PALETTE: Dict[str, str] = {
    "dialog": "CommandPaletteDialog",
    "input": "CommandPaletteInput",
    "results_list": "CommandPaletteResults",
    "trigger_button": "toolbarSearchEverywhereBtn",
}

ALL_SELECTORS: Dict[str, Dict[str, str]] = {
    "main_window": MAIN_WINDOW,
    "run_debug_controls": RUN_DEBUG_CONTROLS,
    "server_rack": SERVER_RACK,
    "inspector_docks": INSPECTOR_DOCKS,
    "git_dock": GIT_DOCK,
    "command_palette": COMMAND_PALETTE,
}


def resolve_fixture_path(testbed_root: Path | str, relative_path: str) -> Path:
    """Resolve and validate a fixture path strictly inside testbed_root.

    Raises:
        ValueError: If relative_path is empty, absolute, or traverses outside testbed_root.
        FileNotFoundError: If the resolved path does not exist on disk.
    """
    if not relative_path or not relative_path.strip():
        raise ValueError("relative_path must be a non-empty relative path")

    rel = Path(relative_path)
    if rel.is_absolute():
        raise ValueError(f"relative_path must not be absolute: {relative_path}")

    root_resolved = Path(testbed_root).resolve()
    candidate = (root_resolved / rel).resolve()

    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(
            f"path traversal outside testbed root is forbidden: {relative_path}"
        ) from exc

    if not candidate.exists():
        raise FileNotFoundError(f"fixture path does not exist: {candidate}")

    return candidate
