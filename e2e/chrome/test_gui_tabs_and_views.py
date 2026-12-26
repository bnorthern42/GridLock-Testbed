"""Live pyatspi GUI tests for GridLock bottom tabs, DISASM controls, and status
bar.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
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
CFG_STATS_RE = re.compile(r"BB:\s*(\d+)\s+E:\s*(\d+)")


def parse_cfg_stats_label(label_text: str) -> tuple[int, int] | None:
    """Parse CFG node/edge counts from a DISASM/CFG stats label like 'BB:18 E:24'."""
    m = CFG_STATS_RE.search(label_text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def find_decompiler_text(frame: Any) -> str:
    """Locate the showing read-only decompiler text widget and return its pseudo-C
    content.
    """
    split_root = find_first(frame, role="split pane", max_depth=3) or frame
    best = ""
    for node in find_all(split_root, role="text", max_depth=9):
        states = get_state_names(node)
        if "showing" not in states:
            continue
        try:
            qt = node.queryText()
            txt = qt.getText(0, qt.characterCount)
        except Exception:
            continue
        if not txt:
            continue
        if "DECOMPILED" in txt or ("{" in txt and ("int " in txt or "void " in txt or "return" in txt)):
            if len(txt) > len(best):
                best = txt
    return best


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
    """Verify the bottom panel tab strip has all 15 tabs, Scroll Left/Right, and
    Pop Out.
    """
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


def _find_bottom_tab_list_and_tab(
    frame: Any,
    target_norm: str,
) -> tuple[Any, Any]:
    """Locate the bottom QTabBar page tab list and the matching page tab node."""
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
    for tab in raw_tabs:
        if _norm_ws(_safe_node_name(tab)) == target_norm:
            return bottom_list, tab
    seen = sorted(_norm_ws(_safe_node_name(t)) for t in raw_tabs if _safe_node_name(t))
    raise AssertionError(f"Bottom panel tab '{target_norm}' not found (seen: {seen})")


def select_bottom_tab(
    frame: Any,
    target_name: str,
    *,
    timeout: float = 4.0,
    interval: float = 0.05,
    press_interval: float = 0.25,
) -> Any:
    """Select a bottom QTabBar tab, retrying Press when Qt scrolls/switches category or refreshes nodes.

    In Qt6, pressing a QTabBar tab belonging to a different bottom-dock category (or scrolled out of view)
    can first switch categories (restoring that category's last-active tab) or scroll the tab bar before
    selecting the requested tab. This helper re-queries the tab node and retries Press until the target
    tab genuinely becomes selected, raising TimeoutError if it never does.
    """
    target_norm = _norm_ws(target_name)
    tab_list, tab_node = _find_bottom_tab_list_and_tab(frame, target_norm)
    last_press_at = 0.0

    def _is_selected(cur_list: Any, cur_tab: Any) -> bool:
        try:
            if "selected" in get_state_names(cur_tab):
                return True
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
        try:
            return _norm_ws(_safe_node_name(cur_list)) == target_norm
        except Exception:
            return False

    def _attempt() -> bool:
        nonlocal tab_list, tab_node, last_press_at
        if _is_selected(tab_list, tab_node):
            return True

        now = time.monotonic()
        if last_press_at == 0.0 or (now - last_press_at) >= press_interval:
            if last_press_at > 0.0:
                # Re-query before retrying in case Qt refreshed QTabBar
                # accessible children
                try:
                    tab_list, tab_node = _find_bottom_tab_list_and_tab(frame, target_norm)
                except Exception:
                    # Best-effort AT-SPI2/UI probe; continue on transient error.
                    pass
                if _is_selected(tab_list, tab_node):
                    return True
            last_press_at = now
            try:
                invoke_action(tab_node, "Press")
            except Exception:
                # Node went stale during category/layout change; re-query and
                # retry immediately
                tab_list, tab_node = _find_bottom_tab_list_and_tab(frame, target_norm)
                invoke_action(tab_node, "Press")
            return _is_selected(tab_list, tab_node)
        return False

    wait_for(
        _attempt,
        timeout=timeout,
        interval=interval,
        description=f"bottom tab '{target_norm}' selected",
    )
    return tab_node


def check_disasm_controls(frame: Any) -> dict[str, Any]:
    """Verify DISASM header label and split/binary controls exist with expected
    enablement.
    """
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
    """Verify status bar telemetry label, diagnostics button, and GIT status
    label.
    """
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
    """Live AT-SPI2 tests exercising bottom tabs, DISASM view controls, and status
    bar.
    """

    session: GridLockSession
    _cfg_tmp: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls._cfg_tmp = tempfile.TemporaryDirectory(prefix="gridlock-tabs-cfg-")
        cls.session = GridLockSession(
            gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
            workspace=REPO_ROOT,
            extra_args=["--config-dir", cls._cfg_tmp.name],
            timeout=15.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        )
        try:
            cls.session.__enter__()
        except Exception:
            cls._cfg_tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            if hasattr(cls, "session"):
                cls.session.__exit__(None, None, None)
        finally:
            if hasattr(cls, "_cfg_tmp"):
                cls._cfg_tmp.cleanup()

    def test_01_bottom_category_toggles(self) -> None:
        toggles = check_bottom_category_toggles(self.session.frame)
        self.assertEqual(len(toggles), len(EXPECTED_CATEGORY_TOGGLES))

    def test_02_bottom_tabs_presence_and_switching(self) -> None:
        info = check_bottom_tabs(self.session.frame)
        tab_list = info["tab_list"]
        tabs = info["tabs"]
        initial_name = _norm_ws(_safe_node_name(tab_list))

        # Visit ALL 15 bottom tabs and verify every single one becomes selected
        visited: list[str] = []
        for target in EXPECTED_BOTTOM_TABS:
            select_bottom_tab(self.session.frame, target, timeout=5.0, interval=0.05, press_interval=0.25)
            visited.append(target)
        self.assertEqual(len(visited), 15)

        # Also exercise the Docs category toggle and confirm Reference Manual
        # activates cleanly
        toggles = check_bottom_category_toggles(self.session.frame)
        docs_btn = toggles["Docs"]
        invoke_action(docs_btn, "Press")
        wait_for(
            lambda: is_checked(docs_btn),
            timeout=3.0,
            interval=0.05,
            description="Docs bottom category active",
        )
        select_bottom_tab(self.session.frame, "Reference Manual", timeout=4.0, interval=0.05, press_interval=0.25)

        if initial_name in tabs:
            select_bottom_tab(self.session.frame, initial_name, timeout=4.0, interval=0.05, press_interval=0.25)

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

    def test_05_cfg_minimap_nodes_and_decompiler_rendering(self) -> None:
        """Verify live CFG basic-block nodes, Minimap toggle, CFG/Decompile
        controls, and non-empty decompiler text.
        """
        c17_src = (REPO_ROOT / "build" / "bin" / "c17_demo").resolve()
        if not c17_src.is_file():
            self.skipTest("build/bin/c17_demo not built")

        with tempfile.TemporaryDirectory(prefix="gl_views_cfg_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir()
            cfg.mkdir()
            target_bin = ws / "c17_demo"
            shutil.copy2(c17_src, target_bin)

            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=ws,
                target=target_bin,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as s:
                tb = find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, "Main Toolbar missing")
                bin_chk = find_first(tb, role="check box", name="BINARY", max_depth=2)
                self.assertIsNotNone(bin_chk, "BINARY toggle missing")
                invoke_action(bin_chk, "Press")
                wait_for(lambda: is_checked(bin_chk), timeout=3.0, interval=0.05, description="BINARY perspective")

                # 1. Verify CFG basic block stats label (BB:<n> E:<m> with n >
                # 0)
                def _find_cfg_stats() -> tuple[int, int] | None:
                    for lbl in find_all(s.frame, role="label", max_depth=9):
                        parsed = parse_cfg_stats_label(_safe_node_name(lbl))
                        if parsed is not None and parsed[0] > 0:
                            return parsed
                    return None

                bb_count, _edge_count = wait_for(
                    _find_cfg_stats,
                    timeout=5.0,
                    interval=0.1,
                    description="CFG basic block count label (BB:>0)",
                )
                self.assertGreater(bb_count, 0, "Expected non-zero CFG basic blocks in BINARY mode")

                # 2. Verify Minimap overlay toggle is visible/enabled and
                # toggles state cleanly
                minimap_chk = wait_for(
                    lambda: find_first(s.frame, role="check box", name="Minimap", max_depth=10),
                    timeout=4.0,
                    interval=0.05,
                    description="CFG Minimap toggle",
                )
                self.assertTrue(is_enabled(minimap_chk), "CFG Minimap toggle must be enabled")
                mm_before = is_checked(minimap_chk)
                invoke_action(minimap_chk, "Press")
                wait_for(
                    lambda: is_checked(minimap_chk) != mm_before,
                    timeout=3.0,
                    interval=0.05,
                    description="CFG Minimap toggled",
                )
                invoke_action(minimap_chk, "Press")
                wait_for(
                    lambda: is_checked(minimap_chk) == mm_before,
                    timeout=3.0,
                    interval=0.05,
                    description="CFG Minimap restored",
                )

                # Exercise any optional CFG zoom buttons if exposed in this
                # build
                for zoom_name in ("Zoom In", "Zoom Out", "Reset Zoom"):
                    zbtn = find_first(s.frame, role="button", name=zoom_name, max_depth=10)
                    if zbtn is not None and is_enabled(zbtn):
                        invoke_action(zbtn, "Press")

                # 3. Verify Decompiler renders non-empty pseudo-C text and
                # Refresh works
                decomp_txt = wait_for(
                    lambda: (t if len(t := find_decompiler_text(s.frame)) >= 40 else None),
                    timeout=5.0,
                    interval=0.1,
                    description="non-empty decompiler text rendering",
                )
                self.assertGreaterEqual(len(decomp_txt), 40)
                self.assertTrue(
                    ("DECOMPILED" in decomp_txt) or ("sym.main" in decomp_txt) or ("int " in decomp_txt),
                    f"Unexpected decompiler text: {decomp_txt[:160]!r}",
                )

                # Toggle Decompile off/on (or Refresh) and verify text stays
                # populated
                refresh_btn = find_first(s.frame, role="button", name="Refresh", max_depth=10)
                if refresh_btn is not None and is_enabled(refresh_btn):
                    invoke_action(refresh_btn, "Press")
                    refreshed = wait_for(
                        lambda: (t if len(t := find_decompiler_text(s.frame)) >= 40 else None),
                        timeout=4.0,
                        interval=0.1,
                        description="decompiler text still populated after Refresh",
                    )
                    self.assertGreaterEqual(len(refreshed), 40)


if __name__ == "__main__":
    unittest.main()
