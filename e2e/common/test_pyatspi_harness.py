"""Offline behavioral unit tests for e2e/common/pyatspi_harness.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)


class _MockAction:
    def __init__(self, names: list[str]) -> None:
        self._names = list(names)
        self.invoked: list[int] = []

    @property
    def nActions(self) -> int:
        return len(self._names)

    def getName(self, idx: int) -> str:
        return self._names[idx]

    def doAction(self, idx: int) -> bool:
        if idx < 0 or idx >= len(self._names):
            return False
        self.invoked.append(idx)
        return True


class _MockEditableText:
    def __init__(self, initial: str = "") -> None:
        self.text = initial

    @property
    def characterCount(self) -> int:
        return len(self.text)

    def deleteText(self, start: int, end: int) -> bool:
        if start < 0 or end < start or end > len(self.text):
            return False
        self.text = self.text[:start] + self.text[end:]
        return True

    def insertText(self, pos: int, value: str, length: int) -> bool:
        if pos < 0 or pos > len(self.text):
            return False
        chunk = value[:length]
        self.text = self.text[:pos] + chunk + self.text[pos:]
        return True


class _MockStateVal:
    def __init__(self, label: str) -> None:
        self._label = label

    def __str__(self) -> str:
        return self._label


class _MockStateSet:
    def __init__(self, states: list[str]) -> None:
        self._states = [_MockStateVal(s) for s in states]

    def getStates(self) -> list[_MockStateVal]:
        return list(self._states)


class _MockValue:
    def __init__(self, initial: float = 0.0) -> None:
        self.currentValue = initial


class _MockNode:
    def __init__(
        self,
        name: str,
        role: str,
        children: list[_MockNode] | None = None,
        pid: int | None = None,
        actions: list[str] | None = None,
        editable_text: str | None = None,
        states: list[str] | None = None,
        value: float | None = None,
    ) -> None:
        self.name = name
        self._role = role
        self._children = children or []
        self._pid = pid
        self._action = _MockAction(actions) if actions is not None else None
        self._editable = _MockEditableText(editable_text) if editable_text is not None else None
        self._states = _MockStateSet(states or [])
        self._value = _MockValue(value) if value is not None else None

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

    def queryAction(self) -> _MockAction:
        if self._action is None:
            raise NotImplementedError("Action interface not supported")
        return self._action

    def queryEditableText(self) -> _MockEditableText:
        if self._editable is None:
            raise NotImplementedError("EditableText interface not supported")
        return self._editable

    def queryText(self) -> _MockEditableText:
        if self._editable is None:
            raise NotImplementedError("Text interface not supported")
        return self._editable

    def getState(self) -> _MockStateSet:
        return self._states

    def queryValue(self) -> _MockValue:
        if self._value is None:
            raise NotImplementedError("Value interface not supported")
        return self._value


class _MockPopen:
    def __init__(
        self,
        pid: int = 4242,
        stdout_text: str = "started\n",
        stderr_text: str = "",
    ) -> None:
        self.pid = pid
        self._returncode: int | None = None
        self._stdout_text = stdout_text
        self._stderr_text = stderr_text
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self.terminated = True
        self._returncode = 0

    def kill(self) -> None:
        self.killed = True
        self._returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        if self._returncode is None:
            self._returncode = 0
        return self._returncode

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        return self._stdout_text, self._stderr_text


class TestPyatspiHarness(unittest.TestCase):
    """Validates lookup, waiting, AT-SPI2 interaction, state helpers, and
    GridLockSession lifecycle.
    """

    def _build_sample_tree(self) -> _MockNode:
        deep_item = _MockNode("Deep Leaf", "label")
        run_btn = _MockNode("Run", "button", actions=["click", "press"], states=["STATE_ENABLED", "STATE_VISIBLE"])
        stop_btn = _MockNode("Stop Session", "button", actions=["click"], states=["STATE_VISIBLE"])
        rec_chk = _MockNode(
            "Record Execution History",
            "check box",
            actions=["toggle"],
            states=["STATE_ENABLED", "STATE_CHECKED"],
        )
        seek_edit = _MockNode("Go to Address or Symbol", "text", editable_text="0x401000", states=["STATE_ENABLED"])
        toolbar = _MockNode("Main Toolbar", "tool bar", [run_btn, stop_btn, rec_chk, seek_edit])
        nested_box = _MockNode("Nested", "panel", [_MockNode("Inner", "panel", [deep_item])])
        return _MockNode("GridLock - gridlock-testbed", "frame", [toolbar, nested_box])

    def test_find_first_and_find_all_filter_by_role_name_regex_and_depth(self) -> None:
        frame = self._build_sample_tree()

        buttons = find_all(frame, role="button")
        self.assertEqual([b.name for b in buttons], ["Run", "Stop Session"])

        stop = find_first(frame, role="button", name="Stop Session")
        self.assertIsNotNone(stop)
        assert stop is not None
        self.assertEqual(stop.name, "Stop Session")

        regex_match = find_first(frame, name_regex=r"^Go to Address")
        self.assertIsNotNone(regex_match)
        assert regex_match is not None
        self.assertEqual(regex_match.getRoleName(), "text")

        # Deep Leaf sits at depth 3 (frame=0 -> Nested=1 -> Inner=2 -> Deep
        # Leaf=3)
        self.assertIsNone(find_first(frame, name="Deep Leaf", max_depth=2))
        self.assertIsNotNone(find_first(frame, name="Deep Leaf", max_depth=3))

    def test_wait_for_polls_until_match_and_raises_on_timeout(self) -> None:
        attempts = {"count": 0}
        target = _MockNode("Breakpoints", "panel")

        def _probe() -> _MockNode | None:
            attempts["count"] += 1
            return target if attempts["count"] >= 3 else None

        found = wait_for(_probe, timeout=0.5, interval=0.01, description="Breakpoints panel")
        self.assertIs(found, target)
        self.assertEqual(attempts["count"], 3)

        with self.assertRaises(TimeoutError):
            wait_for(lambda: None, timeout=0.04, interval=0.01, description="missing widget")

    def test_invoke_action_default_named_and_error_paths(self) -> None:
        btn = _MockNode("Run", "button", actions=["click", "press"])
        invoke_action(btn)
        invoke_action(btn, "PRESS")
        self.assertEqual(btn.queryAction().invoked, [0, 1])

        with self.assertRaises(LookupError):
            invoke_action(btn, "nonexistent")

        plain_label = _MockNode("Static", "label")
        with self.assertRaises(RuntimeError):
            invoke_action(plain_label)

    def test_set_text_replaces_existing_text_and_errors_when_unsupported(self) -> None:
        edit = _MockNode("Filter variables", "text", editable_text="old_value")
        set_text(edit, "rank_id")
        self.assertEqual(edit.queryEditableText().text, "rank_id")

        set_text(edit, "")
        self.assertEqual(edit.queryEditableText().text, "")

        label = _MockNode("ReadOnly", "label")
        with self.assertRaises(RuntimeError):
            set_text(label, "nope")

    def test_state_helpers_report_enabled_and_checked(self) -> None:
        frame = self._build_sample_tree()
        run_btn = find_first(frame, name="Run")
        stop_btn = find_first(frame, name="Stop Session")
        rec_chk = find_first(frame, name="Record Execution History")
        assert run_btn is not None and stop_btn is not None and rec_chk is not None

        self.assertIn("enabled", get_state_names(run_btn))
        self.assertTrue(is_enabled(run_btn))
        self.assertFalse(is_enabled(stop_btn))
        self.assertTrue(is_checked(rec_chk))
        self.assertFalse(is_checked(run_btn))

    def test_state_helpers_handle_gi_enum_value_nick_and_value_name(self) -> None:
        class _GiStateEnum:
            def __init__(
                self,
                numeric: str,
                value_nick: str | None = None,
                value_name: str | None = None,
            ) -> None:
                self._numeric = numeric
                if value_nick is not None:
                    self.value_nick = value_nick
                if value_name is not None:
                    self.value_name = value_name

            def __str__(self) -> str:
                return self._numeric

        class _GiStateSet:
            def __init__(self, vals: list[_GiStateEnum]) -> None:
                self._vals = vals

            def getStates(self) -> list[_GiStateEnum]:
                return list(self._vals)

        node_with_nick = _MockNode("SOURCE", "check box")
        node_with_nick._states = _GiStateSet(  # type: ignore[assignment]
            [
                _GiStateEnum("8", value_nick="enabled", value_name="ATSPI_STATE_ENABLED"),
                _GiStateEnum("4", value_nick="checked", value_name="ATSPI_STATE_CHECKED"),
            ]
        )
        self.assertTrue(is_enabled(node_with_nick))
        self.assertTrue(is_checked(node_with_nick))

        node_with_name_only = _MockNode("Run", "button")
        node_with_name_only._states = _GiStateSet(  # type: ignore[assignment]
            [
                _GiStateEnum("8", value_name="ATSPI_STATE_ENABLED"),
            ]
        )
        self.assertIn("enabled", get_state_names(node_with_name_only))
        self.assertTrue(is_enabled(node_with_name_only))
        self.assertFalse(is_checked(node_with_name_only))

    def test_gridlock_session_lifecycle_pid_match_and_failure_artifact_capture(self) -> None:
        frame = self._build_sample_tree()
        app_node = _MockNode("gridlock", "application", [frame], pid=4242)
        desktop = _MockNode("desktop", "desktop frame", [app_node])

        class _Registry:
            @staticmethod
            def getDesktop(_idx: int) -> _MockNode:
                return desktop

        class _MockPyatspi:
            Registry = _Registry

        fake_proc = _MockPopen(pid=4242, stdout_text="gridlock stdout\n", stderr_text="gridlock stderr\n")
        captured_popen_kwargs: dict[str, object] = {}

        def _fake_popen(cmd: list[str], **kwargs: Any) -> _MockPopen:
            captured_popen_kwargs["cmd"] = cmd
            captured_popen_kwargs["env"] = kwargs.get("env", {})
            captured_popen_kwargs["shell"] = kwargs.get("shell")
            return fake_proc

        with tempfile.TemporaryDirectory(prefix="gridlock-session-test-") as tmp:
            tmp_path = Path(tmp)
            fake_bin = tmp_path / "gridlock"
            fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_bin.chmod(0o755)
            artifact_dir = tmp_path / "artifacts"

            with mock.patch("e2e.common.pyatspi_harness.subprocess.Popen", side_effect=_fake_popen):
                with self.assertRaises(AssertionError):
                    with GridLockSession(
                        gridlock_bin=str(fake_bin),
                        workspace=tmp_path,
                        timeout=1.0,
                        artifacts_dir=artifact_dir,
                        pyatspi_mod=_MockPyatspi,
                    ) as session:
                        self.assertEqual(session.pid, 4242)
                        self.assertIs(session.app, app_node)
                        self.assertIs(session.frame, frame)
                        self.assertEqual(
                            captured_popen_kwargs["env"].get("QT_LINUX_ACCESSIBILITY_ALWAYS_ON"),  # type: ignore[union-attr]
                            "1",
                        )
                        self.assertFalse(captured_popen_kwargs["shell"])
                        raise AssertionError("simulated UI failure")

            self.assertTrue(fake_proc.terminated)
            tree_files = list(artifact_dir.rglob("pyatspi_tree.json"))
            self.assertEqual(len(tree_files), 1)
            payload = json.loads(tree_files[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["pid"], 4242)
            self.assertIn("tree", payload)
            self.assertIn("gridlock stdout", payload["stdout"])
            self.assertIn("gridlock stderr", payload["stderr"])

    def test_set_spin_value_updates_current_value_and_errors_when_unsupported(self) -> None:
        spin = _MockNode("MPI Rank Count", "spin button", value=8.0)
        updated = set_spin_value(spin, 2)
        self.assertEqual(updated, 2.0)
        self.assertEqual(spin.queryValue().currentValue, 2.0)

        plain = _MockNode("Run", "button")
        with self.assertRaises(RuntimeError):
            set_spin_value(plain, 1)

    def test_gridlock_session_target_arg_replaces_argv1_while_preserving_cwd(self) -> None:
        frame = self._build_sample_tree()
        app_node = _MockNode("gridlock", "application", [frame], pid=5151)
        desktop = _MockNode("desktop", "desktop frame", [app_node])

        class _Registry:
            @staticmethod
            def getDesktop(_idx: int) -> _MockNode:
                return desktop

        class _MockPyatspi:
            Registry = _Registry

        fake_proc = _MockPopen(pid=5151)
        captured: dict[str, object] = {}

        def _fake_popen(cmd: list[str], **kwargs: Any) -> _MockPopen:
            captured["cmd"] = cmd
            captured["cwd"] = kwargs.get("cwd")
            return fake_proc

        with tempfile.TemporaryDirectory(prefix="gridlock-target-arg-") as tmp:
            tmp_path = Path(tmp)
            fake_bin = tmp_path / "gridlock"
            fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_bin.chmod(0o755)

            with mock.patch("e2e.common.pyatspi_harness.subprocess.Popen", side_effect=_fake_popen):
                with GridLockSession(
                    gridlock_bin=str(fake_bin),
                    workspace=tmp_path,
                    target="build/bin/hpc_c_mpi_halo",
                    extra_args=["--ranks", "2"],
                    timeout=1.0,
                    pyatspi_mod=_MockPyatspi,
                ) as session:
                    self.assertEqual(session.pid, 5151)

            self.assertEqual(
                captured["cmd"],
                [str(fake_bin.resolve()), "build/bin/hpc_c_mpi_halo", "--ranks", "2"],
            )
            self.assertEqual(captured["cwd"], str(tmp_path.resolve()))


if __name__ == "__main__":
    unittest.main()
