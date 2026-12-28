#!/usr/bin/env python3
"""Offline unit tests for e2e/profiler/test_gui_tldr_viewer.py (Prompt 718).

Validates fake local `tldr` cache generation (`pages/linux/` and
`pages/common/`, subcommand `git-commit.md`, `{{placeholder}}`, escaped
`\\{\\{...\\}\\}`, and `<script>alert(1)</script>` XSS sentinel), invalid
command rejection inputs, safe-rendering assertions, and slow CLI stub builder.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.profiler.test_gui_tldr_viewer import (  # noqa: E402
    check_tldr_rendered_safe,
    EXPECTED_GIT_COMMIT_CLIPBOARD,
    format_tldr_report,
    INVALID_TLDR_QUERIES,
    write_fake_tldr_cache,
    write_slow_tldr_cli_stub,
)


class TestGuiTldrViewerOffline(unittest.TestCase):
    """Offline unit tests for tldr viewer fixtures, XSS checks, and CLI stubs."""

    def test_write_fake_tldr_cache_creates_linux_common_subcommand_and_xss_pages(self) -> None:
        """Fake cache populates pages/linux and pages/common with all required fixtures."""
        with tempfile.TemporaryDirectory(prefix="gl_tldr_off_") as td:
            cache = write_fake_tldr_cache(Path(td))
            pages_root = cache["pages_root"]
            self.assertTrue((pages_root / "linux" / "tar.md").is_file())
            self.assertTrue((pages_root / "common" / "tar.md").is_file())
            self.assertTrue((pages_root / "common" / "git-commit.md").is_file())
            self.assertTrue((pages_root / "common" / "xss-cmd.md").is_file())

            git_txt = (pages_root / "common" / "git-commit.md").read_text(encoding="utf-8")
            self.assertIn("{{stash@{0}}}", git_txt)
            self.assertIn(r"\{\{foo\}\}", git_txt)

            xss_txt = (pages_root / "common" / "xss-cmd.md").read_text(encoding="utf-8")
            self.assertIn("<script>alert(1)</script>", xss_txt)
            self.assertIn("git stash apply stash@{0} && echo {{foo}}", EXPECTED_GIT_COMMIT_CLIPBOARD)

    def test_check_tldr_rendered_safe_and_invalid_queries_list(self) -> None:
        """XSS/escaping helper validates rendered text and invalid query tokens."""
        self.assertIn("../etc/passwd", INVALID_TLDR_QUERIES)
        self.assertIn("-h", INVALID_TLDR_QUERIES)
        self.assertIn("ls;id", INVALID_TLDR_QUERIES)

        rendered_ok = (
            "<script>alert(1)</script>\n"
            "Desc <img src=x onerror=alert(1)>\n"
            "[Copy]\n"
            "echo <script>x</script>\n"
        )
        check_tldr_rendered_safe(
            rendered_ok,
            expected_tokens=("<script>alert(1)</script>", "<script>x</script>"),
        )
        with self.assertRaises(AssertionError):
            check_tldr_rendered_safe(
                "Rendered without escaped script tag",
                expected_tokens=("<script>alert(1)</script>",),
            )

    def test_write_slow_tldr_cli_stub_and_report_formatter(self) -> None:
        """Slow CLI stub is executable and ASCII report formatter has zero em-dashes."""
        with tempfile.TemporaryDirectory(prefix="gl_tldr_stub_") as td:
            root = Path(td)
            stub, sentinel = write_slow_tldr_cli_stub(
                root / "bin",
                root / "stub_ran.txt",
                delay_s=0.1,
            )
            self.assertTrue(stub.is_file())
            self.assertTrue(os.access(stub, os.X_OK))
            self.assertFalse(sentinel.exists())

        table = format_tldr_report(
            [{"check": "tldr_only", "status": "PASS", "details": "linux tar + git commit ok"}]
        )
        self.assertIn("tldr_only", table)
        self.assertIn("PASS", table)
        self.assertNotIn("\u2014", table)


if __name__ == "__main__":
    unittest.main()
