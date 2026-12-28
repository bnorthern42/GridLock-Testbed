"""Live pyatspi GUI tests for GridLock Find in Files and Command Palette."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402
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
from e2e.editor.search_palette_extra_cases import (  # noqa: E402, F401
    SearchPaletteExtraCasesMixin,
)
from e2e.editor.search_palette_helpers import (  # noqa: E402, F401
    _activate_search_everywhere_window,
    _dismiss_dialog_node,
    _dismiss_extra_dialogs,
    _find_in_files_container,
    _find_showing_secondary_dialog,
    _is_bottom_tab_selected,
    _live_prereqs,
    _trigger_and_dismiss_menu_action,
    classify_palette_command,
    classify_tmp_safe_palette_command,
    CURATED_PALETTE_EXECUTIONS,
    DESTRUCTIVE_PATTERNS,
    DIALOG_ROLES,
    filter_palette_items,
    read_node_text,
    SAFE_NONMODAL_MENU_PATHS,
    submit_find_in_files_query,
    TMP_SAFE_PALETTE_PREFIXES,
    verify_search_results,
    verify_workspace_replacement,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiSearchAndPaletteLive(
    SearchPaletteExtraCasesMixin, unittest.TestCase
):
    """Live AT-SPI2 tests for Find in Files search and Command Palette coverage."""

    session: GridLockSession
    _cfg_tmp: tempfile.TemporaryDirectory[str]
    _prev_qpa: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._cfg_tmp = tempfile.TemporaryDirectory(prefix="gridlock-search-cfg-")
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
            if cls._prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa

    def test_01_find_in_files_literal_regex_and_no_match(self) -> None:
        fif = _find_in_files_container(self.session.frame)
        query_edit = fif["query_edit"]
        find_btn = fif["find_btn"]
        regex_chk = fif["regex"]
        tree = fif["tree"]

        self.assertIsNotNone(fif["match_case"])
        self.assertIsNotNone(fif["whole_word"])
        self.assertIsNotNone(regex_chk)

        # Restrict REPO_ROOT scan to *.c so accumulated qa_results/artifacts
        # JSON trees do not flood AT-SPI2 table-cell enumeration.
        all_edits = [
            e
            for e in find_all(fif["root"], role="text", max_depth=5)
            if "editable" in get_state_names(e)
        ]
        glob_edit = all_edits[2] if len(all_edits) >= 3 else None
        if glob_edit is not None:
            set_text(glob_edit, "*.c")

        # Ensure search filter toggles start unchecked so literal query is
        # deterministic
        for opt_label, opt_chk in (
            ("Match Case", fif["match_case"]),
            ("Match Whole Word", fif["whole_word"]),
            ("Use Regular Expression", regex_chk),
        ):
            if is_checked(opt_chk):
                invoke_action(opt_chk, "Press")
                wait_for(
                    lambda c=opt_chk: not is_checked(c),
                    timeout=2.0,
                    interval=0.05,
                    description=f"Find in Files '{opt_label}' unchecked",
                )

        # 1. Literal query: MPI_Init
        committed = submit_find_in_files_query(query_edit, find_btn, "MPI_Init")
        self.assertEqual(committed, "MPI_Init")
        literal_hits = wait_for(
            lambda: verify_search_results(tree, expect_matches=True),
            timeout=10.0,
            interval=0.15,
            description="Find in Files literal MPI_Init matches",
        )
        self.assertTrue(
            any("MPI_Init" in h or "mpi_halo" in h for h in literal_hits),
            f"Expected MPI_Init match in Find in Files results (sample: {literal_hits[:6]})",
        )

        # 2. Regex query: int\s+main
        invoke_action(regex_chk, "Press")
        wait_for(lambda: is_checked(regex_chk), timeout=2.0, interval=0.05, description="Regex toggle checked")
        try:
            committed_re = submit_find_in_files_query(query_edit, find_btn, r"int\s+main")
            self.assertEqual(committed_re, r"int\s+main")
            regex_hits = wait_for(
                lambda: verify_search_results(tree, expect_matches=True),
                timeout=10.0,
                interval=0.15,
                description="Find in Files regex int\\s+main matches",
            )
            self.assertGreater(len(regex_hits), 0)
        finally:
            if is_checked(regex_chk):
                invoke_action(regex_chk, "Press")
                wait_for(
                    lambda: not is_checked(regex_chk),
                    timeout=2.0,
                    interval=0.05,
                    description="Regex toggle restored",
                )

        # 3. No-match query (constructed dynamically so this test file never
        # self-matches)
        no_match_query = "__gl_absent_" + f"{os.getpid()}_" + "z9x8y7__"
        submit_find_in_files_query(query_edit, find_btn, no_match_query)
        wait_for(
            lambda: len(find_all(tree, role="table cell", max_depth=4)) == 0,
            timeout=8.0,
            interval=0.15,
            description="Find in Files zero matches",
        )
        verify_search_results(tree, expect_matches=False)

        # 4. Clear query
        set_text(query_edit, "")

    def test_02_command_palette_capture_filter_and_exercise_safe_commands(self) -> None:
        mb = find_first(self.session.frame, role="menu bar", max_depth=3)
        self.assertIsNotNone(mb)
        view_menu = find_first(mb, role="menu item", name="View", max_depth=2)
        cp_item = find_first(view_menu, role="menu item", name="Command Palette...", max_depth=4)
        self.assertIsNotNone(cp_item)

        invoke_action(cp_item)
        dlg = wait_for(
            lambda: next(
                (
                    w
                    for w in _safe_children(self.session.app)
                    if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Search Everywhere"
                ),
                None,
            ),
            timeout=5.0,
            interval=0.1,
            description="Command Palette (Search Everywhere) dialog",
        )

        filter_edit = next(
            (t for t in find_all(dlg, role="text", max_depth=6) if len(_safe_children(t)) <= 1),
            None,
        )
        palette_list = find_first(dlg, role="list", max_depth=6)
        esc_btn = find_first(dlg, role="button", name="ESC", max_depth=6)
        self.assertIsNotNone(filter_edit)
        self.assertIsNotNone(palette_list)
        self.assertIsNotNone(esc_btn)

        raw_items = find_all(palette_list, role="list item", max_depth=2)
        all_names = sorted(_safe_node_name(it) for it in raw_items if _safe_node_name(it))
        self.assertGreaterEqual(len(all_names), 50, f"Expected >= 50 palette commands, found {len(all_names)}")

        # Filter by 'Breakpoint' and verify narrowing
        expected_sub = filter_palette_items(all_names, "Breakpoint")
        self.assertGreater(len(expected_sub), 0)
        set_text(filter_edit, "Breakpoint")
        narrowed = wait_for(
            lambda: (
                names
                if 0 < len(names := [_safe_node_name(i) for i in find_all(palette_list, role="list item", max_depth=2)]) < len(all_names)
                else None
            ),
            timeout=4.0,
            interval=0.1,
            description="Command Palette filtered by Breakpoint",
        )
        self.assertIn("View: Breakpoints", narrowed)

        # Clear filter and wait for full list restoration
        set_text(filter_edit, "")
        wait_for(
            lambda: len(find_all(palette_list, role="list item", max_depth=2)) >= len(all_names),
            timeout=4.0,
            interval=0.1,
            description="Command Palette full list restored",
        )

        # Classify all discovered palette commands (safe vs destructive/skipped)
        current_items = find_all(palette_list, role="list item", max_depth=2)
        safe_palette: list[str] = []
        skipped_palette: list[tuple[str, str]] = []
        for item in current_items:
            cmd_name = _safe_node_name(item)
            is_safe, reason = classify_palette_command(cmd_name)
            if is_safe:
                safe_palette.append(cmd_name)
            else:
                skipped_palette.append((cmd_name, reason))

        self.assertGreater(len(safe_palette), 0)
        self.assertGreater(len(skipped_palette), 0)

        # Dismiss discovery pass cleanly before executing curated commands via
        # Return
        invoke_action(esc_btn)
        wait_for(
            lambda: _find_showing_secondary_dialog(self.session.app, self.session.frame, "Search Everywhere") is None,
            timeout=4.0,
            interval=0.1,
            description="Command Palette dismissed after discovery",
        )

        # Execute curated safe palette commands (perspectives, docks, dialogs)
        # via real Return
        # and strictly assert each command's observable UI side effect.
        xdo = shutil.which("xdotool")
        self.assertIsNotNone(xdo, "xdotool is required to execute Command Palette items via Return")
        assert xdo is not None
        self.assertTrue(
            bool(os.environ.get("DISPLAY")),
            "DISPLAY is required to execute Command Palette items via Return",
        )

        tb = find_first(self.session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
        self.assertIsNotNone(tb, "Main Toolbar not found")

        def _open_palette_and_execute(cmd_name: str) -> None:
            invoke_action(cp_item)
            pdlg = wait_for(
                lambda: _find_showing_secondary_dialog(self.session.app, self.session.frame, "Search Everywhere"),
                timeout=5.0,
                interval=0.08,
                description=f"Command Palette opened for '{cmd_name}'",
            )
            fedit = next(
                (t for t in find_all(pdlg, role="text", max_depth=6) if len(_safe_children(t)) <= 1),
                None,
            )
            plist = find_first(pdlg, role="list", max_depth=6)
            self.assertIsNotNone(fedit, f"Palette filter input missing for '{cmd_name}'")
            self.assertIsNotNone(plist, f"Palette list missing for '{cmd_name}'")
            set_text(fedit, cmd_name)
            match_idx = wait_for(
                lambda: next(
                    (
                        i
                        for i, it in enumerate(find_all(plist, role="list item", max_depth=2))
                        if _safe_node_name(it).strip().lower() == cmd_name.strip().lower()
                    ),
                    None,
                ),
                timeout=5.0,
                interval=0.08,
                description=f"Command Palette exact match for '{cmd_name}'",
            )
            plist.querySelection().selectChild(match_idx)
            _activate_search_everywhere_window(self.session.pid, fedit)
            subprocess.run([xdo, "key", "Return"], capture_output=True, text=True, shell=False, timeout=5, check=False)
            wait_for(
                lambda: _find_showing_secondary_dialog(self.session.app, self.session.frame, "Search Everywhere")
                is None,
                timeout=5.0,
                interval=0.08,
                description=f"Command Palette closed after Return on '{cmd_name}'",
            )

        executed_palette: list[str] = []
        for cmd_name, effect_kind, effect_target in CURATED_PALETTE_EXECUTIONS:
            is_safe, reason = classify_palette_command(cmd_name)
            self.assertTrue(is_safe, f"Curated palette command '{cmd_name}' unexpectedly classified unsafe: {reason}")

            if effect_kind == "bottom_tab" and _is_bottom_tab_selected(self.session.frame, effect_target):
                other_tab = "Build" if effect_target.strip().lower() != "build" else "Find in Files"
                select_bottom_tab(self.session.frame, other_tab, timeout=4.0, interval=0.05, press_interval=0.2)

            before_dock_showing = False
            if effect_kind == "dock_toggle":
                bp_before = find_first(self.session.frame, role="panel", name=effect_target, max_depth=4)
                before_dock_showing = bool(bp_before is not None and "showing" in get_state_names(bp_before))

            _open_palette_and_execute(cmd_name)

            if effect_kind == "perspective":
                mode_btn = find_first(tb, role="check box", name=effect_target, max_depth=2)
                self.assertIsNotNone(mode_btn, f"Toolbar perspective checkbox '{effect_target}' not found")
                wait_for(
                    lambda b=mode_btn: is_checked(b),
                    timeout=5.0,
                    interval=0.08,
                    description=f"Perspective '{effect_target}' checked after palette Return '{cmd_name}'",
                )
            elif effect_kind == "bottom_tab":
                wait_for(
                    lambda t=effect_target: _is_bottom_tab_selected(self.session.frame, t),
                    timeout=5.0,
                    interval=0.08,
                    description=f"Bottom tab '{effect_target}' selected after palette Return '{cmd_name}'",
                )
            elif effect_kind == "dock_toggle":
                want_showing = not before_dock_showing
                wait_for(
                    lambda d=effect_target, want=want_showing: (
                        bool(
                            (p := find_first(self.session.frame, role="panel", name=d, max_depth=4)) is not None
                            and "showing" in get_state_names(p)
                        )
                        == want
                    ),
                    timeout=5.0,
                    interval=0.08,
                    description=f"Dock '{effect_target}' showing={want_showing} after palette Return '{cmd_name}'",
                )
            elif effect_kind == "dialog":
                opened_dlg = wait_for(
                    lambda t=effect_target: _find_showing_secondary_dialog(self.session.app, self.session.frame, t),
                    timeout=5.0,
                    interval=0.08,
                    description=f"Dialog '{effect_target}' opened after palette Return '{cmd_name}'",
                )
                _dismiss_dialog_node(self.session.app, self.session.frame, opened_dlg, effect_target, timeout=5.0)
            else:
                self.fail(f"Unknown curated effect kind: {effect_kind!r}")

            executed_palette.append(cmd_name)

        self.assertEqual(len(executed_palette), len(CURATED_PALETTE_EXECUTIONS))

        # Exercise non-modal menu actions directly: strictly fail if any menu
        # item is missing
        # or fails to open its expected window/panel.
        exercised_dialogs: list[str] = []
        for menu_name, item_name, expect_kind, expect_target in SAFE_NONMODAL_MENU_PATHS:
            top_menu = find_first(mb, role="menu item", name=menu_name, max_depth=2)
            self.assertIsNotNone(top_menu, f"Required top-level menu '{menu_name}' is missing")
            action_item = find_first(top_menu, role="menu item", name=item_name, max_depth=4)
            self.assertIsNotNone(
                action_item,
                f"Required menu item '{menu_name} -> {item_name}' is missing",
            )
            ok_dialog = _trigger_and_dismiss_menu_action(
                self.session.app,
                self.session.frame,
                action_item,
                expect_kind=expect_kind,
                expect_target=expect_target,
            )
            self.assertTrue(ok_dialog, f"Failed to exercise non-modal menu action '{menu_name}: {item_name}'")
            exercised_dialogs.append(f"{menu_name}: {item_name}")

        # Verify main window remains completely responsive
        toolbar = find_first(self.session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
        self.assertIsNotNone(toolbar)

        print(
            f"\n[Command Palette Coverage] discovered={len(all_names)} "
            f"safe={len(safe_palette)} "
            f"executed_via_return={len(executed_palette)} "
            f"exercised_menus={len(exercised_dialogs)} "
            f"skipped={len(skipped_palette)}",
            flush=True,
        )

    def test_03_find_filters_click_jump_replace_in_files_and_tmp_palette(self) -> None:
        """Verify Match Case, Whole Word, glob filter, click-to-jump, Replace All,
        and tmp-safe palette actions.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required for click-to-jump and non-blocking Replace All click")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.chrome.test_gui_chrome_and_menus import _find_x11_window_id

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_search_tmp_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir()
                cfg.mkdir()

                alpha_c = ws / "alpha.c"
                beta_h = ws / "beta.h"
                notes_txt = ws / "notes.txt"
                alpha_c.write_text(
                    "/* alpha */\n"
                    "int AlphaToken = 1;\n"
                    "int alphaToken = 2; /* OLD_REPLACE_ME */\n"
                    "int AlphaTokenExtra = 3;\n",
                    encoding="utf-8",
                )
                beta_h.write_text(
                    "/* header */\n"
                    "#define HDR_VAL AlphaToken /* OLD_REPLACE_ME */\n",
                    encoding="utf-8",
                )
                notes_txt.write_text(
                    "AlphaToken note with OLD_REPLACE_ME\n",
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
                    if wid:
                        subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
                        time.sleep(0.15)

                    fif = _find_in_files_container(s.frame)
                    fif_root = fif["root"]
                    query_edit = fif["query_edit"]
                    find_btn = fif["find_btn"]
                    match_case = fif["match_case"]
                    whole_word = fif["whole_word"]
                    regex_chk = fif["regex"]
                    tree = fif["tree"]

                    # Locate Replace input (text[1]) and Include globs input
                    # (text[2]) inside Find in Files root
                    all_edits = [e for e in find_all(fif_root, role="text", max_depth=5) if "editable" in get_state_names(e)]
                    self.assertGreaterEqual(len(all_edits), 3, f"Expected query, replace, and glob inputs, got {len(all_edits)}")
                    replace_edit = all_edits[1]
                    glob_edit = all_edits[2]
                    replace_all_btn = find_first(fif_root, role="button", name="Replace All", max_depth=5)
                    self.assertIsNotNone(replace_all_btn, "Replace All button missing in Find in Files")

                    def _set_opt(chk: Any, want: bool, desc: str) -> None:
                        if is_checked(chk) != want:
                            invoke_action(chk, "Press")
                            wait_for(lambda: is_checked(chk) == want, timeout=2.0, interval=0.05, description=desc)

                    _set_opt(regex_chk, False, "regex off")

                    # 1. Match Case ON: 'AlphaToken' matches AlphaToken and
                    # excludes lowercase 'alphaToken'
                    _set_opt(match_case, True, "Match Case ON")
                    _set_opt(whole_word, False, "Whole Word OFF")
                    set_text(glob_edit, "")
                    submit_find_in_files_query(query_edit, find_btn, "AlphaToken")
                    case_hits = wait_for(
                        lambda: verify_search_results(tree, expect_matches=True),
                        timeout=8.0,
                        interval=0.15,
                        description="Match Case AlphaToken hits",
                    )
                    self.assertFalse(
                        any("alphaToken" in h for h in case_hits),
                        f"Match Case ON should exclude 'alphaToken', got: {case_hits}",
                    )

                    # 2. Match Whole Word ON: 'AlphaToken' excludes
                    # 'AlphaTokenExtra'
                    _set_opt(whole_word, True, "Whole Word ON")
                    submit_find_in_files_query(query_edit, find_btn, "AlphaToken")
                    word_hits = wait_for(
                        lambda: (
                            h
                            if (h := verify_search_results(tree, expect_matches=True))
                            and not any("AlphaTokenExtra" in x for x in h)
                            else None
                        ),
                        timeout=8.0,
                        interval=0.15,
                        description="Match Whole Word excludes AlphaTokenExtra",
                    )
                    self.assertTrue(any("AlphaToken" in h for h in word_hits))

                    # 3. Glob filter '*.c': matches ONLY alpha.c (excludes
                    # beta.h and notes.txt)
                    set_text(glob_edit, "*.c")
                    submit_find_in_files_query(query_edit, find_btn, "AlphaToken")
                    glob_hits = wait_for(
                        lambda: (
                            h
                            if (h := verify_search_results(tree, expect_matches=True))
                            and any("alpha.c" in x for x in h)
                            and not any("beta.h" in x or "notes.txt" in x for x in h)
                            else None
                        ),
                        timeout=8.0,
                        interval=0.15,
                        description="Glob filter *.c matches only alpha.c",
                    )
                    self.assertTrue(any("alpha.c" in h for h in glob_hits))

                    # 4. Click/activate a search match row in alpha.c -> verify
                    # editor opens alpha.c!
                    match_cell = next(
                        (
                            c
                            for c in find_all(tree, role="table cell", max_depth=4)
                            if "AlphaToken" in _safe_node_name(c) and "showing" in get_state_names(c)
                        ),
                        None,
                    )
                    self.assertIsNotNone(match_cell, "Showing match cell in Find in Files tree not found")
                    cbb = match_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    tbb = tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    cx = int(cbb.x + min(40, max(10, cbb.width // 3)))
                    cy = int(max(tbb.y + 32, cbb.y + cbb.height // 2))
                    subprocess.run(["xdotool", "mousemove", str(cx), str(cy), "click", "--repeat", "2", "--delay", "50", "1"], check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "key", "Return"], check=False)

                    wait_for(
                        lambda: any(
                            "alpha.c" in _safe_node_name(tab)
                            for tab in find_all(s.frame, role="page tab", max_depth=8)
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Editor opened alpha.c after clicking Find in Files match",
                    )

                    # 5. Replace in Files (Replace All) across all 3 temp
                    # workspace files
                    set_text(glob_edit, "")
                    _set_opt(match_case, False, "Match Case OFF")
                    _set_opt(whole_word, False, "Whole Word OFF")
                    set_text(replace_edit, "NEW_REPLACED_OK")
                    submit_find_in_files_query(query_edit, find_btn, "OLD_REPLACE_ME")
                    wait_for(
                        lambda: is_enabled(replace_all_btn)
                        and any("OLD_REPLACE_ME" in h for h in verify_search_results(tree, expect_matches=True))
                        and any("notes.txt" in h for h in verify_search_results(tree, expect_matches=True)),
                        timeout=8.0,
                        interval=0.15,
                        description="OLD_REPLACE_ME matches across all 3 files ready for Replace All",
                    )
                    rbb = replace_all_btn.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    subprocess.run(
                        ["xdotool", "mousemove", str(int(rbb.x + rbb.width // 2)), str(int(rbb.y + rbb.height // 2)), "click", "1"],
                        check=False,
                    )
                    confirm_dlg = wait_for(
                        lambda: next(
                            (
                                w
                                for w in _safe_children(s.app)
                                if _safe_node_role(w).lower() in ("dialog", "alert")
                                and "replace" in _safe_node_name(w).lower()
                            ),
                            None,
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Confirm Replace All dialog",
                    )
                    yes_btn = find_first(confirm_dlg, role="button", name="Yes", max_depth=6)
                    self.assertIsNotNone(yes_btn, "Yes button missing in Confirm Replace All dialog")
                    invoke_action(yes_btn, "Press")

                    wait_for(
                        lambda: all(
                            "NEW_REPLACED_OK" in p.read_text(encoding="utf-8", errors="replace")
                            and "OLD_REPLACE_ME" not in p.read_text(encoding="utf-8", errors="replace")
                            for p in (alpha_c, beta_h, notes_txt)
                        ),
                        timeout=8.0,
                        interval=0.15,
                        description="Replace All updated alpha.c, beta.h, and notes.txt on disk",
                    )
                    verify_workspace_replacement([alpha_c, beta_h, notes_txt], "OLD_REPLACE_ME", "NEW_REPLACED_OK")

                    # 6. Exercise safe-in-/tmp Command Palette actions in this
                    # isolated temp workspace
                    mb = find_first(s.frame, role="menu bar", max_depth=3)
                    view_menu = find_first(mb, role="menu item", name="View", max_depth=2)
                    cp_item = find_first(view_menu, role="menu item", name="Command Palette...", max_depth=4)
                    self.assertIsNotNone(cp_item)

                    exercised_tmp: list[str] = []
                    for cmd_query in ("Edit: Replace in Files...", "View: Reset Default Layout"):
                        self.assertTrue(classify_tmp_safe_palette_command(cmd_query))
                        invoke_action(cp_item)
                        dlg = wait_for(
                            lambda: next(
                                (
                                    w
                                    for w in _safe_children(s.app)
                                    if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Search Everywhere"
                                ),
                                None,
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description=f"Command Palette for {cmd_query}",
                        )
                        fedit = next((t for t in find_all(dlg, role="text", max_depth=6) if len(_safe_children(t)) <= 1), None)
                        plist = find_first(dlg, role="list", max_depth=6)
                        self.assertIsNotNone(fedit)
                        self.assertIsNotNone(plist)
                        set_text(fedit, cmd_query)
                        wait_for(
                            lambda q=cmd_query: any(
                                q.lower() in _safe_node_name(it).lower()
                                for it in find_all(plist, role="list item", max_depth=2)
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description=f"Palette narrowed to {cmd_query}",
                        )
                        fedit.queryComponent().grabFocus()
                        time.sleep(0.08)
                        subprocess.run(["xdotool", "key", "Return"], check=False)
                        time.sleep(0.25)
                        _dismiss_extra_dialogs(s.app, s.frame)
                        exercised_tmp.append(cmd_query)

                    self.assertEqual(len(exercised_tmp), 2)
                    self.assertIsNotNone(find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3))
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa


if __name__ == "__main__":
    unittest.main()
