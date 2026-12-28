"""Offline unit tests for e2e/test_gui_sessions_and_resilience.py (no live display
required).
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    detect_child_orphans,
    find_visible_dialog,
    prepare_corrupt_config_toml_dir,
    prepare_corrupt_state_toml_dir,
    prepare_corrupt_workspace_settings_dir,
    validate_state_toml,
    verify_restored_session_docks,
    verify_session_file_created,
    walk_and_trigger_menu,
)


class _MockStateVal:
    def __init__(self, nick: str) -> None:
        self.value_nick = nick

    def __str__(self) -> str:
        return self.value_nick


class _MockStateSet:
    def __init__(self, states: list[str]) -> None:
        self._states = [_MockStateVal(s) for s in states]

    def getStates(self) -> list[_MockStateVal]:
        return list(self._states)


class _MockNode:
    def __init__(
        self,
        name: str,
        role: str,
        children: list[_MockNode] | None = None,
        states: list[str] | None = None,
    ) -> None:
        self.name = name
        self._role = role
        self._children = children or []
        self._states = _MockStateSet(states if states is not None else ["enabled"])

    def getRoleName(self) -> str:
        return self._role

    def getState(self) -> _MockStateSet:
        return self._states

    @property
    def childCount(self) -> int:
        return len(self._children)

    def getChildAtIndex(self, idx: int) -> _MockNode:
        return self._children[idx]

    def __len__(self) -> int:
        return len(self._children)

    def __getitem__(self, idx: int) -> _MockNode:
        return self._children[idx]


class TestGuiSessionsAndResilienceOffline(unittest.TestCase):
    """Covers corrupt config fixture setup, session file validation, and orphan
    PID diffing.
    """

    def test_prepare_corrupt_workspace_settings_dir_writes_malformed_gridlock_settings_toml(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-corrupt-ws-") as tmp:
            ws_dir = prepare_corrupt_workspace_settings_dir(Path(tmp) / "broken_ws")
            self.assertTrue(ws_dir.is_dir())
            settings_path = ws_dir / ".gridlock" / "settings.toml"
            self.assertTrue(settings_path.is_file())
            self.assertFalse((ws_dir / "settings.toml").exists())
            content = settings_path.read_text(encoding="utf-8")
            self.assertIn("[broken = {{{", content)

    def test_verify_session_file_created_checks_existence_and_non_empty(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-sess-chk-") as tmp:
            root = Path(tmp)
            missing = root / "missing.toml"
            empty = root / "empty.toml"
            valid = root / "valid.toml"

            empty.write_text("", encoding="utf-8")
            valid.write_text('[session]\nwatched = ["argc"]\n', encoding="utf-8")

            self.assertFalse(verify_session_file_created(missing))
            self.assertFalse(verify_session_file_created(empty))
            self.assertTrue(verify_session_file_created(valid))

    def test_detect_child_orphans_identifies_newly_leaked_pids(self) -> None:
        before = {101: "gdb", 202: "orted"}
        after_clean = {101: "gdb", 202: "orted"}
        after_leaked = {101: "gdb", 202: "orted", 303: "mpirun", 404: "prted"}

        self.assertEqual(detect_child_orphans(before, after_clean), [])
        leaked = detect_child_orphans(before, after_leaked)
        self.assertEqual(sorted(leaked), [(303, "mpirun"), (404, "prted")])

    def test_find_visible_dialog_filters_by_title_and_visibility(self) -> None:
        main_frame = _MockNode("GridLock", "frame", states=["enabled", "showing", "visible"])
        hidden_dlg = _MockNode("Save Session Snapshot", "dialog", states=["enabled"])
        other_dlg = _MockNode("Save Session", "dialog", states=["enabled", "showing", "visible"])
        snap_dlg = _MockNode("Save Session Snapshot", "dialog", states=["enabled", "showing", "visible"])
        app = _MockNode("gridlock", "application", [main_frame, hidden_dlg, other_dlg, snap_dlg])

        found = find_visible_dialog(app, main_frame, title_contains="Save Session Snapshot")
        self.assertIs(found, snap_dlg)
        self.assertIsNone(find_visible_dialog(app, main_frame, title_contains="Nonexistent Dialog"))

    def test_walk_and_trigger_menu_waits_for_lazy_submenu_population(self) -> None:
        invoked: list[str] = []
        leaf_item = _MockNode("Save Named Snapshot...", "menu item", states=["enabled", "showing"])

        def _make_action(label: str, on_do=None):
            class _Act:
                nActions = 1

                def getName(self, _i: int) -> str:
                    return "Click"

                def doAction(self, _i: int) -> bool:
                    invoked.append(label)
                    if on_do is not None:
                        on_do()
                    return True

            return _Act()

        leaf_item.queryAction = lambda: _make_action("Save Named Snapshot...")  # type: ignore[attr-defined]

        # Popup starts empty; Session Snapshots populates it lazily after being
        # triggered
        popup = _MockNode("", "popup menu", [])
        ss_item = _MockNode("Session Snapshots", "menu item", [popup])
        ss_calls = {"n": 0}

        def _populate_later() -> None:
            ss_calls["n"] += 1
            if leaf_item not in popup._children:
                popup._children.append(leaf_item)

        ss_item.queryAction = lambda: _make_action("Session Snapshots", _populate_later)  # type: ignore[attr-defined]

        file_popup = _MockNode("", "popup menu", [])
        file_item = _MockNode("File", "menu item", [file_popup])
        file_item.queryAction = lambda: _make_action(
            "File",
            lambda: file_popup._children.append(ss_item) if ss_item not in file_popup._children else None,
        )  # type: ignore[attr-defined]
        menu_bar = _MockNode("", "menu bar", [file_item])

        walk_and_trigger_menu(
            menu_bar,
            ("File", "Session Snapshots", "Save Named Snapshot..."),
            step_timeout=1.0,
            interval=0.01,
        )
        self.assertEqual(invoked, ["File", "Session Snapshots", "Save Named Snapshot..."])

    def test_walk_and_trigger_menu_raises_timeout_on_missing_submenu_item(self) -> None:
        file_item = _MockNode("File", "menu item", [])

        class _NoopAct:
            nActions = 1

            def getName(self, _i: int) -> str:
                return "Click"

            def doAction(self, _i: int) -> bool:
                return True

        file_item.queryAction = lambda: _NoopAct()  # type: ignore[attr-defined]
        menu_bar = _MockNode("", "menu bar", [file_item])

        with self.assertRaises(TimeoutError) as ctx:
            walk_and_trigger_menu(menu_bar, ("File", "Never Appears"), step_timeout=0.08, interval=0.01)
        self.assertIn("Never Appears", str(ctx.exception))

    def test_prepare_corrupt_config_toml_and_state_toml_dirs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-corrupt-toml-") as tmp:
            root = Path(tmp)
            cfg_dir = prepare_corrupt_config_toml_dir(root / "bad_config")
            config_toml = cfg_dir / "config.toml"
            self.assertTrue(config_toml.is_file())
            self.assertIn("broken", config_toml.read_text(encoding="utf-8").lower())

            state_cfg_dir = prepare_corrupt_state_toml_dir(root / "bad_state")
            state_toml = state_cfg_dir / "state" / "state.toml"
            self.assertTrue(state_toml.is_file())
            self.assertIn("corrupt", state_toml.read_text(encoding="utf-8").lower())

    def test_verify_restored_session_docks_checks_breakpoint_and_watch(self) -> None:
        ok, msg = verify_restored_session_docks(
            ["[fn] main", "All"],
            ["argc", "<not running>"],
            expected_bp="main",
            expected_watch="argc",
        )
        self.assertTrue(ok, msg)

        ok_no_bp, msg_no_bp = verify_restored_session_docks(
            [],
            ["argc"],
            expected_bp="main",
            expected_watch="argc",
        )
        self.assertFalse(ok_no_bp)
        self.assertIn("main", msg_no_bp)

        ok_no_watch, msg_no_watch = verify_restored_session_docks(
            ["[fn] main"],
            [],
            expected_bp="main",
            expected_watch="argc",
        )
        self.assertFalse(ok_no_watch)
        self.assertIn("argc", msg_no_watch)

    def test_validate_state_toml_checks_sessions_profiles_and_gutter(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-state-toml-") as tmp:
            state_path = Path(tmp) / "state.toml"
            state_path.write_text(
                'recent_sessions = ["/tmp/ws/.gridlock/sessions/e2e_snap.toml"]\n'
                'active_layout_profile = "e2e_custom_layout"\n'
                "user_gutter_width_px = 112\n"
                "\n"
                "[layout_profile_states]\n"
                'e2e_custom_layout = "AAAA/wAAAAD9AAAAAg=="\n',
                encoding="utf-8",
            )
            ok, errs, parsed = validate_state_toml(
                state_path,
                expected_active_profile="e2e_custom_layout",
                expected_session_substr="e2e_snap.toml",
            )
            self.assertTrue(ok, f"Unexpected errors: {errs}")
            self.assertEqual(parsed["user_gutter_width_px"], 112)

            state_path.write_text(
                'active_layout_profile = "source"\n',
                encoding="utf-8",
            )
            bad_ok, bad_errs, _ = validate_state_toml(
                state_path,
                expected_active_profile="e2e_custom_layout",
                expected_session_substr="e2e_snap.toml",
            )
            self.assertFalse(bad_ok)
            joined = "\n".join(bad_errs)
            self.assertIn("recent_sessions", joined)
            self.assertIn("active_layout_profile", joined)
            self.assertIn("layout_profile_states.e2e_custom_layout", joined)
            self.assertIn("user_gutter_width_px", joined)


if __name__ == "__main__":
    unittest.main()
