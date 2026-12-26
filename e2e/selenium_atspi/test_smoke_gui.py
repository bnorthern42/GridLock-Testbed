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

COMMAND_PALETTE = _SELECTORS_MOD.COMMAND_PALETTE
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
    """Verify GridLock main chrome and core inspector docks are visible in
    AT-SPI2.
    """
    for chrome_key in ("main_toolbar", "status_bar", "central_editor", "bottom_tabs", "project_explorer"):
        widget = _find_by_object_name(gridlock_driver, MAIN_WINDOW[chrome_key])
        assert widget is not None
        assert widget.is_displayed(), f"Expected MAIN_WINDOW[{chrome_key!r}] to be visible"  # type: ignore[attr-defined]

    for dock_key in ("variables_dock", "watches_dock", "registers_dock", "call_stack_dock"):
        dock = _find_by_object_name(gridlock_driver, INSPECTOR_DOCKS[dock_key])
        assert dock is not None
        assert dock.is_displayed(), f"Expected INSPECTOR_DOCKS[{dock_key!r}] to be visible"  # type: ignore[attr-defined]


@pytest.mark.gui_e2e
def test_serial_fixture_run_stop_controls_reachable(
    gridlock_driver: object, testbed_root: Path
) -> None:
    """Verify serial C17 fixture exists and idle Run/Stop toolbar states match
    expectations.
    """
    fixture_src = resolve_fixture_path(testbed_root, "c/c17/main.c")
    assert fixture_src.is_file()

    run_btn = _find_by_object_name(gridlock_driver, RUN_DEBUG_CONTROLS["run_button"])
    stop_btn = _find_by_object_name(gridlock_driver, RUN_DEBUG_CONTROLS["stop_button"])
    build_btn = _find_by_object_name(gridlock_driver, RUN_DEBUG_CONTROLS["build_button"])
    assert run_btn.is_displayed() and run_btn.is_enabled()  # type: ignore[attr-defined]
    assert build_btn.is_displayed() and build_btn.is_enabled()  # type: ignore[attr-defined]
    assert stop_btn.is_displayed() and not stop_btn.is_enabled()  # type: ignore[attr-defined]


@pytest.mark.gui_e2e
def test_mpi_fixture_server_rack_accessible(
    gridlock_driver: object, testbed_root: Path
) -> None:
    """Verify MPI halo fixture exists and Server Rack / rank spin controls are
    exposed.
    """
    fixture_src = resolve_fixture_path(testbed_root, "hpc/c/mpi_halo.c")
    assert fixture_src.is_file()

    rack_dock = _find_by_object_name(gridlock_driver, SERVER_RACK["dock"])
    rank_spin = _find_by_object_name(gridlock_driver, SERVER_RACK["rank_spin"])
    assert rack_dock is not None
    assert rank_spin.is_displayed() and rank_spin.is_enabled()  # type: ignore[attr-defined]


@pytest.mark.gui_e2e
def test_command_palette_open_filter_and_dismiss(
    gridlock_driver: object,
) -> None:
    """Trigger Search Everywhere / Command Palette via toolbar button, filter, and
    dismiss.
    """
    from selenium.webdriver.common.keys import Keys

    trigger_btn = _find_by_object_name(gridlock_driver, COMMAND_PALETTE["trigger_button"])
    assert trigger_btn.is_displayed() and trigger_btn.is_enabled()  # type: ignore[attr-defined]
    trigger_btn.click()  # type: ignore[attr-defined]

    dialog = _find_by_object_name(gridlock_driver, COMMAND_PALETTE["dialog"])
    input_box = _find_by_object_name(gridlock_driver, COMMAND_PALETTE["input"])
    results_list = _find_by_object_name(gridlock_driver, COMMAND_PALETTE["results_list"])
    assert dialog.is_displayed()  # type: ignore[attr-defined]
    input_box.send_keys("Breakpoint")  # type: ignore[attr-defined]
    assert results_list.is_displayed()  # type: ignore[attr-defined]
    input_box.send_keys(Keys.ESCAPE)  # type: ignore[attr-defined]


@pytest.mark.gui_e2e
def test_git_dock_accessible_non_destructive(gridlock_driver: object) -> None:
    """Verify Git status branch label and Git Dock controls are exposed without
    mutating Git state.
    """
    branch_label = _find_by_object_name(gridlock_driver, GIT_DOCK["branch_label"])
    assert branch_label.is_displayed()  # type: ignore[attr-defined]
    assert str(branch_label.text or "").strip() != ""  # type: ignore[attr-defined]

    git_dock = _find_by_object_name(gridlock_driver, GIT_DOCK["dock"])
    git_tabs = _find_by_object_name(gridlock_driver, GIT_DOCK["tabs"])
    changes_table = _find_by_object_name(gridlock_driver, GIT_DOCK["changes_table"])
    assert git_dock is not None
    assert git_tabs is not None
    assert changes_table is not None
