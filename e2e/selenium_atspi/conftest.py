"""Pytest configuration and Selenium AT-SPI WebDriver fixture for GridLock E2E
tests.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Iterator

import pytest


def pytest_configure(config: pytest.Config) -> None:
    """Register custom pytest markers for the Selenium AT-SPI scaffold.

    Args:
        config: Active pytest configuration object.
    """
    config.addinivalue_line(
        "markers",
        "gui_e2e: live headless Qt6 GUI end-to-end tests requiring selenium-webdriver-at-spi and GRIDLOCK_BIN",
    )


@pytest.fixture(scope="session")
def testbed_root() -> Path:
    """Resolve the gridlock-testbed repository root directory.

    Returns:
        Resolved repository root ``Path``.
    """
    env_root = os.environ.get("GRIDLOCK_TESTBED_ROOT")
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def gridlock_bin(testbed_root: Path) -> Path:
    """Resolve the executable GridLock binary or skip live Selenium E2E tests.

    Args:
        testbed_root: Repository root fixture path.

    Returns:
        Executable ``Path`` to the GridLock binary.
    """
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
    """Connect to selenium-webdriver-at-spi and launch GridLock with clean
    teardown.
    """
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


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
    call: pytest.CallInfo[None],
) -> Iterator[None]:
    """Capture a headless PNG screenshot and update manifest.json on GUI test
    failure.
    """
    outcome = yield
    report = outcome.get_result()

    if report.when != "call" or not report.failed:
        return

    driver = item.funcargs.get("gridlock_driver")
    if driver is None:
        return

    try:
        raw_dir = os.environ.get("GRIDLOCK_ARTIFACT_DIR", "").strip()
        if raw_dir:
            artifact_dir = Path(raw_dir)
        else:
            repo_root = Path(__file__).resolve().parents[2]
            artifact_dir = repo_root / "qa_results" / "artifacts" / "latest"

        artifact_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", item.nodeid).strip("_")
        png_filename = f"{safe_name}.png"
        png_path = artifact_dir / png_filename

        save_fn = getattr(driver, "save_screenshot", None)
        if callable(save_fn):
            save_fn(str(png_path))

        if png_path.is_file():
            manifest_path = artifact_dir / "manifest.json"
            entries = []
            if manifest_path.is_file():
                try:
                    loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, list):
                        entries = loaded
                except Exception:
                    entries = []

            entries.append(
                {
                    "test_name": item.name,
                    "nodeid": item.nodeid,
                    "kind": "screenshot",
                    "file_path": png_filename,
                }
            )
            manifest_path.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    except Exception:
        # Never allow screenshot capture errors to mask the underlying test
        # failure.
        return
