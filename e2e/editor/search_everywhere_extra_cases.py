"""Live AT-SPI2 mixin tests for Search Everywhere #rank, theme:, and @symbol.

Mixed into ``TestGuiSearchEverywhereLive`` in
``e2e/editor/test_gui_search_everywhere.py`` (T-048).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.config.sessions_resilience_helpers import (  # noqa: E402
    _assert_frame_responsive,
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.editor.search_palette_helpers import (  # noqa: E402
    is_focused_rank_hit,
    parse_cursor_line_from_status,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


def _read_status_bar_texts(frame: Any) -> list[str]:
    """Read all non-empty label texts from the main window status bar."""
    sb = find_first(frame, role="status bar", max_depth=3)
    if sb is None:
        return []
    return [
        _safe_node_name(n).strip()
        for n in find_all(sb, max_depth=3)
        if _safe_node_name(n).strip()
    ]


class SearchEverywhereExtraCasesMixin:
    """Mixin adding exact @symbol jump, theme:, and #rank switch tests."""

    def test_03_exact_symbol_line_jump_and_theme_solarized_switch(
        self: Any,
    ) -> None:
        """Assert @symbol jumps to exact definition line and theme:solarized
        switches the active workstation theme cleanly.
        """
        from e2e.editor.test_gui_search_everywhere import (
            _activate_selected_hit,
            _dismiss_search_everywhere,
            _open_toolbar_search_everywhere,
            classify_search_everywhere_hit,
            write_search_popup_config,
        )

        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gl-se-sym-theme-") as tmp:
            root = Path(tmp).resolve()
            cfg = root / "cfg"
            ws = root / "ws"
            ws.mkdir()
            write_search_popup_config(cfg, "large")

            # Put target symbol definition on exact line 12.
            lines = [
                "/* Line 1 header */",
                "static int pad_a(void) { return 1; }",
                "static int pad_b(void) { return 2; }",
                "static int pad_c(void) { return 3; }",
                "static int pad_d(void) { return 4; }",
                "static int pad_e(void) { return 5; }",
                "static int pad_f(void) { return 6; }",
                "static int pad_g(void) { return 7; }",
                "static int pad_h(void) { return 8; }",
                "static int pad_i(void) { return 9; }",
                "",
                "int exact_target_symbol_line12(int x) {",
                "    return x + 12;",
                "}",
                "int main(void) { return exact_target_symbol_line12(0); }",
            ]
            c_file = ws / "jump_target.c"
            c_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws,
                extra_args=["--config-dir", str(cfg), str(c_file)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = (
                    _find_x11_window_id(sess.pid)
                    if os.environ.get("DISPLAY")
                    else None
                )
                if wid:
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.25)

                # 1. Exact @symbol jump -> assert cursor lands on Ln 12.
                _dlg, fedit, plist, _esc = _open_toolbar_search_everywhere(
                    sess, wid
                )
                set_text(fedit, "@exact_target_symbol_line12")
                sym_idx = wait_for(
                    lambda: next(
                        (
                            i
                            for i, it in enumerate(
                                find_all(plist, role="list item", max_depth=2)
                            )
                            if classify_search_everywhere_hit(
                                _safe_node_name(it),
                                "symbol",
                                needle="exact_target_symbol_line12",
                            )
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="@exact_target_symbol_line12 hit",
                )
                _activate_selected_hit(sess, plist, sym_idx)
                time.sleep(0.25)
                # Verify cursor actually jumped to exact line 12 by inserting
                # a marker at the cursor and saving to disk.
                if shutil.which("xdotool"):
                    subprocess.run(
                        ["xdotool", "type", "--delay", "15", "/*AT12*/"],
                        check=False,
                    )
                    time.sleep(0.15)
                    mb = find_first(sess.frame, role="menu bar", max_depth=3)
                    fmenu = (
                        find_first(mb, role="menu item", name="File", max_depth=2)
                        if mb is not None
                        else None
                    )
                    save_act = (
                        find_first(
                            fmenu,
                            role="menu item",
                            name="Save Source File",
                            max_depth=5,
                        )
                        if fmenu is not None
                        else None
                    )
                    self.assertIsNotNone(save_act, "File -> Save Source File missing")
                    invoke_action(save_act)
                    wait_for(
                        lambda: "/*AT12*/" in c_file.read_text(encoding="utf-8"),
                        timeout=4.0,
                        interval=0.1,
                        description="/*AT12*/ marker saved to jump_target.c",
                    )
                    saved_lines = c_file.read_text(encoding="utf-8").splitlines()
                    self.assertGreaterEqual(len(saved_lines), 12)
                    self.assertIn(
                        "/*AT12*/",
                        saved_lines[11],
                        f"Expected @symbol jump on exact line 12, got line 12={saved_lines[11]!r}",
                    )
                    self.assertIn("exact_target_symbol_line12", saved_lines[11])
                else:
                    wait_for(
                        lambda: parse_cursor_line_from_status(
                            _read_status_bar_texts(sess.frame)
                        )
                        == 12,
                        timeout=5.0,
                        interval=0.1,
                        description="Cursor jumped to exact line 12 via @symbol",
                    )
                self._rows.append(
                    {
                        "scope": "Symbols",
                        "query": "@exact_target_symbol_line12",
                        "result": "cursor landed on exact Ln 12",
                        "status": "PASS",
                    }
                )

                # 2. theme:solarized -> switch active theme cleanly.
                _dlg, fedit, plist, _esc = _open_toolbar_search_everywhere(
                    sess, wid
                )
                set_text(fedit, "theme:solarized")
                theme_idx = wait_for(
                    lambda: next(
                        (
                            i
                            for i, it in enumerate(
                                find_all(plist, role="list item", max_depth=2)
                            )
                            if "solarized" in _safe_node_name(it).lower()
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="theme:solarized hit",
                )
                _activate_selected_hit(sess, plist, theme_idx)

                cfg_toml = cfg / "config.toml"
                wait_for(
                    lambda: cfg_toml.is_file()
                    and "solarized"
                    in str(
                        tomllib.loads(cfg_toml.read_text(encoding="utf-8"))
                        .get("appearance", {})
                        .get("theme", "")
                    ).lower(),
                    timeout=5.0,
                    interval=0.1,
                    description="[appearance] theme switched to solarized",
                )

                # Reopen theme:solarized and confirm the theme entry is listed.
                _dlg, fedit, plist, esc_btn = _open_toolbar_search_everywhere(
                    sess, wid
                )
                set_text(fedit, "theme:solarized")
                wait_for(
                    lambda: any(
                        "solarized" in _safe_node_name(it).lower()
                        for it in find_all(plist, role="list item", max_depth=2)
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="theme:solarized listed on reopen",
                )
                _dismiss_search_everywhere(sess, esc_btn, use_escape_key=False)
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "scope": "Themes",
                        "query": "theme:solarized",
                        "result": "switched active theme & persisted to config.toml",
                        "status": "PASS",
                    }
                )

    def test_04_search_everywhere_mpi_rank_switch_to_rank_1(self: Any) -> None:
        """During a paused 2-rank MPI session, query #1 and assert Rank 1 focus."""
        from e2e.debugger.test_gui_debugger_edge_cases import _wait_for_stopped
        from e2e.debugger.test_gui_hpc_execution import (
            _add_function_breakpoint,
            _stop_session_if_active,
        )
        from e2e.editor.test_gui_search_everywhere import (
            _activate_selected_hit,
            _dismiss_search_everywhere,
            _open_toolbar_search_everywhere,
            write_search_popup_config,
        )

        mpi_src = (REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo").resolve()
        if not mpi_src.is_file():
            self.skipTest(f"MPI fixture not built: {mpi_src}")
        if not shutil.which("mpirun") and not shutil.which("mpiexec"):
            self.skipTest("mpirun/mpiexec not installed for #1 rank switch test")
        if not shutil.which("gdb"):
            self.skipTest("gdb not installed for #1 rank switch test")

        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        with tempfile.TemporaryDirectory(prefix="gl-se-rank-") as tmp:
            root = Path(tmp).resolve()
            cfg = root / "cfg"
            ws = root / "ws"
            ws.mkdir()
            write_search_popup_config(cfg, "large")
            mpi_bin = ws / "hpc_c_mpi_halo"
            shutil.copy2(mpi_src, mpi_bin)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws,
                target=mpi_bin,
                extra_args=["--config-dir", str(cfg)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = (
                    _find_x11_window_id(sess.pid)
                    if os.environ.get("DISPLAY")
                    else None
                )
                if wid:
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.25)

                tb = find_first(
                    sess.frame, role="tool bar", name="Main Toolbar", max_depth=3
                )
                self.assertIsNotNone(tb, "Main Toolbar missing")
                spin = find_first(
                    tb, role="spin button", name="MPI Rank Count", max_depth=2
                )
                self.assertIsNotNone(spin, "MPI Rank Count spinbox missing")
                set_spin_value(spin, 2)

                try:
                    _add_function_breakpoint(sess.frame, "main")
                    run_btn = find_first(
                        tb, role="button", name="Run", max_depth=2
                    )
                    self.assertIsNotNone(run_btn, "Run button missing")
                    invoke_action(run_btn, "Press")
                    _wait_for_stopped(sess.frame, timeout=18.0)

                    # Query #1 in Search Everywhere and activate Rank 1.
                    _dlg, fedit, plist, _esc = _open_toolbar_search_everywhere(
                        sess, wid
                    )
                    set_text(fedit, "#1")
                    rank_idx = wait_for(
                        lambda: next(
                            (
                                i
                                for i, it in enumerate(
                                    find_all(
                                        plist, role="list item", max_depth=2
                                    )
                                )
                                if "rank 1" in _safe_node_name(it).lower()
                            ),
                            None,
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Search Everywhere #1 hit for Rank 1",
                    )
                    _activate_selected_hit(sess, plist, rank_idx)

                    # Verify Variables dock rank combo updates to Rank 1 after
                    # activating #1 in Search Everywhere.
                    vars_panel = find_first(
                        sess.frame, role="panel", name="Variables", max_depth=4
                    )
                    self.assertIsNotNone(vars_panel, "Variables dock missing")

                    def _vars_rank_combo_text() -> str:
                        for cb in find_all(
                            vars_panel, role="combo box", max_depth=6
                        ):
                            nm = _safe_node_name(cb).strip()
                            if "rank" in nm.lower():
                                return nm
                        return ""

                    wait_for(
                        lambda: "rank 1" in _vars_rank_combo_text().lower(),
                        timeout=6.0,
                        interval=0.1,
                        description=(
                            "Active rank switched to Rank 1 in Variables dock "
                            "after #1 Search Everywhere"
                        ),
                    )
                    _assert_frame_responsive(sess.frame)
                    self._rows.append(
                        {
                            "scope": "MPI Ranks",
                            "query": "#1",
                            "result": f"switched active focus to {_vars_rank_combo_text()}",
                            "status": "PASS",
                        }
                    )
                finally:
                    _stop_session_if_active(sess.frame)

        time.sleep(0.4)
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(
            leaked, [], f"Orphan debug/MPI processes leaked after #1 test: {leaked}"
        )
