"""Offline unit tests for e2e/test_gui_git_vcs.py (no live display required)."""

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

from e2e.vcs.test_gui_git_vcs import (  # noqa: E402
    audit_active_tab_layout,
    create_temp_git_repo,
    EXPECTED_GIT_TABS,
    format_git_layout_matrix_table,
    validate_git_split_tabs,
    verify_bisect_inactive_not_in_graph,
    verify_git_status_label,
    verify_no_corner_wide_buttons,
    verify_plumbing_output,
    verify_refresh_preserves_selection_and_diff,
)


class _MockText:
    def __init__(self, text: str) -> None:
        self._text = text

    @property
    def characterCount(self) -> int:
        return len(self._text)

    def getText(self, start: int, end: int) -> str:
        return self._text[start:end]


class _MockStateSet:
    def __init__(self, states: set[str]) -> None:
        self._states = set(states)

    def getStates(self) -> list[str]:
        return sorted(self._states)


class _MockNode:
    def __init__(
        self,
        name: str,
        role: str,
        children: list[_MockNode] | None = None,
        text_body: str | None = None,
        states: set[str] | None = None,
    ) -> None:
        self.name = name
        self._role = role
        self._children = children or []
        self._text = _MockText(text_body) if text_body is not None else None
        self._states = {"visible", "showing", "enabled"} if states is None else set(states)

    def getRoleName(self) -> str:
        return self._role

    def getState(self) -> _MockStateSet:
        return _MockStateSet(self._states)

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
    """Validates disposable temp Git repo, split-tab hygiene, overlap/clipping
    audits, and refresh selection.
    """

    def test_create_temp_git_repo_has_commits_diffs_untracked_and_stash(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-git-offline-") as tmp:
            info = create_temp_git_repo(tmp)
            repo = info["repo_dir"]
            self.assertTrue((repo / ".git").is_dir())
            self.assertEqual(info["branch"], "main")
            self.assertTrue(info["head_short"])

            env = {**os.environ, "GIT_PAGER": "cat"}

            def _git(*args: str) -> str:
                return subprocess.run(
                    ["git", *args],
                    cwd=str(repo),
                    env=env,
                    capture_output=True,
                    text=True,
                    shell=False,
                    check=True,
                ).stdout

            self.assertEqual(_git("rev-parse", "--abbrev-ref", "HEAD").strip(), "main")
            commit_count = int(_git("rev-list", "--count", "HEAD").strip())
            self.assertGreaterEqual(commit_count, 3)

            status = _git("status", "--short")
            self.assertIn(" M README.md", status)
            self.assertIn(" M multi_hunk.c", status)
            self.assertIn("M  staged_sample.c", status)
            self.assertIn("?? untracked_note.txt", status)

            stashes = _git("stash", "list").strip()
            self.assertTrue(stashes, "Expected at least one seeded stash entry")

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
                _MockNode(
                    "",
                    "text",
                    text_body="On branch main\nChanges not staged for commit:\n\tmodified: README.md\n",
                ),
            ],
        )
        matched = verify_plumbing_output(dlg, "README.md")
        self.assertIn("README.md", matched)

        with self.assertRaises(AssertionError):
            verify_plumbing_output(dlg, "nonexistent_token_xyz")

    def test_validate_git_split_tabs_accepts_expected_and_rejects_legacy_or_missing(self) -> None:
        res = validate_git_split_tabs(list(EXPECTED_GIT_TABS))
        self.assertEqual(res["tabs"], list(EXPECTED_GIT_TABS))
        self.assertFalse(res["has_maintenance_tab"])

        res_maint = validate_git_split_tabs([*EXPECTED_GIT_TABS, "Maintenance"])
        self.assertTrue(res_maint["has_maintenance_tab"])

        with self.assertRaises(AssertionError):
            validate_git_split_tabs(["Changes", "Graph", "Branches"])

        with self.assertRaises(AssertionError):
            validate_git_split_tabs([*EXPECTED_GIT_TABS, "History & Reflog"])

    def test_verify_no_corner_wide_buttons_flags_pinned_patches_or_plumbing(self) -> None:
        clean_corner = _MockNode(
            "gitDockTabs",
            "page tab list",
            [
                _MockNode("Pop Out Active Git Pane", "push button"),
                _MockNode("More Git tools menu", "push button"),
            ],
        )
        verify_no_corner_wide_buttons(clean_corner)

        bad_patches = _MockNode(
            "gitDockTabs",
            "page tab list",
            [_MockNode("Patches & Email...", "push button")],
        )
        with self.assertRaises(AssertionError):
            verify_no_corner_wide_buttons(bad_patches)

        bad_plumbing = _MockNode(
            "gitDockTabs",
            "page tab list",
            [_MockNode("Plumbing...", "push button")],
        )
        with self.assertRaises(AssertionError):
            verify_no_corner_wide_buttons(bad_plumbing)

    def test_verify_bisect_inactive_not_in_graph(self) -> None:
        clean_graph = _MockNode(
            "Graph",
            "panel",
            [
                _MockNode("Filter commit graph rows", "text"),
                _MockNode("Refresh commit graph", "push button"),
                _MockNode("Multi-lane Git commit graph table", "table"),
                # Hidden/inactive bisect widget should be ignored
                _MockNode("Start git bisect session", "push button", states={"enabled"}),
            ],
        )
        verify_bisect_inactive_not_in_graph(clean_graph)

        bad_graph = _MockNode(
            "Graph",
            "panel",
            [
                _MockNode("Filter commit graph rows", "text"),
                _MockNode("Start git bisect session", "push button", states={"visible", "showing", "enabled"}),
            ],
        )
        with self.assertRaises(AssertionError):
            verify_bisect_inactive_not_in_graph(bad_graph)

    def test_audit_active_tab_layout_overlap_rules(self) -> None:
        panel_rect = (0, 0, 1000, 320)

        # Disjoint siblings + 2px border touch + parent-child nesting +
        # non-showing sibling -> PASS
        controls_ok = [
            {
                "id": "toolbar",
                "ancestor_ids": [],
                "role": "panel",
                "name": "toolbar",
                "rect": (10, 10, 400, 32),
                "visible": True,
                "showing": True,
            },
            {
                "id": "btn_a",
                "ancestor_ids": ["toolbar"],
                "role": "push button",
                "name": "Refresh",
                "rect": (12, 12, 80, 26),
                "visible": True,
                "showing": True,
            },
            {
                "id": "btn_b",
                "ancestor_ids": ["toolbar"],
                "role": "push button",
                "name": "Stage",
                # Touches btn_a by exactly 2px horizontally (92 - 90 = 2px <=
                # tolerance)
                "rect": (90, 12, 80, 26),
                "visible": True,
                "showing": True,
            },
            {
                "id": "hidden_overlap",
                "ancestor_ids": [],
                "role": "push button",
                "name": "Hidden Btn",
                "rect": (12, 12, 80, 26),
                "visible": False,
                "showing": False,
            },
        ]
        res_ok = audit_active_tab_layout(panel_rect, controls_ok, overlap_tolerance_px=2)
        self.assertEqual(res_ok["status"], "OK")
        self.assertEqual(res_ok["overlaps"], [])
        self.assertEqual(res_ok["clipped"], [])

        # Genuine 10px vertical overlap between two showing sibling controls ->
        # OVERLAP with both rects
        controls_overlap = [
            {
                "id": "btn_top",
                "ancestor_ids": [],
                "role": "push button",
                "name": "Top Action",
                "rect": (20, 20, 120, 28),
                "visible": True,
                "showing": True,
            },
            {
                "id": "btn_bot",
                "ancestor_ids": [],
                "role": "push button",
                "name": "Bottom Action",
                "rect": (20, 38, 120, 28),
                "visible": True,
                "showing": True,
            },
        ]
        res_bad = audit_active_tab_layout(panel_rect, controls_overlap, overlap_tolerance_px=2)
        self.assertEqual(res_bad["status"], "OVERLAP")
        self.assertEqual(len(res_bad["overlaps"]), 1)
        ov = res_bad["overlaps"][0]
        self.assertEqual(ov["a"]["name"], "Top Action")
        self.assertEqual(ov["b"]["name"], "Bottom Action")
        self.assertEqual(ov["a"]["rect"], [20, 20, 120, 28])
        self.assertEqual(ov["b"]["rect"], [20, 38, 120, 28])

    def test_audit_active_tab_layout_clipping_and_squished_panes(self) -> None:
        panel_rect = (0, 0, 800, 300)

        # 8px tall sliver button -> CLIPPED
        sliver = [
            {
                "id": "sliv",
                "ancestor_ids": [],
                "role": "push button",
                "name": "Squished Button",
                "rect": (10, 10, 80, 8),
                "visible": True,
                "showing": True,
            }
        ]
        res_sliv = audit_active_tab_layout(panel_rect, sliver)
        self.assertEqual(res_sliv["status"], "CLIPPED")
        self.assertEqual(len(res_sliv["clipped"]), 1)

        # Control extending outside panel bounds -> CLIPPED
        oob = [
            {
                "id": "oob",
                "ancestor_ids": [],
                "role": "push button",
                "name": "Overflow Button",
                "rect": (760, 10, 80, 24),
                "visible": True,
                "showing": True,
                "in_scroll_viewport": False,
            }
        ]
        res_oob = audit_active_tab_layout(panel_rect, oob)
        self.assertEqual(res_oob["status"], "CLIPPED")
        self.assertEqual(len(res_oob["clipped"]), 1)

        # Squished 20px-tall Graph table -> SQUOOSHED
        res_sq = audit_active_tab_layout(
            panel_rect,
            [],
            primary_panes=[
                {
                    "name": "Multi-lane Git commit graph table",
                    "rect": (10, 40, 780, 20),
                    "visible": True,
                    "showing": True,
                    "min_height": 60,
                }
            ],
        )
        self.assertEqual(res_sq["status"], "SQUOOSHED")
        self.assertEqual(res_sq["primary_panes"][0]["status"], "SQUOOSHED")

        # Healthy primary pane -> OK
        res_healthy = audit_active_tab_layout(
            panel_rect,
            [],
            primary_panes=[
                {
                    "name": "Multi-lane Git commit graph table",
                    "rect": (10, 40, 780, 160),
                    "visible": True,
                    "showing": True,
                    "min_height": 60,
                }
            ],
        )
        self.assertEqual(res_healthy["status"], "OK")
        self.assertEqual(res_healthy["primary_panes"][0]["status"], "OK")

        table_text = format_git_layout_matrix_table(
            [
                {
                    "resolution": "1920x1080",
                    "tab": "Graph",
                    "overlaps": 0,
                    "clipped": 0,
                    "primary_pane_heights": "Graph table=160px",
                    "status": "OK",
                }
            ]
        )
        self.assertIn("1920x1080", table_text)
        self.assertIn("Graph", table_text)

    def test_verify_refresh_preserves_selection_and_diff(self) -> None:
        verify_refresh_preserves_selection_and_diff(
            "multi_hunk.c",
            "multi_hunk.c",
            "diff --git a/multi_hunk.c b/multi_hunk.c\n@@ -1,3 +1,3 @@\n+int v = 99;\n",
            "int v = 99;",
        )
        with self.assertRaises(AssertionError):
            verify_refresh_preserves_selection_and_diff("multi_hunk.c", "", "diff text", "diff")
        with self.assertRaises(AssertionError):
            verify_refresh_preserves_selection_and_diff("multi_hunk.c", "README.md", "diff text", "diff")
        with self.assertRaises(AssertionError):
            verify_refresh_preserves_selection_and_diff("multi_hunk.c", "multi_hunk.c", "", "int v = 99;")


if __name__ == "__main__":
    unittest.main()
