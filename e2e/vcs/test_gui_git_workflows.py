"""Live pyatspi GUI tests for mutating Git/VCS workflows on disposable temporary
repositories.
"""

from __future__ import annotations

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
    _dismiss_dialogs,
    _finish_helper,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.vcs.git_workflows_helpers import (  # noqa: E402, F401
    _activate_floating_pane_window,
    _find_table_by_header,
    _find_visible_dialog,
    _pop_out_git_dock,
    _run_git,
    _run_plumbing_command,
    _select_table_row_containing,
    _trigger_button_subprocess,
    _trigger_vcs_nonmodal,
    create_corrupt_git_dir,
    create_disposable_git_repo,
    create_merge_conflict_repo,
    DIALOG_ROLES,
    format_git_workflow_report,
    INITIAL_APP_C,
)
from e2e.vcs.test_gui_git_vcs import (  # noqa: E402
    _read_text_node,
    _select_git_tab,
    _trigger_vcs_menu_subprocess,
    _wait_dialog,
    _wait_dialog_gone,
    verify_git_status_label,
)


class GitWorkflowsLiveTests(unittest.TestCase):
    """Live pyatspi GUI tests exercising real mutating Git/VCS workflows on
    disposable temp repos.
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

    def test_01_stage_unstage_discard_commit_amend_diff_and_blame(self) -> None:
        """Exercise hunk/file stage & unstage, discard, commit, amend, diff
        preview, and blame gutter.
        """
        with tempfile.TemporaryDirectory(prefix="gl_git_wf_01_") as td:
            info = create_disposable_git_repo(td)
            repo = Path(info["repo_dir"])
            tracked = Path(info["tracked_file"])
            cfg_dir = Path(td) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            # Modify two separated lines so both hunk staging and full-file
            # staging have real diffs.
            tracked.write_text(
                INITIAL_APP_C.replace("return x + 1;", "return x + 10;").replace("return y * 2;", "return y * 20;"),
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

                # Open Changes & Hunks tab and pop out Git Changes pane for
                # full table visibility
                _trigger_vcs_nonmodal(session.frame, "Open Changes & Hunks")
                git_root = _pop_out_git_dock(session, "Git Changes")
                refresh_btn = wait_for(
                    lambda: find_first(
                        git_root, role="button", name="Refresh Git working tree status", max_depth=18
                    ),
                    timeout=6.0,
                    description="Git Staging Refresh button",
                )
                invoke_action(refresh_btn)

                # Select app.c in files table and inspect unstaged diff preview
                _select_table_row_containing(git_root, "app.c", table_header="Worktree")
                unstaged_diff_btn = find_first(
                    git_root, name="Show unstaged working tree diff", max_depth=18
                )
                self.assertIsNotNone(unstaged_diff_btn)
                invoke_action(unstaged_diff_btn, "Press")

                hunk_preview = find_first(git_root, role="text", name="Diff hunk preview", max_depth=18)
                self.assertIsNotNone(hunk_preview, "Diff hunk preview text area missing")
                diff_body = wait_for(
                    lambda: (
                        txt
                        if ("@@" in (txt := _read_text_node(hunk_preview)) and "x + 10" in txt)
                        else None
                    ),
                    timeout=6.0,
                    description="Unstaged diff preview containing @@ and x + 10",
                )
                self.assertIn("@@", diff_body)

                # Stage single hunk -> verify partial git diff --cached
                stage_hunk_btn = find_first(
                    git_root, role="button", name="Stage selected diff hunk", max_depth=18
                )
                self.assertIsNotNone(stage_hunk_btn)
                invoke_action(stage_hunk_btn)
                wait_for(
                    lambda: "x + 10" in _run_git(repo, ["diff", "--cached"]).stdout,
                    timeout=6.0,
                    description="git diff --cached containing staged hunk",
                )

                # Switch to Staged Diff view and unstage hunk -> verify index
                # cleared
                # (Stage Hunk triggers refreshStatus() which clears table
                # selection, so re-select app.c first)
                time.sleep(0.3)
                _select_table_row_containing(git_root, "app.c", table_header="Worktree")
                staged_diff_btn = find_first(
                    git_root, name="Show staged index diff", max_depth=18
                )
                self.assertIsNotNone(staged_diff_btn)
                invoke_action(staged_diff_btn, "Press")
                wait_for(
                    lambda: "x + 10" in _read_text_node(hunk_preview),
                    timeout=6.0,
                    description="Staged diff preview showing x + 10",
                )
                unstage_hunk_btn = find_first(
                    git_root, role="button", name="Unstage selected diff hunk", max_depth=18
                )
                self.assertIsNotNone(unstage_hunk_btn)
                invoke_action(unstage_hunk_btn)
                wait_for(
                    lambda: _run_git(repo, ["diff", "--cached"]).stdout.strip() == "",
                    timeout=6.0,
                    description="git diff --cached empty after Unstage Hunk",
                )

                # Stage full file -> verify git diff --cached has both hunks ->
                # Unstage full file
                _select_table_row_containing(git_root, "app.c", table_header="Worktree")
                stage_file_btn = find_first(git_root, role="button", name="Stage selected file", max_depth=18)
                unstage_file_btn = find_first(
                    git_root, role="button", name="Unstage selected file", max_depth=18
                )
                self.assertIsNotNone(stage_file_btn)
                self.assertIsNotNone(unstage_file_btn)
                invoke_action(stage_file_btn)
                wait_for(
                    lambda: (
                        "x + 10" in (cached := _run_git(repo, ["diff", "--cached"]).stdout)
                        and "y * 20" in cached
                    ),
                    timeout=6.0,
                    description="git diff --cached containing full staged file",
                )
                _select_table_row_containing(git_root, "app.c", table_header="Worktree")
                invoke_action(unstage_file_btn)
                wait_for(
                    lambda: _run_git(repo, ["diff", "--cached"]).stdout.strip() == "",
                    timeout=6.0,
                    description="git diff --cached empty after Unstage File",
                )

                # Discard changes: prefer a Changes tab Discard button if
                # present, otherwise use
                # GridLock's Plumbing Inspector (`restore app.c`) when
                # GitStagingTab omits Discard.
                _select_table_row_containing(git_root, "app.c", table_header="Worktree")
                discard_btn = find_first(
                    git_root,
                    role="button",
                    name_regex=r"Discard",
                    max_depth=18,
                )
                if discard_btn is not None and is_enabled(discard_btn):
                    discard_name = _safe_node_name(discard_btn)
                    h_disc = _trigger_button_subprocess(session.pid, discard_name)
                    try:
                        disc_dlg = _find_visible_dialog(session.app, session.frame, r"Discard|Restore")
                        if disc_dlg is None:
                            time.sleep(0.3)
                            disc_dlg = _find_visible_dialog(session.app, session.frame, r"Discard|Restore")
                        if disc_dlg is not None:
                            yes_btn = (
                                find_first(disc_dlg, role="button", name="Yes", max_depth=6)
                                or find_first(disc_dlg, role="button", name="OK", max_depth=6)
                            )
                            if yes_btn is not None:
                                invoke_action(yes_btn)
                    finally:
                        _finish_helper(h_disc)
                    discard_details = "Changes tab Discard button -> git status --porcelain clean"
                else:
                    _run_plumbing_command(session, "restore app.c")
                    discard_details = "Plumbing restore app.c (no Discard button on Changes tab) -> clean"
                wait_for(
                    lambda: _run_git(repo, ["status", "--porcelain"]).stdout.strip() == "",
                    timeout=6.0,
                    description="clean git status --porcelain after discard",
                )

                # Commit & Amend workflow
                tracked.write_text(
                    INITIAL_APP_C.replace("return x + 1;", "return x + 42;"),
                    encoding="utf-8",
                )
                _activate_floating_pane_window(session.pid, "Git Changes")
                invoke_action(refresh_btn)
                _select_table_row_containing(git_root, "app.c", table_header="Worktree")
                invoke_action(stage_file_btn)
                wait_for(
                    lambda: "x + 42" in _run_git(repo, ["diff", "--cached"]).stdout,
                    timeout=6.0,
                    description="staged commit change in index",
                )

                msg_edit = find_first(git_root, role="text", name="Git commit message", max_depth=18)
                commit_btn = find_first(git_root, role="button", name="Create Git commit", max_depth=18)
                opts_btn = find_first(
                    git_root,
                    name="Toggle commit amend, fixup, sign-off, and hook options",
                    max_depth=18,
                )
                self.assertIsNotNone(msg_edit)
                self.assertIsNotNone(commit_btn)

                set_text(msg_edit, "feat: e2e commit via staging tab")
                invoke_action(commit_btn)
                wait_for(
                    lambda: _run_git(repo, ["log", "-1", "--pretty=%s"]).stdout.strip()
                    == "feat: e2e commit via staging tab",
                    timeout=6.0,
                    description="git log -1 showing new commit message",
                )
                orig_sha = _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()

                # Expand commit Options drawer (collapsed by default) and amend
                # commit message
                if opts_btn is not None and not is_checked(opts_btn):
                    invoke_action(opts_btn, "Press")
                amend_chk = wait_for(
                    lambda: find_first(git_root, role="check box", name="Amend", max_depth=18),
                    timeout=4.0,
                    description="Amend checkbox in commit options drawer",
                )
                if not is_checked(amend_chk):
                    invoke_action(amend_chk)
                wait_for(lambda: is_checked(amend_chk), timeout=3.0, description="Amend checkbox checked")
                set_text(msg_edit, "feat: amended e2e commit message")
                invoke_action(commit_btn)
                wait_for(
                    lambda: _run_git(repo, ["log", "-1", "--pretty=%s"]).stdout.strip()
                    == "feat: amended e2e commit message",
                    timeout=6.0,
                    description="git log -1 showing amended commit message",
                )
                amended_sha = _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()
                self.assertNotEqual(orig_sha, amended_sha, "Amend should produce a new HEAD commit SHA")
                self.assertEqual(_run_git(repo, ["rev-list", "--count", "HEAD"]).stdout.strip(), "2")

                # Open app.c in editor via Project file tree / View -> Show Git
                # Blame gutter toggle
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                view_menu = find_first(mb, role="menu item", name="View", max_depth=2) if mb else None
                blame_item = (
                    find_first(view_menu, role="menu item", name="Show Git Blame", max_depth=4)
                    if view_menu
                    else None
                )
                self.assertIsNotNone(blame_item, "View -> Show Git Blame menu item missing")
                invoke_action(blame_item)
                wait_for(
                    lambda: find_first(view_menu, role="menu item", name="Hide Git Blame", max_depth=4) is not None,
                    timeout=5.0,
                    description="View menu toggling to Hide Git Blame",
                )
                hide_blame = find_first(view_menu, role="menu item", name="Hide Git Blame", max_depth=4)
                invoke_action(hide_blame)
                _assert_frame_responsive(session.frame)

            rows = [
                {"workflow": "hunk_and_file_stage_unstage", "details": "diff preview + cached verified", "status": "PASS"},
                {"workflow": "discard_changes", "details": discard_details, "status": "PASS"},
                {"workflow": "commit_and_amend", "details": f"HEAD {orig_sha[:7]} -> {amended_sha[:7]}", "status": "PASS"},
                {"workflow": "git_blame_gutter_toggle", "details": "Show -> Hide Git Blame verified", "status": "PASS"},
            ]
            print("\n" + format_git_workflow_report(rows))

    def test_02_branch_create_switch_and_delete(self) -> None:
        """Create feat/e2e-tmp, switch back to main, delete feat/e2e-tmp, and
        assert git branch --list.
        """
        with tempfile.TemporaryDirectory(prefix="gl_git_wf_02_") as td:
            info = create_disposable_git_repo(td)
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

                _trigger_vcs_nonmodal(session.frame, "Open Branches / Tags / Remotes")
                git_root = _pop_out_git_dock(session, "Git Branches")
                wait_for(
                    lambda: find_first(git_root, role="button", name="Create new branch", max_depth=18)
                    is not None,
                    timeout=6.0,
                    description="Branches tab Create new branch button",
                )

                # 1. Create & switch to feat/e2e-tmp
                h_new = _trigger_button_subprocess(session.pid, "Create new branch")
                try:
                    dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Create\s*&\s*Switch\s+Branch"),
                        timeout=6.0,
                        description="Create & Switch Branch input dialog",
                    )
                    txt = find_first(dlg, role="text", max_depth=6)
                    ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
                    self.assertIsNotNone(txt)
                    self.assertIsNotNone(ok_btn)
                    set_text(txt, "feat/e2e-tmp")
                    invoke_action(ok_btn)
                    _wait_dialog_gone(session.app, session.frame, "Create & Switch Branch", timeout=5.0)
                finally:
                    _finish_helper(h_new)

                wait_for(
                    lambda: _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip() == "feat/e2e-tmp",
                    timeout=6.0,
                    description="HEAD switched to feat/e2e-tmp",
                )
                branches_after_create = [
                    b.lstrip("* ").strip() for b in _run_git(repo, ["branch", "--list"]).stdout.splitlines() if b.strip()
                ]
                self.assertIn("feat/e2e-tmp", branches_after_create)
                self.assertIn("main", branches_after_create)

                # 2. Switch back to main via UI (scoped strictly to Git
                # branches table)
                _select_table_row_containing(git_root, "main", table_header="Git branches table", exact=True)
                switch_btn = find_first(git_root, role="button", name="Switch to selected branch", max_depth=18)
                self.assertIsNotNone(switch_btn)
                invoke_action(switch_btn)
                wait_for(
                    lambda: _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip() == "main",
                    timeout=6.0,
                    description="HEAD switched back to main",
                )

                # 3. Delete feat/e2e-tmp via UI
                _select_table_row_containing(git_root, "feat/e2e-tmp", table_header="Git branches table")
                h_del = _trigger_button_subprocess(session.pid, "Delete selected branch")
                try:
                    del_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Delete\s+Branch"),
                        timeout=6.0,
                        description="Delete Branch confirmation dialog",
                    )
                    yes_btn = (
                        find_first(del_dlg, role="button", name="Yes", max_depth=6)
                        or find_first(del_dlg, role="button", name="OK", max_depth=6)
                    )
                    self.assertIsNotNone(yes_btn)
                    invoke_action(yes_btn)
                    _wait_dialog_gone(session.app, session.frame, "Delete Branch", timeout=5.0)
                finally:
                    _finish_helper(h_del)

                wait_for(
                    lambda: [
                        b.lstrip("* ").strip()
                        for b in _run_git(repo, ["branch", "--list"]).stdout.splitlines()
                        if b.strip()
                    ]
                    == ["main"],
                    timeout=6.0,
                    description="git branch --list containing only main",
                )
                _assert_frame_responsive(session.frame)

            rows = [
                {
                    "workflow": "branch_create_switch_delete",
                    "details": "feat/e2e-tmp created -> main switched -> deleted",
                    "status": "PASS",
                }
            ]
            print("\n" + format_git_workflow_report(rows))

    def test_03_stash_push_pop_and_worktree_add_remove(self) -> None:
        """Exercise stash push/pop in dedicated Stashes tab and worktree
        add/remove in Worktrees tab.
        """
        with tempfile.TemporaryDirectory(prefix="gl_git_wf_03_") as td:
            info = create_disposable_git_repo(td)
            repo = Path(info["repo_dir"])
            tracked = Path(info["tracked_file"])
            wt_parent = Path(td) / "wt_parent"
            wt_parent.mkdir(parents=True, exist_ok=True)
            cfg_dir = Path(td) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            tracked.write_text(INITIAL_APP_C.replace("return x + 1;", "return x + 99;"), encoding="utf-8")

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=repo,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(lambda: verify_git_status_label(sb, "main"), timeout=8.0, description="GIT: main")

                # 1. Open Git dock via Changes & Hunks, then switch explicitly
                # to dedicated Stashes tab
                _trigger_vcs_nonmodal(session.frame, "Open Changes & Hunks")
                _select_git_tab(session.frame, "Stashes")
                git_root = _pop_out_git_dock(session, "Git Stashes")
                stash_msg = wait_for(
                    lambda: find_first(git_root, role="text", name="Stash message", max_depth=18),
                    timeout=6.0,
                    description="Stash message input",
                )
                push_btn = find_first(
                    git_root, role="button", name="Save current changes to a new Git stash", max_depth=18
                )
                pop_btn = find_first(
                    git_root, role="button", name="Apply and remove selected Git stash", max_depth=18
                )
                self.assertIsNotNone(push_btn)
                self.assertIsNotNone(pop_btn)

                set_text(stash_msg, "e2e-stash-entry")
                invoke_action(push_btn)
                wait_for(
                    lambda: "e2e-stash-entry" in _run_git(repo, ["stash", "list"]).stdout,
                    timeout=6.0,
                    description="git stash list containing e2e-stash-entry",
                )
                self.assertEqual(_run_git(repo, ["status", "--porcelain"]).stdout.strip(), "")

                _select_table_row_containing(git_root, "e2e-stash-entry", table_header="Stash")
                invoke_action(pop_btn)
                wait_for(
                    lambda: _run_git(repo, ["stash", "list"]).stdout.strip() == "",
                    timeout=6.0,
                    description="git stash list empty after Pop",
                )
                self.assertIn("x + 99", tracked.read_text(encoding="utf-8"))
                # Clean working tree before worktree add/remove
                _run_git(repo, ["checkout", "--", "app.c"])

                # 2. Worktree add & remove in Worktrees & Maintenance tab
                _trigger_vcs_nonmodal(session.frame, "Open Worktrees & Maintenance")
                wt_root = _pop_out_git_dock(session, "Git Worktrees")
                wt_refresh = wait_for(
                    lambda: find_first(
                        wt_root,
                        role="button",
                        name="Refresh worktrees, submodules, LFS, and maintenance status",
                        max_depth=18,
                    ),
                    timeout=6.0,
                    description="Worktrees tab Refresh button",
                )
                self.assertIsNotNone(wt_refresh)

                # Add a temp worktree via GridLock's Plumbing Inspector
                # (deterministic path in wt_parent)
                # then verify Worktrees tab lists it and Remove button removes
                # it via UI confirmation!
                wt_path = wt_parent / "wt_e2e_branch"
                _run_plumbing_command(session, f"worktree add -b wt-e2e {wt_path}")
                wait_for(
                    lambda: "wt_e2e_branch" in _run_git(repo, ["worktree", "list"]).stdout,
                    timeout=6.0,
                    description="git worktree list containing wt_e2e_branch",
                )

                # Refresh Worktrees table and remove the worktree through the
                # UI Remove button + dialog
                _activate_floating_pane_window(session.pid, "Git Worktrees")
                invoke_action(wt_refresh)
                _select_table_row_containing(wt_root, "wt_e2e_branch", table_header="Git worktrees table")
                h_rm = _trigger_button_subprocess(session.pid, "Remove selected Git worktree")
                try:
                    rm_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Remove\s+Git\s+Worktree"),
                        timeout=6.0,
                        description="Remove Git Worktree confirmation dialog",
                    )
                    yes_btn = (
                        find_first(rm_dlg, role="button", name="Yes", max_depth=6)
                        or find_first(rm_dlg, role="button", name="OK", max_depth=6)
                    )
                    self.assertIsNotNone(yes_btn)
                    invoke_action(yes_btn)
                    _wait_dialog_gone(session.app, session.frame, "Remove Git Worktree", timeout=5.0)
                finally:
                    _finish_helper(h_rm)

                wait_for(
                    lambda: "wt_e2e_branch" not in _run_git(repo, ["worktree", "list"]).stdout,
                    timeout=6.0,
                    description="wt_e2e_branch removed from git worktree list",
                )
                _assert_frame_responsive(session.frame)

            rows = [
                {"workflow": "stash_push_and_pop", "details": "e2e-stash-entry pushed & popped", "status": "PASS"},
                {"workflow": "worktree_add_and_remove", "details": "wt_e2e_branch added & removed via UI", "status": "PASS"},
            ]
            print("\n" + format_git_workflow_report(rows))

    def test_04_merge_conflict_resolution_ui(self) -> None:
        """Open merge conflict resolver on seeded 2-branch conflict, accept ours,
        stage, and verify markers cleared.
        """
        with tempfile.TemporaryDirectory(prefix="gl_git_wf_04_") as td:
            info = create_merge_conflict_repo(td)
            repo = Path(info["repo_dir"])
            conflict_file = Path(info["conflict_file"])
            cfg_dir = Path(td) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            self.assertIn("<<<<<<<", conflict_file.read_text(encoding="utf-8"))

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=repo,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                _assert_frame_responsive(session.frame)

                # Open Changes & Hunks first so async status refresh populates
                # firstConflictedFilePath()
                _trigger_vcs_nonmodal(session.frame, "Open Changes & Hunks")
                _select_table_row_containing(session.frame, "conflict.c", table_header="Worktree")
                wait_for(
                    lambda: (
                        (btn := find_first(
                            session.frame,
                            role="button",
                            name="Open interactive merge conflict resolver",
                            max_depth=14,
                        )) is not None
                        and is_enabled(btn)
                    ),
                    timeout=6.0,
                    description="enabled Resolve Conflict button on merge banner",
                )

                h_conf = _trigger_button_subprocess(session.pid, "Open interactive merge conflict resolver")
                try:
                    dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Conflict"),
                        timeout=8.0,
                        description="Merge Conflict Resolver dialog",
                    )
                    preview = find_first(
                        dlg,
                        role="text",
                        name="Merge conflict preview with highlighted markers",
                        max_depth=10,
                    )
                    self.assertIsNotNone(preview, "Conflict preview text view missing")
                    preview_txt = wait_for(
                        lambda: txt if "<<<<<<<" in (txt := _read_text_node(preview)) else None,
                        timeout=5.0,
                        description="Conflict preview displaying <<<<<<< markers",
                    )
                    self.assertIn("<<<<<<<", preview_txt)

                    accept_ours = (
                        find_first(
                            dlg,
                            role="button",
                            name="Accept ours for all conflicts in this file",
                            max_depth=10,
                        )
                        or find_first(
                            dlg,
                            role="button",
                            name="Accept current branch changes for this conflict block",
                            max_depth=10,
                        )
                    )
                    stage_btn = find_first(
                        dlg, role="button", name="Stage resolved file with git add", max_depth=10
                    )
                    self.assertIsNotNone(accept_ours, "Accept Ours button missing in conflict resolver")
                    self.assertIsNotNone(stage_btn, "Mark Resolved & Stage button missing")

                    invoke_action(accept_ours)
                    wait_for(
                        lambda: "<<<<<<<" not in _read_text_node(preview),
                        timeout=5.0,
                        description="Conflict preview markers cleared after Accept Ours",
                    )
                    invoke_action(stage_btn)
                    wait_for(
                        lambda: "UU" not in _run_git(repo, ["status", "--porcelain"]).stdout,
                        timeout=6.0,
                        description="git status --porcelain cleared of UU conflict",
                    )
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(h_conf)

                resolved_text = conflict_file.read_text(encoding="utf-8")
                self.assertNotIn("<<<<<<<", resolved_text)
                self.assertNotIn("=======", resolved_text)
                self.assertNotIn(">>>>>>>", resolved_text)
                self.assertIn("return 100;", resolved_text)
                _assert_frame_responsive(session.frame)

            rows = [
                {
                    "workflow": "merge_conflict_resolution_ui",
                    "details": "Accept All Ours + Mark Resolved & Stage cleared markers",
                    "status": "PASS",
                }
            ]
            print("\n" + format_git_workflow_report(rows))

    def test_05_non_repo_and_corrupt_git_head_resilience(self) -> None:
        """Launch GridLock on a plain non-git dir and a corrupt .git/HEAD dir;
        verify zero crashes.
        """
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_git_wf_05_") as td:
            root = Path(td)
            plain_dir = root / "plain_non_git"
            plain_dir.mkdir(parents=True, exist_ok=True)
            (plain_dir / "hello.txt").write_text("not a git repository\n", encoding="utf-8")

            corrupt_dir = create_corrupt_git_dir(root)

            for label, ws_path in (("plain_non_git_dir", plain_dir), ("corrupt_git_head_dir", corrupt_dir)):
                cfg_dir = root / f"cfg_{label}"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_path,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                ) as session:
                    _assert_frame_responsive(session.frame)
                    _trigger_vcs_nonmodal(session.frame, "Open Git Dock")
                    time.sleep(0.4)
                    _assert_frame_responsive(session.frame)
                    rows.append({"workflow": label, "details": "Git Dock opened cleanly; responsive", "status": "PASS"})

        print("\n" + format_git_workflow_report(rows))


if __name__ == "__main__":
    unittest.main()
