"""Live pyatspi GUI tests for advanced Git/VCS tabs, bisect, remotes, notes,
modal dialogs, and editor Git gutter workflows (T-032).
"""

from __future__ import annotations

import os
import shutil
import subprocess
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
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _finish_helper,
)
from e2e.pyatspi_smoke import _safe_node_name, resolve_gridlock_bin  # noqa: E402
from e2e.vcs.git_advanced_extra_cases import GitAdvancedExtraCasesMixin  # noqa: E402
from e2e.vcs.git_advanced_gutter_cases import GitAdvancedGutterCasesMixin  # noqa: E402
from e2e.vcs.git_advanced_helpers import (  # noqa: E402, F401
    _right_click_node_and_choose_menu_item,
    create_git_repo_with_bare_remote,
    format_git_advanced_report,
    MULTI_HUNK_GUTTER_C,
    parse_git_grep_output,
    verify_notes_list_contains,
    verify_patch_files_generated,
    verify_signoff_trailer,
)
from e2e.vcs.git_workflows_helpers import (  # noqa: E402
    _activate_floating_pane_window,
    _find_visible_dialog,
    _pop_out_git_dock,
    _run_git,
    _select_table_row_containing,
    _trigger_button_subprocess,
    _trigger_vcs_nonmodal,
)
from e2e.vcs.test_gui_git_vcs import (  # noqa: E402
    _is_showing,
    _read_text_node,
    _select_git_tab,
    _wait_dialog_gone,
    verify_git_status_label,
)


class GitAdvancedLiveTests(
    GitAdvancedExtraCasesMixin,
    GitAdvancedGutterCasesMixin,
    unittest.TestCase,
):
    """Live AT-SPI2 tests deepening Git/VCS coverage across all 8 tabs, dialogs,
    bare-remote sync, bisect, and editor Git gutter.
    """

    gridlock_bin: str = ""
    _prev_qpa: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
            raise unittest.SkipTest("Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1")
        try:
            import pyatspi  # noqa: F401
        except Exception as exc:
            raise unittest.SkipTest(f"python3-pyatspi unavailable: {exc}")
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        if not resolved:
            raise unittest.SkipTest("GridLock binary not found (set GRIDLOCK_BIN or build ../Gridlock)")
        cls.gridlock_bin = str(resolved)
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa

    def test_01_signoff_commit_and_stash_apply_drop_branch(self) -> None:
        """Verify Commit Sign-off trailer plus Stash Apply, Drop, and Branch from Stash."""
        with tempfile.TemporaryDirectory(prefix="gl_git_adv_01_") as td:
            info = create_git_repo_with_bare_remote(td)
            repo = Path(info["repo_dir"])
            app_file = Path(info["app_file"])
            cfg_dir = Path(td) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            app_file.write_text(
                MULTI_HUNK_GUTTER_C.replace("int base = x + 1;", "int base = x + 77;"),
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=repo,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(lambda: verify_git_status_label(sb, "main"), timeout=8.0, description="GIT: main")

                # 1. Stage file and create a Sign-off commit
                _trigger_vcs_nonmodal(session.frame, "Open Changes & Hunks")
                chg_root = _pop_out_git_dock(session, "Git Changes")
                refresh_btn = wait_for(
                    lambda: find_first(chg_root, role="button", name="Refresh Git working tree status", max_depth=18),
                    timeout=6.0,
                    description="Changes refresh button",
                )
                invoke_action(refresh_btn)
                _select_table_row_containing(chg_root, "app.c", table_header="Worktree")
                stage_btn = find_first(chg_root, role="button", name="Stage selected file", max_depth=18)
                self.assertIsNotNone(stage_btn)
                invoke_action(stage_btn)
                wait_for(
                    lambda: "x + 77" in _run_git(repo, ["diff", "--cached"]).stdout,
                    timeout=6.0,
                    description="staged x + 77 change",
                )

                opts_btn = find_first(
                    chg_root,
                    name="Toggle commit amend, fixup, sign-off, and hook options",
                    max_depth=18,
                )
                if opts_btn is not None and not is_checked(opts_btn):
                    invoke_action(opts_btn, "Press")
                signoff_chk = wait_for(
                    lambda: find_first(chg_root, role="check box", name="Sign-off", max_depth=18),
                    timeout=4.0,
                    description="Sign-off checkbox",
                )
                if not is_checked(signoff_chk):
                    invoke_action(signoff_chk)
                wait_for(lambda: is_checked(signoff_chk), timeout=3.0, description="Sign-off checked")

                msg_edit = find_first(chg_root, role="text", name="Git commit message", max_depth=18)
                commit_btn = find_first(chg_root, role="button", name="Create Git commit", max_depth=18)
                set_text(msg_edit, "feat: signed off e2e commit")
                invoke_action(commit_btn)
                body = wait_for(
                    lambda: (
                        txt
                        if "signed off e2e commit" in (txt := _run_git(repo, ["log", "-1", "--pretty=%B"]).stdout)
                        else None
                    ),
                    timeout=6.0,
                    description="Sign-off commit created",
                )
                self.assertTrue(
                    verify_signoff_trailer(body, "GridLock QA"),
                    f"Expected Signed-off-by trailer in commit body: {body!r}",
                )

                # 2. Stash Apply + Drop
                app_file.write_text(
                    app_file.read_text(encoding="utf-8").replace("int delta = y + 3;", "int delta = y + 88;"),
                    encoding="utf-8",
                )
                _trigger_vcs_nonmodal(session.frame, "Open Changes & Hunks")
                _select_git_tab(session.frame, "Stashes")
                st_root = _pop_out_git_dock(session, "Git Stashes")
                st_msg = wait_for(
                    lambda: find_first(st_root, role="text", name="Stash message", max_depth=18),
                    timeout=6.0,
                    description="Stash message input",
                )
                push_btn = find_first(st_root, role="button", name="Save current changes to a new Git stash", max_depth=18)
                apply_btn = find_first(st_root, role="button", name="Apply selected Git stash", max_depth=18)
                self.assertIsNotNone(push_btn)
                self.assertIsNotNone(apply_btn)

                set_text(st_msg, "adv-stash-apply-drop")
                invoke_action(push_btn)
                wait_for(
                    lambda: "adv-stash-apply-drop" in _run_git(repo, ["stash", "list"]).stdout,
                    timeout=6.0,
                    description="stash adv-stash-apply-drop created",
                )

                _select_table_row_containing(st_root, "adv-stash-apply-drop", table_header="Stash")
                invoke_action(apply_btn)
                wait_for(
                    lambda: "y + 88" in app_file.read_text(encoding="utf-8"),
                    timeout=6.0,
                    description="Apply restored y + 88 change",
                )
                self.assertIn("adv-stash-apply-drop", _run_git(repo, ["stash", "list"]).stdout)

                # Reset working tree and Drop the stash via confirmation dialog
                _run_git(repo, ["checkout", "--", "app.c"])
                _activate_floating_pane_window(session.pid, "Git Stashes")
                _select_table_row_containing(st_root, "adv-stash-apply-drop", table_header="Stash")
                h_drop = _trigger_button_subprocess(session.pid, "Permanently drop selected Git stash")
                try:
                    drop_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Drop Stash"),
                        timeout=6.0,
                        description="Drop Stash confirmation dialog",
                    )
                    yes_btn = find_first(drop_dlg, role="button", name="Yes", max_depth=6)
                    self.assertIsNotNone(yes_btn)
                    invoke_action(yes_btn, "Press")
                    _wait_dialog_gone(session.app, session.frame, "Drop Stash", timeout=5.0)
                finally:
                    _finish_helper(h_drop)
                wait_for(
                    lambda: _run_git(repo, ["stash", "list"]).stdout.strip() == "",
                    timeout=6.0,
                    description="git stash list empty after Drop",
                )

                # 3. Stash Branch from Stash
                app_file.write_text(
                    app_file.read_text(encoding="utf-8").replace("int delta = y + 3;", "int delta = y + 99;"),
                    encoding="utf-8",
                )
                set_text(st_msg, "adv-stash-branch")
                invoke_action(push_btn)
                wait_for(
                    lambda: "adv-stash-branch" in _run_git(repo, ["stash", "list"]).stdout,
                    timeout=6.0,
                    description="stash adv-stash-branch created",
                )
                _select_table_row_containing(st_root, "adv-stash-branch", table_header="Stash")
                h_sbr = _trigger_button_subprocess(session.pid, "Create a new branch from selected Git stash")
                try:
                    br_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Branch from Stash"),
                        timeout=6.0,
                        description="Branch from Stash dialog",
                    )
                    br_edit = find_first(br_dlg, role="text", max_depth=6)
                    ok_btn = find_first(br_dlg, role="button", name="OK", max_depth=6)
                    set_text(br_edit, "feat/from-stash")
                    invoke_action(ok_btn, "Press")
                    _wait_dialog_gone(session.app, session.frame, "Branch from Stash", timeout=5.0)
                finally:
                    _finish_helper(h_sbr)
                wait_for(
                    lambda: _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip() == "feat/from-stash",
                    timeout=6.0,
                    description="HEAD switched to feat/from-stash",
                )
                self.assertIn("y + 99", app_file.read_text(encoding="utf-8"))
                self.assertEqual(_run_git(repo, ["stash", "list"]).stdout.strip(), "")
                _assert_frame_responsive(session.frame)

            print(
                "\n"
                + format_git_advanced_report(
                    [
                        {"workflow": "commit_signoff", "details": "Signed-off-by trailer verified", "status": "PASS"},
                        {"workflow": "stash_apply_drop_branch", "details": "Apply -> Drop -> feat/from-stash", "status": "PASS"},
                    ]
                )
            )

    def test_02_graph_search_inspector_and_reflog_recover_revert(self) -> None:
        """Verify Graph search + commit inspector diff, Reflog Recover Branch,
        and Commit History Revert.
        """
        with tempfile.TemporaryDirectory(prefix="gl_git_adv_02_") as td:
            info = create_git_repo_with_bare_remote(td)
            repo = Path(info["repo_dir"])
            cfg_dir = Path(td) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=repo,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(lambda: verify_git_status_label(sb, "main"), timeout=8.0, description="GIT: main")

                # 1. Graph search & commit inspector diff
                _trigger_vcs_nonmodal(session.frame, "Open Graph / History")
                graph_root = _select_git_tab(session.frame, "Graph")
                filter_edit = wait_for(
                    lambda: find_first(graph_root, role="text", name="Filter commit graph rows", max_depth=18),
                    timeout=6.0,
                    description="Graph filter input",
                )
                graph_tbl = find_first(graph_root, name="Multi-lane Git commit graph table", max_depth=18)
                diff_view = find_first(graph_root, role="text", name="Commit unified diff viewer", max_depth=18)
                self.assertIsNotNone(graph_tbl)
                self.assertIsNotNone(diff_view)

                wait_for(
                    lambda: graph_tbl.queryTable().nRows >= 4,
                    timeout=6.0,
                    description="Graph populated with >= 4 commits",
                )
                set_text(filter_edit, "UNIQUE_GRAPH_SEARCH_121")
                wait_for(
                    lambda: graph_tbl.queryTable().nRows == 1,
                    timeout=5.0,
                    description="Graph filtered to 1 matching commit",
                )
                first_cell = find_first(graph_tbl, role="table cell", max_depth=3)
                self.assertIsNotNone(first_cell)
                ext = first_cell.queryComponent().getExtents(0)
                subprocess.run(
                    ["xdotool", "mousemove", str(int(ext.x) + 16), str(int(ext.y) + 8), "click", "1"],
                    shell=False,
                    check=False,
                )
                wait_for(
                    lambda: "UNIQUE_GRAPH_SEARCH_121" in _read_text_node(diff_view),
                    timeout=6.0,
                    description="Commit inspector diff showing UNIQUE_GRAPH_SEARCH_121",
                )
                set_text(filter_edit, "")

                # 2. Reflog Recover Branch & Commit History Revert
                ref_root = _select_git_tab(session.frame, "Reflog")
                reflog_tbl = wait_for(
                    lambda: find_first(ref_root, name="Git reflog table", max_depth=18),
                    timeout=6.0,
                    description="Git reflog table",
                )
                wait_for(
                    lambda: reflog_tbl.queryTable().nRows >= 1,
                    timeout=6.0,
                    description="Git reflog table populated",
                )
                ref_cell = find_first(reflog_tbl, role="table cell", max_depth=3)
                self.assertIsNotNone(ref_cell)
                rext = ref_cell.queryComponent().getExtents(0)
                subprocess.run(
                    ["xdotool", "mousemove", str(int(rext.x) + 12), str(int(rext.y) + 8), "click", "1"],
                    shell=False,
                    check=False,
                )
                time.sleep(0.15)

                h_rec = _trigger_button_subprocess(session.pid, "Create recovery branch from selected reflog entry")
                try:
                    rec_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Recover|Branch"),
                        timeout=6.0,
                        description="Reflog Recover Branch dialog",
                    )
                    rec_edit = find_first(rec_dlg, role="text", max_depth=6)
                    ok_btn = find_first(rec_dlg, role="button", name="OK", max_depth=6)
                    set_text(rec_edit, "recover/reflog-121")
                    invoke_action(ok_btn, "Press")
                    _wait_dialog_gone(session.app, session.frame, _safe_node_name(rec_dlg), timeout=5.0)
                finally:
                    _finish_helper(h_rec)
                wait_for(
                    lambda: "recover/reflog-121" in _run_git(repo, ["branch", "--list"]).stdout,
                    timeout=6.0,
                    description="recover/reflog-121 created from reflog",
                )

                # Right-click top commit in Commit Log & Signatures table -> Revert
                # Context menu order in GitHistoryBisectTab:
                # 0: Add/Edit Note, (sep), 1: Cherry-pick, 2: Revert
                hist_tbl = find_first(ref_root, name="Git commit history table", max_depth=18)
                self.assertIsNotNone(hist_tbl)
                wait_for(
                    lambda: hist_tbl.queryTable().nRows >= 4,
                    timeout=6.0,
                    description="Commit history table populated",
                )
                hist_cell = find_first(hist_tbl, role="table cell", max_depth=3)
                self.assertIsNotNone(hist_cell)
                hext = hist_cell.queryComponent().getExtents(0)
                subprocess.run(
                    ["xdotool", "mousemove", str(int(hext.x) + 12), str(int(hext.y) + 8), "click", "1"],
                    shell=False,
                    check=False,
                )
                time.sleep(0.15)
                _right_click_node_and_choose_menu_item(session.pid, hist_cell, down_steps=3)
                wait_for(
                    lambda: _run_git(repo, ["log", "-1", "--pretty=%s"]).stdout.strip().startswith("Revert "),
                    timeout=8.0,
                    description="Revert commit created at HEAD",
                )
                _assert_frame_responsive(session.frame)

            print(
                "\n"
                + format_git_advanced_report(
                    [
                        {"workflow": "graph_search_inspector", "details": "filtered + unified diff verified", "status": "PASS"},
                        {"workflow": "reflog_recover_and_revert", "details": "recover/reflog-121 + Revert HEAD", "status": "PASS"},
                    ]
                )
            )

    def test_03_bisect_lifecycle_graph_chip_tags_remotes_and_grep(self) -> None:
        """Verify live Bisect Start->Good->Bad->Reset + Graph bisect chip,
        Tags CRUD, local bare-remote Fetch/Pull/Push, and Inspect -> git grep.
        """
        with tempfile.TemporaryDirectory(prefix="gl_git_adv_03_") as td:
            info = create_git_repo_with_bare_remote(td)
            repo = Path(info["repo_dir"])
            bare = Path(info["bare_remote"])
            cfg_dir = Path(td) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=repo,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(lambda: verify_git_status_label(sb, "main"), timeout=8.0, description="GIT: main")

                # 1. Bisect Start -> mark c1 good -> step Good/Bad -> Graph chip visible -> Reset -> chip cleared
                _trigger_vcs_nonmodal(session.frame, "Open Git Dock")
                bisect_tab = _select_git_tab(session.frame, "Bisect")
                start_btn = wait_for(
                    lambda: find_first(bisect_tab, role="button", name="Start git bisect session", max_depth=14),
                    timeout=6.0,
                    description="Start git bisect button",
                )
                good_btn = find_first(bisect_tab, role="button", name="Mark current commit good in bisect", max_depth=14)
                bad_btn = find_first(bisect_tab, role="button", name="Mark current commit bad in bisect", max_depth=14)
                reset_btn = find_first(bisect_tab, role="button", name="Reset and end git bisect session", max_depth=14)
                self.assertIsNotNone(good_btn)
                self.assertIsNotNone(bad_btn)
                self.assertIsNotNone(reset_btn)

                invoke_action(start_btn)
                wait_for(
                    lambda: (repo / ".git" / "BISECT_LOG").is_file(),
                    timeout=6.0,
                    description=".git/BISECT_LOG created on bisect start",
                )
                # Mark initial good commit c1 so bisect checks out midpoint, then exercise UI Good & Bad buttons
                _run_git(repo, ["bisect", "good", info["c1"]])
                mid_sha = _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()
                invoke_action(bad_btn if "BAD_TOKEN_121" in (repo / "README.txt").read_text(encoding="utf-8") else good_btn)
                wait_for(
                    lambda: _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip() != mid_sha
                    or "first bad commit" in _run_git(repo, ["bisect", "log"]).stdout.lower(),
                    timeout=6.0,
                    description="bisect step advanced via UI Good/Bad button",
                )

                # Switch to Graph tab -> assert Bisect active chip is showing
                graph_tab = _select_git_tab(session.frame, "Graph")
                wait_for(
                    lambda: (
                        chip
                        if (
                            chip := find_first(
                                graph_tab,
                                role="button",
                                name="Active git bisect indicator; click to open Bisect tab",
                                max_depth=14,
                            )
                        )
                        is not None
                        and _is_showing(chip)
                        else None
                    ),
                    timeout=6.0,
                    description="Graph 'Bisect active' chip visible during active bisect",
                )

                # Reset bisect -> assert BISECT_LOG gone and Graph chip hidden
                _select_git_tab(session.frame, "Bisect")
                invoke_action(reset_btn)
                wait_for(
                    lambda: not (repo / ".git" / "BISECT_LOG").is_file(),
                    timeout=6.0,
                    description=".git/BISECT_LOG removed after bisect reset",
                )
                graph_tab = _select_git_tab(session.frame, "Graph")
                wait_for(
                    lambda: (
                        (
                            chip := find_first(
                                graph_tab,
                                role="button",
                                name="Active git bisect indicator; click to open Bisect tab",
                                max_depth=14,
                            )
                        )
                        is None
                        or not _is_showing(chip)
                    ),
                    timeout=6.0,
                    description="Graph 'Bisect active' chip hidden after bisect reset",
                )

                # 2. Tags CRUD (Create -> Push to bare remote -> Delete)
                _trigger_vcs_nonmodal(session.frame, "Open Branches / Tags / Remotes")
                br_root = _pop_out_git_dock(session, "Git Branches")
                wait_for(
                    lambda: find_first(br_root, role="button", name="Create Git tag", max_depth=18),
                    timeout=6.0,
                    description="Create Git tag button",
                )
                h_tag = _trigger_button_subprocess(session.pid, "Create Git tag")
                try:
                    t_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Create Tag"),
                        timeout=6.0,
                        description="Create Tag dialog",
                    )
                    set_text(find_first(t_dlg, role="text", max_depth=6), "v0.121.0")
                    invoke_action(find_first(t_dlg, role="button", name="OK", max_depth=6), "Press")
                    m_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Tag Message"),
                        timeout=6.0,
                        description="Tag Message dialog",
                    )
                    set_text(find_first(m_dlg, role="text", max_depth=6), "release 121")
                    invoke_action(find_first(m_dlg, role="button", name="OK", max_depth=6), "Press")
                    _wait_dialog_gone(session.app, session.frame, "Tag Message", timeout=5.0)
                finally:
                    _finish_helper(h_tag)
                wait_for(
                    lambda: "v0.121.0" in _run_git(repo, ["tag", "-l"]).stdout,
                    timeout=6.0,
                    description="git tag v0.121.0 created",
                )

                _activate_floating_pane_window(session.pid, "Git Branches")
                _select_table_row_containing(br_root, "v0.121.0", table_header="Git tags table")
                push_tag_btn = find_first(br_root, role="button", name="Push selected tag to remote", max_depth=18)
                self.assertIsNotNone(push_tag_btn)
                invoke_action(push_tag_btn)
                wait_for(
                    lambda: "refs/tags/v0.121.0" in _run_git(bare, ["show-ref"]).stdout,
                    timeout=6.0,
                    description="bare remote received refs/tags/v0.121.0",
                )

                _select_table_row_containing(br_root, "v0.121.0", table_header="Git tags table")
                h_dtag = _trigger_button_subprocess(session.pid, "Delete selected Git tag")
                try:
                    dt_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Delete Tag"),
                        timeout=6.0,
                        description="Delete Tag confirmation dialog",
                    )
                    invoke_action(find_first(dt_dlg, role="button", name="Yes", max_depth=6), "Press")
                    _wait_dialog_gone(session.app, session.frame, "Delete Tag", timeout=5.0)
                finally:
                    _finish_helper(h_dtag)
                wait_for(
                    lambda: "v0.121.0" not in _run_git(repo, ["tag", "-l"]).stdout,
                    timeout=6.0,
                    description="local tag v0.121.0 deleted",
                )

                # 3. Local-remote Push, Fetch, and Pull via VCS menu
                (repo / "pushed.txt").write_text("local push commit\n", encoding="utf-8")
                _run_git(repo, ["add", "pushed.txt"])
                _run_git(repo, ["commit", "-m", "feat: local push test"])
                local_pushed = _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()
                _trigger_vcs_nonmodal(session.frame, "Push")
                wait_for(
                    lambda: _run_git(bare, ["rev-parse", "refs/heads/main"]).stdout.strip() == local_pushed,
                    timeout=8.0,
                    description="VCS -> Push updated bare remote main",
                )

                # Push a new commit to bare remote from a disposable peer clone
                peer = Path(td) / "peer"
                _run_git(Path(td), ["clone", str(bare), str(peer)])
                _run_git(peer, ["config", "user.name", "Peer QA"])
                _run_git(peer, ["config", "user.email", "peer@gridlock.local"])
                (peer / "from_remote.txt").write_text("peer remote commit\n", encoding="utf-8")
                _run_git(peer, ["add", "from_remote.txt"])
                _run_git(peer, ["commit", "-m", "feat: peer remote commit"])
                _run_git(peer, ["push", "origin", "main"])
                remote_head = _run_git(bare, ["rev-parse", "refs/heads/main"]).stdout.strip()

                _trigger_vcs_nonmodal(session.frame, "Fetch")
                wait_for(
                    lambda: _run_git(repo, ["rev-parse", "refs/remotes/origin/main"]).stdout.strip() == remote_head,
                    timeout=8.0,
                    description="VCS -> Fetch updated origin/main",
                )
                _trigger_vcs_nonmodal(session.frame, "Pull")
                wait_for(
                    lambda: _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip() == remote_head,
                    timeout=8.0,
                    description="VCS -> Pull fast-forwarded local HEAD",
                )
                self.assertTrue((repo / "from_remote.txt").is_file())

                # 4. Inspect -> git grep
                _activate_floating_pane_window(session.pid, "Git Branches")
                inspect_btn = find_first(
                    br_root,
                    name="Show Git describe, shortlog, range-diff, and grep view",
                    max_depth=18,
                )
                self.assertIsNotNone(inspect_btn)
                invoke_action(inspect_btn, "Press")
                grep_edit = wait_for(
                    lambda: find_first(br_root, role="text", name="Git grep search pattern", max_depth=18),
                    timeout=5.0,
                    description="Git grep search pattern input",
                )
                grep_btn = find_first(br_root, role="button", name="Search repository using git grep", max_depth=18)
                out_view = find_first(br_root, role="text", name="Git workflow inspection output", max_depth=18)
                self.assertIsNotNone(grep_btn)
                self.assertIsNotNone(out_view)
                set_text(grep_edit, "GRIDLOCK_GREP_TOKEN_121")
                invoke_action(grep_btn, "Press")
                matches = wait_for(
                    lambda: parse_git_grep_output(_read_text_node(out_view), "GRIDLOCK_GREP_TOKEN_121") or None,
                    timeout=6.0,
                    description="git grep output containing GRIDLOCK_GREP_TOKEN_121",
                )
                self.assertTrue(any("app.c" in ln for ln in matches), f"Unexpected grep output: {matches!r}")
                _assert_frame_responsive(session.frame)

            print(
                "\n"
                + format_git_advanced_report(
                    [
                        {"workflow": "bisect_and_graph_chip", "details": "start/good-bad/chip/reset verified", "status": "PASS"},
                        {"workflow": "tags_and_bare_remote", "details": "v0.121.0 CRUD + Push/Fetch/Pull", "status": "PASS"},
                        {"workflow": "inspect_git_grep", "details": "GRIDLOCK_GREP_TOKEN_121 matched app.c", "status": "PASS"},
                    ]
                )
            )


if __name__ == "__main__":
    unittest.main()
