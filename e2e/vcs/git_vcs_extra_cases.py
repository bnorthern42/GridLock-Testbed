"""Additional live test case mixin for e2e/vcs/test_gui_git_vcs.py."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _capture_window_screenshot,
    _find_x11_window_id,
    _resize_x11_window,
    detect_capture_and_ocr_tools,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    audit_active_tab_layout,
    collect_showing_panel_controls,
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)
from e2e.vcs.git_vcs_helpers import (  # noqa: E402
    _click_changes_row,
    _find_git_tab_list,
    _get_selected_changes_filepath,
    _read_text_node,
    _select_git_tab,
    create_temp_git_repo,
    format_git_layout_matrix_table,
    verify_refresh_preserves_selection_and_diff,
)


class GitVcsExtraCasesMixin:
    """Additional live test cases mixed into TestGuiGitVcsLive."""

    def test_03_changes_refresh_preserves_selection_and_staged_diff(self) -> None:
        """Verify Prompt 619: Changes keeps non-zero filePath selection and diff
        preview across Refresh.
        """
        with tempfile.TemporaryDirectory(prefix="gridlock-git-refresh-") as tmp:
            info = create_temp_git_repo(tmp)
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=info["repo_dir"],
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                assert session.pid is not None
                wid = _find_x11_window_id(session.pid)
                if wid:
                    _resize_x11_window(wid, 1920, 1080)
                    time.sleep(0.3)

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                vcs_menu = find_first(mb, role="menu item", name="VCS", max_depth=2)
                open_changes = find_first(vcs_menu, role="menu item", name="Open Changes & Hunks", max_depth=4)
                self.assertIsNotNone(open_changes)
                invoke_action(open_changes)

                changes_tab = _select_git_tab(session.frame, "Changes")
                files_tbl = wait_for(
                    lambda: find_first(changes_tab, name="Git changed files table", max_depth=14),
                    timeout=6.0,
                    description="Git changed files table",
                )
                wait_for(
                    lambda: files_tbl.queryTable().nRows >= 3,
                    timeout=6.0,
                    description="Git changed files table populated with >= 3 rows",
                )

                refresh_btn = find_first(changes_tab, name="Refresh Git working tree status", max_depth=14)
                unstaged_btn = find_first(changes_tab, name="Show unstaged working tree diff", max_depth=14)
                staged_btn = find_first(changes_tab, name="Show staged index diff", max_depth=14)
                diff_preview = find_first(changes_tab, role="text", name="Diff hunk preview", max_depth=14)
                self.assertIsNotNone(refresh_btn)
                self.assertIsNotNone(unstaged_btn)
                self.assertIsNotNone(staged_btn)
                self.assertIsNotNone(diff_preview)

                # 1. Select non-zero modified row (multi_hunk.c) -> verify
                # unstaged diff -> Refresh -> verify preserved
                row_idx = _click_changes_row(files_tbl, "multi_hunk.c")
                self.assertGreaterEqual(row_idx, 1, f"Expected non-zero row for multi_hunk.c, got row {row_idx}")
                invoke_action(unstaged_btn, "Press")
                wait_for(
                    lambda: "a + 101" in _read_text_node(diff_preview),
                    timeout=6.0,
                    description="Unstaged diff preview for multi_hunk.c",
                )
                before_path = _get_selected_changes_filepath(files_tbl)
                self.assertIn("multi_hunk.c", before_path)

                invoke_action(refresh_btn)
                time.sleep(0.7)
                after_path = _get_selected_changes_filepath(files_tbl)
                after_diff = wait_for(
                    lambda: txt if "a + 101" in (txt := _read_text_node(diff_preview)) else None,
                    timeout=6.0,
                    description="Unstaged diff preserved after Refresh",
                )
                verify_refresh_preserves_selection_and_diff(before_path, after_path, after_diff, "a + 101")

                # 2. Select staged_sample.c -> switch to Staged Diff -> Refresh
                # -> verify selection + staged diff kept
                _click_changes_row(files_tbl, "staged_sample.c")
                invoke_action(staged_btn, "Press")
                wait_for(
                    lambda: "return 777;" in _read_text_node(diff_preview),
                    timeout=6.0,
                    description="Staged diff preview for staged_sample.c",
                )
                staged_before = _get_selected_changes_filepath(files_tbl)
                self.assertIn("staged_sample.c", staged_before)

                invoke_action(refresh_btn)
                time.sleep(0.7)
                staged_after = _get_selected_changes_filepath(files_tbl)
                staged_diff_after = wait_for(
                    lambda: txt if "return 777;" in (txt := _read_text_node(diff_preview)) else None,
                    timeout=6.0,
                    description="Staged diff preserved after Refresh",
                )
                verify_refresh_preserves_selection_and_diff(
                    staged_before, staged_after, staged_diff_after, "return 777;"
                )

    def test_04_docked_layout_overlap_and_clipping_matrix(self) -> None:
        """Audit docked Git split tabs at 1920x1080 and 1280x720 for overlap,
        clipping, and squished panes.
        """
        resolutions: tuple[tuple[int, int], ...] = ((1920, 1080), (1280, 720))
        artifacts_root = Path(
            os.environ.get("GRIDLOCK_ARTIFACTS_DIR", str(REPO_ROOT / "qa_results" / "artifacts"))
        )
        run_art_dir = artifacts_root / f"git_dock_layout_{int(time.time())}"
        run_art_dir.mkdir(parents=True, exist_ok=True)
        tools = detect_capture_and_ocr_tools()

        # Primary panes to check for multi-row usability when docked
        primary_pane_specs: dict[str, tuple[tuple[str, int], ...]] = {
            "Changes": (("Git changed files table", 48), ("Diff hunk preview", 48)),
            "Stashes": (("Git stashes table", 48),),
            "Graph": (("Multi-lane Git commit graph table", 60), ("Commit unified diff viewer", 48)),
            "Reflog": (("Git reflog table", 48),),
            "Bisect": (("Git bisect log and output", 48),),
            "Branches": (("Git branches table", 48),),
            "Worktrees": (("Git worktrees table", 48),),
            "Notes": (("Git note message editor", 48),),
        }

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if not use_xcb:
            self.skipTest(
                "X11 resize requires DISPLAY and xdotool for docked Git layout matrix; refusing un-resized fallback"
            )
        os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
          with tempfile.TemporaryDirectory(prefix="gridlock-git-layout-") as tmp:
            info = create_temp_git_repo(tmp)
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=info["repo_dir"],
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=run_art_dir,
            ) as session:
                assert session.pid is not None
                wid = None
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline:
                    wid = _find_x11_window_id(session.pid)
                    if wid:
                        break
                    time.sleep(0.15)
                if not wid:
                    self.fail(
                        f"Unable to resolve X11 window ID for PID {session.pid} in docked Git layout matrix; "
                        "refusing to audit un-resized frame"
                    )
                init_ext = session.frame.queryComponent().getExtents(0)
                init_size = (int(init_ext.width), int(init_ext.height))

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                vcs_menu = find_first(mb, role="menu item", name="VCS", max_depth=2)
                invoke_action(find_first(vcs_menu, role="menu item", name="Open Git Dock", max_depth=4))
                tab_list = _find_git_tab_list(session.frame)
                tab_names = [_safe_node_name(t).strip() for t in find_all(tab_list, role="page tab", max_depth=2)]

                matrix_rows: list[dict[str, Any]] = []
                detailed_records: list[dict[str, Any]] = []
                failures: list[str] = []

                try:
                    for target_w, target_h in resolutions:
                        res_label = f"{target_w}x{target_h}"
                        _resize_x11_window(wid, target_w, target_h)
                        time.sleep(0.45)

                        for tab_name in tab_names:
                            tab_panel = _select_git_tab(session.frame, tab_name)
                            panel_rect, controls = collect_showing_panel_controls(tab_panel, max_depth=16)

                            panes_data: list[dict[str, Any]] = []
                            for pane_name, min_h in primary_pane_specs.get(tab_name, ()):
                                node = find_first(tab_panel, name=pane_name, max_depth=16)
                                if node is None:
                                    panes_data.append(
                                        {
                                            "name": pane_name,
                                            "rect": (0, 0, 0, 0),
                                            "visible": False,
                                            "showing": False,
                                            "min_height": min_h,
                                        }
                                    )
                                else:
                                    st = get_state_names(node)
                                    ext = node.queryComponent().getExtents(0)
                                    panes_data.append(
                                        {
                                            "name": pane_name,
                                            "rect": (int(ext.x), int(ext.y), int(ext.width), int(ext.height)),
                                            "visible": "visible" in st,
                                            "showing": "showing" in st,
                                            "min_height": min_h,
                                        }
                                    )

                            audit = audit_active_tab_layout(
                                panel_rect,
                                controls,
                                primary_panes=panes_data,
                                overlap_tolerance_px=2,
                                min_width=12,
                                min_height=14,
                                clip_tolerance_px=2,
                            )

                            pane_summary = ", ".join(
                                f"{p['name']}={p['rect'][3]}px({p['status']})" for p in audit["primary_panes"]
                            ) or "-"
                            row = {
                                "resolution": res_label,
                                "tab": tab_name,
                                "overlaps": len(audit["overlaps"]),
                                "clipped": len(audit["clipped"]),
                                "primary_pane_heights": pane_summary,
                                "status": audit["status"],
                            }
                            matrix_rows.append(row)

                            screenshot_path = None
                            if audit["status"] != "OK":
                                slug = re.sub(r"[^a-z0-9]+", "_", f"{res_label}_{tab_name}".lower()).strip("_")
                                png = run_art_dir / f"fail_{slug}.png"
                                ok_cap, _ = _capture_window_screenshot(
                                    png,
                                    wid=wid,
                                    tools=tools,
                                )
                                if ok_cap:
                                    screenshot_path = str(png)
                                failures.append(
                                    f"[{res_label} | {tab_name}] status={audit['status']} "
                                    f"overlaps={audit['overlaps'][:3]} clipped={audit['clipped'][:3]} "
                                    f"panes={audit['primary_panes']} screenshot={screenshot_path}"
                                )

                            detailed_records.append(
                                {
                                    **row,
                                    "audit": audit,
                                    "screenshot": screenshot_path,
                                }
                            )
                finally:
                    if wid and init_size[0] > 0 and init_size[1] > 0:
                        _resize_x11_window(wid, init_size[0], init_size[1])

                matrix_path = run_art_dir / "git_dock_layout_matrix.json"
                matrix_path.write_text(
                    json.dumps(
                        {
                            "artifact_path": str(matrix_path),
                            "rows": matrix_rows,
                            "details": detailed_records,
                        },
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                print(f"\nGit Dock Layout Matrix ({matrix_path}):\n" + format_git_layout_matrix_table(matrix_rows))

                self.assertEqual(
                    failures,
                    [],
                    "Docked Git layout audit detected overlap/clipping/squished regressions:\n"
                    + "\n".join(failures),
                )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa
