"""Offline unit tests for e2e/vcs/test_gui_git_advanced.py (no display or
GridLock binary required).
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from e2e.vcs.git_advanced_helpers import (
    create_git_repo_with_bare_remote,
    format_git_advanced_report,
    parse_git_grep_output,
    verify_notes_list_contains,
    verify_patch_files_generated,
    verify_signoff_trailer,
)
from e2e.vcs.git_workflows_helpers import _run_git


class TestGuiGitAdvancedOffline(unittest.TestCase):
    """Validate pure-Python fixture and assertion helpers for advanced Git tests."""

    def test_create_git_repo_with_bare_remote_seeds_4_commits_and_origin(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_git_adv_off_") as td:
            info = create_git_repo_with_bare_remote(td)
            repo = Path(info["repo_dir"])
            bare = Path(info["bare_remote"])
            self.assertTrue((repo / ".git").is_dir())
            self.assertTrue((bare / "HEAD").is_file())
            count = _run_git(repo, ["rev-list", "--count", "HEAD"]).stdout.strip()
            self.assertEqual(count, "4")
            remote_head = _run_git(bare, ["rev-parse", "refs/heads/main"]).stdout.strip()
            self.assertEqual(remote_head, info["c4"])

    def test_verify_signoff_trailer_matches_author_case_insensitively(self) -> None:
        body = "feat: sample\n\nSigned-off-by: GridLock QA <qa@gridlock.local>\n"
        self.assertTrue(verify_signoff_trailer(body, "GridLock QA"))
        self.assertFalse(verify_signoff_trailer("feat: unsigned commit\n", "GridLock QA"))

    def test_verify_notes_list_contains_matches_target_sha_column(self) -> None:
        sample = "1111111111111111111111111111111111111111 abcdef0123456789abcdef0123456789abcdef01\n"
        self.assertTrue(verify_notes_list_contains(sample, "abcdef0123"))
        self.assertFalse(verify_notes_list_contains(sample, "1111111111"))
        self.assertFalse(verify_notes_list_contains("", "abcdef0123"))

    def test_verify_patch_files_generated_and_parse_git_grep_output(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_patch_off_") as td:
            pdir = Path(td)
            with self.assertRaises(AssertionError):
                verify_patch_files_generated(pdir)
            patch = pdir / "0001-demo.patch"
            patch.write_text("From 00000000 Mon Sep 17 00:00:00 2001\n", encoding="utf-8")
            found = verify_patch_files_generated(pdir)
            self.assertEqual(found, [patch])

        grep_out = "app.c:25:    printf(\"GRIDLOCK_GREP_TOKEN_121\");\nother.c:1: noop\n"
        hits = parse_git_grep_output(grep_out, "GRIDLOCK_GREP_TOKEN_121")
        self.assertEqual(len(hits), 1)
        self.assertIn("app.c:25:", hits[0])

    def test_format_git_advanced_report_renders_table(self) -> None:
        rendered = format_git_advanced_report(
            [{"workflow": "bisect", "details": "chip verified", "status": "PASS"}]
        )
        self.assertIn("workflow", rendered)
        self.assertIn("bisect", rendered)
        self.assertIn("PASS", rendered)


if __name__ == "__main__":
    unittest.main()
