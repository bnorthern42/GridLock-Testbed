"""Offline behavioral unit tests for e2e/pyatspi_smoke.py (no live display
required).
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_smoke import (  # noqa: E402
    _poll_gridlock_app,
    dump_tree,
    resolve_gridlock_bin,
    verify_main_window,
)
from qa.db import open_qa_db  # noqa: E402


class _MockNode:
    """Minimal mock mimicking a pyatspi.Accessible node."""

    def __init__(
        self,
        name: str,
        role: str,
        children: list[_MockNode] | None = None,
        pid: int | None = None,
        raise_on_pid: bool = False,
    ) -> None:
        self.name = name
        self._role = role
        self._children = children or []
        self._pid = pid
        self._raise_on_pid = raise_on_pid

    def getRoleName(self) -> str:
        return self._role

    def get_process_id(self) -> int:
        if self._raise_on_pid:
            raise RuntimeError("stale AT-SPI2 peer")
        if self._pid is None:
            return -1
        return self._pid

    @property
    def childCount(self) -> int:
        return len(self._children)

    def __len__(self) -> int:
        return len(self._children)

    def __getitem__(self, idx: int) -> _MockNode:
        return self._children[idx]

    def __iter__(self) -> Iterator[_MockNode]:
        return iter(self._children)


class TestPyatspiSmoke(unittest.TestCase):
    """Validates tree traversal, main-window verification, binary resolution, and
    dry-run persistence.
    """

    def test_dump_tree_respects_max_depth_and_counts_unnamed_nodes(self) -> None:
        deep_leaf = _MockNode("DeepLeaf", "label")
        btn = _MockNode("Run", "push button", [deep_leaf])
        unnamed_panel = _MockNode("", "panel", [btn])
        unnamed_bar = _MockNode("   ", "tool bar")
        frame = _MockNode("GridLock", "frame", [unnamed_panel, unnamed_bar])

        # max_depth=2 visits frame (0) -> unnamed_panel (1), unnamed_bar (1) ->
        # btn (2), skipping deep_leaf (3)
        tree, stats = dump_tree(frame, max_depth=2)
        self.assertEqual(tree["name"], "GridLock")
        self.assertEqual(tree["role"], "frame")
        self.assertEqual(len(tree["children"]), 2)
        self.assertEqual(tree["children"][0]["children"][0]["name"], "Run")
        self.assertEqual(tree["children"][0]["children"][0]["children"], [])
        self.assertEqual(stats["total_nodes"], 4)
        self.assertEqual(stats["unnamed_nodes"], 2)

    def test_verify_main_window_passes_with_non_empty_frame_and_fails_when_missing(self) -> None:
        valid_app = _MockNode(
            "gridlock",
            "application",
            [_MockNode("GridLock", "frame", [_MockNode("Menu", "menu bar")])],
        )
        ok, msg = verify_main_window(valid_app)
        self.assertTrue(ok, msg)

        empty_frame_app = _MockNode(
            "gridlock",
            "application",
            [_MockNode("GridLock", "frame", [])],
        )
        ok_empty, _ = verify_main_window(empty_frame_app)
        self.assertFalse(ok_empty)

        no_window_app = _MockNode(
            "gridlock",
            "application",
            [_MockNode("Status", "panel", [_MockNode("Ready", "label")])],
        )
        ok_missing, _ = verify_main_window(no_window_app)
        self.assertFalse(ok_missing)

    def test_resolve_gridlock_bin_precedence_explicit_env_sibling(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-resolve-") as tmp:
            base = Path(tmp)
            ws = base / "gridlock-testbed"
            ws.mkdir()

            sibling_bin = base / "Gridlock" / "bazel-bin" / "gridlock"
            sibling_bin.parent.mkdir(parents=True)
            sibling_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            sibling_bin.chmod(sibling_bin.stat().st_mode | stat.S_IXUSR)

            env_bin = base / "env_gridlock"
            env_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            env_bin.chmod(env_bin.stat().st_mode | stat.S_IXUSR)

            explicit_bin = base / "explicit_gridlock"
            explicit_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            explicit_bin.chmod(explicit_bin.stat().st_mode | stat.S_IXUSR)

            # 1. Explicit path wins over env and sibling
            self.assertEqual(
                resolve_gridlock_bin(str(explicit_bin), workspace_root=ws, env={"GRIDLOCK_BIN": str(env_bin)}),
                str(explicit_bin.resolve()),
            )
            # 2. GRIDLOCK_BIN env wins over sibling
            self.assertEqual(
                resolve_gridlock_bin(None, workspace_root=ws, env={"GRIDLOCK_BIN": str(env_bin)}),
                str(env_bin.resolve()),
            )
            # 3. Sibling auto-detection when neither explicit nor env is set
            self.assertEqual(
                resolve_gridlock_bin(None, workspace_root=ws, env={}),
                str(sibling_bin.resolve()),
            )

    def test_cli_dry_run_persists_run_and_test_case_to_sqlite(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-pyatspi-dry-") as tmp:
            db_path = Path(tmp) / "results.db"
            artifacts_dir = Path(tmp) / "artifacts"
            script = E2E_DIR / "pyatspi_smoke.py"

            env = {
                **os.environ,
                "CI": "true",
                "GIT_PAGER": "cat",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            proc = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "--dry-run",
                    "--db",
                    str(db_path),
                    "--artifacts-dir",
                    str(artifacts_dir),
                ],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"pyatspi_smoke.py --dry-run failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertRegex(proc.stdout, r"Run ID:\s*[0-9]+")

            with open_qa_db(db_path) as db:
                runs = db.list_runs()
                self.assertEqual(len(runs), 1)
                detail = db.get_run_details(runs[0]["id"])
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail["total_failed"], 0)
                self.assertGreaterEqual(len(detail["test_cases"]), 1)
                tc = detail["test_cases"][0]
                self.assertIn(tc["status"], ("PASS", "SKIP"))
                self.assertIsInstance(tc["stdout"], str)
                self.assertIsInstance(tc["stderr"], str)

    def _make_mock_pyatspi(self, apps: list[_MockNode]) -> Any:
        desktop = _MockNode("desktop", "desktop frame", apps)

        class _Registry:
            @staticmethod
            def getDesktop(_idx: int) -> _MockNode:
                return desktop

        class _Mod:
            Registry = _Registry

        return _Mod

    def test_poll_gridlock_app_matches_target_pid_over_earlier_same_name_app(self) -> None:
        older = _MockNode(
            "gridlock",
            "application",
            [_MockNode("GridLock - old", "frame", [_MockNode("Menu", "menu bar")])],
            pid=100,
        )
        spawned = _MockNode(
            "gridlock",
            "application",
            [_MockNode("GridLock - new", "frame", [_MockNode("Menu", "menu bar")])],
            pid=200,
        )
        mod = self._make_mock_pyatspi([older, spawned])
        found = _poll_gridlock_app(mod, timeout_sec=0.05, target_pid=200)
        self.assertIs(found, spawned)

    def test_poll_gridlock_app_ignores_wrong_pid_without_name_fallback(self) -> None:
        older = _MockNode(
            "gridlock",
            "application",
            [_MockNode("GridLock - old", "frame", [_MockNode("Menu", "menu bar")])],
            pid=100,
        )
        mod = self._make_mock_pyatspi([older])
        found = _poll_gridlock_app(mod, timeout_sec=0.05, target_pid=200)
        self.assertIsNone(found)

    def test_poll_gridlock_app_skips_exception_in_get_process_id(self) -> None:
        broken = _MockNode(
            "gridlock",
            "application",
            [_MockNode("GridLock - stale", "frame", [_MockNode("Menu", "menu bar")])],
            raise_on_pid=True,
        )
        spawned = _MockNode(
            "gridlock",
            "application",
            [_MockNode("GridLock - live", "frame", [_MockNode("Menu", "menu bar")])],
            pid=300,
        )
        mod = self._make_mock_pyatspi([broken, spawned])
        found = _poll_gridlock_app(mod, timeout_sec=0.05, target_pid=300)
        self.assertIs(found, spawned)

    def test_poll_gridlock_app_falls_back_to_name_when_target_pid_is_none(self) -> None:
        other = _MockNode("firefox", "application", [_MockNode("Browser", "frame")], pid=50)
        app = _MockNode(
            "GridLock",
            "application",
            [_MockNode("GridLock", "frame", [_MockNode("Menu", "menu bar")])],
            pid=400,
        )
        mod = self._make_mock_pyatspi([other, app])
        found = _poll_gridlock_app(mod, timeout_sec=0.05, target_pid=None)
        self.assertIs(found, app)


if __name__ == "__main__":
    unittest.main()
