"""Headless black-box Selenium AT-SPI GUI smoke tests for GridLock."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_HARNESS_DIR = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location(
    "gridlock_atspi_selectors", _HARNESS_DIR / "selectors.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_SELECTORS_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_SELECTORS_MOD)

GIT_DOCK = _SELECTORS_MOD.GIT_DOCK
INSPECTOR_DOCKS = _SELECTORS_MOD.INSPECTOR_DOCKS
MAIN_WINDOW = _SELECTORS_MOD.MAIN_WINDOW
RUN_DEBUG_CONTROLS = _SELECTORS_MOD.RUN_DEBUG_CONTROLS
SERVER_RACK = _SELECTORS_MOD.SERVER_RACK
resolve_fixture_path = _SELECTORS_MOD.resolve_fixture_path


def _find_by_object_name(driver: object, object_name: str) -> object:
    from appium.webdriver.common.appiumby import AppiumBy

    return driver.find_element(AppiumBy.ACCESSIBILITY_ID, object_name)  # type: ignore[attr-defined]


@pytest.mark.gui_e2e
def test_main_window_and_core_docks_accessible(gridlock_driver: object) -> None:
    """Verify GridLock main window and core inspector docks appear in AT-SPI2."""
    main_win = _find_by_object_name(gridlock_driver, MAIN_WINDOW["window"])
    assert main_win is not None

    for dock_key in ("variables_dock", "watches_dock", "registers_dock"):
        dock = _find_by_object_name(gridlock_driver, INSPECTOR_DOCKS[dock_key])
        assert dock is not None


@pytest.mark.gui_e2e
def test_serial_fixture_run_stop_controls_reachable(
    gridlock_driver: object, testbed_root: Path
) -> None:
    """Verify serial C17 fixture exists and Run/Stop toolbar actions are reachable."""
    fixture_src = resolve_fixture_path(testbed_root, "c/c17/main.c")
    assert fixture_src.is_file()

    run_btn = _find_by_object_name(gridlock_driver, RUN_DEBUG_CONTROLS["run_button"])
    stop_btn = _find_by_object_name(gridlock_driver, RUN_DEBUG_CONTROLS["stop_button"])
    assert run_btn is not None
    assert stop_btn is not None


@pytest.mark.gui_e2e
def test_mpi_fixture_server_rack_accessible(
    gridlock_driver: object, testbed_root: Path
) -> None:
    """Verify MPI halo fixture exists and Server Rack / scope controls are exposed."""
    fixture_src = resolve_fixture_path(testbed_root, "hpc/c/mpi_halo.c")
    assert fixture_src.is_file()

    rack_dock = _find_by_object_name(gridlock_driver, SERVER_RACK["dock"])
    scope_toggle = _find_by_object_name(gridlock_driver, SERVER_RACK["scope_toggle"])
    assert rack_dock is not None
    assert scope_toggle is not None


@pytest.mark.gui_e2e
def test_git_dock_accessible_non_destructive(gridlock_driver: object) -> None:
    """Verify Git Dock is exposed in AT-SPI2 without triggering destructive actions."""
    git_dock = _find_by_object_name(gridlock_driver, GIT_DOCK["dock"])
    status_tree = _find_by_object_name(gridlock_driver, GIT_DOCK["status_tree"])
    assert git_dock is not None
    assert status_tree is not None
