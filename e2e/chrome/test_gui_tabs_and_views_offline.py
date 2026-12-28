"""Offline unit tests for e2e/test_gui_tabs_and_views.py (no live display
required).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.tabs_views_binary_helpers import (  # noqa: E402
    DECOMPILER_ACCESSIBLE_NAME,
    parse_disasm_instruction_rows,
    parse_zoom_percent,
    validate_heuristic_pseudo_c,
    verify_cfg_zoom_controls,
    verify_disasm_contains_address,
)
from e2e.chrome.test_gui_tabs_and_views import (  # noqa: E402
    check_bottom_category_toggles,
    check_bottom_tabs,
    check_disasm_controls,
    check_status_bar,
    find_decompiler_text,
    parse_cfg_stats_label,
    select_bottom_tab,
    verify_dynamic_telemetry_label,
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

    @property
    def childCount(self) -> int:
        return len(self._children)

    def __len__(self) -> int:
        return len(self._children)

    def __getitem__(self, idx: int) -> _MockNode:
        return self._children[idx]

    def getState(self) -> _MockStateSet:
        return self._states


def _make_full_views_frame() -> _MockNode:
    category_strip = _MockNode(
        "",
        "filler",
        [
            _MockNode("Build", "check box"),
            _MockNode("Debug", "check box"),
            _MockNode("MPI", "check box"),
            _MockNode("Threading", "check box"),
            _MockNode("Terminal", "check box"),
            _MockNode("Git", "check box"),
            _MockNode("Docs", "check box"),
        ],
    )
    bottom_tab_list = _MockNode(
        "Find in Files",
        "page tab list",
        [
            _MockNode("Build", "page tab"),
            _MockNode("Code Diagnostics", "page tab"),
            _MockNode("Find in Files", "page tab", states=["enabled", "selected"]),
            _MockNode("Program Output", "page tab"),
            _MockNode("GDB Console", "page tab"),
            _MockNode("Memory View", "page tab"),
            _MockNode("Evaluator", "page tab"),
            _MockNode("MPI Diagnostics", "page tab"),
            _MockNode("Caliper Report", "page tab"),
            _MockNode("OpenMP Inspector", "page tab"),
            _MockNode("OS Threads  Locks", "page tab"),
            _MockNode("Package Manager", "page tab"),
            _MockNode("Terminal", "page tab"),
            _MockNode("Git", "page tab"),
            _MockNode("Reference Manual", "page tab"),
            _MockNode("Scroll Left", "button"),
            _MockNode("Scroll Right", "button"),
        ],
    )
    bottom_container = _MockNode(
        "",
        "filler",
        [
            category_strip,
            bottom_tab_list,
            _MockNode("", "filler", [_MockNode("Pop Out Find in Files", "button")]),
        ],
    )
    disasm_header = _MockNode(
        "",
        "filler",
        [
            _MockNode("DISASM", "label"),
            _MockNode("StepI", "button"),
            _MockNode("NextI", "button"),
            _MockNode("Split", "check box"),
            _MockNode("CFG (Space)", "check box"),
            _MockNode("Decompile", "check box"),
            _MockNode("×", "button"),
        ],
    )
    disasm_container = _MockNode(
        "",
        "filler",
        [
            disasm_header,
            _MockNode("Revert All Patches", "button", states=[]),
        ],
    )
    split_root = _MockNode(
        "",
        "split pane",
        [
            _MockNode("", "split pane", [disasm_container]),
            _MockNode("", "filler", [bottom_container]),
        ],
    )
    status_bar = _MockNode(
        "",
        "status bar",
        [
            _MockNode(
                "ARCH: x86_64 | MPI RANK: 0 | PC/SEEK: 0x4019b6 | STATUS: IDLE",
                "label",
            ),
            _MockNode("0 Errors  0 Warnings", "button"),
            _MockNode("GIT: main*", "label"),
        ],
    )
    return _MockNode("GridLock - gridlock-testbed", "frame", [split_root, status_bar])


class TestGuiTabsAndViewsOffline(unittest.TestCase):
    """Validates bottom category toggles, 15 bottom tabs, DISASM controls, and
    status bar offline.
    """

    def test_bottom_category_toggles_pass_and_report_missing(self) -> None:
        frame = _make_full_views_frame()
        toggles = check_bottom_category_toggles(frame)
        self.assertEqual(len(toggles), 7)
        self.assertIn("Threading", toggles)

        # Remove Docs toggle
        cat_strip = frame[0][1][0][0]
        cat_strip._children = [c for c in cat_strip._children if c.name != "Docs"]
        with self.assertRaises(AssertionError) as ctx:
            check_bottom_category_toggles(frame)
        self.assertIn("Docs", str(ctx.exception))

    def test_bottom_tabs_match_all_15_tabs_scroll_and_pop_out(self) -> None:
        frame = _make_full_views_frame()
        info = check_bottom_tabs(frame)
        self.assertEqual(len(info["tabs"]), 15)
        self.assertIn("OS Threads Locks", info["tabs"])
        self.assertIsNotNone(info["scroll_left"])
        self.assertIsNotNone(info["scroll_right"])
        self.assertIsNotNone(info["pop_out"])

        # Remove Caliper Report tab
        tab_list = frame[0][1][0][1]
        tab_list._children = [c for c in tab_list._children if c.name != "Caliper Report"]
        with self.assertRaises(AssertionError) as ctx:
            check_bottom_tabs(frame)
        self.assertIn("Caliper Report", str(ctx.exception))

    def test_disasm_controls_verify_presence_and_enabled_state(self) -> None:
        frame = _make_full_views_frame()
        # Idle safety: StepI/NextI may be disabled when session_active=False,
        # but must be enabled when session_active=True.
        disasm_hdr = frame[0][0][0][0]
        for btn in disasm_hdr._children:
            if btn.name in ("StepI", "NextI"):
                btn._states = _MockStateSet([])
        controls = check_disasm_controls(frame, session_active=False)
        self.assertIn("DISASM", controls)
        self.assertIn("CFG (Space)", controls)
        self.assertIn("Decompile", controls)
        self.assertIn("Revert All Patches", controls)
        with self.assertRaises(AssertionError) as active_ctx:
            check_disasm_controls(frame, session_active=True)
        self.assertIn("StepI", str(active_ctx.exception))

        # Remove Decompile check box
        disasm_hdr._children = [c for c in disasm_hdr._children if c.name != "Decompile"]
        with self.assertRaises(AssertionError) as ctx:
            check_disasm_controls(frame)
        self.assertIn("Decompile", str(ctx.exception))

    def test_status_bar_matches_telemetry_diagnostics_and_git_regexes(self) -> None:
        frame = _make_full_views_frame()
        sb = check_status_bar(frame)
        self.assertIn("telemetry", sb)
        self.assertIn("diagnostics", sb)
        self.assertIn("git", sb)

        # Remove GIT label
        status_bar = frame[1]
        status_bar._children = [c for c in status_bar._children if not c.name.startswith("GIT:")]
        with self.assertRaises(AssertionError) as ctx:
            check_status_bar(frame)
        self.assertIn("GIT:", str(ctx.exception))

    def test_select_bottom_tab_retries_when_first_press_only_scrolls_or_switches_category(self) -> None:
        frame = _make_full_views_frame()
        tab_list = frame[0][1][0][1]
        gdb_tab = next(c for c in tab_list._children if c.name == "GDB Console")
        presses = 0

        class _Action:
            nActions = 1

            def getName(self, _idx: int) -> str:
                return "Press"

            def doAction(self, _idx: int) -> bool:
                nonlocal presses
                presses += 1
                if presses == 1:
                    # Simulate Qt6 QTabBar switching category/restoring prior
                    # tab on 1st Press
                    tab_list.name = "Caliper Report"
                    return True
                # 2nd Press selects the target tab
                tab_list.name = "GDB Console"
                gdb_tab._states = _MockStateSet(["enabled", "selected"])
                return True

        gdb_tab.queryAction = lambda: _Action()  # type: ignore[attr-defined]

        select_bottom_tab(frame, "GDB Console", timeout=1.0, interval=0.01, press_interval=0.02)
        self.assertEqual(presses, 2)
        self.assertEqual(tab_list.name, "GDB Console")

    def test_select_bottom_tab_requeries_tab_node_after_stale_action_error(self) -> None:
        frame = _make_full_views_frame()
        tab_list = frame[0][1][0][1]
        stale_tab = next(c for c in tab_list._children if c.name == "GDB Console")
        fresh_tab = _MockNode("GDB Console", "page tab")
        fresh_presses = 0

        class _StaleAction:
            nActions = 1

            def getName(self, _idx: int) -> str:
                return "Press"

            def doAction(self, _idx: int) -> bool:
                # Replace stale node in tree with refreshed node, then raise
                # like AT-SPI LookupError
                idx = tab_list._children.index(stale_tab)
                tab_list._children[idx] = fresh_tab
                raise RuntimeError("stale AT-SPI node")

        class _FreshAction:
            nActions = 1

            def getName(self, _idx: int) -> str:
                return "Press"

            def doAction(self, _idx: int) -> bool:
                nonlocal fresh_presses
                fresh_presses += 1
                tab_list.name = "GDB Console"
                fresh_tab._states = _MockStateSet(["enabled", "selected"])
                return True

        stale_tab.queryAction = lambda: _StaleAction()  # type: ignore[attr-defined]
        fresh_tab.queryAction = lambda: _FreshAction()  # type: ignore[attr-defined]

        select_bottom_tab(frame, "GDB Console", timeout=1.0, interval=0.01, press_interval=0.02)
        self.assertEqual(fresh_presses, 1)
        self.assertEqual(tab_list.name, "GDB Console")

    def test_select_bottom_tab_raises_timeout_when_tab_never_selects(self) -> None:
        frame = _make_full_views_frame()
        tab_list = frame[0][1][0][1]
        gdb_tab = next(c for c in tab_list._children if c.name == "GDB Console")

        class _NoopAction:
            nActions = 1

            def getName(self, _idx: int) -> str:
                return "Press"

            def doAction(self, _idx: int) -> bool:
                return True

        gdb_tab.queryAction = lambda: _NoopAction()  # type: ignore[attr-defined]

        with self.assertRaises(TimeoutError) as ctx:
            select_bottom_tab(frame, "GDB Console", timeout=0.08, interval=0.01, press_interval=0.02)
        self.assertIn("GDB Console", str(ctx.exception))

    def test_cfg_stats_parser_and_decompiler_text_finder(self) -> None:
        self.assertEqual(parse_cfg_stats_label("BB:18 E:24"), (18, 24))
        self.assertEqual(parse_cfg_stats_label("BB: 4  E: 0"), (4, 0))
        self.assertIsNone(parse_cfg_stats_label("DISASM"))

        decomp_node = _MockNode("", "text", states=["enabled", "read-only", "multi-line", "showing", "visible"])

        class _MockText:
            def __init__(self, txt: str) -> None:
                self._txt = txt
                self.characterCount = len(txt)

            def getText(self, start: int, end: int) -> str:
                return self._txt[start:end]

        sample_c = (
            "// Heuristic Pseudo-C (lifted from disassembly; not full SSA)\n"
            "// Symbol: main\n"
            "/* unknown signature */ main(...) {\n"
            "loc_0x004004f0:\n"
            "  return eax;\n"
            "}\n"
        )
        source_tab = _MockNode(
            "main.c",
            "text",
            states=["enabled", "editable", "multi-line", "showing", "visible"],
        )
        source_tab.queryText = lambda: _MockText("int main(void) {\n  return 0;\n}\n")  # type: ignore[attr-defined]
        decomp_node.name = DECOMPILER_ACCESSIBLE_NAME
        decomp_node.queryText = lambda: _MockText(sample_c)  # type: ignore[attr-defined]
        # Ensure a nested RegisterView splitter at depth 3 before MainVerticalSplitter
        # and an editable C source editor tab do not shadow the decompiler pane.
        nested_reg_splitter = _MockNode(
            "Registers",
            "panel",
            [_MockNode("", "filler", [_MockNode("", "split pane", [])])],
        )
        frame = _MockNode(
            "GridLock",
            "frame",
            [nested_reg_splitter, _MockNode("", "split pane", [source_tab, decomp_node])],
        )
        found_txt = find_decompiler_text(frame)
        self.assertIn("Heuristic Pseudo-C", found_txt)
        ok_pc, errs_pc = validate_heuristic_pseudo_c(found_txt, expected_symbol="main")
        self.assertTrue(ok_pc, f"Unexpected pseudo-C errors: {errs_pc}")

        # Editable C source tab alone must never be returned by find_decompiler_text.
        src_only_frame = _MockNode(
            "GridLock", "frame", [_MockNode("", "split pane", [source_tab])]
        )
        self.assertEqual(find_decompiler_text(src_only_frame), "")

    def test_t051_disasm_rows_zoom_and_address_helpers(self) -> None:
        listing = (
            "; === section .text ===\n"
            "00000000004004f0 <main>:\n"
            "0x004004f0 <main+0>: push rbp\n"
            "0x004004f1 <main+1>: mov rbp, rsp\n"
        )
        rows = parse_disasm_instruction_rows(listing)
        self.assertEqual([(r[0], r[1]) for r in rows], [(2, 0x4004F0), (3, 0x4004F1)])

        ok_addr, _ = verify_disasm_contains_address(
            listing, "main @ 0x4004f0", 0x4004F0, require_listing_match=True
        )
        self.assertTrue(ok_addr)
        bad_addr, _ = verify_disasm_contains_address(
            listing, "main @ 0x401240", 0x401240, require_listing_match=True
        )
        self.assertFalse(bad_addr)
        ok_badge_only, _ = verify_disasm_contains_address(
            listing, "main @ 0x403024", 0x403024, require_listing_match=False
        )
        self.assertTrue(ok_badge_only)

        self.assertEqual(parse_zoom_percent("Zoom: 115%"), 115)
        self.assertIsNone(parse_zoom_percent("DISASM"))

        # Missing CFG zoom controls report 'missing' cleanly.
        empty_disasm = _MockNode("DisassemblyView", "filler", [])
        st_miss, _ = verify_cfg_zoom_controls(empty_disasm)
        self.assertEqual(st_miss, "missing")

        # Present CFG zoom controls must update zoom indicator on Zoom In/Out/Reset.
        zoom_state = {"pct": 100}
        zoom_lbl = _MockNode("100%", "label")

        def _make_btn(name: str, delta: int | None) -> _MockNode:
            btn = _MockNode(name, "button")

            class _Act:
                nActions = 1

                def getName(self, _idx: int) -> str:
                    return "Press"

                def doAction(self, _idx: int) -> bool:
                    zoom_state["pct"] = 100 if delta is None else zoom_state["pct"] + delta
                    zoom_lbl.name = f"{zoom_state['pct']}%"
                    return True

            btn.queryAction = lambda: _Act()  # type: ignore[attr-defined]
            return btn

        disasm_with_zoom = _MockNode(
            "DisassemblyView",
            "filler",
            [
                zoom_lbl,
                _make_btn("Zoom In", 20),
                _make_btn("Zoom Out", -20),
                _make_btn("Reset Zoom", None),
            ],
        )
        st_ok, detail_ok = verify_cfg_zoom_controls(disasm_with_zoom)
        self.assertEqual(st_ok, "ok")
        self.assertIn("120%", detail_ok)

        # Fake/source-like text fails validate_heuristic_pseudo_c.
        bad_pc, bad_errs = validate_heuristic_pseudo_c("int main(void) { return 0; }\n" * 3)
        self.assertFalse(bad_pc)
        self.assertTrue(any("Heuristic Pseudo-C" in e for e in bad_errs))

    def test_verify_dynamic_telemetry_label_checks_arch_and_paused_symbol(self) -> None:
        good = (
            "ARCH: x86_64 | [STEPPING: RANK 0] | RANK 0 [COORDINATOR] | "
            "sym.hash_double_array @ 0x00400496 | STATUS: STOPPED"
        )
        ok, errs = verify_dynamic_telemetry_label(
            good, expected_arch="x86_64", expected_symbol="hash_double_array"
        )
        self.assertTrue(ok, f"Unexpected errors: {errs}")

        hardcoded = (
            "ARCH: x86_64 | [STEPPING: RANK 0] | RANK 0 [COORDINATOR] | "
            "sym.main @ 0x00400496 | STATUS: STOPPED"
        )
        bad_ok, bad_errs = verify_dynamic_telemetry_label(
            hardcoded, expected_arch="x86_64", expected_symbol="hash_double_array"
        )
        self.assertFalse(bad_ok)
        self.assertTrue(any("sym.main" in e for e in bad_errs))

        wrong_arch_ok, arch_errs = verify_dynamic_telemetry_label(
            good, expected_arch="aarch64", expected_symbol="hash_double_array"
        )
        self.assertFalse(wrong_arch_ok)
        self.assertTrue(any("aarch64" in e for e in arch_errs))


if __name__ == "__main__":
    unittest.main()
