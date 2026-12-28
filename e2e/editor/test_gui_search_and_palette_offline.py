"""Offline unit tests for e2e/test_gui_search_and_palette.py (no live display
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

from e2e.editor.search_palette_helpers import (  # noqa: E402
    write_lua_palette_probe_init,
)
from e2e.editor.test_gui_search_and_palette import (  # noqa: E402
    _find_in_files_container,
    classify_palette_command,
    classify_tmp_safe_palette_command,
    filter_palette_items,
    read_node_text,
    submit_find_in_files_query,
    verify_search_results,
    verify_workspace_replacement,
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
        self.parent: _MockNode | None = None
        for ch in self._children:
            ch.parent = self

    def getRoleName(self) -> str:
        return self._role

    def getState(self) -> _MockStateSet:
        return self._states

    @property
    def childCount(self) -> int:
        return len(self._children)

    def __len__(self) -> int:
        return len(self._children)

    def __getitem__(self, idx: int) -> _MockNode:
        return self._children[idx]


class TestGuiSearchAndPaletteOffline(unittest.TestCase):
    """Validates Find in Files result helpers and Command Palette
    classification/filtering offline.
    """

    def test_classify_palette_command_separates_safe_and_destructive(self) -> None:
        for safe_cmd in (
            "View: Breakpoints",
            "Help: About GridLock",
            "Edit: Preferences...",
            "Tools: Programmer's Calculator...",
            "View: Command Palette...",
        ):
            allowed, reason = classify_palette_command(safe_cmd)
            self.assertTrue(allowed, f"Expected '{safe_cmd}' to be safe, got skip reason: {reason}")
            self.assertEqual(reason, "")

        for destructive_cmd in (
            "File: Exit",
            "Tools: Clean Target",
            "Tools: Rebuild Target",
            "Edit: Revert All Binary Patches",
            "VCS: Push",
            "Restart GridLock Now",
            "Delete Breakpoints",
            "Remove Watch",
        ):
            allowed, reason = classify_palette_command(destructive_cmd)
            self.assertFalse(allowed, f"Expected '{destructive_cmd}' to be skipped as destructive")
            self.assertTrue(reason, f"Expected non-empty skip reason for '{destructive_cmd}'")

    def test_verify_search_results_handles_populated_and_empty_trees(self) -> None:
        populated_tree = _MockNode(
            "",
            "tree",
            [
                _MockNode("hpc/c/mpi_halo.c (2)", "table cell"),
                _MockNode("L31:5", "table cell"),
                _MockNode("MPI_Init(&argc, &argv);", "table cell"),
            ],
        )
        empty_tree = _MockNode("", "tree", [])

        hits = verify_search_results(populated_tree, expect_matches=True)
        self.assertEqual(len(hits), 3)

        empty_hits = verify_search_results(empty_tree, expect_matches=False)
        self.assertEqual(empty_hits, [])

        with self.assertRaises(AssertionError):
            verify_search_results(empty_tree, expect_matches=True)

        with self.assertRaises(AssertionError):
            verify_search_results(populated_tree, expect_matches=False)

    def test_filter_palette_items_narrows_case_insensitively(self) -> None:
        items = [
            "File: New Project...",
            "View: Breakpoints",
            "Debug: Add Function Breakpoint...",
            "Help: About GridLock",
        ]
        narrowed = filter_palette_items(items, "breakpoint")
        self.assertEqual(
            narrowed,
            ["View: Breakpoints", "Debug: Add Function Breakpoint..."],
        )
        self.assertEqual(filter_palette_items(items, ""), items)
        self.assertEqual(filter_palette_items(items, "nonexistent_xyz"), [])

    def test_read_node_text_and_submit_find_in_files_query_verifies_commit_before_press(self) -> None:
        events: list[str] = []
        state = {"text": "", "set_calls": 0}

        class _TextIface:
            @property
            def characterCount(self) -> int:
                return len(state["text"])

            def getText(self, start: int, end: int) -> str:
                return state["text"][start:end]

            def deleteText(self, start: int, end: int) -> bool:
                state["text"] = state["text"][:start] + state["text"][end:]
                return True

            def insertText(self, pos: int, val: str, _length: int) -> bool:
                state["set_calls"] += 1
                events.append(f"set:{val}")
                # Drop 1st write to verify retry/verification before Find press
                if state["set_calls"] >= 2:
                    state["text"] = state["text"][:pos] + val + state["text"][pos:]
                return True

        class _BtnAction:
            nActions = 1

            def getName(self, _idx: int) -> str:
                return "Press"

            def doAction(self, _idx: int) -> bool:
                events.append(f"press:{state['text']}")
                return True

        edit = _MockNode("Search query", "text", states=["editable", "enabled", "showing", "visible"])
        edit.queryText = lambda: _TextIface()  # type: ignore[attr-defined]
        edit.queryEditableText = lambda: _TextIface()  # type: ignore[attr-defined]

        btn = _MockNode("Find", "button", states=["enabled", "showing", "visible"])
        btn.queryAction = lambda: _BtnAction()  # type: ignore[attr-defined]

        self.assertEqual(read_node_text(edit), "")
        committed = submit_find_in_files_query(edit, btn, "MPI_Init", timeout=1.0, interval=0.01)
        self.assertEqual(committed, "MPI_Init")
        self.assertEqual(read_node_text(edit), "MPI_Init")
        self.assertEqual(events[-1], "press:MPI_Init")
        self.assertGreaterEqual(state["set_calls"], 2)

    def test_find_in_files_container_waits_for_tab_selection_and_showing_widgets(self) -> None:
        # Simulate hidden Find in Files controls on an inactive stacked page
        # (no 'showing' state)
        query_edit = _MockNode("", "text", states=["editable", "enabled"])
        find_btn = _MockNode("Find", "button", states=["enabled"])
        match_case = _MockNode("Match Case", "check box", states=["enabled"])
        whole_word = _MockNode("Match Whole Word", "check box", states=["enabled"])
        regex_chk = _MockNode("Use Regular Expression", "check box", states=["enabled"])
        tree = _MockNode("", "tree", states=["enabled"])
        fif_root = _MockNode(
            "",
            "filler",
            [query_edit, find_btn, match_case, whole_word, regex_chk, tree],
            states=["enabled"],
        )

        fif_tab = _MockNode("Find in Files", "page tab", states=["enabled", "showing", "visible"])
        build_tab = _MockNode("Build", "page tab", states=["enabled", "showing", "visible"])
        tab_list = _MockNode("Caliper Report", "page tab list", [build_tab, fif_tab])
        frame = _MockNode("GridLock", "frame", [tab_list, fif_root])

        presses = 0

        class _FifTabAction:
            nActions = 1

            def getName(self, _idx: int) -> str:
                return "Press"

            def doAction(self, _idx: int) -> bool:
                nonlocal presses
                presses += 1
                if presses == 1:
                    # 1st Press switches category Debug -> Build, restoring
                    # 'Build' tab (FiF still hidden!)
                    tab_list.name = "Build"
                    return True
                # 2nd Press selects Find in Files and reveals its stacked
                # controls
                tab_list.name = "Find in Files"
                fif_tab._states = _MockStateSet(["enabled", "selected", "showing", "visible"])
                for widget in (query_edit, find_btn, match_case, whole_word, regex_chk, tree):
                    widget._states = _MockStateSet(["enabled", "showing", "visible"])
                return True

        fif_tab.queryAction = lambda: _FifTabAction()  # type: ignore[attr-defined]

        res = _find_in_files_container(frame)
        self.assertEqual(presses, 2)
        self.assertIs(res["find_btn"], find_btn)
        self.assertIs(res["query_edit"], query_edit)
        self.assertIs(res["tree"], tree)

    def test_tmp_safe_palette_classification_and_workspace_replacement_check(self) -> None:
        self.assertTrue(classify_tmp_safe_palette_command("Edit: Replace in Files..."))
        self.assertTrue(classify_tmp_safe_palette_command("View: Reset Default Layout"))
        self.assertTrue(classify_tmp_safe_palette_command("Window: Reset Layout"))
        self.assertFalse(classify_tmp_safe_palette_command("File: Exit"))
        self.assertFalse(classify_tmp_safe_palette_command("VCS: Push"))

        with tempfile.TemporaryDirectory(prefix="gl_repl_off_") as td:
            p1 = Path(td) / "a.c"
            p2 = Path(td) / "b.h"
            p1.write_text("int NEW_TOK = 1;\n", encoding="utf-8")
            p2.write_text("#define X NEW_TOK\n", encoding="utf-8")
            verify_workspace_replacement([p1, p2], "OLD_TOK", "NEW_TOK")

            p2.write_text("#define X OLD_TOK\n", encoding="utf-8")
            with self.assertRaises(AssertionError):
                verify_workspace_replacement([p1, p2], "OLD_TOK", "NEW_TOK")

    def test_write_lua_palette_probe_init_emits_register_command(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_lua_pal_off_") as td:
            init_lua = write_lua_palette_probe_init(Path(td))
            self.assertTrue(init_lua.is_file())
            txt = init_lua.read_text(encoding="utf-8")
            self.assertIn('gl.keymap.register_command("e2e.palette.lua_probe"', txt)
            self.assertIn("E2E Palette Lua Probe", txt)
            self.assertIn("LUA_PALETTE_OK", txt)


if __name__ == "__main__":
    unittest.main()
