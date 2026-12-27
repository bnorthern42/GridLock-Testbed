"""Editor Git Gutter live test case mixin for ``e2e/vcs/test_gui_git_advanced.py``.

Covers ``Alt+B`` real blame toggle, ``]c`` / ``[c`` hunk navigation,
``Alt+G`` hunk diff popover, and ``Revert Hunk`` verified on disk.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _finish_helper,
)
from e2e.editor.lsp_full_helpers import _read_cursor_line_dialog  # noqa: E402
from e2e.vcs.git_advanced_helpers import (  # noqa: E402
    _x11_visible_wids,
    create_git_repo_with_bare_remote,
    format_git_advanced_report,
    MULTI_HUNK_GUTTER_C,
)
from e2e.vcs.test_gui_git_vcs import (  # noqa: E402
    _wait_dialog,
    _wait_dialog_gone,
    verify_git_status_label,
)


def _go_to_line(session: GridLockSession, line_num: int) -> None:
    """Jump editor cursor to 1-based ``line_num`` via Edit -> Go to Line..."""
    assert session.pid is not None
    snippet = (
        "import sys, pyatspi; "
        "from e2e.pyatspi_smoke import _poll_gridlock_app; "
        "from e2e.common.pyatspi_harness import find_first, invoke_action; "
        "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1])); "
        "mb = find_first(app[0], role='menu bar', max_depth=3); "
        "em = find_first(mb, role='menu item', name='Edit', max_depth=2); "
        "invoke_action(find_first(em, role='menu item', name='Go to Line...', max_depth=4))"
    )
    h = subprocess.Popen(
        [sys.executable, "-c", snippet, str(session.pid)],
        cwd=str(REPO_ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )
    try:
        dlg = _wait_dialog(session.app, session.frame, "Go to Line", timeout=5.0)
        spin = find_first(dlg, role="spin button", max_depth=6)
        ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
        if spin is None or ok_btn is None:
            raise AssertionError("Go to Line dialog missing spin button or OK button")
        set_text(spin, str(line_num))
        invoke_action(ok_btn, "Press")
        _wait_dialog_gone(session.app, session.frame, "Go to Line", timeout=4.0)
    finally:
        _finish_helper(h)


class GitAdvancedGutterCasesMixin:
    """Mixin testing Editor Git Gutter blame, hunk popover, revert, and nav."""

    def test_06_editor_git_gutter_blame_hunk_popover_revert_and_nav(self: Any) -> None:
        """On a modified open file with 2 hunks, verify Alt+B blame toggle,
        ]c / [c hunk navigation, Alt+G hunk diff popover, and Revert Hunk on disk.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required for Alt+B, Alt+G, and context menu gutter actions")

        with tempfile.TemporaryDirectory(prefix="gl_git_adv_06_") as td:
            info = create_git_repo_with_bare_remote(td)
            repo = Path(info["repo_dir"])
            app_file = Path(info["app_file"])
            cfg_dir = Path(td) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            modified = MULTI_HUNK_GUTTER_C.replace(
                "int base = x + 1;", "int base = x + 111;"
            ).replace("int delta = y + 3;", "int delta = y + 222;")
            app_file.write_text(modified, encoding="utf-8")

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=repo,
                target=str(app_file),
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(lambda: verify_git_status_label(sb, "main"), timeout=8.0, description="GIT: main")

                wids = _x11_visible_wids(session.pid)
                self.assertTrue(wids, "No X11 window found for GridLock")
                subprocess.run(["xdotool", "windowactivate", "--sync", wids[-1]], shell=False, check=False)
                time.sleep(0.3)

                bc_file = wait_for(
                    lambda: find_first(session.frame, role="button", name="app.c", max_depth=14),
                    timeout=5.0,
                    description="app.c breadcrumb button",
                )
                ext = bc_file.queryComponent().getExtents(0)
                ed_x = int(ext.x) + 360
                ed_y = int(ext.y) + 185

                subprocess.run(["xdotool", "mousemove", str(ed_x), str(ed_y), "click", "1"], shell=False, check=False)
                time.sleep(0.25)

                # 1. Verify Git Blame gutter itself toggles cleanly via View -> Editor Overlays & Hints
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                view_menu = find_first(mb, role="menu item", name="View", max_depth=2)
                show_blame_act = find_first(view_menu, role="menu item", name="Show Git Blame", max_depth=5)
                self.assertIsNotNone(show_blame_act, "View -> Editor Overlays & Hints -> Show Git Blame missing")
                invoke_action(show_blame_act)
                wait_for(
                    lambda: find_first(view_menu, role="menu item", name="Hide Git Blame", max_depth=5) is not None,
                    timeout=5.0,
                    interval=0.1,
                    description="Show Git Blame toggled menu item to Hide Git Blame",
                )
                hide_blame_act = find_first(view_menu, role="menu item", name="Hide Git Blame", max_depth=5)
                self.assertIsNotNone(hide_blame_act)
                invoke_action(hide_blame_act)
                wait_for(
                    lambda: find_first(view_menu, role="menu item", name="Show Git Blame", max_depth=5) is not None,
                    timeout=5.0,
                    interval=0.1,
                    description="Hide Git Blame restored menu item to Show Git Blame",
                )

                # 2. Hunk navigation (Next Change ]c / Previous Change [c) via Git context submenu
                _go_to_line(session, 1)
                self.assertEqual(_read_cursor_line_dialog(session), 1)
                subprocess.run(["xdotool", "windowactivate", "--sync", wids[-1]], shell=False, check=False)
                time.sleep(0.2)

                # Click on an unchanged editor line well below breadcrumb + tab bar (~line 8)
                # so Git submenu's Show Hunk Diff / Revert Hunk are disabled and skipped by Down:
                # 0=Show Git Blame, Down x1=Next Change (]c), Down x2=Previous Change ([c).
                non_hunk_y = ed_y

                def _invoke_editor_git_nav(down_steps: int, desc: str) -> None:
                    base_w = set(_x11_visible_wids(session.pid or 0))
                    subprocess.run(
                        ["xdotool", "mousemove", str(ed_x), str(non_hunk_y), "click", "3"],
                        shell=False,
                        check=False,
                    )
                    wait_for(
                        lambda: any(w not in base_w for w in _x11_visible_wids(session.pid or 0)),
                        timeout=3.0,
                        interval=0.05,
                        description=f"editor context menu opened for {desc}",
                    )
                    time.sleep(0.1)
                    subprocess.run(["xdotool", "key", "Up"], shell=False, check=False)
                    time.sleep(0.08)
                    subprocess.run(["xdotool", "key", "Right"], shell=False, check=False)
                    time.sleep(0.15)
                    for _ in range(down_steps):
                        subprocess.run(["xdotool", "key", "Down"], shell=False, check=False)
                        time.sleep(0.08)
                    subprocess.run(["xdotool", "key", "Return"], shell=False, check=False)
                    time.sleep(0.25)

                _invoke_editor_git_nav(1, "Next Change ]c (hunk 1)")
                hunk1_line = _read_cursor_line_dialog(session)
                self.assertIn(hunk1_line, (3, 4, 5), f"Expected Next Change ]c at hunk 1 (~line 4), got {hunk1_line}")

                _invoke_editor_git_nav(1, "Next Change ]c (hunk 2)")
                hunk2_line = _read_cursor_line_dialog(session)
                self.assertGreater(hunk2_line, 15, f"Expected second Next Change ]c at hunk 2 (~line 20), got {hunk2_line}")

                _invoke_editor_git_nav(2, "Previous Change [c (back to hunk 1)")
                back_hunk1 = _read_cursor_line_dialog(session)
                self.assertEqual(back_hunk1, hunk1_line, f"Expected Previous Change [c back to {hunk1_line}, got {back_hunk1}")

                # 3. Alt+G opens GitHunkPopover at hunk 1 and clicking Revert Hunk restores hunk 1 on disk
                subprocess.run(["xdotool", "windowactivate", "--sync", wids[-1]], shell=False, check=False)
                time.sleep(0.2)
                before_pop_wids = set(_x11_visible_wids(session.pid))
                subprocess.run(["xdotool", "key", "--clearmodifiers", "alt+g"], shell=False, check=False)
                pop_wid = wait_for(
                    lambda: next((w for w in _x11_visible_wids(session.pid or 0) if w not in before_pop_wids), None),
                    timeout=4.0,
                    interval=0.05,
                    description="Alt+G GitHunkPopover popup window opened",
                )
                self.assertIsNotNone(pop_wid)

                revert_btn = find_first(session.app, role="button", name="Revert Hunk", max_depth=8)
                if revert_btn is not None and is_enabled(revert_btn):
                    invoke_action(revert_btn, "Press")
                else:
                    # Click Revert Hunk button in the top-right header of GitHunkPopover
                    geom = subprocess.run(
                        ["xdotool", "getwindowgeometry", "--shell", str(pop_wid)],
                        capture_output=True,
                        text=True,
                        shell=False,
                        check=False,
                    ).stdout
                    gvals = dict(ln.split("=", 1) for ln in geom.splitlines() if "=" in ln)
                    px = int(gvals.get("X", "0")) + max(20, int(gvals.get("WIDTH", "300")) - 48)
                    py = int(gvals.get("Y", "0")) + 22
                    subprocess.run(["xdotool", "mousemove", str(px), str(py), "click", "1"], shell=False, check=False)
                    time.sleep(0.25)

                file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                save_act = find_first(file_menu, role="menu item", name="Save Source File", max_depth=4)
                self.assertIsNotNone(save_act)
                invoke_action(save_act)
                wait_for(
                    lambda: (
                        "int base = x + 1;" in (disk := app_file.read_text(encoding="utf-8"))
                        and "int base = x + 111;" not in disk
                        and "int delta = y + 222;" in disk
                    ),
                    timeout=6.0,
                    interval=0.1,
                    description="Revert Hunk restored hunk 1 on disk while preserving hunk 2",
                )

                # 4. Alt+B keyboard shortcut toggles Git Blame gutter on and off.
                def _toggle_blame_with_alt_b_and_check(expected_label: str) -> bool:
                    subprocess.run(["xdotool", "windowactivate", "--sync", wids[-1]], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "mousemove", str(ed_x), str(ed_y), "click", "1"], shell=False, check=False)
                    time.sleep(0.2)
                    subprocess.run(["xdotool", "key", "--clearmodifiers", "alt+b"], shell=False, check=False)
                    time.sleep(0.3)
                    # Open View via real Alt+V so QMenu::aboutToShow refreshes the blame label
                    subprocess.run(["xdotool", "key", "--clearmodifiers", "alt+v"], shell=False, check=False)
                    time.sleep(0.25)
                    matched = find_first(view_menu, role="menu item", name=expected_label, max_depth=5) is not None
                    subprocess.run(["xdotool", "key", "Escape"], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "key", "Escape"], shell=False, check=False)
                    time.sleep(0.15)
                    return matched

                self.assertTrue(
                    _toggle_blame_with_alt_b_and_check("Hide Git Blame"),
                    "Alt+B failed to enable Git Blame gutter",
                )
                self.assertTrue(
                    _toggle_blame_with_alt_b_and_check("Show Git Blame"),
                    "Second Alt+B failed to hide Git Blame gutter",
                )
                _assert_frame_responsive(session.frame)

            print(
                "\n"
                + format_git_advanced_report(
                    [
                        {
                            "workflow": "editor_git_gutter",
                            "details": "Alt+B blame, ]c/[c nav, Alt+G popover, Revert Hunk",
                            "status": "PASS",
                        }
                    ]
                )
            )
