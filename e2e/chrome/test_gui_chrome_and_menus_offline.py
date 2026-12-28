"""Offline unit tests for e2e/test_gui_chrome_and_menus.py (no live display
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

from e2e.chrome.chrome_window_view_helpers import (  # noqa: E402
    audit_window_menu_inventory,
    EXPECTED_VIEW_MODE_LABELS,
    EXPECTED_WINDOW_TOP_ACTIONS,
    validate_exclusive_view_mode_radio,
)
from e2e.chrome.test_gui_chrome_and_menus import (  # noqa: E402
    audit_menu_bar_hygiene,
    check_address_space_toolbar,
    check_main_toolbar,
    check_menu_bar,
    check_window_chrome,
    detect_seek_error_feedback,
    parse_pc_seek_address,
    parse_section_label_address,
    seed_breadcrumb_overflow_workspace,
    seed_session_snapshot_fixtures,
    validate_session_snapshots_menu_items,
)


class _MockStateVal:
    def __init__(self, label: str) -> None:
        self._label = label

    def __str__(self) -> str:
        return self._label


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
        self._states = _MockStateSet(states if states is not None else ["STATE_ENABLED"])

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


def _make_full_mock_frame(
    *,
    omit_toolbar_name: str | None = None,
    omit_menu: str | None = None,
) -> _MockNode:
    build_menu = _MockNode(
        "",
        "menu",
        [
            _MockNode("Build Target (Ctrl+B)", "menu item"),
            _MockNode("Clean Target", "menu item"),
            _MockNode("Rebuild Target", "menu item"),
            _MockNode("Reconfigure Build Directory", "menu item"),
        ],
    )
    step_into_menu = _MockNode(
        "",
        "menu",
        [
            _MockNode("Step Instruction (stepi)", "menu item"),
            _MockNode("Step Over Instruction (nexti) (Ctrl+Shift+F10)", "menu item"),
        ],
    )
    toolbar_children = [
        _MockNode("More Toolbar Actions", "check box"),
        _MockNode("asm_host_demo (build/bin)", "combo box"),
        _MockNode("Default Config", "combo box"),
        _MockNode("Config", "push button menu"),
        _MockNode("MPI Rank Count", "spin button"),
        _MockNode("Build", "push button menu", [build_menu]),
        _MockNode("Step Over", "button"),
        _MockNode("Step Into", "push button menu", [step_into_menu]),
        _MockNode("Step Out", "button"),
        _MockNode("Run to Cursor", "button"),
        _MockNode("All Ranks", "combo box"),
        _MockNode("Pause", "button"),
        _MockNode("Pause All Ranks", "button"),
        _MockNode("Stop Session", "button"),
        _MockNode("Record Execution History", "check box"),
        _MockNode("Back", "button"),
        _MockNode("Rev", "button"),
        _MockNode("Navigate Back", "button"),
        _MockNode("Navigate Forward", "button"),
        _MockNode("Search Everywhere", "button"),
        _MockNode("Go to Address or Symbol", "text"),
        _MockNode("SOURCE", "check box", states=["STATE_ENABLED", "STATE_CHECKED"]),
        _MockNode("DEBUG", "check box"),
        _MockNode("BINARY", "check box"),
        _MockNode("Run", "button"),
        _MockNode("Continue", "button"),
    ]
    if omit_toolbar_name is not None:
        toolbar_children = [c for c in toolbar_children if c.name != omit_toolbar_name]
    main_toolbar = _MockNode("Main Toolbar", "tool bar", toolbar_children)

    addr_toolbar = _MockNode(
        "Address Space Navigation",
        "tool bar",
        [
            _MockNode("More Address Space Navigation Actions", "check box"),
            _MockNode(
                "",
                "filler",
                [
                    _MockNode(".plt 0x400360", "label"),
                    _MockNode(".text 0x400380 (sym.main)", "label"),
                    _MockNode(".rodata 0x402170", "label"),
                    _MockNode(".data 0x404008", "label"),
                    _MockNode("stack", "label"),
                ],
            ),
        ],
    )

    chrome_filler = _MockNode(
        "",
        "filler",
        [
            _MockNode("Minimize", "button"),
            _MockNode("Maximize", "button"),
            _MockNode("Close", "button"),
        ],
    )

    submenu_specs = {
        "File": ["New Project...", "Open Workspace..."],
        "Edit": ["Undo", "Preferences..."],
        "Refactor": [],
        "View": ["Command Palette...", "Git Panel"],
        "Debug": ["Run Target", "Stop Session"],
        "VCS": ["Open Git Dock"],
        "Tools": ["Build Target", "Reload init.lua"],
        "Window": [],
        "Help": ["About GridLock"],
    }
    menu_nodes: list[_MockNode] = []
    for title, items in submenu_specs.items():
        if title == omit_menu:
            continue
        sub_nodes = [_MockNode("", "menu", [_MockNode(it, "menu item") for it in items])] if items else []
        menu_nodes.append(_MockNode(title, "menu item", sub_nodes))
    menu_bar = _MockNode("", "menu bar", menu_nodes)

    return _MockNode(
        "GridLock - gridlock-testbed",
        "frame",
        [main_toolbar, addr_toolbar, menu_bar, chrome_filler],
    )


class TestGuiChromeAndMenusOffline(unittest.TestCase):
    """Validates toolbar, address-space bar, window chrome, and menu bar check
    helpers offline.
    """

    def test_main_toolbar_completeness_passes_and_reports_missing_control(self) -> None:
        full_frame = _make_full_mock_frame()
        found = check_main_toolbar(full_frame)
        self.assertIn("MPI Rank Count", found)
        self.assertIn("Go to Address or Symbol", found)
        self.assertIn("Build", found)

        incomplete_frame = _make_full_mock_frame(omit_toolbar_name="MPI Rank Count")
        with self.assertRaises(AssertionError) as ctx:
            check_main_toolbar(incomplete_frame)
        self.assertIn("MPI Rank Count", str(ctx.exception))

    def test_menu_bar_completeness_passes_and_reports_missing_menu(self) -> None:
        full_frame = _make_full_mock_frame()
        menus = check_menu_bar(full_frame)
        self.assertEqual(len(menus), 9)
        self.assertIn("VCS", menus)

        missing_vcs = _make_full_mock_frame(omit_menu="VCS")
        with self.assertRaises(AssertionError) as ctx:
            check_menu_bar(missing_vcs)
        self.assertIn("VCS", str(ctx.exception))

    def test_address_space_toolbar_matches_section_prefixes(self) -> None:
        full_frame = _make_full_mock_frame()
        sections = check_address_space_toolbar(full_frame)
        self.assertEqual(set(sections.keys()), {".plt", ".text", ".rodata", ".data", "stack"})

        # Remove .rodata and ensure clear failure
        addr_bar = full_frame[1]
        addr_bar[1]._children = [c for c in addr_bar[1]._children if not c.name.startswith(".rodata")]
        with self.assertRaises(AssertionError) as ctx:
            check_address_space_toolbar(full_frame)
        self.assertIn(".rodata", str(ctx.exception))

    def test_window_chrome_verifies_minimize_maximize_close_enabled(self) -> None:
        full_frame = _make_full_mock_frame()
        chrome = check_window_chrome(full_frame)
        self.assertEqual(set(chrome.keys()), {"Minimize", "Maximize", "Close"})

    def test_address_parsers_extract_hex_addresses_cleanly(self) -> None:
        self.assertEqual(
            parse_pc_seek_address("ARCH: x86_64 | MPI RANK: 0 | PC/SEEK: 0x00401240 | STATUS: IDLE"),
            0x401240,
        )
        self.assertEqual(
            parse_pc_seek_address(
                "ARCH: x86_64 | [STEPPING: RANK 0] | RANK 0 [COORDINATOR] | sym.main @ 0x00400360 | STATUS: PAUSED"
            ),
            0x400360,
        )
        self.assertIsNone(parse_pc_seek_address("ARCH: x86_64 | STATUS: IDLE"))
        self.assertEqual(parse_section_label_address(".plt 0x400360"), 0x400360)
        self.assertEqual(parse_section_label_address(".text 0x4003b0 (sym.main)"), 0x4003B0)
        self.assertEqual(parse_section_label_address("stack 0x7fffffffe000"), 0x7FFFFFFFE000)
        self.assertIsNone(parse_section_label_address("stack"))

    def test_audit_menu_bar_hygiene_enforces_direct_cap_and_depth_1(self) -> None:
        ok_frame = _make_full_mock_frame()
        mb = ok_frame[2]
        report = audit_menu_bar_hygiene(
            mb,
            expected_menus=("File", "Edit", "View", "Debug", "VCS", "Tools", "Help"),
            max_direct_items=12,
            max_submenu_depth=1,
        )
        self.assertEqual(report["File"]["direct_count"], 2)
        self.assertEqual(report["File"]["max_depth"], 0)

        # Exceeding 12 direct items must raise
        bloated = _MockNode(
            "",
            "menu bar",
            [
                _MockNode(
                    "File",
                    "menu item",
                    [
                        _MockNode(
                            "",
                            "popup menu",
                            [_MockNode(f"Item {i}", "menu item") for i in range(13)],
                        )
                    ],
                )
            ],
        )
        with self.assertRaises(AssertionError) as ctx_cap:
            audit_menu_bar_hygiene(bloated, expected_menus=("File",))
        self.assertIn("13 direct items", str(ctx_cap.exception))

        # Depth-2 nested submenu must raise
        deep_nested = _MockNode(
            "",
            "menu bar",
            [
                _MockNode(
                    "Tools",
                    "menu item",
                    [
                        _MockNode(
                            "",
                            "popup menu",
                            [
                                _MockNode(
                                    "Sub1",
                                    "menu item",
                                    [
                                        _MockNode(
                                            "",
                                            "popup menu",
                                            [
                                                _MockNode(
                                                    "Sub2",
                                                    "menu item",
                                                    [
                                                        _MockNode(
                                                            "",
                                                            "popup menu",
                                                            [_MockNode("Leaf", "menu item")],
                                                        )
                                                    ],
                                                )
                                            ],
                                        )
                                    ],
                                )
                            ],
                        )
                    ],
                )
            ],
        )
        with self.assertRaises(AssertionError) as ctx_depth:
            audit_menu_bar_hygiene(deep_nested, expected_menus=("Tools",))
        self.assertIn("submenu depth 2", str(ctx_depth.exception))

    def test_session_snapshot_and_breadcrumb_fixture_helpers(self) -> None:
        valid_items = [
            "Save Named Snapshot...",
            *[f"snap_{i:02d}" for i in range(15, 5, -1)],
            "Manage / Load Snapshot...",
        ]
        summary = validate_session_snapshots_menu_items(valid_items, total_seeded=15, max_visible=10)
        self.assertEqual(len(summary["visible_snapshots"]), 10)
        self.assertTrue(summary["has_overflow_action"])

        # Missing overflow action must fail when > 10 seeded
        with self.assertRaises(AssertionError):
            validate_session_snapshots_menu_items(valid_items[:-1], total_seeded=15, max_visible=10)

        with tempfile.TemporaryDirectory(prefix="gl-hygiene-off-") as td:
            ws = Path(td)
            snaps = seed_session_snapshot_fixtures(ws, count=15)
            self.assertEqual(len(snaps), 15)
            self.assertTrue(snaps[0].stat().st_mtime < snaps[-1].stat().st_mtime)

            bc = seed_breadcrumb_overflow_workspace(
                ws, file_count=25, symbol_count=25, large_dir_file_count=50
            )
            self.assertEqual(len(list(bc["medium_dir"].glob("*.cpp"))), 25)
            self.assertEqual(len(list(bc["large_dir"].glob("*.cpp"))), 50)
            self.assertIn("int fn_25(", bc["primary_file"].read_text(encoding="utf-8"))

    def test_detect_seek_error_feedback_distinguishes_clean_error_from_corrupted_pc(self) -> None:
        ok, _ = detect_seek_error_feedback(
            ["ARCH: x86_64 | PC/SEEK: 0x00402000 | STATUS: IDLE", "Invalid address or symbol: 0xdeadbeef_invalid"],
            invalid_token="0xdeadbeef_invalid",
            prev_pc_seek=0x402000,
            curr_pc_seek=0x402000,
        )
        self.assertTrue(ok)

        bad_corrupt, reason1 = detect_seek_error_feedback(
            ["ARCH: x86_64 | PC/SEEK: 0xdeadbeef_invalid | STATUS: IDLE"],
            invalid_token="0xdeadbeef_invalid",
            prev_pc_seek=0x402000,
            curr_pc_seek=None,
        )
        self.assertFalse(bad_corrupt)
        self.assertIn("corrupted PC/SEEK", reason1)

        bad_silent, reason2 = detect_seek_error_feedback(
            ["ARCH: x86_64 | PC/SEEK: 0x00402000 | STATUS: IDLE"],
            invalid_token="0xdeadbeef_invalid",
            prev_pc_seek=0x402000,
            curr_pc_seek=0x402000,
        )
        self.assertFalse(bad_silent)
        self.assertIn("No error feedback", reason2)

    def test_window_menu_inventory_and_view_mode_radio_helpers(self) -> None:
        submenus = {
            "Move Current Pane To": ["Bottom", "Left", "Right"],
            "Workspace Perspective": [
                "Source Perspective",
                "Debug Perspective",
                "Binary Perspective",
            ],
            "Sidebar Docks": [
                "Project / Files",
                "Variables",
                "Watch",
                "Call Stack",
                "Breakpoints",
                "Symbols",
                "Server Rack",
            ],
            "Debug & HPC Panels": [
                "Memory View",
                "GDB / LLDB Console",
                "Evaluator",
                "MPI Diagnostics",
                "OpenMP Inspector",
                "OS Threads & Locks",
                "Collective Alignment",
                "Differential Grid",
            ],
            "Workspace & Tool Panels": [
                "Build Output",
                "Code Diagnostics",
                "Program Output",
                "Find in Files",
                "Terminal",
                "Git",
                "Reference Manual",
                "Caliper Report",
                "Package Manager",
                "Execution Control",
            ],
        }
        ok, errs, total = audit_window_menu_inventory(
            EXPECTED_WINDOW_TOP_ACTIONS, submenus, min_total_actions=30
        )
        self.assertTrue(ok, f"Unexpected inventory errors: {errs}")
        self.assertEqual(total, 37)

        bad_ok, bad_errs, _ = audit_window_menu_inventory(
            ("Reset Layout",), {"Move Current Pane To": ["Bottom"]}, min_total_actions=30
        )
        self.assertFalse(bad_ok)
        self.assertTrue(any("Sidebar Docks" in e for e in bad_errs))

        radio_map = {lbl: (lbl == EXPECTED_VIEW_MODE_LABELS[2]) for lbl in EXPECTED_VIEW_MODE_LABELS}
        ok_r, errs_r = validate_exclusive_view_mode_radio(
            radio_map, EXPECTED_VIEW_MODE_LABELS[2]
        )
        self.assertTrue(ok_r, f"Unexpected radio errors: {errs_r}")

        radio_map[EXPECTED_VIEW_MODE_LABELS[0]] = True
        bad_r, errs_br = validate_exclusive_view_mode_radio(
            radio_map, EXPECTED_VIEW_MODE_LABELS[2]
        )
        self.assertFalse(bad_r)
        self.assertTrue(any("Multiple View Mode" in e for e in errs_br))


if __name__ == "__main__":
    unittest.main()
