"""Live pyatspi GUI tests for GridLock Git / VCS dock and safe dialogs in a disposable temp repo."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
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

DIALOG_ROLES: tuple[str, ...] = ("dialog", "alert", "frame", "window")


def _run_git(repo: Path, args: list[str]) -> str:
    env = {**os.environ, "GIT_PAGER": "cat", "CI": "true"}
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        shell=False,
        check=True,
    )
    return proc.stdout.strip()


def create_temp_git_repo(tmp_dir: str | Path) -> dict[str, Any]:
    """Create a disposable Git repo on branch 'main' with 1 commit and 1 unstaged change."""
    root = Path(tmp_dir).resolve()
    repo = root / "temp_repo"
    repo.mkdir(parents=True, exist_ok=True)

    _run_git(repo, ["init", "-b", "main"])
    _run_git(repo, ["config", "user.name", "GridLock E2E"])
    _run_git(repo, ["config", "user.email", "e2e@example.invalid"])

    readme = repo / "README.md"
    readme.write_text("# Temp Repo\n\nInitial line.\n", encoding="utf-8")
    _run_git(repo, ["add", "README.md"])
    _run_git(repo, ["commit", "-m", "Initial commit"])
    head_short = _run_git(repo, ["rev-parse", "--short", "HEAD"])

    # Create an unstaged modification for diff/staging/stash checks
    readme.write_text("# Temp Repo\n\nInitial line.\nUnstaged change for E2E.\n", encoding="utf-8")

    return {
        "root": root,
        "repo_dir": repo,
        "branch": "main",
        "head_short": head_short,
        "readme": readme,
    }


def verify_git_status_label(status_bar: Any, expected_branch: str = "main") -> str:
    """Verify the status bar displays 'GIT: <expected_branch>' (allowing dirty marker '*')."""
    if status_bar is None:
        raise AssertionError("Status bar node is None")
    pattern = re.compile(rf"^GIT:\s*{re.escape(expected_branch)}(\b|\*|$)")
    labels = [_safe_node_name(lbl).strip() for lbl in find_all(status_bar, role="label", max_depth=3)]
    for text in labels:
        if pattern.search(text):
            return text
    raise AssertionError(
        f"Status bar missing 'GIT: {expected_branch}' label (seen: {[t for t in labels if t]})"
    )


def _read_text_node(node: Any, max_chars: int = 8000) -> str:
    try:
        ti = node.queryText()
        count = int(getattr(ti, "characterCount", 0))
        if count <= 0:
            return ""
        return str(ti.getText(0, min(count, max_chars)) or "")
    except Exception:
        return ""


def verify_plumbing_output(container: Any, expected_token: str) -> str:
    """Verify expected_token appears in the Git plumbing command output text or cells."""
    if container is None:
        raise AssertionError("Plumbing container is None")

    seen: list[str] = []
    for n in find_all(container, role="text", max_depth=8):
        body = _read_text_node(n)
        if body:
            seen.append(body)
            if expected_token in body:
                return body
    for n in find_all(container, max_depth=8):
        nm = _safe_node_name(n)
        if nm and expected_token in nm:
            return nm

    raise AssertionError(
        f"Expected token '{expected_token}' not found in Git plumbing output (samples: {[s[:80] for s in seen[:3]]})"
    )


def _trigger_vcs_menu_subprocess(target_pid: int, item_name: str) -> subprocess.Popen[str]:
    snippet = (
        "import sys, pyatspi; "
        "from e2e.pyatspi_smoke import _poll_gridlock_app; "
        "from e2e.pyatspi_harness import find_first, invoke_action; "
        "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1])); "
        "mb = find_first(app[0], role='menu bar', max_depth=3); "
        "m = find_first(mb, role='menu item', name='VCS', max_depth=2); "
        "it = find_first(m, role='menu item', name=sys.argv[2], max_depth=4); "
        "invoke_action(it)"
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), item_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _wait_dialog(app_node: Any, main_frame: Any, title_substring: str, timeout: float = 6.0) -> Any:
    return wait_for(
        lambda: next(
            (
                w
                for w in _safe_children(app_node)
                if w != main_frame
                and _safe_node_role(w).lower() in DIALOG_ROLES
                and title_substring.lower() in _safe_node_name(w).lower()
            ),
            None,
        ),
        timeout=timeout,
        interval=0.1,
        description=f"dialog matching '{title_substring}'",
    )


def _wait_dialog_gone(app_node: Any, main_frame: Any, title_substring: str, timeout: float = 4.0) -> None:
    wait_for(
        lambda: all(
            title_substring.lower() not in _safe_node_name(w).lower()
            for w in _safe_children(app_node)
            if w != main_frame and _safe_node_role(w).lower() in DIALOG_ROLES
        ),
        timeout=timeout,
        interval=0.1,
        description=f"dialog '{title_substring}' closed",
    )


def _finish_helper(proc: subprocess.Popen[str]) -> None:
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2.0)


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
class TestGuiGitVcsLive(unittest.TestCase):
    """Live AT-SPI2 tests for GridLock Git dock and VCS dialogs inside a disposable temp repo."""

    def test_01_status_bar_and_git_dock_sub_views(self) -> None:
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

                for item_name in (
                    "Open Git Dock",
                    "Open Staging & Hunks",
                    "Open Branches / Tags / Remotes",
                    "Open History / Reflog / Bisect",
                    "Open Notes",
                    "Open Worktrees & Maintenance",
                ):
                    act = find_first(vcs_menu, role="menu item", name=item_name, max_depth=4)
                    self.assertIsNotNone(act, f"VCS menu missing '{item_name}'")
                    invoke_action(act)
                    time.sleep(0.2)

                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

    def test_02_safe_vcs_dialogs_and_plumbing_runner(self) -> None:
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

                # 6. Plumbing Inspector / Run Git Command... (run rev-parse --short HEAD)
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

                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))


if __name__ == "__main__":
    unittest.main()
