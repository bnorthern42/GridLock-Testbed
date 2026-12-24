"""Live pyatspi GUI tests for GridLock chrome, toolbars, and menu bar."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)

EXPECTED_MAIN_TOOLBAR_CONTROLS: list[tuple[str, str]] = [
    ("combo box", "Default Config"),
    ("push button menu", "Config"),
    ("spin button", "MPI Rank Count"),
    ("push button menu", "Build"),
    ("button", "Step Over"),
    ("push button menu", "Step Into"),
    ("button", "Step Out"),
    ("button", "Run to Cursor"),
    ("combo box", "All Ranks"),
    ("button", "Pause"),
    ("button", "Pause All Ranks"),
    ("button", "Stop Session"),
    ("check box", "Record Execution History"),
    ("button", "Back"),
    ("button", "Rev"),
    ("button", "Navigate Back"),
    ("button", "Navigate Forward"),
    ("button", "Search Everywhere"),
    ("text", "Go to Address or Symbol"),
    ("check box", "SOURCE"),
    ("check box", "DEBUG"),
    ("check box", "BINARY"),
    ("button", "Run"),
    ("button", "Continue"),
]

EXPECTED_BUILD_MENU_ITEMS: list[str] = [
    "Build Target (Ctrl+B)",
    "Clean Target",
    "Rebuild Target",
    "Reconfigure Build Directory",
]

EXPECTED_STEP_INTO_MENU_PREFIXES: list[str] = [
    "Step Instruction (stepi)",
    "Step Over Instruction (nexti)",
]

EXPECTED_ADDRESS_SECTION_PREFIXES: list[str] = [
    ".plt",
    ".text",
    ".rodata",
    ".data",
    "stack",
]

EXPECTED_WINDOW_CHROME_BUTTONS: list[str] = [
    "Minimize",
    "Maximize",
    "Close",
]

EXPECTED_TOP_MENUS: list[str] = [
    "File",
    "Edit",
    "Refactor",
    "View",
    "Debug",
    "VCS",
    "Tools",
    "Window",
    "Help",
]

EXPECTED_SUBMENU_ITEMS: dict[str, list[str]] = {
    "File": ["New Project..."],
    "Edit": ["Preferences..."],
    "View": ["Command Palette..."],
    "Debug": ["Run Target"],
    "VCS": ["Open Git Dock"],
    "Tools": ["Reload init.lua"],
    "Help": ["About GridLock"],
}


def check_main_toolbar(frame: Any) -> dict[str, Any]:
    """Verify all expected Main Toolbar controls and Build/Step Into submenu items exist."""
    toolbar = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if toolbar is None:
        raise AssertionError("Main Toolbar (role='tool bar', name='Main Toolbar') not found")

    found: dict[str, Any] = {}
    missing: list[str] = []

    # Target selector combo box (any combo box in Main Toolbar other than Default Config / All Ranks)
    combos = find_all(toolbar, role="combo box", max_depth=2)
    target_combo = next(
        (c for c in combos if _safe_node_name(c) not in ("Default Config", "All Ranks", "")),
        None,
    )
    if target_combo is None:
        missing.append("target combo box")
    else:
        found["target_combo"] = target_combo

    for role, name in EXPECTED_MAIN_TOOLBAR_CONTROLS:
        node = find_first(toolbar, role=role, name=name, max_depth=2)
        if node is None:
            missing.append(f"{name} ({role})")
        else:
            found[name] = node

    if missing:
        raise AssertionError(f"Main Toolbar missing controls: {', '.join(missing)}")

    # Verify Build dropdown menu items
    build_items = {_safe_node_name(n) for n in find_all(found["Build"], role="menu item", max_depth=4)}
    missing_build = [it for it in EXPECTED_BUILD_MENU_ITEMS if it not in build_items]
    if missing_build:
        raise AssertionError(f"Build menu missing items: {', '.join(missing_build)}")

    # Verify Step Into dropdown menu items
    step_items = [_safe_node_name(n) for n in find_all(found["Step Into"], role="menu item", max_depth=4)]
    missing_step = [
        pref for pref in EXPECTED_STEP_INTO_MENU_PREFIXES if not any(it.startswith(pref) for it in step_items)
    ]
    if missing_step:
        raise AssertionError(f"Step Into menu missing items: {', '.join(missing_step)}")

    return found


def check_address_space_toolbar(frame: Any) -> dict[str, Any]:
    """Verify Address Space Navigation toolbar and section labels by prefix."""
    nav_bar = find_first(frame, role="tool bar", name="Address Space Navigation", max_depth=3)
    if nav_bar is None:
        raise AssertionError("Address Space Navigation toolbar not found")

    labels = find_all(nav_bar, role="label", max_depth=5)
    matched: dict[str, Any] = {}
    missing: list[str] = []
    for prefix in EXPECTED_ADDRESS_SECTION_PREFIXES:
        hit = next((lbl for lbl in labels if _safe_node_name(lbl).startswith(prefix)), None)
        if hit is None:
            missing.append(prefix)
        else:
            matched[prefix] = hit

    if missing:
        seen = [_safe_node_name(lbl) for lbl in labels]
        raise AssertionError(
            f"Address Space Navigation missing section prefixes: {', '.join(missing)} (seen: {seen})"
        )
    return matched


def check_window_chrome(frame: Any) -> dict[str, Any]:
    """Verify Minimize, Maximize, and Close window chrome buttons exist and are enabled."""
    found: dict[str, Any] = {}
    missing: list[str] = []
    disabled: list[str] = []
    for name in EXPECTED_WINDOW_CHROME_BUTTONS:
        btn = find_first(frame, role="button", name=name, max_depth=3)
        if btn is None:
            missing.append(name)
            continue
        if not is_enabled(btn):
            disabled.append(name)
        found[name] = btn

    if missing:
        raise AssertionError(f"Window chrome missing buttons: {', '.join(missing)}")
    if disabled:
        raise AssertionError(f"Window chrome buttons not enabled: {', '.join(disabled)}")
    return found


def check_menu_bar(frame: Any) -> dict[str, Any]:
    """Verify all 9 top-level menus and key submenu items exist under the menu bar."""
    menu_bar = find_first(frame, role="menu bar", max_depth=3)
    if menu_bar is None:
        raise AssertionError("Top-level menu bar (role='menu bar') not found")

    found: dict[str, Any] = {}
    missing_top: list[str] = []
    for title in EXPECTED_TOP_MENUS:
        item = find_first(menu_bar, role="menu item", name=title, max_depth=2)
        if item is None:
            missing_top.append(title)
        else:
            found[title] = item

    if missing_top:
        raise AssertionError(f"Menu bar missing top-level menus: {', '.join(missing_top)}")

    missing_sub: list[str] = []
    for menu_title, expected_items in EXPECTED_SUBMENU_ITEMS.items():
        sub_names = {
            _safe_node_name(n)
            for n in find_all(found[menu_title], max_depth=4)
            if _safe_node_name(n) and _safe_node_role(n).lower() in ("menu item", "menu")
        }
        for req in expected_items:
            if req not in sub_names:
                missing_sub.append(f"{menu_title} -> {req}")

    if missing_sub:
        raise AssertionError(f"Menu bar missing submenu items: {', '.join(missing_sub)}")

    return found


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiChromeAndMenusLive(unittest.TestCase):
    """Live AT-SPI2 tests exercising GridLock chrome, toolbars, and menu bar."""

    session: GridLockSession

    @classmethod
    def setUpClass(cls) -> None:
        cls.session = GridLockSession(
            gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
            workspace=REPO_ROOT,
            timeout=15.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        )
        cls.session.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "session"):
            cls.session.__exit__(None, None, None)

    def test_01_main_toolbar_presence_and_submenus(self) -> None:
        controls = check_main_toolbar(self.session.frame)
        for always_enabled in (
            "target_combo",
            "Default Config",
            "Config",
            "MPI Rank Count",
            "Build",
            "Search Everywhere",
            "SOURCE",
            "DEBUG",
            "BINARY",
        ):
            self.assertTrue(
                is_enabled(controls[always_enabled]),
                f"Expected Main Toolbar control '{always_enabled}' to be enabled",
            )

    def test_02_main_toolbar_safe_interactions(self) -> None:
        controls = check_main_toolbar(self.session.frame)
        source_chk = controls["SOURCE"]
        debug_chk = controls["DEBUG"]
        binary_chk = controls["BINARY"]

        # Switch SOURCE -> DEBUG -> BINARY -> SOURCE via Press (fires QPushButton::clicked)
        invoke_action(debug_chk, "Press")
        wait_for(
            lambda: is_checked(debug_chk) and not is_checked(source_chk),
            timeout=3.0,
            interval=0.05,
            description="DEBUG perspective active",
        )

        invoke_action(binary_chk, "Press")
        wait_for(
            lambda: is_checked(binary_chk) and not is_checked(debug_chk),
            timeout=3.0,
            interval=0.05,
            description="BINARY perspective active",
        )

        # Exercise Go to Address or Symbol input while visible in BINARY perspective, then clear
        seek_edit = controls["Go to Address or Symbol"]
        if is_enabled(seek_edit):
            set_text(seek_edit, "main")
            set_text(seek_edit, "")

        # Restore SOURCE perspective
        invoke_action(source_chk, "Press")
        wait_for(
            lambda: is_checked(source_chk) and not is_checked(binary_chk),
            timeout=3.0,
            interval=0.05,
            description="SOURCE perspective restored",
        )

        # Toggle Record Execution History only if enabled (idle sessions keep it disabled)
        rec_chk = controls["Record Execution History"]
        if is_enabled(rec_chk):
            before = is_checked(rec_chk)
            invoke_action(rec_chk)
            wait_for(
                lambda: is_checked(rec_chk) != before,
                timeout=2.0,
                interval=0.05,
                description="Record Execution History toggled",
            )
            invoke_action(rec_chk)
            wait_for(
                lambda: is_checked(rec_chk) == before,
                timeout=2.0,
                interval=0.05,
                description="Record Execution History restored",
            )

    def test_03_address_space_navigation_toolbar(self) -> None:
        sections = check_address_space_toolbar(self.session.frame)
        self.assertEqual(len(sections), len(EXPECTED_ADDRESS_SECTION_PREFIXES))

    def test_04_window_chrome_buttons(self) -> None:
        chrome = check_window_chrome(self.session.frame)
        self.assertEqual(set(chrome.keys()), {"Minimize", "Maximize", "Close"})

    def test_05_menu_bar_and_key_submenus(self) -> None:
        menus = check_menu_bar(self.session.frame)
        self.assertEqual(len(menus), 9)


if __name__ == "__main__":
    unittest.main()
