"""Additional live E2E test cases for ``e2e/vcs/test_gui_git_advanced.py``.

Covers Worktrees UI add, Maintenance (Bundle/Archive/Clean Preview/GC/Fsck),
Notes CRUD, ``GitSetupConfigDialog``, and ``GitPatchEmailDialog``.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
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
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _finish_helper,
)
from e2e.vcs.git_advanced_helpers import (  # noqa: E402
    _close_dialog_cleanly,
    _complete_qt_dir_or_save_dialog,
    _trigger_menu_btn_action,
    create_git_repo_with_bare_remote,
    format_git_advanced_report,
    verify_notes_list_contains,
    verify_patch_files_generated,
)
from e2e.vcs.git_workflows_helpers import (  # noqa: E402
    _activate_floating_pane_window,
    _find_visible_dialog,
    _pop_out_git_dock,
    _run_git,
    _trigger_button_subprocess,
    _trigger_vcs_nonmodal,
)
from e2e.vcs.test_gui_git_vcs import (  # noqa: E402
    _read_text_node,
    _trigger_vcs_menu_subprocess,
    _wait_dialog,
    _wait_dialog_gone,
    verify_git_status_label,
)


class GitAdvancedExtraCasesMixin:
    """Additional advanced Git/VCS E2E test cases mixed into GitAdvancedLiveTests."""

    def test_04_worktrees_add_maintenance_and_notes(self: Any) -> None:
        """Exercise Worktree Add via UI, Maintenance (Bundle/Archive/Clean/GC/Fsck),
        and Notes Add/Show/Remove verified via ``git notes list``.
        """
        with tempfile.TemporaryDirectory(prefix="gl_git_adv_04_") as td:
            info = create_git_repo_with_bare_remote(td)
            repo = Path(info["repo_dir"])
            cfg_dir = Path(td) / "cfg"
            wt_parent = Path(td) / "wt_parent"
            out_dir = Path(td) / "exports"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            wt_parent.mkdir(parents=True, exist_ok=True)
            out_dir.mkdir(parents=True, exist_ok=True)

            untracked_probe = repo / "untracked_clean_preview.tmp"
            untracked_probe.write_text("clean preview sentinel\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=repo,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(lambda: verify_git_status_label(sb, "main"), timeout=8.0, description="GIT: main")

                # 1. Worktree Add via UI (Add... -> directory QFileDialog -> branch QInputDialog)
                _trigger_vcs_nonmodal(session.frame, "Open Worktrees & Maintenance")
                wt_root = _pop_out_git_dock(session, "Git Worktrees")
                wait_for(
                    lambda: find_first(wt_root, role="button", name="Add a new Git worktree", max_depth=18),
                    timeout=6.0,
                    description="Worktrees Add button",
                )
                h_add = _trigger_button_subprocess(session.pid, "Add a new Git worktree")
                try:
                    dir_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Select Parent Directory"),
                        timeout=6.0,
                        description="Worktree parent directory QFileDialog",
                    )
                    _complete_qt_dir_or_save_dialog(
                        session, wt_parent, dir_dlg, button_names=("Choose", "Open", "Select")
                    )
                    br_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Add Worktree"),
                        timeout=6.0,
                        description="Add Worktree branch input dialog",
                    )
                    br_edit = find_first(br_dlg, role="text", max_depth=6)
                    ok_btn = find_first(br_dlg, role="button", name="OK", max_depth=6)
                    self.assertIsNotNone(br_edit)
                    self.assertIsNotNone(ok_btn)
                    set_text(br_edit, "wt-ui-added")
                    invoke_action(ok_btn, "Press")
                    _wait_dialog_gone(session.app, session.frame, "Add Worktree", timeout=5.0)
                finally:
                    _finish_helper(h_add)

                wait_for(
                    lambda: "wt-ui-added" in _run_git(repo, ["worktree", "list"]).stdout,
                    timeout=6.0,
                    description="git worktree list containing wt-ui-added",
                )

                # 2. Maintenance: Export Bundle, Export Archive, Clean Preview, GC, Fsck
                maint_out = wait_for(
                    lambda: find_first(wt_root, role="text", name="Git maintenance command output", max_depth=18),
                    timeout=6.0,
                    description="Git maintenance command output pane",
                )
                bundle_path = out_dir / "repo.bundle"
                _activate_floating_pane_window(session.pid, "Git Worktrees")
                _trigger_menu_btn_action(
                    wt_root,
                    "Export and verify Git bundles or snapshot archives",
                    1,
                    target_pid=session.pid,
                )
                bun_dlg = wait_for(
                    lambda: _find_visible_dialog(session.app, session.frame, r"Export Git Bundle"),
                    timeout=6.0,
                    description="Export Git Bundle save dialog",
                )
                _complete_qt_dir_or_save_dialog(session, bundle_path, bun_dlg, button_names=("Save",))
                wait_for(
                    lambda: bundle_path.is_file() and bundle_path.stat().st_size > 0,
                    timeout=6.0,
                    description="Exported repo.bundle exists on disk",
                )
                self.assertEqual(_run_git(repo, ["bundle", "verify", str(bundle_path)]).returncode, 0)

                archive_path = out_dir / "snapshot.tar.gz"
                _activate_floating_pane_window(session.pid, "Git Worktrees")
                _trigger_menu_btn_action(
                    wt_root,
                    "Export and verify Git bundles or snapshot archives",
                    3,
                    target_pid=session.pid,
                )
                arc_dlg = wait_for(
                    lambda: _find_visible_dialog(session.app, session.frame, r"Export Git Archive"),
                    timeout=6.0,
                    description="Export Git Archive save dialog",
                )
                _complete_qt_dir_or_save_dialog(session, archive_path, arc_dlg, button_names=("Save",))
                wait_for(
                    lambda: archive_path.is_file() and archive_path.stat().st_size > 0,
                    timeout=6.0,
                    description="Exported snapshot.tar.gz exists on disk",
                )

                _activate_floating_pane_window(session.pid, "Git Worktrees")
                _trigger_menu_btn_action(
                    wt_root,
                    "Repository cleanup and object storage actions",
                    1,
                    target_pid=session.pid,
                )
                wait_for(
                    lambda: "untracked_clean_preview.tmp" in _read_text_node(maint_out),
                    timeout=6.0,
                    description="Clean preview output listing untracked_clean_preview.tmp",
                )
                self.assertTrue(untracked_probe.is_file(), "Clean preview must not delete untracked files")

                _trigger_menu_btn_action(
                    wt_root,
                    "Repository cleanup and object storage actions",
                    3,
                    target_pid=session.pid,
                )
                wait_for(
                    lambda: "gc" in _read_text_node(maint_out).lower()
                    or "garbage" in _read_text_node(maint_out).lower()
                    or "completed" in _read_text_node(maint_out).lower(),
                    timeout=8.0,
                    description="git gc output reported",
                )

                _trigger_menu_btn_action(
                    wt_root,
                    "Repository integrity verification and scheduled maintenance actions",
                    2,
                    target_pid=session.pid,
                )
                wait_for(
                    lambda: "fsck" in _read_text_node(maint_out).lower()
                    or "ok" in _read_text_node(maint_out).lower()
                    or "clean" in _read_text_node(maint_out).lower()
                    or "checking" in _read_text_node(maint_out).lower(),
                    timeout=8.0,
                    description="git fsck output reported",
                )

                # 3. Notes Add / Show / Remove verified via git notes list
                _trigger_vcs_nonmodal(session.frame, "Open Notes")
                notes_root = _pop_out_git_dock(session, "Git Notes")
                head_sha = _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()
                commit_edit = wait_for(
                    lambda: find_first(notes_root, role="text", name="Target commit hash", max_depth=18),
                    timeout=6.0,
                    description="Notes target commit input",
                )
                note_editor = find_first(notes_root, role="text", name="Git note message editor", max_depth=18)
                save_note_btn = find_first(
                    notes_root, role="button", name="Save Git note for target commit", max_depth=18
                )
                self.assertIsNotNone(note_editor)
                self.assertIsNotNone(save_note_btn)

                set_text(commit_edit, "HEAD")
                set_text(note_editor, "e2e-note-alpha-121")
                invoke_action(save_note_btn)
                wait_for(
                    lambda: verify_notes_list_contains(
                        _run_git(repo, ["notes", "list"], check=False).stdout, head_sha
                    ),
                    timeout=6.0,
                    description="git notes list containing HEAD SHA",
                )
                self.assertIn("e2e-note-alpha-121", _run_git(repo, ["notes", "show", "HEAD"]).stdout)

                # Clear editor and reload via commit input Return (Show)
                set_text(note_editor, "")
                refresh_notes = find_first(notes_root, role="button", name="Refresh Git notes", max_depth=18)
                if refresh_notes is not None:
                    invoke_action(refresh_notes)
                notes_tbl = find_first(notes_root, name="Git notes table", max_depth=18)
                wait_for(
                    lambda: notes_tbl is not None and notes_tbl.queryTable().nRows >= 1,
                    timeout=6.0,
                    description="Git notes table populated with >= 1 note",
                )
                # Click row 0 in notes table to trigger Show note
                first_cell = find_first(notes_tbl, role="table cell", max_depth=3)
                if first_cell is not None:
                    ext = first_cell.queryComponent().getExtents(0)
                    subprocess.run(
                        ["xdotool", "mousemove", str(int(ext.x) + 12), str(int(ext.y) + 8), "click", "1"],
                        shell=False,
                        check=False,
                    )
                    wait_for(
                        lambda: "e2e-note-alpha-121" in _read_text_node(note_editor),
                        timeout=5.0,
                        description="Notes editor displaying loaded note text",
                    )

                # Remove note via UI confirmation dialog
                h_rm_note = _trigger_button_subprocess(session.pid, "Remove Git note from target commit")
                try:
                    rm_dlg = wait_for(
                        lambda: _find_visible_dialog(session.app, session.frame, r"Remove Git Note"),
                        timeout=6.0,
                        description="Remove Git Note confirmation dialog",
                    )
                    yes_btn = find_first(rm_dlg, role="button", name="Yes", max_depth=6)
                    self.assertIsNotNone(yes_btn)
                    invoke_action(yes_btn, "Press")
                    _wait_dialog_gone(session.app, session.frame, "Remove Git Note", timeout=5.0)
                finally:
                    _finish_helper(h_rm_note)
                wait_for(
                    lambda: not verify_notes_list_contains(
                        _run_git(repo, ["notes", "list"], check=False).stdout, head_sha
                    ),
                    timeout=6.0,
                    description="HEAD removed from git notes list",
                )
                _assert_frame_responsive(session.frame)

            print(
                "\n"
                + format_git_advanced_report(
                    [
                        {"workflow": "worktree_add_ui", "details": "wt-ui-added via Add...", "status": "PASS"},
                        {"workflow": "maintenance_suite", "details": "bundle+archive+clean-nd+gc+fsck", "status": "PASS"},
                        {"workflow": "notes_crud", "details": "add/show/remove verified on git notes list", "status": "PASS"},
                    ]
                )
            )

    def test_05_setup_config_and_patch_email_dialogs(self: Any) -> None:
        """Exercise GitSetupConfigDialog (Init, Clone, Config) and
        GitPatchEmailDialog (format-patch, apply --check, dry-run send-email).
        """
        with tempfile.TemporaryDirectory(prefix="gl_git_adv_05_") as td:
            info = create_git_repo_with_bare_remote(td)
            repo = Path(info["repo_dir"])
            bare = Path(info["bare_remote"])
            cfg_dir = Path(td) / "cfg"
            init_sub = Path(td) / "init_sub"
            clone_sub = Path(td) / "clone_sub"
            patch_dir = Path(td) / "patches"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            init_sub.mkdir(parents=True, exist_ok=True)
            patch_dir.mkdir(parents=True, exist_ok=True)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=repo,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(lambda: verify_git_status_label(sb, "main"), timeout=8.0, description="GIT: main")

                # 1. GitSetupConfigDialog: Init, Clone, and Local Config
                h_setup = _trigger_vcs_menu_subprocess(session.pid, "Config & Aliases...")
                try:
                    setup_dlg = _wait_dialog(session.app, session.frame, "Git Setup, Config", timeout=6.0)
                    # Config & Aliases tab: set local key e2e.probe = ok121
                    key_edit = wait_for(
                        lambda: find_first(setup_dlg, role="text", name="Git configuration key name", max_depth=12),
                        timeout=4.0,
                        description="Git config key input",
                    )
                    val_edit = find_first(setup_dlg, role="text", name="Git configuration key value", max_depth=12)
                    set_btn = find_first(setup_dlg, role="button", name="Set Git configuration key", max_depth=12)
                    self.assertIsNotNone(val_edit)
                    self.assertIsNotNone(set_btn)
                    set_text(key_edit, "e2e.probe")
                    set_text(val_edit, "ok121")
                    invoke_action(set_btn, "Press")
                    wait_for(
                        lambda: _run_git(repo, ["config", "--local", "--get", "e2e.probe"], check=False).stdout.strip()
                        == "ok121",
                        timeout=6.0,
                        description="git config --local e2e.probe == ok121",
                    )

                    # Switch to Init & Clone tab
                    init_tab = find_first(setup_dlg, role="page tab", name="Init & Clone", max_depth=6)
                    self.assertIsNotNone(init_tab, "Init & Clone tab missing")
                    invoke_action(init_tab, "Press")
                    init_path_edit = wait_for(
                        lambda: find_first(
                            setup_dlg, role="text", name="Directory path for new Git repository", max_depth=12
                        ),
                        timeout=4.0,
                        description="git init path edit",
                    )
                    init_btn = find_first(setup_dlg, role="button", name="Run git init", max_depth=12)
                    self.assertIsNotNone(init_btn)
                    set_text(init_path_edit, str(init_sub))
                    wait_for(lambda: is_enabled(init_btn), timeout=4.0, description="Run git init enabled")
                    invoke_action(init_btn, "Press")
                    wait_for(
                        lambda: (init_sub / ".git").is_dir(),
                        timeout=6.0,
                        description="init_sub/.git initialized via GitSetupConfigDialog",
                    )

                    # Clone local bare remote into clone_sub
                    clone_url = find_first(
                        setup_dlg, role="text", name="Source repository URL for git clone", max_depth=12
                    )
                    clone_dest = find_first(
                        setup_dlg, role="text", name="Destination directory for git clone", max_depth=12
                    )
                    clone_btn = find_first(setup_dlg, role="button", name="Run git clone", max_depth=12)
                    self.assertIsNotNone(clone_url)
                    self.assertIsNotNone(clone_dest)
                    self.assertIsNotNone(clone_btn)
                    set_text(clone_url, str(bare))
                    set_text(clone_dest, str(clone_sub))
                    invoke_action(clone_btn, "Press")
                    wait_for(
                        lambda: (clone_sub / ".git").is_dir() and (clone_sub / "app.c").is_file(),
                        timeout=8.0,
                        description="clone_sub cloned from local bare remote",
                    )
                    _close_dialog_cleanly(session, setup_dlg, h_setup)
                except Exception:
                    _finish_helper(h_setup)
                    raise

                # 2. GitPatchEmailDialog: format-patch, apply --check, dry-run send-email
                h_patch = _trigger_vcs_menu_subprocess(session.pid, "Patches & Email Workflows...")
                try:
                    patch_dlg = _wait_dialog(session.app, session.frame, "Git Patches & Email", timeout=6.0)
                    preview = find_first(patch_dlg, role="text", name="Patch and email output preview", max_depth=12)
                    self.assertIsNotNone(preview)

                    # Tab 1: Format Patch
                    fmt_tab = find_first(patch_dlg, role="page tab", name="Format Patch & Request-Pull", max_depth=6)
                    self.assertIsNotNone(fmt_tab)
                    invoke_action(fmt_tab, "Press")
                    range_edit = wait_for(
                        lambda: find_first(patch_dlg, role="text", name="Commit range for format-patch", max_depth=12),
                        timeout=4.0,
                        description="format-patch range input",
                    )
                    out_edit = find_first(
                        patch_dlg, role="text", name="Output directory for generated patches", max_depth=12
                    )
                    gen_btn = find_first(
                        patch_dlg, role="button", name="Generate patch files with git format-patch", max_depth=12
                    )
                    self.assertIsNotNone(out_edit)
                    self.assertIsNotNone(gen_btn)
                    set_text(range_edit, "HEAD~1..HEAD")
                    set_text(out_edit, str(patch_dir))
                    invoke_action(gen_btn, "Press")
                    patches = wait_for(
                        lambda: list(patch_dir.glob("*.patch")) or None,
                        timeout=6.0,
                        description="format-patch created .patch file",
                    )
                    patch_files = verify_patch_files_generated(patch_dir)
                    self.assertGreaterEqual(len(patches), 1)
                    patch_file = patch_files[0]

                    # Tab 0: Apply --check --reverse against HEAD
                    apply_tab = find_first(patch_dlg, role="page tab", name="Apply & Mailbox", max_depth=6)
                    self.assertIsNotNone(apply_tab)
                    invoke_action(apply_tab, "Press")
                    ap_edit = wait_for(
                        lambda: find_first(patch_dlg, role="text", name="Patch or mailbox file paths", max_depth=12),
                        timeout=4.0,
                        description="Apply patch path edit",
                    )
                    chk_only = find_first(patch_dlg, role="check box", name="Check only (--check)", max_depth=12)
                    rev_chk = find_first(patch_dlg, role="check box", name="Reverse (--reverse)", max_depth=12)
                    ap_btn = find_first(patch_dlg, role="button", name="Run git apply on selected patch", max_depth=12)
                    self.assertIsNotNone(chk_only)
                    self.assertIsNotNone(rev_chk)
                    self.assertIsNotNone(ap_btn)
                    set_text(ap_edit, str(patch_file))
                    if not is_checked(chk_only):
                        invoke_action(chk_only)
                    if not is_checked(rev_chk):
                        invoke_action(rev_chk)
                    invoke_action(ap_btn, "Press")
                    wait_for(
                        lambda: len(_read_text_node(preview).strip()) > 0,
                        timeout=6.0,
                        description="git apply --check preview updated",
                    )

                    # Tab 2: Send Email dry-run preview
                    email_tab = find_first(patch_dlg, role="page tab", name="Send Email & IMAP", max_depth=6)
                    self.assertIsNotNone(email_tab)
                    invoke_action(email_tab, "Press")
                    em_patch = wait_for(
                        lambda: find_first(patch_dlg, role="text", name="Email patch files", max_depth=12),
                        timeout=4.0,
                        description="Email patch files edit",
                    )
                    em_to = find_first(patch_dlg, role="text", name="To recipients", max_depth=12)
                    dry_btn = find_first(
                        patch_dlg, role="button", name="Preview git send-email with --dry-run", max_depth=12
                    )
                    self.assertIsNotNone(em_to)
                    self.assertIsNotNone(dry_btn)
                    set_text(em_patch, str(patch_file))
                    set_text(em_to, "qa@example.org")
                    prev_text_before = _read_text_node(preview)
                    invoke_action(dry_btn, "Press")
                    wait_for(
                        lambda: (
                            (txt := _read_text_node(preview).strip()) != ""
                            and (txt != prev_text_before.strip() or "send-email" in txt.lower() or "dry" in txt.lower())
                        ),
                        timeout=6.0,
                        description="send-email --dry-run preview output",
                    )
                    _close_dialog_cleanly(session, patch_dlg, h_patch)
                except Exception:
                    _finish_helper(h_patch)
                    raise

                _assert_frame_responsive(session.frame)

            print(
                "\n"
                + format_git_advanced_report(
                    [
                        {"workflow": "setup_config_dialog", "details": "init + bare clone + local config", "status": "PASS"},
                        {"workflow": "patch_email_dialog", "details": "format-patch + apply --check + dry-run", "status": "PASS"},
                    ]
                )
            )
