"""Live GUI mixin for menu-bar hygiene, Ctrl+Shift+R, and dynamic popup caps.

Mixed into ``TestGuiChromeAndMenusLive`` in
``e2e/chrome/test_gui_chrome_and_menus.py`` so every module under ``e2e/``
stays comfortably under the 700-line limit.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.chrome_menu_hygiene_helpers import (  # noqa: E402, F401
    _direct_menu_items,
    audit_menu_bar_hygiene,
    EXPECTED_WINDOW_PANEL_SUBMENUS,
    REMOVED_DUPLICATE_MENU_ACTIONS,
    seed_breadcrumb_overflow_workspace,
    seed_session_snapshot_fixtures,
    validate_session_snapshots_menu_items,
)
from e2e.chrome.docks_helpers import (  # noqa: E402
    _invoke_window_menu_action,
    check_floating_dock_window,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
)


def _x11_visible_wids(pid: int) -> list[str]:
    proc = subprocess.run(
        ["xdotool", "search", "--onlyvisible", "--pid", str(pid)],
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )
    return [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip().isdigit()]


def _x11_window_geometry(wid: str) -> tuple[int, int]:
    proc = subprocess.run(
        ["xdotool", "getwindowgeometry", "--shell", str(wid)],
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )
    vals: dict[str, str] = {}
    for ln in (proc.stdout or "").splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            vals[k.strip()] = v.strip()
    return int(vals.get("WIDTH", "0")), int(vals.get("HEIGHT", "0"))


def _click_node_center_x11(node: Any) -> None:
    ext = node.queryComponent().getExtents(0)
    cx = int(ext.x) + max(4, int(ext.width) // 2)
    cy = int(ext.y) + max(4, int(ext.height) // 2)
    subprocess.run(
        ["xdotool", "mousemove", str(cx), str(cy), "click", "1"],
        shell=False,
        check=False,
    )


def _wait_new_popup_wid(pid: int, base_wids: Sequence[str], desc: str) -> str:
    base_set = set(base_wids)

    def _probe() -> str | None:
        fresh = [w for w in _x11_visible_wids(pid) if w not in base_set]
        return fresh[-1] if fresh else None

    return wait_for(_probe, timeout=4.0, interval=0.05, description=desc)


def _find_search_everywhere_dialog(app: Any, frame: Any) -> Any | None:
    for child in _safe_children(app):
        if child == frame:
            continue
        if _safe_node_role(child).lower() == "dialog" and _safe_node_name(child) == "Search Everywhere":
            return child
    return None


class ChromeMenuHygieneMixin:
    """Mixin adding menu-bar hygiene, Ctrl+Shift+R, and popup-cap tests."""

    def test_08_menu_bar_item_cap_depth_and_ctrl_shift_r(self: Any) -> None:
        """Assert every top-level menu has <= 12 direct items, max depth <= 1,
        zero removed duplicates, and unambiguous Ctrl+Shift+R Refactor binding.
        """
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-menu-hygiene-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                sample_cpp = ws_dir / "sample.cpp"
                sample_cpp.write_text(
                    "struct Vec { int x; int y; };\n"
                    "int add(int a, int b) {\n  return a + b;\n}\n",
                    encoding="utf-8",
                )

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws_dir,
                    target=str(sample_cpp),
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    assert s.pid is not None
                    mb = find_first(s.frame, role="menu bar", max_depth=3)
                    self.assertIsNotNone(mb, "Menu bar not found")

                    # Trigger aboutToShow on lazily populated menus (Refactor, Window)
                    for lazy_name in ("Refactor", "Window"):
                        m = find_first(mb, role="menu item", name=lazy_name, max_depth=2)
                        self.assertIsNotNone(m, f"Top-level '{lazy_name}' menu not found")
                        invoke_action(m)
                        wait_for(
                            lambda node=m: len(_direct_menu_items(node)) > 0,
                            timeout=3.0,
                            interval=0.05,
                            description=f"lazy '{lazy_name}' menu populated",
                        )
                        if shutil.which("xdotool"):
                            subprocess.run(["xdotool", "key", "Escape"], shell=False, check=False)
                        else:
                            invoke_action(m)
                        time.sleep(0.15)

                    top_menus = (
                        "File",
                        "Edit",
                        "Refactor",
                        "View",
                        "Debug",
                        "VCS",
                        "Tools",
                        "Window",
                        "Help",
                    )
                    report = audit_menu_bar_hygiene(
                        mb,
                        expected_menus=top_menus,
                        max_direct_items=12,
                        max_submenu_depth=1,
                    )
                    self.assertEqual(len(report), 9)

                    # Confirm Window menu exposes the 3 split panel submenus and
                    # canonical Redock / Reset actions (replacing Panels & Tool Windows)
                    win_items = set(report["Window"]["items"])
                    self.assertNotIn("Panels & Tool Windows", win_items)
                    for req_sub in EXPECTED_WINDOW_PANEL_SUBMENUS:
                        self.assertIn(req_sub, report["Window"]["submenus"])
                    self.assertIn("Redock All Floating Panes", win_items)
                    self.assertIn("Reset Layout", win_items)

                    # Confirm deduplicated File/View entries are absent
                    for top_name, removed_label in REMOVED_DUPLICATE_MENU_ACTIONS:
                        top_node = find_first(mb, role="menu item", name=top_name, max_depth=2)
                        stale = find_first(top_node, role="menu item", name=removed_label, max_depth=5)
                        self.assertIsNone(
                            stale,
                            f"Removed duplicate '{top_name} -> {removed_label}' reappeared",
                        )

                    # Verify Ctrl+Shift+R unambiguously targets Refactor (not Redock)
                    if shutil.which("xdotool"):
                        base_wids = _x11_visible_wids(s.pid)
                        self.assertTrue(base_wids, "No X11 window found for GridLock")
                        pop_btn = find_first(
                            s.frame, role="button", name="Pop Out Project / Files", max_depth=6
                        )
                        self.assertIsNotNone(pop_btn, "Pop Out Project / Files button not found")
                        invoke_action(pop_btn, "Press")
                        wait_for(
                            lambda: check_floating_dock_window(s.app, s.frame, "Project / Files"),
                            timeout=4.0,
                            interval=0.05,
                            description="Project / Files floating window opened",
                        )

                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", base_wids[-1]],
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.2)
                        bc_file = wait_for(
                            lambda: find_first(
                                s.frame, role="button", name="sample.cpp", max_depth=14
                            ),
                            timeout=4.0,
                            interval=0.05,
                            description="sample.cpp breadcrumb button",
                        )
                        ext = bc_file.queryComponent().getExtents(0)
                        subprocess.run(
                            [
                                "xdotool",
                                "mousemove",
                                str(int(ext.x) + 80),
                                str(int(ext.y) + 80),
                                "click",
                                "1",
                            ],
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.2)
                        before_r_wids = set(_x11_visible_wids(s.pid))
                        subprocess.run(
                            ["xdotool", "key", "--clearmodifiers", "ctrl+shift+r"],
                            shell=False,
                            check=False,
                        )

                        def _refactor_responded() -> bool:
                            if any(
                                "refactor" in _safe_node_name(c).lower()
                                for c in _safe_children(s.app)
                                if _safe_node_role(c).lower() in ("tool tip", "popup menu", "dialog")
                            ):
                                return True
                            return any(w not in before_r_wids for w in _x11_visible_wids(s.pid))

                        wait_for(
                            _refactor_responded,
                            timeout=4.0,
                            interval=0.05,
                            description="Ctrl+Shift+R triggered Refactor UI response",
                        )
                        self.assertIsNotNone(
                            check_floating_dock_window(s.app, s.frame, "Project / Files"),
                            "Ctrl+Shift+R unexpectedly redocked floating Project / Files pane",
                        )
                        subprocess.run(["xdotool", "key", "Escape"], shell=False, check=False)
                        time.sleep(0.15)
                        _invoke_window_menu_action(s.frame, "Redock All Floating Panes")
                        wait_for(
                            lambda: check_floating_dock_window(s.app, s.frame, "Project / Files")
                            is None,
                            timeout=4.0,
                            interval=0.05,
                            description="Project / Files redocked cleanly",
                        )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_09_session_snapshots_and_breadcrumb_popup_caps(self: Any) -> None:
        """Assert File -> Session Snapshots caps at 10 + overflow and
        EditorBreadcrumbBar sibling-file/symbol popups cap cleanly with
        Quick Open / Go to Symbol overflow actions.
        """
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-popup-caps-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                bc_paths = seed_breadcrumb_overflow_workspace(
                    ws_dir,
                    file_count=25,
                    symbol_count=25,
                    large_dir_file_count=50,
                )
                # GridLock derives the active workspace root from the opened target
                # file's directory when launched with a source file positional arg.
                seed_session_snapshot_fixtures(bc_paths["medium_dir"], count=15)

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws_dir,
                    target=str(bc_paths["primary_file"]),
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    assert s.pid is not None
                    mb = find_first(s.frame, role="menu bar", max_depth=3)
                    self.assertIsNotNone(mb)

                    # 1. File -> Session Snapshots cap (15 seeded -> 10 shown + overflow)
                    file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                    snaps_menu = find_first(
                        file_menu, role="menu item", name="Session Snapshots", max_depth=4
                    )
                    self.assertIsNotNone(snaps_menu, "File -> Session Snapshots submenu not found")
                    invoke_action(file_menu)
                    time.sleep(0.15)
                    invoke_action(snaps_menu)
                    wait_for(
                        lambda: len(_direct_menu_items(snaps_menu)) >= 10,
                        timeout=3.0,
                        interval=0.05,
                        description="File -> Session Snapshots populated",
                    )
                    snap_item_names = [_safe_node_name(it) for it in _direct_menu_items(snaps_menu)]
                    validate_session_snapshots_menu_items(
                        snap_item_names,
                        total_seeded=15,
                        max_visible=10,
                    )
                    if shutil.which("xdotool"):
                        subprocess.run(["xdotool", "key", "Escape"], shell=False, check=False)
                        subprocess.run(["xdotool", "key", "Escape"], shell=False, check=False)
                    time.sleep(0.2)

                    # 2. EditorBreadcrumbBar sibling-files & symbols popup caps
                    if not shutil.which("xdotool"):
                        self.skipTest("xdotool is required to click EditorBreadcrumbBar popups")

                    base_wids = _x11_visible_wids(s.pid)
                    self.assertTrue(base_wids, "No X11 window found for GridLock")
                    subprocess.run(
                        ["xdotool", "windowactivate", "--sync", base_wids[-1]],
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.25)

                    file_btn = wait_for(
                        lambda: find_first(s.frame, role="button", name="mod_01.cpp", max_depth=14),
                        timeout=4.0,
                        interval=0.05,
                        description="mod_01.cpp breadcrumb button",
                    )
                    sym_btn = wait_for(
                        lambda: find_first(s.frame, role="button", name="fn_01", max_depth=14),
                        timeout=4.0,
                        interval=0.05,
                        description="fn_01 symbol breadcrumb button",
                    )

                    # 2a. Sibling-files popup (25 files): verify popup height and
                    # overflow item opens Search Everywhere (Quick Open)
                    _click_node_center_x11(file_btn)
                    f25_wid = _wait_new_popup_wid(s.pid, base_wids, "25-file breadcrumb popup")
                    _, h_files_25 = _x11_window_geometry(f25_wid)
                    self.assertGreater(h_files_25, 100, "Breadcrumb file popup height invalid")
                    subprocess.run(["xdotool", "key", "Up"], shell=False, check=False)
                    time.sleep(0.1)
                    subprocess.run(["xdotool", "key", "Return"], shell=False, check=False)
                    qo_dlg = wait_for(
                        lambda: _find_search_everywhere_dialog(s.app, s.frame),
                        timeout=4.0,
                        interval=0.05,
                        description="Search Everywhere opened from breadcrumb Quick Open overflow",
                    )
                    self.assertIsNotNone(qo_dlg)
                    subprocess.run(["xdotool", "key", "Escape"], shell=False, check=False)
                    wait_for(
                        lambda: _find_search_everywhere_dialog(s.app, s.frame) is None,
                        timeout=3.0,
                        interval=0.05,
                        description="Quick Open dialog dismissed",
                    )

                    # 2b. Symbols popup (25 functions): verify capped height and
                    # overflow item opens Go to Symbol ('@')
                    _click_node_center_x11(sym_btn)
                    s25_wid = _wait_new_popup_wid(s.pid, base_wids, "25-symbol breadcrumb popup")
                    _, h_syms_25 = _x11_window_geometry(s25_wid)
                    self.assertLessEqual(
                        abs(h_syms_25 - h_files_25),
                        12,
                        f"Expected 20-item symbol popup height ({h_syms_25}px) to match "
                        f"20-item file popup height ({h_files_25}px)",
                    )
                    subprocess.run(["xdotool", "key", "Up"], shell=False, check=False)
                    time.sleep(0.1)
                    subprocess.run(["xdotool", "key", "Return"], shell=False, check=False)
                    sym_dlg = wait_for(
                        lambda: _find_search_everywhere_dialog(s.app, s.frame),
                        timeout=4.0,
                        interval=0.05,
                        description="Search Everywhere opened from Go to Symbol overflow",
                    )
                    sym_edits = [
                        t.queryText().getText(0, 64)
                        for t in find_all(sym_dlg, role="text", max_depth=6)
                    ]
                    self.assertTrue(
                        any(txt.startswith("@") for txt in sym_edits),
                        f"Expected Go to Symbol '@' prefix in Search Everywhere, got {sym_edits!r}",
                    )
                    subprocess.run(["xdotool", "key", "Escape"], shell=False, check=False)
                    wait_for(
                        lambda: _find_search_everywhere_dialog(s.app, s.frame) is None,
                        timeout=3.0,
                        interval=0.05,
                        description="Go to Symbol dialog dismissed",
                    )

                # 2c. Open 50-file folder and prove its sibling-files popup height
                # matches the 25-file folder height (hard cap at 20 + overflow)
                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws_dir,
                    target=str(bc_paths["large_file"]),
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s2:
                    assert s2.pid is not None
                    base_wids2 = _x11_visible_wids(s2.pid)
                    self.assertTrue(base_wids2)
                    subprocess.run(
                        ["xdotool", "windowactivate", "--sync", base_wids2[-1]],
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.25)
                    big_btn = wait_for(
                        lambda: find_first(s2.frame, role="button", name="big_01.cpp", max_depth=14),
                        timeout=4.0,
                        interval=0.05,
                        description="big_01.cpp breadcrumb button",
                    )
                    _click_node_center_x11(big_btn)
                    f50_wid = _wait_new_popup_wid(s2.pid, base_wids2, "50-file breadcrumb popup")
                    _, h_files_50 = _x11_window_geometry(f50_wid)
                    self.assertLessEqual(
                        abs(h_files_50 - h_files_25),
                        8,
                        f"50-file breadcrumb popup ({h_files_50}px) grew beyond 25-file "
                        f"capped popup ({h_files_25}px)",
                    )
                    subprocess.run(["xdotool", "key", "Escape"], shell=False, check=False)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa
