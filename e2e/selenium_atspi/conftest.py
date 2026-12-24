"""Pytest configuration and Selenium AT-SPI WebDriver fixture for GridLock E2E tests."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterator

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "gui_e2e: live headless Qt6 GUI end-to-end tests requiring selenium-webdriver-at-spi and GRIDLOCK_BIN",
    )


@pytest.fixture(scope="session")
def testbed_root() -> Path:
    env_root = os.environ.get("GRIDLOCK_TESTBED_ROOT")
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def gridlock_bin(testbed_root: Path) -> Path:
    raw = os.environ.get("GRIDLOCK_BIN", "").strip()
    if raw:
        path = Path(raw)
    else:
        default_sibling = testbed_root.parent / "Gridlock" / "bazel-bin" / "gridlock"
        if default_sibling.is_file() and os.access(default_sibling, os.X_OK):
            return default_sibling
        pytest.skip(
            "GRIDLOCK_BIN is not set and ../Gridlock/bazel-bin/gridlock was not found; skipping live GUI E2E tests"
        )
    if not path.is_file() or not os.access(path, os.X_OK):
        pytest.skip(f"GRIDLOCK_BIN is missing or not executable: {path}")
    return path


@pytest.fixture(scope="function")
def gridlock_driver(gridlock_bin: Path, testbed_root: Path) -> Iterator[object]:
    """Connect to selenium-webdriver-at-spi and launch GridLock with clean teardown."""
    try:
        from appium import webdriver
        from appium.options.common.base import AppiumOptions
    except ImportError:
        pytest.skip("Appium-Python-Client / selenium packages are not installed")

    atspi_url = os.environ.get("GRIDLOCK_ATSPI_URL", "http://127.0.0.1:4723")

    options = AppiumOptions()
    options.set_capability("app", str(gridlock_bin))
    options.set_capability("arguments", [str(testbed_root)])

    driver = webdriver.Remote(command_executor=atspi_url, options=options)
    try:
        yield driver
    finally:
        driver.quit()
