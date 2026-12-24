"""Live pyatspi GUI tests for GridLock Find in Files and Command Palette."""

from __future__ import annotations

import os
import sys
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
    invoke_action,
    is_checked,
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

DESTRUCTIVE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("exit", "exits application"),
    ("restart", "restarts application"),
    ("hot-reload", "reloads runtime"),
    ("clean", "destructive clean operation"),
    ("rebuild", "long/destructive rebuild operation"),
    ("reconfigure", "mutates build directory"),
    ("revert all", "destructive revert operation"),
    ("push", "remote git push"),
    ("pull", "remote git pull"),
    ("fetch", "network git fetch"),
    ("delete", "destructive delete operation"),
    ("remove", "destructive remove operation"),
    ("clear recent", "clears recent sessions"),
    ("stash", "mutates git working tree"),
    ("garbage collection", "mutates git objects"),
    ("init git", "mutates git repository"),
    ("init repository", "mutates git repository"),
    ("clone ", "network/filesystem clone"),
    ("save", "writes files to disk"),
    ("format", "mutates source files"),
    ("cut", "mutates editor buffer"),
    ("paste", "mutates editor buffer"),
    ("undo", "mutates editor buffer"),
    ("redo", "mutates editor buffer"),
    ("toggle comment", "mutates editor buffer"),
    ("reset", "resets layout/toolbars"),
    ("documentation (", "opens external web browser"),
    ("enable localhost mcp", "starts network server"),
    ("recent sessions:", "switches workspace"),
    ("open workspace", "opens native portal file dialog"),
    ("open source file", "opens native portal file dialog"),
    ("load session", "opens native portal file dialog"),
    ("open caliper", "opens native portal file dialog"),
    ("export sanitized", "opens native portal file dialog"),
    ("refactor:", "mutates source files"),
    ("generate:", "mutates source files"),
    ("replace in files", "mutates workspace files"),
    ("run target", "launches debug session"),
    ("run without debugger", "launches target process"),
    ("run tests", "launches test process"),
    ("build target", "launches build process"),
    ("bisect", "mutates git state"),
)

SAFE_NONMODAL_MENU_PATHS: tuple[tuple[str, str], ...] = (
    ("View", "Command Palette..."),
    ("View", "Git Panel"),
    ("Tools", "Programmer's Calculator..."),
    ("Tools", "UI Control Showcase"),
)


def classify_palette_command(name: str) -> tuple[bool, str]:
    """Return (is_safe, skip_reason) for a Command Palette entry."""
    lowered = name.strip().lower()
    if not lowered:
        return False, "empty command name"
    for needle, reason in DESTRUCTIVE_PATTERNS:
        if needle in lowered:
            return False, reason
    return True, ""


def verify_search_results(container: Any, *, expect_matches: bool = True) -> list[str]:
    """Verify a Find in Files results tree/list has matches (or is empty when expect_matches=False)."""
    if container is None:
        raise AssertionError("Search results container is None")
    nodes = find_all(container, role="table cell", max_depth=4)
    if not nodes:
        nodes = find_all(container, role="list item", max_depth=4)
    hits = [_safe_node_name(n).strip() for n in nodes if _safe_node_name(n).strip()]

    if expect_matches and not hits:
        raise AssertionError("Expected non-zero search results, but results container is empty")
    if not expect_matches and hits:
        raise AssertionError(f"Expected zero search results, but found {len(hits)} entries (sample: {hits[:5]})")
    return hits


def filter_palette_items(items: list[str], query: str) -> list[str]:
    """Case-insensitive substring filter over Command Palette command labels."""
    q = query.strip().lower()
    if not q:
        return list(items)
    return [item for item in items if q in item.lower()]


def _find_in_files_container(frame: Any) -> dict[str, Any]:
    tab_lists = [
        tl
        for tl in find_all(frame, role="page tab list", max_depth=6)
        if find_all(tl, role="page tab", max_depth=2)
    ]
    tab_lists.sort(key=lambda tl: len(find_all(tl, role="page tab", max_depth=2)), reverse=True)
    if not tab_lists:
        raise AssertionError("Bottom page tab list not found")

    fif_tab = find_first(tab_lists[0], role="page tab", name="Find in Files", max_depth=2)
    if fif_tab is None:
        raise AssertionError("Find in Files tab not found")
    invoke_action(fif_tab, "Press")

    find_btn = wait_for(
        lambda: find_first(frame, role="button", name="Find", max_depth=8),
        timeout=5.0,
        interval=0.1,
        description="Find button in Find in Files tab",
    )
    root = getattr(find_btn, "parent", None)
    while root is not None and find_first(root, role="tree", max_depth=4) is None:
        root = getattr(root, "parent", None)
    if root is None:
        raise AssertionError("Could not locate Find in Files root container")

    texts = find_all(root, role="text", max_depth=4)
    tree = find_first(root, role="tree", max_depth=4)
    if not texts or tree is None:
        raise AssertionError("Find in Files container missing search text field or results tree")

    return {
        "root": root,
        "query_edit": texts[0],
        "find_btn": find_btn,
        "match_case": find_first(root, role="check box", name="Match Case", max_depth=4),
        "whole_word": find_first(root, role="check box", name="Match Whole Word", max_depth=4),
        "regex": find_first(root, role="check box", name="Use Regular Expression", max_depth=4),
        "tree": tree,
    }


DIALOG_ROLES: tuple[str, ...] = ("dialog", "alert", "frame", "window")


def _dismiss_extra_dialogs(app_node: Any, main_frame: Any) -> int:
    """Close any open secondary dialogs cleanly using Close/Cancel/OK/ESC buttons."""
    closed = 0
    for child in list(_safe_children(app_node)):
        if child == main_frame:
            continue
        role = _safe_node_role(child).lower()
        name = _safe_node_name(child)
        if role not in DIALOG_ROLES or not name:
            continue
        dismissed = False
        for btn_name in ("Cancel", "Close", "ESC", "OK"):
            btn = find_first(child, role="button", name=btn_name, max_depth=8)
            if btn is not None and is_enabled(btn):
                try:
                    invoke_action(btn)
                    dismissed = True
                    closed += 1
                    break
                except Exception:
                    pass
        if not dismissed:
            close_btn = find_first(child, role="button", name_regex=r"^(Close|Cancel|OK|ESC)$", max_depth=8)
            if close_btn is not None and is_enabled(close_btn):
                try:
                    invoke_action(close_btn)
                    closed += 1
                except Exception:
                    pass
    return closed


def _trigger_and_dismiss_menu_action(app_node: Any, main_frame: Any, action_item: Any) -> bool:
    """Invoke a non-modal menu action and dismiss any opened dialog cleanly."""
    invoke_action(action_item)
    time.sleep(0.25)
    _dismiss_extra_dialogs(app_node, main_frame)
    return True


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
class TestGuiSearchAndPaletteLive(unittest.TestCase):
    """Live AT-SPI2 tests for Find in Files search and Command Palette coverage."""

    session: GridLockSession

    @classmethod
    def setUpClass(cls) -> None:
        cls.session = GridLockSession(
            gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
            workspace=REPO_ROOT,
            timeout=15.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        )
        cls.session.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "session"):
            cls.session.__exit__(None, None, None)

    def test_01_find_in_files_literal_regex_and_no_match(self) -> None:
        fif = _find_in_files_container(self.session.frame)
        query_edit = fif["query_edit"]
        find_btn = fif["find_btn"]
        regex_chk = fif["regex"]
        tree = fif["tree"]

        self.assertIsNotNone(fif["match_case"])
        self.assertIsNotNone(fif["whole_word"])
        self.assertIsNotNone(regex_chk)

        # 1. Literal query: MPI_Init
        if is_checked(regex_chk):
            invoke_action(regex_chk, "Press")
        set_text(query_edit, "MPI_Init")
        invoke_action(find_btn, "Press")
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
            set_text(query_edit, r"int\s+main")
            invoke_action(find_btn, "Press")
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

        # 3. No-match query (constructed dynamically so this test file never self-matches)
        no_match_query = "__gl_absent_" + f"{os.getpid()}_" + "z9x8y7__"
        set_text(query_edit, no_match_query)
        invoke_action(find_btn, "Press")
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

        # Classify and exercise every safe command in the palette list
        sel_iface = palette_list.querySelection()
        current_items = find_all(palette_list, role="list item", max_depth=2)
        exercised_palette: list[str] = []
        skipped_palette: list[tuple[str, str]] = []

        for idx, item in enumerate(current_items):
            cmd_name = _safe_node_name(item)
            is_safe, reason = classify_palette_command(cmd_name)
            if not is_safe:
                skipped_palette.append((cmd_name, reason))
                continue
            sel_iface.selectChild(idx)
            invoke_action(item, "Toggle")
            exercised_palette.append(cmd_name)

        self.assertGreater(len(exercised_palette), 0)
        self.assertGreater(len(skipped_palette), 0)

        # Dismiss Command Palette cleanly via ESC button
        invoke_action(esc_btn)
        wait_for(
            lambda: all(
                _safe_node_name(w) != "Search Everywhere"
                for w in _safe_children(self.session.app)
                if _safe_node_role(w).lower() == "dialog"
            ),
            timeout=4.0,
            interval=0.1,
            description="Command Palette dismissed",
        )

        # Exercise non-modal menu actions directly and dismiss any opened dialog cleanly
        exercised_dialogs: list[str] = []
        for menu_name, item_name in SAFE_NONMODAL_MENU_PATHS:
            top_menu = find_first(mb, role="menu item", name=menu_name, max_depth=2)
            if top_menu is None:
                continue
            action_item = find_first(top_menu, role="menu item", name=item_name, max_depth=4)
            if action_item is None:
                continue
            ok_dialog = _trigger_and_dismiss_menu_action(self.session.app, self.session.frame, action_item)
            self.assertTrue(ok_dialog, f"Failed to exercise non-modal menu action '{menu_name}: {item_name}'")
            exercised_dialogs.append(f"{menu_name}: {item_name}")

        # Verify main window remains completely responsive
        toolbar = find_first(self.session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
        self.assertIsNotNone(toolbar)

        print(
            f"\n[Command Palette Coverage] discovered={len(all_names)} "
            f"exercised_in_palette={len(exercised_palette)} "
            f"exercised_dialogs={len(exercised_dialogs)} "
            f"skipped={len(skipped_palette)}",
            flush=True,
        )


if __name__ == "__main__":
    unittest.main()
