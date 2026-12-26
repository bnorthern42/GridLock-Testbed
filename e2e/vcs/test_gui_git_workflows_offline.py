#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_git_workflows.py.

Verifies disposable git repo creation, deterministic 2-branch merge conflict
seeding, and corrupt .git/HEAD fixture generation without launching GridLock.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.vcs.test_gui_git_workflows import (  # noqa: E402
    create_corrupt_git_dir,
    create_disposable_git_repo,
    create_merge_conflict_repo,
)


def _git_out(repo: Path, *args: str) -> str:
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


class GitWorkflowsOfflineTests(unittest.TestCase):
    def test_create_disposable_git_repo_initializes_clean_main_repo(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_git_wf_clean_") as td:
            info = create_disposable_git_repo(td)
            repo = Path(info["repo_dir"])
            self.assertTrue((repo / ".git").is_dir())
            self.assertEqual(_git_out(repo, "rev-parse", "--abbrev-ref", "HEAD"), "main")
            self.assertEqual(_git_out(repo, "config", "user.name"), "GridLock E2E")
            self.assertEqual(_git_out(repo, "config", "user.email"), "e2e@example.invalid")
            self.assertEqual(_git_out(repo, "status", "--porcelain"), "")
            self.assertEqual(_git_out(repo, "log", "-1", "--pretty=%s"), "Initial commit")
            self.assertTrue(Path(info["tracked_file"]).is_file())

    def test_create_merge_conflict_repo_seeds_reproducible_conflict(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_git_wf_conflict_") as td:
            info = create_merge_conflict_repo(td)
            repo = Path(info["repo_dir"])
            conflict_file = Path(info["conflict_file"])
            self.assertTrue(conflict_file.is_file())
            content = conflict_file.read_text(encoding="utf-8")
            self.assertIn("<<<<<<<", content)
            self.assertIn("=======", content)
            self.assertIn(">>>>>>>", content)
            porcelain = _git_out(repo, "status", "--porcelain")
            self.assertIn("UU", porcelain)
            self.assertTrue((repo / ".git" / "MERGE_HEAD").is_file())

    def test_create_corrupt_git_dir_writes_invalid_head(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_git_wf_corrupt_") as td:
            corrupt_dir = create_corrupt_git_dir(td)
            head_file = corrupt_dir / ".git" / "HEAD"
            self.assertTrue(head_file.is_file())
            raw = head_file.read_text(encoding="utf-8")
            self.assertNotIn("ref: refs/heads/main", raw)
            # git rev-parse HEAD must fail on the corrupted repository
            env = {**os.environ, "GIT_PAGER": "cat", "CI": "true"}
            proc = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=str(corrupt_dir),
                env=env,
                capture_output=True,
                text=True,
                shell=False,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
