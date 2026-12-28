"""Project Explorer hidden-files, file-color highlight, and build-file checks (T-052).

Mixed into ``TestGuiExplorerAndEditorSafetyLive`` in
``e2e/editor/test_gui_explorer_and_editor_safety.py``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from e2e.chrome.test_gui_resolutions_and_ocr import _find_x11_window_id
from e2e.common.pyatspi_harness import (
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    wait_for,
)
from e2e.debugger.hpc_tools_helpers import (
    _dismiss_dialog,
    _find_visible_dialogs,
)
from e2e.editor.explorer_safety_helpers import (
    _find_explorer_tree,
    _find_tree_entry_node,
    _right_click_menu_select_index,
    _window_relative_coords,
    _xdo,
)
from e2e.pyatspi_smoke import _safe_node_name, _safe_node_role

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent


def parse_highlighted_files_json(json_path: Path) -> dict[str, str]:
    """Read ``.gridlock/highlighted_files.json`` into a ``{rel_path: hex}`` map.

    Args:
        json_path: Path to ``<workspace>/.gridlock/highlighted_files.json``.

    Returns:
        Dictionary mapping normalized relative paths to lowercase ``#rrggbb``
        hex strings, or empty dict if file is missing or malformed.
    """
    if not json_path.is_file():
        return {}
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        # Malformed or partial JSON write; treat as empty for polling.
        return {}
    colors = data.get("colors") if isinstance(data, dict) else None
    if not isinstance(colors, dict):
        return {}
    return {
        str(k): str(v).strip().lower()
        for k, v in colors.items()
        if isinstance(k, str) and isinstance(v, str)
    }


def parse_build_file_has_source(content: str, relative_source_path: str) -> bool:
    """Return True when ``relative_source_path`` is registered in build file text.

    Args:
        content: Text of ``CMakeLists.txt`` or ``meson.build``.
        relative_source_path: Relative path such as ``'new_kernel.c'``.

    Returns:
        True if the source path appears inside the build file text.
    """
    clean = (relative_source_path or "").strip()
    return bool(clean) and (clean in (content or ""))


def _right_click_node_keys(
    session: GridLockSession, wid: str | None, node: Any, keys: tuple[str, ...]
) -> None:
    """Open Explorer context menu via window-relative right-click and send keys."""
    import pyatspi  # type: ignore[import-not-found]

    bb = node.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    abs_x = int(bb.x + max(10, bb.width // 2))
    abs_y = int(bb.y + max(4, bb.height // 2))
    rx, ry = _window_relative_coords(session.frame, abs_x, abs_y)
    if wid:
        _xdo("windowactivate", wid)
        time.sleep(0.08)
        _xdo("mousemove", "--window", wid, str(rx), str(ry))
    else:
        _xdo("mousemove", "--sync", str(abs_x), str(abs_y))
    time.sleep(0.06)
    _xdo("click", "1")
    time.sleep(0.08)
    _xdo("click", "3")
    time.sleep(0.25)
    for k in keys:
        _xdo("key", k)
        time.sleep(0.2 if k == "Right" else 0.08)
    time.sleep(0.25)


class ExplorerVisibilityColorCasesMixin:
    """Project Explorer visibility, file-color highlight, and build-file cases."""

    def test_09_explorer_hidden_files_toggle_and_file_color_highlights(self) -> None:
        """Toggle Show Hidden Files and set/clear per-file Highlight Color."""
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required for Project Explorer context-menu tests")

        with tempfile.TemporaryDirectory(prefix="gl_exp_vis_col_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir()
            cfg.mkdir()

            visible_file = ws / "visible_main.c"
            hidden_file = ws / ".hidden_probe.txt"
            visible_file.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            hidden_file.write_text("secret hidden probe\n", encoding="utf-8")

            # Enable opt-in per-project FileColorHighlightService in isolated cfg.
            (cfg / "debugger.conf").write_text(
                "[appearance]\nfile_color_highlight=true\n",
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=ws,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as s:
                wid = _find_x11_window_id(s.pid or 0)
                tree = _find_explorer_tree(s.frame)
                vis_node = wait_for(
                    lambda: _find_tree_entry_node(tree, "visible_main.c"),
                    timeout=5.0,
                    interval=0.1,
                    description="visible_main.c in Project Explorer",
                )
                self.assertIsNotNone(vis_node)
                self.assertIsNone(
                    _find_tree_entry_node(tree, ".hidden_probe.txt"),
                    "Hidden dotfile should not appear when show_hidden_files=false",
                )

                # 1. Toggle Show Hidden Files ON (last context menu item: Up -> Return).
                _right_click_node_keys(s, wid, vis_node, ("Up", "Return"))
                wait_for(
                    lambda: _find_tree_entry_node(
                        _find_explorer_tree(s.frame), ".hidden_probe.txt"
                    )
                    is not None,
                    timeout=5.0,
                    interval=0.1,
                    description=".hidden_probe.txt visible after Show Hidden Files ON",
                )
                cfg_toml = cfg / "config.toml"
                wait_for(
                    lambda: cfg_toml.is_file()
                    and "show_hidden_files = true" in cfg_toml.read_text(encoding="utf-8"),
                    timeout=4.0,
                    interval=0.1,
                    description="show_hidden_files = true persisted in config.toml",
                )

                # 2. Toggle Show Hidden Files OFF -> dotfile disappears.
                vis_node = _find_tree_entry_node(
                    _find_explorer_tree(s.frame), "visible_main.c"
                )
                self.assertIsNotNone(vis_node)
                _right_click_node_keys(s, wid, vis_node, ("Up", "Return"))
                wait_for(
                    lambda: _find_tree_entry_node(
                        _find_explorer_tree(s.frame), ".hidden_probe.txt"
                    )
                    is None,
                    timeout=5.0,
                    interval=0.1,
                    description=".hidden_probe.txt hidden after Show Hidden Files OFF",
                )

                # 3. Set per-file Highlight Color preset and assert BOTH disk
                #    persistence (<ws>/.gridlock/highlighted_files.json, e1674fcc)
                #    and Manage Highlight Colors dialog reflection.
                hl_json = ws / ".gridlock" / "highlighted_files.json"
                preset_hexes = {"#3b82f6", "#14b8a6", "#10b981", "#f59e0b"}

                def _read_manage_highlight_cells() -> list[str]:
                    node = _find_tree_entry_node(
                        _find_explorer_tree(s.frame), "visible_main.c"
                    )
                    self.assertIsNotNone(node)
                    _right_click_node_keys(
                        s, wid, node, ("Up", "Up", "Right", "Up", "Return")
                    )
                    dlg = wait_for(
                        lambda: next(
                            (
                                d
                                for d in _find_visible_dialogs(s.app, s.frame)
                                if "highlight colors" in _safe_node_name(d).lower()
                            ),
                            None,
                        ),
                        timeout=4.0,
                        interval=0.1,
                        description="Manage Highlight Colors dialog",
                    )
                    cells = [
                        _safe_node_name(c).strip()
                        for c in find_all(dlg, role="table cell", max_depth=8)
                        if _safe_node_name(c).strip()
                    ]
                    _dismiss_dialog(s.app, s.frame, dlg)
                    return cells

                vis_node = _find_tree_entry_node(
                    _find_explorer_tree(s.frame), "visible_main.c"
                )
                self.assertIsNotNone(vis_node)
                _right_click_node_keys(
                    s, wid, vis_node, ("Up", "Up", "Right", "Down", "Return")
                )
                persisted = wait_for(
                    lambda: (
                        m
                        if (m := parse_highlighted_files_json(hl_json)).get(
                            "visible_main.c"
                        )
                        in preset_hexes
                        else None
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="visible_main.c highlight color persisted to .gridlock/highlighted_files.json",
                )
                self.assertIn(persisted["visible_main.c"], preset_hexes)

                cells_after_set = _read_manage_highlight_cells()
                self.assertTrue(
                    any("visible_main.c" in c for c in cells_after_set),
                    f"Expected visible_main.c in Manage Highlight Colors, got: {cells_after_set}",
                )
                self.assertTrue(
                    any(c.lower() in preset_hexes for c in cells_after_set),
                    f"Expected preset hex color in Manage Highlight Colors, got: {cells_after_set}",
                )

                # 4. Clear Highlight Color and assert removal from both disk JSON and dialog.
                vis_node = _find_tree_entry_node(
                    _find_explorer_tree(s.frame), "visible_main.c"
                )
                self.assertIsNotNone(vis_node)
                _right_click_node_keys(
                    s, wid, vis_node, ("Up", "Up", "Right", "Up", "Up", "Return")
                )
                wait_for(
                    lambda: "visible_main.c" not in parse_highlighted_files_json(hl_json),
                    timeout=5.0,
                    interval=0.1,
                    description="visible_main.c cleared from .gridlock/highlighted_files.json",
                )
                cells_after_clear = _read_manage_highlight_cells()
                self.assertFalse(
                    any("visible_main.c" in c for c in cells_after_clear),
                    f"Expected visible_main.c cleared from Manage Highlight Colors, got: {cells_after_clear}",
                )

    def test_10_explorer_register_source_in_build_file(self) -> None:
        """Verify registerSourceInBuildFile() via inline-create prompt (CMakeLists.txt)
        and Explorer context menu (meson.build) (9c6a3b36).
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required for Project Explorer context-menu tests")

        # Subcase A: CMakeLists.txt via inline file creation prompt ("Register Source in Build File").
        with tempfile.TemporaryDirectory(prefix="gl_exp_regcmake_") as td:
            root = Path(td).resolve()
            ws, cfg = root / "ws", root / "cfg"
            ws.mkdir()
            cfg.mkdir()

            cmake_path = ws / "CMakeLists.txt"
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            cmake_path.write_text(
                "cmake_minimum_required(VERSION 3.20)\n"
                "project(reg_probe C)\n"
                "add_executable(reg_probe\n"
                "  main.c\n"
                ")\n",
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=ws,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as s:
                wid = _find_x11_window_id(s.pid or 0)
                tree = _find_explorer_tree(s.frame)
                wait_for(
                    lambda: _find_tree_entry_node(tree, "main.c"),
                    timeout=5.0,
                    interval=0.1,
                    description="main.c in CMake workspace Explorer",
                )

                # Create new_kernel.c via empty-area Explorer context menu (item 1).
                tree_ext = tree.queryComponent().getExtents(0)
                empty_x = int(tree_ext.x) + max(24, int(tree_ext.width) // 2)
                empty_y = int(tree_ext.y) + min(160, max(70, int(tree_ext.height) // 2))
                _right_click_menu_select_index(s, wid or "", empty_x, empty_y, 1)
                time.sleep(0.2)
                _xdo("key", "ctrl+a")
                time.sleep(0.06)
                _xdo("type", "--delay", "20", "new_kernel.c")
                time.sleep(0.1)
                _xdo("key", "Return")

                new_file = ws / "new_kernel.c"
                wait_for(
                    lambda: new_file.is_file(),
                    timeout=5.0,
                    interval=0.1,
                    description="new_kernel.c created on disk via Project Explorer",
                )

                # Accept the "Register Source in Build File" prompt ("Add").
                prompt_dlg = wait_for(
                    lambda: next(
                        (
                            d
                            for d in _find_visible_dialogs(s.app, s.frame)
                            if "register source" in _safe_node_name(d).lower()
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="Register Source in Build File prompt after inline create",
                )
                add_btn = find_first(
                    prompt_dlg, role="button", name="Add source file to build file", max_depth=8
                ) or find_first(prompt_dlg, role="button", name="Add", max_depth=8)
                self.assertIsNotNone(add_btn, "Add button missing on Register Source prompt")
                invoke_action(add_btn, "Press")

                wait_for(
                    lambda: parse_build_file_has_source(
                        cmake_path.read_text(encoding="utf-8"), "new_kernel.c"
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="new_kernel.c registered in CMakeLists.txt",
                )

        # Subcase B: meson.build via Project Explorer context menu ("Register in Build File").
        with tempfile.TemporaryDirectory(prefix="gl_exp_regmeson_") as td:
            root = Path(td).resolve()
            ws, cfg = root / "ws", root / "cfg"
            ws.mkdir()
            cfg.mkdir()

            meson_path = ws / "meson.build"
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            (ws / "meson_kernel.c").write_text("int meson_k(void) { return 7; }\n", encoding="utf-8")
            meson_path.write_text(
                "project('reg_probe', 'c')\n"
                "executable('reg_probe',\n"
                "  'main.c',\n"
                ")\n",
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=ws,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as s:
                wid = _find_x11_window_id(s.pid or 0)
                tree = _find_explorer_tree(s.frame)
                kernel_node = wait_for(
                    lambda: _find_tree_entry_node(tree, "meson_kernel.c"),
                    timeout=5.0,
                    interval=0.1,
                    description="meson_kernel.c in Meson workspace Explorer",
                )
                self.assertIsNotNone(kernel_node)

                # File context menu order: 1 Open, 2 Split Right, 3 Split Down,
                # 4 Register in Build File (single candidate -> immediate write).
                _right_click_node_keys(
                    s, wid, kernel_node, ("Down", "Down", "Down", "Down", "Return")
                )
                wait_for(
                    lambda: parse_build_file_has_source(
                        meson_path.read_text(encoding="utf-8"), "meson_kernel.c"
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="meson_kernel.c registered in meson.build via context menu",
                )
                self.assertIn("'meson_kernel.c'", meson_path.read_text(encoding="utf-8"))
