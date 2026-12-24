"""Offline unit tests for e2e/test_gui_git_vcs.py (no live display required)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_git_vcs import (  # noqa: E402
    create_temp_git_repo,
    verify_git_status_label,
    verify_plumbing_output,
)


class _MockText:
    def __init__(self, text: str) -> None:
        self._text = text

    @property
    def characterCount(self) -> int:
        return len(self._text)

    def getText(self, start: int, end: int) -> str:
        return self._text[start:end]


class _MockNode:
    def __init__(
        self,
        name: str,
        role: str,
        children: list[_MockNode] | None = None,
        text_body: str | None = None,
    ) -> None:
        self.name = name
        self._role = role
        self._children = children or []
        self._text = _MockText(text_body) if text_body is not None else None

    def getRoleName(self) -> str:
        return self._role

    @property
    def childCount(self) -> int:
        return len(self._children)

    def __len__(self) -> int:
        return len(self._children)

    def __getitem__(self, idx: int) -> _MockNode:
        return self._children[idx]

    def queryText(self) -> _MockText:
        if self._text is None:
            raise NotImplementedError("Text interface unsupported")
        return self._text


class TestGuiGitVcsOffline(unittest.TestCase):
    """Validates disposable temp Git repo creation, status bar branch match, and plumbing output check."""

    def test_create_temp_git_repo_has_main_commit_and_unstaged_diff(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-git-offline-") as tmp:
            info = create_temp_git_repo(tmp)
            repo = info["repo_dir"]
            self.assertTrue((repo / ".git").is_dir())
            self.assertEqual(info["branch"], "main")
            self.assertTrue(info["head_short"])

            env = {**os.environ, "GIT_PAGER": "cat"}
            branch = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=str(repo),
                env=env,
                capture_output=True,
                text=True,
                shell=False,
                check=True,
            ).stdout.strip()
            self.assertEqual(branch, "main")

            status = subprocess.run(
                ["git", "status", "--short"],
                cwd=str(repo),
                env=env,
                capture_output=True,
                text=True,
                shell=False,
                check=True,
            ).stdout
            self.assertIn(" M README.md", status)

    def test_verify_git_status_label_matches_expected_branch_and_rejects_mismatch(self) -> None:
        sb_ok = _MockNode("", "status bar", [_MockNode("GIT: main*", "label")])
        lbl = verify_git_status_label(sb_ok, expected_branch="main")
        self.assertEqual(lbl, "GIT: main*")

        sb_wrong = _MockNode("", "status bar", [_MockNode("GIT: feature-x", "label")])
        with self.assertRaises(AssertionError):
            verify_git_status_label(sb_wrong, expected_branch="main")

        sb_empty = _MockNode("", "status bar", [])
        with self.assertRaises(AssertionError):
            verify_git_status_label(sb_empty, expected_branch="main")

    def test_verify_plumbing_output_matches_token_in_text_or_cells(self) -> None:
        dlg = _MockNode(
            "Git Plumbing Inspector & Command Catalog",
            "dialog",
            [
                _MockNode("", "text", text_body="On branch main\nChanges not staged for commit:\n\tmodified: README.md\n"),
            ],
        )
        matched = verify_plumbing_output(dlg, "README.md")
        self.assertIn("README.md", matched)

        with self.assertRaises(AssertionError):
            verify_plumbing_output(dlg, "nonexistent_token_xyz")


if __name__ == "__main__":
    unittest.main()
