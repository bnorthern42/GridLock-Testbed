"""Live AT-SPI2 mixin tests for Command Palette static & Lua plugin commands.

Mixed into ``TestGuiSearchAndPaletteLive`` in
``e2e/editor/test_gui_search_and_palette.py`` (T-048).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.all_dialogs_helpers import _is_showing  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    set_text,
    wait_for,
)
from e2e.config.sessions_resilience_helpers import (  # noqa: E402
    _assert_frame_responsive,
    find_visible_dialog,
)
from e2e.editor.search_palette_helpers import write_lua_palette_probe_init  # noqa: E402
from e2e.plugins.test_gui_plugin_abi_and_lockfile import discover_native_plugins  # noqa: E402
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


def _read_status_bar_texts(frame: Any) -> list[str]:
    """Read all non-empty labels from the main window status bar."""
    sb = find_first(frame, role="status bar", max_depth=3)
    if sb is None:
        return []
    return [
        _safe_node_name(n).strip()
        for n in find_all(sb, max_depth=3)
        if _safe_node_name(n).strip()
    ]


def _run_palette_command(sess: GridLockSession, query: str) -> None:
    """Open View -> Command Palette..., filter for ``query``, and activate it."""
    mb = find_first(sess.frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    view_menu = find_first(mb, role="menu item", name="View", max_depth=2)
    if view_menu is None:
        raise AssertionError("View menu not found")
    cp_item = find_first(
        view_menu, role="menu item", name="Command Palette...", max_depth=4
    )
    if cp_item is None:
        raise AssertionError("View -> Command Palette... not found")
    invoke_action(cp_item)

    dlg = wait_for(
        lambda: next(
            (
                w
                for w in _safe_children(sess.app)
                if _safe_node_role(w).lower() == "dialog"
                and _safe_node_name(w) == "Search Everywhere"
            ),
            None,
        ),
        timeout=5.0,
        interval=0.1,
        description=f"Command Palette dialog for {query!r}",
    )
    fedit = next(
        (
            t
            for t in find_all(dlg, role="text", max_depth=6)
            if len(_safe_children(t)) <= 1
        ),
        None,
    )
    plist = find_first(dlg, role="list", max_depth=6)
    if fedit is None or plist is None:
        raise AssertionError("Command Palette input or list missing")

    set_text(fedit, query)
    wait_for(
        lambda: any(
            query.lower() in _safe_node_name(it).lower()
            for it in find_all(plist, role="list item", max_depth=2)
        ),
        timeout=5.0,
        interval=0.1,
        description=f"Command Palette matched {query!r}",
    )
    fedit.queryComponent().grabFocus()
    time.sleep(0.08)
    if shutil.which("xdotool"):
        subprocess.run(["xdotool", "key", "Return"], check=False)
    else:
        first_item = next(
            (
                it
                for it in find_all(plist, role="list item", max_depth=2)
                if query.lower() in _safe_node_name(it).lower()
            ),
            None,
        )
        if first_item is None:
            raise AssertionError(f"Matched item for {query!r} vanished")
        invoke_action(first_item)
    time.sleep(0.25)


class SearchPaletteExtraCasesMixin:
    """Mixin adding Create Event Point, Git Grep, and Lua Command Palette tests."""

    def test_05_palette_create_event_point_and_git_grep_repository(
        self: Any,
    ) -> None:
        """Invoke Debug: Create Event Point... and Git: Grep Repository via
        Command Palette and assert their real UI surfaces open cleanly.
        """
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl-pal-cmds-") as td:
                root = Path(td).resolve()
                cfg = root / "cfg"
                ws = root / "ws"
                cfg.mkdir()
                ws.mkdir()
                (ws / "probe.c").write_text(
                    "int e2e_git_grep_token(void) { return 42; }\n",
                    encoding="utf-8",
                )
                if shutil.which("git"):
                    subprocess.run(
                        ["git", "init", "-q"], cwd=ws, check=False, timeout=10
                    )
                    subprocess.run(
                        ["git", "config", "user.email", "qa@example.com"],
                        cwd=ws,
                        check=False,
                        timeout=10,
                    )
                    subprocess.run(
                        ["git", "config", "user.name", "GridLock QA"],
                        cwd=ws,
                        check=False,
                        timeout=10,
                    )
                    subprocess.run(
                        ["git", "add", "probe.c"],
                        cwd=ws,
                        check=False,
                        timeout=10,
                    )
                    subprocess.run(
                        ["git", "commit", "-q", "-m", "init"],
                        cwd=ws,
                        check=False,
                        timeout=10,
                    )

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _assert_frame_responsive(sess.frame)

                    # 1. Debug: Create Event Point... -> opens dialog, dismiss via Cancel.
                    _run_palette_command(sess, "Debug: Create Event Point...")
                    ev_dlg = wait_for(
                        lambda: find_visible_dialog(
                            sess.app, sess.frame, title_contains="Event Point"
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Create Event Point dialog opened from palette",
                    )
                    cancel_btn = find_first(
                        ev_dlg, role="push button", name="Cancel", max_depth=8
                    ) or find_first(
                        ev_dlg, role="button", name="Cancel", max_depth=8
                    )
                    self.assertIsNotNone(
                        cancel_btn, "Create Event Point dialog missing Cancel"
                    )
                    invoke_action(cancel_btn)
                    wait_for(
                        lambda: find_visible_dialog(
                            sess.app, sess.frame, title_contains="Event Point"
                        )
                        is None,
                        timeout=5.0,
                        interval=0.1,
                        description="Create Event Point dialog dismissed cleanly",
                    )

                    # 2. Git: Grep Repository -> opens Git dock to Branches/Grep.
                    _run_palette_command(sess, "Git: Grep Repository")
                    wait_for(
                        lambda: any(
                            (
                                "grep" in _safe_node_name(n).lower()
                                or "branches" in _safe_node_name(n).lower()
                            )
                            and _is_showing(n)
                            for n in find_all(
                                sess.frame, role="page tab", max_depth=12
                            )
                            + find_all(sess.frame, role="button", max_depth=12)
                            + find_all(
                                sess.frame, role="push button", max_depth=12
                            )
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="Git: Grep Repository opened Git grep UI",
                    )
                    _assert_frame_responsive(sess.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_06_palette_executes_disposable_lua_plugin_command(
        self: Any,
    ) -> None:
        """Register a disposable Lua plugin command and execute it via Command
        Palette, asserting its observable status-bar side effect.
        """
        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None
        # Avoid .resolve() before .parents[1] because bazel-bin/gridlock is a
        # symlink into ~/.cache/bazel; preserve the sibling Gridlock repo root.
        gridlock_root = Path(gridlock_bin).parent.parent
        discovered = discover_native_plugins(gridlock_root)
        lua_so = discovered.get("libgridlock_lua.so")
        if lua_so is None or not Path(lua_so).is_file():
            sibling_root = REPO_ROOT.parent / "Gridlock"
            if sibling_root.is_dir():
                gridlock_root = sibling_root
                lua_so = discover_native_plugins(sibling_root).get(
                    "libgridlock_lua.so"
                )
        if lua_so is None or not Path(lua_so).is_file():
            self.skipTest(
                f"libgridlock_lua.so not built under {gridlock_root} "
                "(required for Lua plugin Command Palette test)"
            )

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl-pal-lua-") as td:
                root = Path(td).resolve()
                cfg = root / "cfg"
                ws = root / "ws"
                plugins_dir = cfg / "plugins"
                plugins_dir.mkdir(parents=True, exist_ok=True)
                ws.mkdir(parents=True, exist_ok=True)
                (ws / "main.c").write_text(
                    "int main(void) { return 0; }\n", encoding="utf-8"
                )

                dst_so = plugins_dir / Path(lua_so).name
                shutil.copy2(lua_so, dst_so)
                dst_so.chmod(0o755)
                write_lua_palette_probe_init(
                    cfg,
                    command_id="e2e.palette.lua_probe",
                    command_title="E2E Palette Lua Probe",
                    status_token="LUA_PALETTE_OK",
                )

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _assert_frame_responsive(sess.frame)
                    # Allow Lua plugin runtime to finish loading init.lua.
                    time.sleep(0.8)
                    _run_palette_command(sess, "E2E Palette Lua Probe")
                    wait_for(
                        lambda: any(
                            "LUA_PALETTE_OK" in t
                            for t in _read_status_bar_texts(sess.frame)
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="Lua plugin command emitted LUA_PALETTE_OK",
                    )
                    _assert_frame_responsive(sess.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa
