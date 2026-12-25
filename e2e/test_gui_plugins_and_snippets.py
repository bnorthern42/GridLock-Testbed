"""Live pyatspi GUI tests for GridLock Lua init.lua reload, plugins, and snippets UI."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)

VALID_INIT_LUA = """-- GridLock E2E isolated init.lua fixture
local gridlock_e2e_ok = true
if gridlock_e2e_ok then
  local _version_tag = "e2e-valid"
end
"""

MALFORMED_INIT_LUA = "this is not valid lua {{{\n"

SAMPLE_SNIPPETS_TOML = """[[snippets]]
trigger = "gle2e"
name = "GridLock E2E Sample Snippet"
language = "c"
body = "printf(\\"e2e=%d\\\\n\\", ${1:0});"
"""

SAMPLE_SOURCE_C = """#include <stdio.h>

int main(void) {
    printf("gridlock snippet e2e\\n");
    return 0;
}
"""


def create_temp_lua_workspace(tmp_dir: str | Path, *, valid: bool = True) -> dict[str, Path]:
    """Create an isolated config_dir (with init.lua) and workspace_dir (with snippets.toml + sample.c)."""
    root = Path(tmp_dir).resolve()
    config_dir = root / "config"
    workspace_dir = root / "workspace"
    gl_dir = workspace_dir / ".gridlock"
    config_dir.mkdir(parents=True, exist_ok=True)
    gl_dir.mkdir(parents=True, exist_ok=True)

    init_lua = config_dir / "init.lua"
    init_lua.write_text(VALID_INIT_LUA if valid else MALFORMED_INIT_LUA, encoding="utf-8")

    snippets_toml = gl_dir / "snippets.toml"
    if not snippets_toml.exists():
        snippets_toml.write_text(SAMPLE_SNIPPETS_TOML, encoding="utf-8")

    source_file = workspace_dir / "sample.c"
    if not source_file.exists():
        source_file.write_text(SAMPLE_SOURCE_C, encoding="utf-8")

    return {
        "root": root,
        "config_dir": config_dir,
        "workspace_dir": workspace_dir,
        "init_lua": init_lua,
        "snippets_toml": snippets_toml,
        "source_file": source_file,
    }


def verify_plugin_reports_accessible(panel: Any) -> dict[str, Any]:
    """Verify the Plugin Reports dock panel exposes its header label, Pop Out, and Close controls."""
    if panel is None:
        raise AssertionError("Plugin Reports dock panel is None")

    lbl = find_first(panel, role="label", name="PLUGIN REPORTS", max_depth=4)
    pop_out = find_first(panel, role="button", name="Pop Out Plugin Reports", max_depth=4)
    close_btn = find_first(panel, role="button", name="Close PLUGIN REPORTS", max_depth=4)

    missing: list[str] = []
    if lbl is None:
        missing.append("PLUGIN REPORTS label")
    if pop_out is None:
        missing.append("Pop Out Plugin Reports button")
    if close_btn is None:
        missing.append("Close PLUGIN REPORTS button")
    if missing:
        raise AssertionError(f"Plugin Reports dock missing controls: {', '.join(missing)}")

    if not is_enabled(pop_out) or not is_enabled(close_btn):
        raise AssertionError("Plugin Reports Pop Out / Close buttons must be enabled")

    return {"label": lbl, "pop_out": pop_out, "close": close_btn}


def detect_hot_reload_banner(status_bar: Any) -> Any | None:
    """Return the Hot-Reload Now button in status_bar if present, never touching Restart GridLock Now."""
    if status_bar is None:
        return None
    return find_first(status_bar, role="button", name="Hot-Reload Now", max_depth=5)


def verify_snippet_in_toml(toml_text: str, trigger: str) -> bool:
    """Return True when trigger appears as a persisted snippet entry in snippets.toml text."""
    trig = str(trigger or "").strip()
    if not trig:
        return False
    return f'"{trig}"' in str(toml_text or "") or f"'{trig}'" in str(toml_text or "")


def verify_snippet_expansion_result(file_text: str, expected_snippet_body: str) -> bool:
    """Return True when expected_snippet_body appears in the expanded editor/file text."""
    needle = str(expected_snippet_body or "").strip()
    return bool(needle) and needle in str(file_text or "")


def _trigger_modal_menu_subprocess(target_pid: int, menu_name: str, item_name: str) -> subprocess.Popen[str]:
    snippet = (
        "import sys, pyatspi; "
        "from e2e.pyatspi_smoke import _poll_gridlock_app; "
        "from e2e.pyatspi_harness import find_first, invoke_action; "
        "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1])); "
        "mb = find_first(app[0], role='menu bar', max_depth=3); "
        "m = find_first(mb, role='menu item', name=sys.argv[2], max_depth=2); "
        "it = find_first(m, role='menu item', name=sys.argv[3], max_depth=4); "
        "invoke_action(it)"
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), menu_name, item_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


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
class TestGuiPluginsAndSnippetsLive(unittest.TestCase):
    """Live AT-SPI2 tests for isolated Lua init.lua reload, plugins dock, and snippets UI."""

    def test_01_lua_init_reload_plugins_dock_and_malformed_resilience(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-lua-e2e-") as tmp:
            ws = create_temp_lua_workspace(tmp, valid=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws["workspace_dir"],
                extra_args=["--config-dir", str(ws["config_dir"])],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb)
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2)
                self.assertIsNotNone(tools_menu)

                reload_lua = find_first(tools_menu, role="menu item", name="Reload init.lua", max_depth=4)
                plugins_sub = find_first(tools_menu, role="menu item", name="Plugins", max_depth=4)
                self.assertIsNotNone(reload_lua, "Tools -> Reload init.lua not found")
                self.assertIsNotNone(plugins_sub, "Tools -> Plugins submenu not found")

                # 1. Reload valid init.lua
                invoke_action(reload_lua)
                time.sleep(0.25)

                # 2. Verify Plugin Reports dock
                pr_panel = find_first(session.frame, role="panel", name="Plugin Reports", max_depth=3)
                verify_plugin_reports_accessible(pr_panel)

                # 3. Check optional Hot-Reload Now banner (never click Restart GridLock Now)
                sb = find_first(session.frame, role="status bar", max_depth=3)
                hot_btn = detect_hot_reload_banner(sb)
                if hot_btn is not None and "showing" in get_state_names(hot_btn) and is_enabled(hot_btn):
                    invoke_action(hot_btn)
                    time.sleep(0.25)

                # 4. Write malformed Lua, reload, and verify GridLock does not crash or freeze
                create_temp_lua_workspace(tmp, valid=False)
                invoke_action(reload_lua)
                time.sleep(0.35)
                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, "Main Toolbar missing after malformed init.lua reload")
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

                # 5. Restore valid Lua and reload again
                create_temp_lua_workspace(tmp, valid=True)
                invoke_action(reload_lua)
                time.sleep(0.25)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

    def test_02_preferences_snippets_ui_accessible_and_dismissable(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-snip-e2e-") as tmp:
            ws = create_temp_lua_workspace(tmp, valid=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws["workspace_dir"],
                extra_args=["--config-dir", str(ws["config_dir"])],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                assert session.pid is not None
                helper = _trigger_modal_menu_subprocess(session.pid, "Edit", "Preferences...")
                try:
                    dlg = wait_for(
                        lambda: next(
                            (
                                w
                                for w in _safe_children(session.app)
                                if _safe_node_role(w).lower() == "dialog"
                                and "Preferences" in _safe_node_name(w)
                            ),
                            None,
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="Preferences dialog",
                    )
                    cat_tree = find_first(dlg, role="tree", name="Preferences categories", max_depth=6)
                    self.assertIsNotNone(cat_tree, "Preferences categories tree not found")
                    cat_cells = [
                        _safe_node_name(c) for c in find_all(cat_tree, role="table cell", max_depth=4)
                    ]
                    self.assertTrue(
                        any("Snippets" in c for c in cat_cells),
                        f"Expected 'Snippets' category in Preferences (seen: {cat_cells[:15]})",
                    )

                    # Dismiss Preferences cleanly via Cancel button
                    cancel_btn = find_first(dlg, role="button", name="Cancel", max_depth=8)
                    self.assertIsNotNone(cancel_btn, "Preferences Cancel button not found")
                    invoke_action(cancel_btn)
                    wait_for(
                        lambda: all(
                            "Preferences" not in _safe_node_name(w)
                            for w in _safe_children(session.app)
                            if _safe_node_role(w).lower() == "dialog"
                        ),
                        timeout=4.0,
                        interval=0.1,
                        description="Preferences dialog dismissed",
                    )
                finally:
                    try:
                        helper.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        helper.kill()
                        helper.wait(timeout=2.0)

                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

    def test_03_create_save_expand_and_delete_snippet_end_to_end(self) -> None:
        """Create a snippet in Preferences -> Snippets, save it, expand it in a temp editor file, then delete it."""
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to select Preferences -> Snippets and type/expand trigger in editor")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.test_gui_chrome_and_menus import _find_x11_window_id
        from e2e.test_gui_treesitter_polyglot import _open_file_in_editor

        trigger = "gle2ex"
        snippet_body = "int e2e_expanded_var = 4242;"
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-snip-e2e-full-") as tmp:
                ws = create_temp_lua_workspace(tmp, valid=True)
                gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

                def _open_snippets_prefs(session: GridLockSession) -> tuple[Any, subprocess.Popen[str]]:
                    assert session.pid is not None
                    helper = _trigger_modal_menu_subprocess(session.pid, "Edit", "Preferences...")
                    dlg = wait_for(
                        lambda: next(
                            (
                                w
                                for w in _safe_children(session.app)
                                if _safe_node_role(w).lower() == "dialog" and "Preferences" in _safe_node_name(w)
                            ),
                            None,
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="Preferences dialog",
                    )
                    cat_tree = find_first(dlg, role="tree", name="Preferences categories", max_depth=6)
                    self.assertIsNotNone(cat_tree, "Preferences categories tree missing")
                    snip_cell = next(
                        (c for c in find_all(cat_tree, role="table cell", max_depth=4) if "Snippets" in _safe_node_name(c)),
                        None,
                    )
                    self.assertIsNotNone(snip_cell, "Snippets category item missing")
                    cbb = snip_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    tbb = cat_tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    cx = int(cbb.x + min(40, max(10, cbb.width // 2)))
                    cy = int(max(tbb.y + 8, cbb.y + cbb.height // 2))
                    subprocess.run(["xdotool", "mousemove", str(cx), str(cy), "click", "1"], check=False)
                    wait_for(
                        lambda: (
                            b
                            if (b := find_first(dlg, role="button", name="+ New Snippet", max_depth=12)) is not None
                            and "showing" in get_state_names(b)
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Snippets page (+ New Snippet button) showing",
                    )
                    return dlg, helper

                def _close_prefs(session: GridLockSession, dlg: Any, helper: subprocess.Popen[str], btn_name: str = "OK") -> None:
                    try:
                        btn = find_first(dlg, role="button", name=btn_name, max_depth=8) or find_first(
                            dlg, role="button", name="Cancel", max_depth=8
                        )
                        if btn is not None and is_enabled(btn):
                            invoke_action(btn, "Press")
                        wait_for(
                            lambda: all(
                                "Preferences" not in _safe_node_name(w)
                                for w in _safe_children(session.app)
                                if _safe_node_role(w).lower() == "dialog"
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="Preferences closed",
                        )
                    finally:
                        try:
                            helper.wait(timeout=3.0)
                        except subprocess.TimeoutExpired:
                            helper.kill()
                            helper.wait(timeout=2.0)

                def _read_all_snippets_toml() -> str:
                    parts: list[str] = []
                    for candidate in (ws["config_dir"] / "snippets.toml", ws["snippets_toml"]):
                        if candidate.is_file():
                            parts.append(candidate.read_text(encoding="utf-8", errors="replace"))
                    return "\n".join(parts)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws["workspace_dir"],
                    extra_args=["--config-dir", str(ws["config_dir"])],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    # 1. Create and save custom snippet in Preferences -> Snippets
                    dlg, helper = _open_snippets_prefs(session)
                    try:
                        new_btn = find_first(dlg, role="button", name="+ New Snippet", max_depth=12)
                        save_btn = find_first(dlg, role="button", name="Save Trigger & Snippet", max_depth=12)
                        self.assertIsNotNone(new_btn)
                        self.assertIsNotNone(save_btn)
                        invoke_action(new_btn, "Press")
                        time.sleep(0.15)

                        # Showing editable text inputs on the right pane:
                        # [0] search filter (left), [1] Name, [2] Trigger Prefix, [3] Version, [4] Description, [5] Body (multi-line)
                        showing_edits = [
                            e
                            for e in find_all(dlg, role="text", max_depth=12)
                            if "showing" in get_state_names(e)
                            and "editable" in get_state_names(e)
                            and "read-only" not in get_state_names(e)
                        ]
                        single_edits = [e for e in showing_edits if "multi-line" not in get_state_names(e)]
                        multi_edits = [e for e in showing_edits if "multi-line" in get_state_names(e)]
                        self.assertGreaterEqual(len(single_edits), 3, f"Expected >= 3 single-line snippet edits, got {len(single_edits)}")
                        self.assertGreaterEqual(len(multi_edits), 1, "Expected editable multi-line snippet body input")

                        set_text(single_edits[1], "E2E Custom Macro")
                        set_text(single_edits[2], trigger)
                        set_text(multi_edits[0], snippet_body)
                        invoke_action(save_btn, "Press")
                        time.sleep(0.3)
                    finally:
                        _close_prefs(session, dlg, helper, btn_name="OK")

                    # Confirm snippet persisted to snippets.toml
                    wait_for(
                        lambda: verify_snippet_in_toml(_read_all_snippets_toml(), trigger),
                        timeout=4.0,
                        interval=0.1,
                        description=f"Snippet trigger '{trigger}' persisted to snippets.toml",
                    )

                    # 2. Open sample.c, type trigger, expand snippet via Ctrl+Space -> Return, save, and verify on disk!
                    _open_file_in_editor(session, ws["source_file"], timeout=8.0)
                    wid = _find_x11_window_id(session.pid or 0)
                    if wid:
                        subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
                        time.sleep(0.15)

                    # Click inside the central editor viewport (center of main window) and insert on a fresh line inside main
                    fbb = session.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    ex = int(fbb.x + fbb.width // 2)
                    ey = int(fbb.y + fbb.height // 3)
                    subprocess.run(["xdotool", "mousemove", str(ex), str(ey), "click", "1"], check=False)
                    time.sleep(0.15)
                    # Navigate to line 4 (inside main) -> end of line -> new line -> type trigger -> Ctrl+Space -> Return
                    subprocess.run(["xdotool", "key", "ctrl+Home"], check=False)
                    time.sleep(0.08)
                    subprocess.run(["xdotool", "key", "Down", "Down", "Down", "End", "Return"], check=False)
                    time.sleep(0.1)
                    subprocess.run(["xdotool", "type", "--delay", "25", trigger], check=False)
                    time.sleep(0.2)
                    subprocess.run(["xdotool", "key", "ctrl+space"], check=False)
                    time.sleep(0.35)
                    subprocess.run(["xdotool", "key", "Return"], check=False)
                    time.sleep(0.25)

                    # Save file via File -> Save (or Ctrl+S) and assert expanded snippet body is on disk!
                    subprocess.run(["xdotool", "key", "ctrl+s"], check=False)
                    wait_for(
                        lambda: verify_snippet_expansion_result(
                            ws["source_file"].read_text(encoding="utf-8", errors="replace"),
                            snippet_body,
                        ),
                        timeout=6.0,
                        interval=0.15,
                        description=f"Expanded snippet body '{snippet_body}' saved into sample.c",
                    )

                    # 3. Re-open Preferences -> Snippets, filter for trigger, click Delete, and verify removal
                    dlg2, helper2 = _open_snippets_prefs(session)
                    try:
                        search_edits = [
                            e
                            for e in find_all(dlg2, role="text", max_depth=12)
                            if "showing" in get_state_names(e)
                            and "editable" in get_state_names(e)
                            and "multi-line" not in get_state_names(e)
                        ]
                        self.assertGreater(len(search_edits), 0)
                        set_text(search_edits[0], trigger)
                        time.sleep(0.25)
                        del_btn = find_first(dlg2, role="button", name="Delete", max_depth=12)
                        self.assertIsNotNone(del_btn, "Delete snippet button missing")
                        wait_for(lambda: is_enabled(del_btn), timeout=3.0, interval=0.05, description="Delete button enabled")
                        invoke_action(del_btn, "Press")
                        time.sleep(0.3)
                    finally:
                        _close_prefs(session, dlg2, helper2, btn_name="OK")

                    wait_for(
                        lambda: not verify_snippet_in_toml(_read_all_snippets_toml(), trigger),
                        timeout=4.0,
                        interval=0.1,
                        description=f"Snippet trigger '{trigger}' removed from snippets.toml after Delete",
                    )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa


if __name__ == "__main__":
    unittest.main()
