"""Live pyatspi GUI tests for GridLock bottom tabs, DISASM controls, and status bar."""

from __future__ import annotations

import os
import re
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
    get_state_names,
    invoke_action,
    is_checked,
    is_enabled,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)

EXPECTED_CATEGORY_TOGGLES: list[str] = [
    "Build",
    "Debug",
    "MPI",
    "Threading",
    "Terminal",
    "Git",
    "Docs",
]

EXPECTED_BOTTOM_TABS: list[str] = [
    "Build",
    "Code Diagnostics",
    "Find in Files",
    "Program Output",
    "GDB Console",
    "Memory View",
    "Evaluator",
    "MPI Diagnostics",
    "Caliper Report",
    "OpenMP Inspector",
    "OS Threads Locks",
    "Package Manager",
    "Terminal",
    "Git",
    "Reference Manual",
]

EXPECTED_DISASM_CONTROLS: list[tuple[str, str, bool]] = [
    ("label", "DISASM", False),
    ("button", "StepI", True),
    ("button", "NextI", True),
    ("check box", "Split", True),
    ("check box", "CFG (Space)", True),
    ("check box", "Decompile", True),
    ("button", "×", True),
    ("button", "Revert All Patches", False),
]

TELEMETRY_RE = re.compile(r"ARCH:.*MPI RANK:")
DIAGNOSTICS_RE = re.compile(r"\d+\s+Errors\s+\d+\s+Warnings")
GIT_STATUS_RE = re.compile(r"^GIT:")


def _norm_ws(text: str) -> str:
    return " ".join(text.split())


def check_bottom_category_toggles(frame: Any) -> dict[str, Any]:
    """Verify the 7 bottom category toggle checkboxes exist and are enabled."""
    found: dict[str, Any] = {}
    missing: list[str] = []
    disabled: list[str] = []
    for name in EXPECTED_CATEGORY_TOGGLES:
        node = find_first(frame, role="check box", name=name, max_depth=7)
        if node is None:
            missing.append(name)
            continue
        if not is_enabled(node):
            disabled.append(name)
        found[name] = node

    if missing:
        raise AssertionError(f"Bottom category strip missing toggles: {', '.join(missing)}")
    if disabled:
        raise AssertionError(f"Bottom category toggles not enabled: {', '.join(disabled)}")
    return found


def check_bottom_tabs(frame: Any) -> dict[str, Any]:
    """Verify the bottom panel tab strip has all 15 tabs, Scroll Left/Right, and Pop Out."""
    tab_lists = find_all(frame, role="page tab list", max_depth=6)
    candidates: list[tuple[int, Any, list[Any]]] = []
    for tl in tab_lists:
        tabs = find_all(tl, role="page tab", max_depth=2)
        if tabs:
            candidates.append((len(tabs), tl, tabs))
    if not candidates:
        raise AssertionError("Bottom panel page tab list with page tabs not found")

    candidates.sort(key=lambda item: item[0], reverse=True)
    _, bottom_list, raw_tabs = candidates[0]

    by_norm_name: dict[str, Any] = {}
    for tab in raw_tabs:
        norm = _norm_ws(_safe_node_name(tab))
        if norm:
            by_norm_name[norm] = tab

    missing_tabs = [t for t in EXPECTED_BOTTOM_TABS if t not in by_norm_name]
    if missing_tabs:
        raise AssertionError(
            f"Bottom panel tab strip missing tabs: {', '.join(missing_tabs)} (seen: {sorted(by_norm_name.keys())})"
        )

    scroll_left = find_first(bottom_list, role="button", name="Scroll Left", max_depth=2)
    scroll_right = find_first(bottom_list, role="button", name="Scroll Right", max_depth=2)
    if scroll_left is None or scroll_right is None:
        raise AssertionError("Bottom panel tab strip missing Scroll Left / Scroll Right buttons")

    split_root = find_first(frame, role="split pane", max_depth=3) or frame
    pop_out = find_first(split_root, role="button", name_regex=r"^Pop Out ", max_depth=6)
    if pop_out is None:
        raise AssertionError("Bottom panel missing 'Pop Out ...' button")

    return {
        "tab_list": bottom_list,
        "tabs": {t: by_norm_name[t] for t in EXPECTED_BOTTOM_TABS},
        "scroll_left": scroll_left,
        "scroll_right": scroll_right,
        "pop_out": pop_out,
    }


def check_disasm_controls(frame: Any) -> dict[str, Any]:
    """Verify DISASM header label and split/binary controls exist with expected enablement."""
    found: dict[str, Any] = {}
    missing: list[str] = []
    disabled: list[str] = []

    for role, name, must_be_enabled in EXPECTED_DISASM_CONTROLS:
        node = find_first(frame, role=role, name=name, max_depth=8)
        if node is None:
            missing.append(f"{name} ({role})")
            continue
        if must_be_enabled and not is_enabled(node):
            disabled.append(name)
        found[name] = node

    if missing:
        raise AssertionError(f"DISASM view missing controls: {', '.join(missing)}")
    if disabled:
        raise AssertionError(f"DISASM view controls not enabled: {', '.join(disabled)}")
    return found


def check_status_bar(frame: Any) -> dict[str, Any]:
    """Verify status bar telemetry label, diagnostics button, and GIT status label."""
    status_bar = find_first(frame, role="status bar", max_depth=3)
    if status_bar is None:
        raise AssertionError("Top-level status bar (role='status bar') not found")

    labels = find_all(status_bar, role="label", max_depth=3)
    buttons = find_all(status_bar, role="button", max_depth=3)

    telemetry = next((n for n in labels if TELEMETRY_RE.search(_safe_node_name(n))), None)
    diagnostics = next((n for n in buttons if DIAGNOSTICS_RE.search(_safe_node_name(n))), None)
    git_label = next((n for n in labels if GIT_STATUS_RE.search(_safe_node_name(n))), None)

    missing: list[str] = []
    if telemetry is None:
        missing.append("telemetry label matching 'ARCH:.*MPI RANK:'")
    if diagnostics is None:
        missing.append("diagnostics button matching '\\d+ Errors \\d+ Warnings'")
    if git_label is None:
        missing.append("git label matching '^GIT:'")

    if missing:
        seen_labels = [_safe_node_name(n) for n in labels if _safe_node_name(n)]
        seen_btns = [_safe_node_name(n) for n in buttons if _safe_node_name(n)]
        raise AssertionError(
            f"Status bar missing indicators: {', '.join(missing)} (labels={seen_labels}, buttons={seen_btns})"
        )

    return {
        "status_bar": status_bar,
        "telemetry": telemetry,
        "diagnostics": diagnostics,
        "git": git_label,
    }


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
class TestGuiTabsAndViewsLive(unittest.TestCase):
    """Live AT-SPI2 tests exercising bottom tabs, DISASM view controls, and status bar."""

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

    def test_01_bottom_category_toggles(self) -> None:
        toggles = check_bottom_category_toggles(self.session.frame)
        self.assertEqual(len(toggles), len(EXPECTED_CATEGORY_TOGGLES))

    def test_02_bottom_tabs_presence_and_switching(self) -> None:
        info = check_bottom_tabs(self.session.frame)
        tab_list = info["tab_list"]
        tabs = info["tabs"]
        initial_name = _norm_ws(_safe_node_name(tab_list))

        def _is_tab_selected(tab_node: Any, expected_norm: str) -> bool:
            if "selected" in get_state_names(tab_node):
                return True
            return _norm_ws(_safe_node_name(tab_list)) == expected_norm

        for target in ("Build", "GDB Console", "Memory View", "Terminal", "Git"):
            tab_node = tabs[target]
            invoke_action(tab_node, "Press")
            wait_for(
                lambda n=tab_node, nm=target: _is_tab_selected(n, nm),
                timeout=3.0,
                interval=0.05,
                description=f"bottom tab '{target}' selected",
            )

        if initial_name in tabs:
            init_tab = tabs[initial_name]

            def _select_initial() -> bool:
                if _is_tab_selected(init_tab, initial_name):
                    return True
                invoke_action(init_tab, "Press")
                return _is_tab_selected(init_tab, initial_name)

            wait_for(
                _select_initial,
                timeout=3.0,
                interval=0.1,
                description=f"initial bottom tab '{initial_name}' restored",
            )

    def test_03_disasm_controls_and_safe_toggles(self) -> None:
        controls = check_disasm_controls(self.session.frame)
        for toggle_name in ("CFG (Space)", "Decompile"):
            chk = controls[toggle_name]
            before = is_checked(chk)
            invoke_action(chk, "Press")
            wait_for(
                lambda c=chk, b=before: is_checked(c) != b,
                timeout=3.0,
                interval=0.05,
                description=f"DISASM '{toggle_name}' toggled",
            )
            invoke_action(chk, "Press")
            wait_for(
                lambda c=chk, b=before: is_checked(c) == b,
                timeout=3.0,
                interval=0.05,
                description=f"DISASM '{toggle_name}' restored",
            )

    def test_04_status_bar_indicators(self) -> None:
        sb = check_status_bar(self.session.frame)
        self.assertRegex(_safe_node_name(sb["telemetry"]), TELEMETRY_RE)
        self.assertRegex(_safe_node_name(sb["diagnostics"]), DIAGNOSTICS_RE)
        self.assertRegex(_safe_node_name(sb["git"]), GIT_STATUS_RE)


if __name__ == "__main__":
    unittest.main()
