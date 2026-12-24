"""Centralized Qt6 AT-SPI2 (objectName / ACCESSIBILITY_ID) selector registry for GridLock."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

MAIN_WINDOW: Dict[str, str] = {
    "window": "gridlockMainWindow",
    "menu_bar": "gridlockMenuBar",
    "status_bar": "gridlockStatusBar",
    "central_editor": "gridlockEditorTabs",
}

RUN_DEBUG_CONTROLS: Dict[str, str] = {
    "run_button": "actionRunTarget",
    "stop_button": "actionStopTarget",
    "pause_all_button": "actionPauseAll",
    "step_over_button": "actionStepOver",
    "step_into_button": "actionStepInto",
    "build_button": "actionBuildProject",
}

SERVER_RACK: Dict[str, str] = {
    "dock": "serverRackDock",
    "rank_list": "serverRackRankList",
    "scope_toggle": "executionScopeToggle",
    "focused_rank_label": "focusedRankLabel",
}

INSPECTOR_DOCKS: Dict[str, str] = {
    "variables_dock": "variablesDock",
    "watches_dock": "watchesDock",
    "registers_dock": "registersDock",
    "memory_dock": "memoryDock",
    "mpi_queue_dock": "mpiMessageQueueDock",
    "openmp_dock": "openmpInspectorDock",
}

GIT_DOCK: Dict[str, str] = {
    "dock": "gitWorkbenchDock",
    "status_tree": "gitStatusTree",
    "diff_viewer": "gitDiffViewer",
    "branch_label": "gitBranchLabel",
}

COMMAND_PALETTE: Dict[str, str] = {
    "dialog": "commandPaletteDialog",
    "input": "commandPaletteInput",
    "results_list": "commandPaletteResults",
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
