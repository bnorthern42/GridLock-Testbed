"""Live pyatspi GUI edge-case tests for GridLock (invalid inputs, rapid switching,
dual-window PID isolation).
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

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
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_app_pid,
    _safe_node_name,
    resolve_gridlock_bin,
)


PERSPECTIVE_SEQUENCE: tuple[str, ...] = ("DEBUG", "BINARY", "SOURCE")


def _norm_ws(text: str) -> str:
    return " ".join(text.split())


def check_rapid_perspective_cycle(
    frame: Any,
    *,
    timeout: float = 3.0,
) -> list[str]:
    """Cycle SOURCE -> DEBUG -> BINARY -> SOURCE via Press and verify final state."""
    toolbar = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if toolbar is None:
        raise AssertionError("Main Toolbar not found for rapid perspective cycle")

    buttons: dict[str, Any] = {}
    missing: list[str] = []
    for name in ("SOURCE", "DEBUG", "BINARY"):
        btn = find_first(toolbar, role="check box", name=name, max_depth=2)
        if btn is None:
            missing.append(name)
        else:
            buttons[name] = btn
    if missing:
        raise AssertionError(f"Main Toolbar missing perspective buttons: {', '.join(missing)}")

    completed: list[str] = []
    for target in PERSPECTIVE_SEQUENCE:
        btn = buttons[target]
        invoke_action(btn, "Press")
        wait_for(
            lambda b=btn: is_checked(b),
            timeout=timeout,
            interval=0.05,
            description=f"perspective '{target}' active",
        )
        completed.append(target)

    if not is_checked(buttons["SOURCE"]):
        raise AssertionError("Expected SOURCE perspective to be active after rapid cycle")
    return completed


def verify_dual_session_isolation(session_a: Any, session_b: Any) -> None:
    """Assert two concurrent GridLockSession instances have distinct, matching
    AT-SPI2 PIDs.
    """
    pid_a = getattr(session_a, "pid", None)
    pid_b = getattr(session_b, "pid", None)
    if not pid_a or not pid_b:
        raise AssertionError(f"Both sessions must expose valid PIDs (got pid_a={pid_a!r}, pid_b={pid_b!r})")
    if pid_a == pid_b:
        raise AssertionError(f"Concurrent sessions collided on identical PID {pid_a}")

    for label, sess, expected_pid in (("session_a", session_a, pid_a), ("session_b", session_b, pid_b)):
        app_pid = _safe_app_pid(getattr(sess, "app", None))
        if app_pid != expected_pid:
            raise AssertionError(
                f"{label} app PID mismatch: expected {expected_pid}, got {app_pid}"
            )
        frame = getattr(sess, "frame", None)
        if frame is None:
            raise AssertionError(f"{label} is missing main frame")
        frame_pid = _safe_app_pid(frame)
        if frame_pid is not None and frame_pid > 0 and frame_pid != expected_pid:
            raise AssertionError(
                f"{label} frame PID mismatch: expected {expected_pid}, got {frame_pid}"
            )


def _find_bottom_tab_strip(frame: Any) -> tuple[Any, dict[str, Any]]:
    candidates: list[tuple[int, Any, list[Any]]] = []
    for tl in find_all(frame, role="page tab list", max_depth=6):
        tabs = find_all(tl, role="page tab", max_depth=2)
        if tabs:
            candidates.append((len(tabs), tl, tabs))
    if not candidates:
        raise AssertionError("Bottom panel tab list not found")
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, tab_list, raw_tabs = candidates[0]
    tabs_by_name = {_norm_ws(_safe_node_name(t)): t for t in raw_tabs if _safe_node_name(t)}
    return tab_list, tabs_by_name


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
class TestGuiEdgeCasesLive(unittest.TestCase):
    """Live AT-SPI2 edge-case tests: invalid inputs, rapid switching, and
    dual-window PID isolation.
    """

    session: GridLockSession
    _cfg_tmp: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls._cfg_tmp = tempfile.TemporaryDirectory(prefix="gridlock-edge-cfg-")
        cls.session = GridLockSession(
            gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
            workspace=REPO_ROOT,
            extra_args=["--config-dir", cls._cfg_tmp.name],
            timeout=15.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        )
        try:
            cls.session.__enter__()
        except Exception:
            cls._cfg_tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            if hasattr(cls, "session"):
                cls.session.__exit__(None, None, None)
        finally:
            if hasattr(cls, "_cfg_tmp"):
                cls._cfg_tmp.cleanup()

    def _assert_session_responsive(self, sess: GridLockSession) -> None:
        toolbar = find_first(sess.frame, role="tool bar", name="Main Toolbar", max_depth=3)
        self.assertIsNotNone(toolbar, "Main Toolbar missing; window may have crashed or hung")
        src_btn = find_first(toolbar, role="check box", name="SOURCE", max_depth=2)
        self.assertIsNotNone(src_btn)
        self.assertTrue(is_enabled(src_btn))

    def test_01_empty_and_invalid_inputs_do_not_crash(self) -> None:
        # 1. Empty Watch expression submitted via + Watch
        watch_panel = find_first(self.session.frame, role="panel", name="Watch", max_depth=3)
        self.assertIsNotNone(watch_panel)
        watch_edit = find_first(watch_panel, role="text", name="Watch expression", max_depth=6)
        add_watch_btn = find_first(watch_panel, role="button", name="+ Watch", max_depth=6)
        self.assertIsNotNone(watch_edit)
        self.assertIsNotNone(add_watch_btn)
        set_text(watch_edit, "")
        invoke_action(add_watch_btn, "Press")
        self._assert_session_responsive(self.session)

        # 2. Invalid/nonexistent Function breakpoint symbol submitted via + Add
        bp_panel = find_first(self.session.frame, role="panel", name="Breakpoints", max_depth=3)
        self.assertIsNotNone(bp_panel)
        bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
        add_bp_btn = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
        self.assertIsNotNone(bp_edit)
        self.assertIsNotNone(add_bp_btn)
        set_text(bp_edit, "__nonexistent_gridlock_symbol_999__")
        invoke_action(add_bp_btn, "Press")
        set_text(bp_edit, "")
        self._assert_session_responsive(self.session)

        # 3. Invalid address/symbol in Go to Address or Symbol (activate BINARY
        # so seek bar is visible)
        toolbar = find_first(self.session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
        self.assertIsNotNone(toolbar)
        binary_btn = find_first(toolbar, role="check box", name="BINARY", max_depth=2)
        source_btn = find_first(toolbar, role="check box", name="SOURCE", max_depth=2)
        seek_edit = find_first(toolbar, role="text", name="Go to Address or Symbol", max_depth=2)
        self.assertIsNotNone(binary_btn)
        self.assertIsNotNone(source_btn)
        self.assertIsNotNone(seek_edit)

        invoke_action(binary_btn, "Press")
        wait_for(lambda: is_checked(binary_btn), timeout=3.0, interval=0.05, description="BINARY active")
        set_text(seek_edit, "0xdeadbeef_invalid")
        set_text(seek_edit, "")
        invoke_action(source_btn, "Press")
        wait_for(lambda: is_checked(source_btn), timeout=3.0, interval=0.05, description="SOURCE restored")
        self._assert_session_responsive(self.session)

    def test_02_rapid_mode_and_tab_switching(self) -> None:
        cycled = check_rapid_perspective_cycle(self.session.frame, timeout=3.0)
        self.assertEqual(cycled, list(PERSPECTIVE_SEQUENCE))

        tab_list, tabs = _find_bottom_tab_strip(self.session.frame)

        def _is_selected(tab_node: Any, name: str) -> bool:
            if "selected" in get_state_names(tab_node):
                return True
            return _norm_ws(_safe_node_name(tab_list)) == name

        for tab_name in ("Build", "GDB Console", "Memory View", "Terminal", "Find in Files"):
            self.assertIn(tab_name, tabs)
            node = tabs[tab_name]

            def _select(n=node, nm=tab_name) -> bool:
                if _is_selected(n, nm):
                    return True
                invoke_action(n, "Press")
                return _is_selected(n, nm)

            wait_for(_select, timeout=3.0, interval=0.1, description=f"tab '{tab_name}' selected")

        self.assertTrue(_is_selected(tabs["Find in Files"], "Find in Files"))
        self._assert_session_responsive(self.session)

    def test_03_concurrent_dual_window_pid_isolation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-edge-b-cfg-") as cfg_b:
            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=REPO_ROOT,
                extra_args=["--config-dir", cfg_b],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session_b:
                verify_dual_session_isolation(self.session, session_b)
                self._assert_session_responsive(session_b)

        # After session_b exits cleanly, session_a must remain alive and
        # responsive
        self._assert_session_responsive(self.session)


if __name__ == "__main__":
    unittest.main()
