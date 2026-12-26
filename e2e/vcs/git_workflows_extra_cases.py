"""Additional live test case mixin for e2e/vcs/test_gui_git_workflows.py."""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
)
from e2e.vcs.git_workflows_helpers import (  # noqa: E402
    _activate_floating_pane_window,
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
    format_git_workflow_report,
    INITIAL_APP_C,
)
from e2e.vcs.test_gui_git_vcs import (  # noqa: E402
    _read_text_node,
    _select_git_tab,
    _wait_dialog_gone,
    verify_git_status_label,
)


class GitWorkflowsExtraCasesMixin:
    """Additional live test cases mixed into GitWorkflowsLiveTests."""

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
