"""Live pyatspi GUI tests for GridLock split Git dock tabs, VCS dialogs, refresh
stability, and docked layout.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _capture_window_screenshot,
    _find_x11_window_id,
    _resize_x11_window,
    detect_capture_and_ocr_tools,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    audit_active_tab_layout,
    collect_showing_panel_controls,
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.vcs.git_vcs_extra_cases import GitVcsExtraCasesMixin  # noqa: E402
from e2e.vcs.git_vcs_helpers import (  # noqa: E402, F401
    _click_changes_row,
    _find_git_dock_container,
    _find_git_tab_list,
    _finish_helper,
    _get_selected_changes_filepath,
    _is_showing,
    _live_prereqs,
    _read_text_node,
    _run_git,
    _select_git_tab,
    _trigger_vcs_menu_subprocess,
    _wait_dialog,
    _wait_dialog_gone,
    BISECT_CONTROL_RE,
    create_temp_git_repo,
    DIALOG_ROLES,
    EXPECTED_GIT_TABS,
    FORBIDDEN_CORNER_BUTTON_RE,
    format_git_layout_matrix_table,
    LEGACY_COMBINED_GIT_TABS,
    MULTI_HUNK_BASE_C,
    validate_git_split_tabs,
    verify_bisect_inactive_not_in_graph,
    verify_git_status_label,
    verify_no_corner_wide_buttons,
    verify_plumbing_output,
    verify_refresh_preserves_selection_and_diff,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiGitVcsLive(GitVcsExtraCasesMixin, unittest.TestCase):
    """Live AT-SPI2 tests for GridLock split Git tabs, VCS dialogs, refresh
    selection, and docked layout.
    """

    _prev_qpa: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa

    def test_01_split_tabs_hygiene_and_core_controls(self) -> None:
        """Verify split Git tabs, corner-widget hygiene, More/VCS reachability,
        and every tab's controls.
        """
        with tempfile.TemporaryDirectory(prefix="gridlock-git-e2e-") as tmp:
            info = create_temp_git_repo(tmp)
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=info["repo_dir"],
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                assert session.pid is not None
                wid = _find_x11_window_id(session.pid)
                if wid:
                    _resize_x11_window(wid, 1920, 1080)
                    time.sleep(0.35)

                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(
                    lambda: verify_git_status_label(sb, "main"),
                    timeout=8.0,
                    interval=0.2,
                    description="status bar GIT: main label",
                )

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                vcs_menu = find_first(mb, role="menu item", name="VCS", max_depth=2)
                self.assertIsNotNone(vcs_menu)

                # Open Git Dock via VCS menu
                open_git_act = find_first(vcs_menu, role="menu item", name="Open Git Dock", max_depth=4)
                self.assertIsNotNone(open_git_act, "VCS menu missing 'Open Git Dock'")
                invoke_action(open_git_act)

                tab_list = _find_git_tab_list(session.frame)
                dock_container = _find_git_dock_container(tab_list)
                tab_names = [_safe_node_name(t).strip() for t in find_all(tab_list, role="page tab", max_depth=2)]
                tab_check = validate_git_split_tabs(tab_names)
                self.assertGreaterEqual(len(tab_check["tabs"]), 8)

                # Tab-bar corner hygiene: no wide Patches & Email / Plumbing
                # buttons; More button present
                verify_no_corner_wide_buttons(dock_container)
                more_btn = find_first(dock_container, name="More Git tools menu", max_depth=5)
                self.assertIsNotNone(more_btn, "Git dock corner missing 'More Git tools menu' button")
                self.assertTrue(_is_showing(more_btn), "'More Git tools menu' button should be showing")

                # Verify Patches & Email... and Plumbing Inspector... open &
                # dismiss cleanly via VCS menu
                for menu_label, dlg_title in (
                    ("Patches & Email Workflows...", "Patch"),
                    ("Plumbing Inspector / Run Git Command...", "Git Plumbing Inspector"),
                ):
                    act = find_first(vcs_menu, role="menu item", name=menu_label, max_depth=4)
                    self.assertIsNotNone(act, f"VCS menu missing '{menu_label}'")
                    h_dlg = _trigger_vcs_menu_subprocess(session.pid, menu_label)
                    try:
                        dlg = _wait_dialog(session.app, session.frame, dlg_title, timeout=6.0)
                        close_btn = (
                            find_first(dlg, role="button", name="Close", max_depth=8)
                            or find_first(dlg, role="button", name="Cancel", max_depth=8)
                        )
                        self.assertIsNotNone(close_btn, f"Dialog '{dlg_title}' missing Close/Cancel")
                        invoke_action(close_btn)
                        _wait_dialog_gone(session.app, session.frame, dlg_title, timeout=5.0)
                    finally:
                        _finish_helper(h_dlg)

                # 1. Changes tab controls + confirm Stashes table is NOT
                # embedded here
                changes_tab = _select_git_tab(session.frame, "Changes")
                for req_name in (
                    "Git changed files table",
                    "Show unstaged working tree diff",
                    "Show staged index diff",
                    "Select diff hunk",
                    "Diff hunk preview",
                    "Git commit message",
                    "Create Git commit",
                ):
                    node = wait_for(
                        lambda n=req_name: (
                            el if (el := find_first(changes_tab, name=n, max_depth=14)) and _is_showing(el) else None
                        ),
                        timeout=5.0,
                        description=f"Changes control {req_name!r}",
                    )
                    self.assertIsNotNone(node)
                embedded_stash = find_first(changes_tab, name="Git stashes table", max_depth=14)
                self.assertTrue(
                    embedded_stash is None or not _is_showing(embedded_stash),
                    "Git stashes table must not be embedded inside Changes tab",
                )

                # 2. Stashes tab controls
                stashes_tab = _select_git_tab(session.frame, "Stashes")
                for req_name in (
                    "Stash message",
                    "Save current changes to a new Git stash",
                    "Apply selected Git stash",
                    "Apply and remove selected Git stash",
                    "Git stashes table",
                ):
                    node = wait_for(
                        lambda n=req_name: (
                            el if (el := find_first(stashes_tab, name=n, max_depth=14)) and _is_showing(el) else None
                        ),
                        timeout=5.0,
                        description=f"Stashes control {req_name!r}",
                    )
                    self.assertIsNotNone(node)

                # 3. Graph tab controls + no inactive Bisect bar + no nested
                # sub-tabs
                graph_tab = _select_git_tab(session.frame, "Graph")
                for req_name in (
                    "Filter commit graph rows",
                    "Load next batch of commits into the graph",
                    "Refresh commit graph",
                    "Multi-lane Git commit graph table",
                    "Selected commit summary",
                    "Commit unified diff viewer",
                ):
                    node = wait_for(
                        lambda n=req_name: (
                            el if (el := find_first(graph_tab, name=n, max_depth=14)) and _is_showing(el) else None
                        ),
                        timeout=5.0,
                        description=f"Graph control {req_name!r}",
                    )
                    self.assertIsNotNone(node)
                verify_bisect_inactive_not_in_graph(graph_tab)
                nested_tabs = [
                    _safe_node_name(t).strip()
                    for t in find_all(graph_tab, role="page tab", max_depth=6)
                    if t != graph_tab
                ]
                self.assertEqual(
                    [t for t in nested_tabs if t in ("Commit Graph", "History & Reflog")],
                    [],
                    f"Nested legacy sub-tabs should be removed from Graph (seen: {nested_tabs})",
                )

                # 4. Reflog tab controls
                reflog_tab = _select_git_tab(session.frame, "Reflog")
                reflog_tbl = wait_for(
                    lambda: (
                        el
                        if (el := find_first(reflog_tab, name="Git reflog table", max_depth=14)) and _is_showing(el)
                        else None
                    ),
                    timeout=5.0,
                    description="Reflog table showing",
                )
                wait_for(
                    lambda: reflog_tbl.queryTable().nRows >= 1,
                    timeout=6.0,
                    description="Reflog table populated with >= 1 row",
                )

                # 5. Bisect tab controls
                bisect_tab = _select_git_tab(session.frame, "Bisect")
                for req_name in (
                    "Start git bisect session",
                    "Mark current commit good in bisect",
                    "Mark current commit bad in bisect",
                    "Skip current commit in bisect",
                    "Reset and end git bisect session",
                    "Refresh git bisect status and log",
                    "Git bisect log and output",
                ):
                    node = wait_for(
                        lambda n=req_name: (
                            el if (el := find_first(bisect_tab, name=n, max_depth=14)) and _is_showing(el) else None
                        ),
                        timeout=5.0,
                        description=f"Bisect control {req_name!r}",
                    )
                    self.assertIsNotNone(node)

                # 6. Branches tab controls + verify Branches tab header text is
                # not clipped behind scroll arrows at 1920x1080
                branches_tab = _select_git_tab(session.frame, "Branches")
                br_hdr = find_first(tab_list, role="page tab", name="Branches", max_depth=2)
                self.assertIsNotNone(br_hdr)
                br_ext = br_hdr.queryComponent().getExtents(0)
                tl_ext = tab_list.queryComponent().getExtents(0)
                self.assertGreater(br_ext.width, 40, f"Branches tab width suspiciously narrow: {br_ext}")
                if tl_ext.width > 0:
                    self.assertLessEqual(
                        br_ext.x + br_ext.width,
                        tl_ext.x + tl_ext.width + 2,
                        f"Branches tab clipped past tab bar at 1920x1080: tab={br_ext}, bar={tl_ext}",
                    )
                wait_for(
                    lambda: (
                        el
                        if (el := find_first(branches_tab, name="Git branches table", max_depth=14))
                        and _is_showing(el)
                        else None
                    ),
                    timeout=5.0,
                    description="Git branches table showing",
                )

                # 7. Worktrees tab controls
                worktrees_tab = _select_git_tab(session.frame, "Worktrees")
                wait_for(
                    lambda: (
                        el
                        if (el := find_first(worktrees_tab, name="Git worktrees table", max_depth=14))
                        and _is_showing(el)
                        else None
                    ),
                    timeout=5.0,
                    description="Git worktrees table showing",
                )

                # 8. Notes tab controls
                notes_tab = _select_git_tab(session.frame, "Notes")
                wait_for(
                    lambda: (
                        el
                        if (el := find_first(notes_tab, name="Refresh Git notes", max_depth=14))
                        and _is_showing(el)
                        else None
                    ),
                    timeout=5.0,
                    description="Git notes Refresh button showing",
                )

                # Updated VCS menu navigation actions
                for item_name in (
                    "Open Git Dock",
                    "Open Changes & Hunks",
                    "Open Branches / Tags / Remotes",
                    "Open Graph / History",
                    "Open Notes",
                    "Open Worktrees & Maintenance",
                ):
                    act = find_first(vcs_menu, role="menu item", name=item_name, max_depth=4)
                    self.assertIsNotNone(act, f"VCS menu missing '{item_name}'")
                    invoke_action(act)
                    time.sleep(0.15)

                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

    def test_02_safe_vcs_dialogs_and_plumbing_runner(self) -> None:
        """Open and dismiss Config & Aliases, Clean Preview, GC/Fsck, Stash/Pop,
        Add Note, and Plumbing.
        """
        with tempfile.TemporaryDirectory(prefix="gridlock-git-vcs-") as tmp:
            info = create_temp_git_repo(tmp)
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=info["repo_dir"],
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                assert session.pid is not None
                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(
                    lambda: verify_git_status_label(sb, "main"),
                    timeout=8.0,
                    interval=0.2,
                    description="status bar GIT: main label",
                )

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                vcs_menu = find_first(mb, role="menu item", name="VCS", max_depth=2)
                self.assertIsNotNone(vcs_menu)

                # 1. Config & Aliases... (open, inspect, close)
                h_cfg = _trigger_vcs_menu_subprocess(session.pid, "Config & Aliases...")
                try:
                    cfg_dlg = _wait_dialog(session.app, session.frame, "Git")
                    close_btn = (
                        find_first(cfg_dlg, role="button", name="Close", max_depth=8)
                        or find_first(cfg_dlg, role="button", name="Cancel", max_depth=8)
                    )
                    self.assertIsNotNone(close_btn, "Config & Aliases dialog missing Close/Cancel")
                    invoke_action(close_btn)
                    _wait_dialog_gone(session.app, session.frame, _safe_node_name(cfg_dlg))
                finally:
                    _finish_helper(h_cfg)

                # 2. Clean Preview... (dry-run only, never deletes)
                clean_act = find_first(vcs_menu, role="menu item", name="Clean Preview...", max_depth=4)
                self.assertIsNotNone(clean_act)
                invoke_action(clean_act)
                time.sleep(0.3)

                # 3. Run Garbage Collection / Fsck (confirm dialog -> Yes)
                h_gc = _trigger_vcs_menu_subprocess(session.pid, "Run Garbage Collection / Fsck")
                try:
                    gc_dlg = _wait_dialog(session.app, session.frame, "Garbage Collection")
                    yes_btn = find_first(gc_dlg, role="button", name="Yes", max_depth=6)
                    self.assertIsNotNone(yes_btn, "GC/Fsck confirmation missing Yes button")
                    invoke_action(yes_btn)
                    _wait_dialog_gone(session.app, session.frame, "Garbage Collection")
                finally:
                    _finish_helper(h_gc)
                time.sleep(0.3)

                # 4. Stash Changes... -> OK, then Pop Stash
                h_stash = _trigger_vcs_menu_subprocess(session.pid, "Stash Changes...")
                try:
                    stash_dlg = _wait_dialog(session.app, session.frame, "Stash Changes")
                    msg_edit = find_first(stash_dlg, role="text", max_depth=6)
                    ok_btn = find_first(stash_dlg, role="button", name="OK", max_depth=6)
                    self.assertIsNotNone(msg_edit)
                    self.assertIsNotNone(ok_btn)
                    set_text(msg_edit, "e2e temp stash")
                    invoke_action(ok_btn)
                    _wait_dialog_gone(session.app, session.frame, "Stash Changes")
                finally:
                    _finish_helper(h_stash)
                time.sleep(0.4)

                pop_act = find_first(vcs_menu, role="menu item", name="Pop Stash", max_depth=4)
                self.assertIsNotNone(pop_act)
                invoke_action(pop_act)
                time.sleep(0.4)

                # 5. Add Note... (focuses Notes tab editor cleanly)
                note_act = find_first(vcs_menu, role="menu item", name="Add Note...", max_depth=4)
                self.assertIsNotNone(note_act)
                invoke_action(note_act)
                time.sleep(0.25)

                # 6. Plumbing Inspector / Run Git Command... (run rev-parse
                # --short HEAD)
                plumb_act = find_first(
                    vcs_menu, role="menu item", name="Plumbing Inspector / Run Git Command...", max_depth=4
                )
                self.assertIsNotNone(plumb_act)
                invoke_action(plumb_act)
                plumb_dlg = _wait_dialog(session.app, session.frame, "Git Plumbing Inspector")
                cmd_edit = find_first(
                    plumb_dlg, role="text", name="Git command arguments (no shell)", max_depth=8
                )
                run_btn = find_first(
                    plumb_dlg,
                    role="button",
                    name="Run Git command directly via argument array",
                    max_depth=8,
                )
                self.assertIsNotNone(cmd_edit, "Plumbing dialog missing command input")
                self.assertIsNotNone(run_btn, "Plumbing dialog missing Run button")
                set_text(cmd_edit, "rev-parse --short HEAD")
                invoke_action(run_btn)
                wait_for(
                    lambda: verify_plumbing_output(plumb_dlg, info["head_short"]),
                    timeout=6.0,
                    interval=0.15,
                    description=f"Plumbing output containing HEAD {info['head_short']}",
                )
                close_plumb = find_first(plumb_dlg, role="button", name="Close", max_depth=6)
                self.assertIsNotNone(close_plumb)
                invoke_action(close_plumb)
                _wait_dialog_gone(session.app, session.frame, "Git Plumbing Inspector")


if __name__ == "__main__":
    unittest.main()
