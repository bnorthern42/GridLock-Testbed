"""Offline unit tests for e2e/test_gui_edge_cases.py and e2e/run_all_gui_tests.py."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.debugger.test_gui_edge_cases import (  # noqa: E402
    check_rapid_perspective_cycle,
    verify_dual_session_isolation,
)
from e2e.run_all_gui_tests import (  # noqa: E402
    format_progress_result,
    format_progress_start,
    should_continue_after_failure,
)
from qa.db import open_qa_db  # noqa: E402


class _MockStateVal:
    def __init__(self, nick: str) -> None:
        self.value_nick = nick

    def __str__(self) -> str:
        return self.value_nick


class _MockStateSet:
    def __init__(self, states: set[str]) -> None:
        self._states = states

    def getStates(self) -> list[_MockStateVal]:
        return [_MockStateVal(s) for s in self._states]


class _MockAction:
    def __init__(self, on_press) -> None:
        self._on_press = on_press

    @property
    def nActions(self) -> int:
        return 2

    def getName(self, idx: int) -> str:
        return ["Toggle", "Press"][idx]

    def doAction(self, idx: int) -> bool:
        if idx == 1:
            self._on_press()
            return True
        return False


class _MockNode:
    def __init__(
        self,
        name: str,
        role: str,
        children: list[_MockNode] | None = None,
        states: set[str] | None = None,
        pid: int | None = None,
        on_press=None,
    ) -> None:
        self.name = name
        self._role = role
        self._children = children or []
        self._states = set(states if states is not None else {"enabled"})
        self._pid = pid
        self._action = _MockAction(on_press) if on_press is not None else None

    def getRoleName(self) -> str:
        return self._role

    def get_process_id(self) -> int:
        return -1 if self._pid is None else self._pid

    @property
    def childCount(self) -> int:
        return len(self._children)

    def __len__(self) -> int:
        return len(self._children)

    def __getitem__(self, idx: int) -> _MockNode:
        return self._children[idx]

    def getState(self) -> _MockStateSet:
        return _MockStateSet(self._states)

    def queryAction(self) -> _MockAction:
        if self._action is None:
            raise NotImplementedError("No action")
        return self._action


def _make_perspective_frame(*, omit: str | None = None) -> _MockNode:
    buttons: dict[str, _MockNode] = {}

    def _activate(target: str) -> None:
        for nm, btn in buttons.items():
            if nm == target:
                btn._states.add("checked")
            else:
                btn._states.discard("checked")

    for nm in ("SOURCE", "DEBUG", "BINARY"):
        if nm == omit:
            continue
        init_states = {"enabled", "checked"} if nm == "SOURCE" else {"enabled"}
        buttons[nm] = _MockNode(nm, "check box", states=init_states, on_press=lambda t=nm: _activate(t))

    toolbar = _MockNode("Main Toolbar", "tool bar", list(buttons.values()))
    return _MockNode("GridLock - gridlock-testbed", "frame", [toolbar])


class TestGuiEdgeCasesOffline(unittest.TestCase):
    """Validates edge-case helpers and run_all_gui_tests.py dry-run persistence
    offline.
    """

    def test_rapid_perspective_cycle_restores_initial_and_fails_when_missing(self) -> None:
        frame = _make_perspective_frame()
        cycled = check_rapid_perspective_cycle(frame, timeout=1.0)
        self.assertEqual(cycled, ["DEBUG", "BINARY", "SOURCE"])

        missing_bin_frame = _make_perspective_frame(omit="BINARY")
        with self.assertRaises(AssertionError) as ctx:
            check_rapid_perspective_cycle(missing_bin_frame, timeout=1.0)
        self.assertIn("BINARY", str(ctx.exception))

    def test_verify_dual_session_isolation_passes_distinct_and_rejects_collisions(self) -> None:
        app_a = _MockNode("gridlock", "application", pid=1001)
        frame_a = _MockNode("GridLock A", "frame", pid=1001)
        app_b = _MockNode("gridlock", "application", pid=1002)
        frame_b = _MockNode("GridLock B", "frame", pid=1002)

        sess_a = SimpleNamespace(pid=1001, app=app_a, frame=frame_a)
        sess_b = SimpleNamespace(pid=1002, app=app_b, frame=frame_b)
        verify_dual_session_isolation(sess_a, sess_b)

        # Collision: identical PIDs must fail
        sess_dup = SimpleNamespace(pid=1001, app=app_a, frame=frame_a)
        with self.assertRaises(AssertionError):
            verify_dual_session_isolation(sess_a, sess_dup)

        # Mismatch: session_b.app reports PID 1001 instead of 1002
        sess_bad = SimpleNamespace(pid=1002, app=app_a, frame=frame_b)
        with self.assertRaises(AssertionError):
            verify_dual_session_isolation(sess_a, sess_bad)

    def test_run_all_gui_tests_dry_run_persists_run_and_four_suites_to_sqlite(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-gui-all-dry-") as tmp:
            db_path = Path(tmp) / "results.db"
            artifacts_dir = Path(tmp) / "artifacts"
            script = E2E_DIR / "run_all_gui_tests.py"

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
                f"run_all_gui_tests.py --dry-run failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertRegex(proc.stdout, r"Run ID:\s*[0-9]+")

            with open_qa_db(db_path) as db:
                runs = db.list_runs()
                self.assertEqual(len(runs), 1)
                detail = db.get_run_details(runs[0]["id"])
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail["total_failed"], 0)
                self.assertEqual(len(detail["test_cases"]), 4)
                names = {tc["name"] for tc in detail["test_cases"]}
                self.assertEqual(
                    names,
                    {
                        "test_gui_chrome_and_menus",
                        "test_gui_docks",
                        "test_gui_tabs_and_views",
                        "test_gui_edge_cases",
                    },
                )
                for tc in detail["test_cases"]:
                    self.assertIn(tc["status"], ("PASS", "SKIP"))
                    self.assertIsInstance(tc["stdout"], str)
                    self.assertIsInstance(tc["stderr"], str)

    def test_progress_formatters_and_prompt_on_fail_contract(self) -> None:
        self.assertEqual(
            format_progress_start(1, 15, "test_gui_chrome_and_menus"),
            "[1/15] Running test_gui_chrome_and_menus ...",
        )
        self.assertEqual(
            format_progress_result(1, 15, "PASS", "test_gui_chrome_and_menus", 6100),
            "[1/15] PASS test_gui_chrome_and_menus (6.10s)",
        )
        self.assertEqual(
            format_progress_result(4, 15, "FAIL", "test_gui_edge_cases", 11250),
            "[4/15] FAIL test_gui_edge_cases (11.25s)",
        )

        # Must never invoke input_fn when prompt_on_fail=False or not a TTY
        def _boom(_prompt: str) -> str:
            raise AssertionError("input_fn must not be called when disabled or non-TTY")

        self.assertTrue(
            should_continue_after_failure("suite_a", prompt_on_fail=False, is_tty=True, input_fn=_boom)
        )
        self.assertTrue(
            should_continue_after_failure("suite_a", prompt_on_fail=True, is_tty=False, input_fn=_boom)
        )

        # Continue responses: c, continue, empty Enter
        prompts_seen: list[str] = []
        for ans in ("c", "C", "continue", ""):
            prompts_seen.clear()
            ok = should_continue_after_failure(
                "test_gui_docks",
                prompt_on_fail=True,
                is_tty=True,
                input_fn=lambda p, a=ans: (prompts_seen.append(p) or a),
            )
            self.assertTrue(ok, f"Expected continue=True for reply {ans!r}")
            self.assertEqual(
                prompts_seen,
                ["Suite 'test_gui_docks' failed. Continue remaining suites? [c]ontinue / [e]xit: "],
            )

        # Exit responses: e, exit, q, EOFError
        for ans in ("e", "E", "exit", "q"):
            ok = should_continue_after_failure(
                "test_gui_docks",
                prompt_on_fail=True,
                is_tty=True,
                input_fn=lambda _p, a=ans: a,
            )
            self.assertFalse(ok, f"Expected continue=False for reply {ans!r}")

        def _eof(_p: str) -> str:
            raise EOFError

        self.assertFalse(
            should_continue_after_failure("test_gui_docks", prompt_on_fail=True, is_tty=True, input_fn=_eof)
        )


if __name__ == "__main__":
    unittest.main()
