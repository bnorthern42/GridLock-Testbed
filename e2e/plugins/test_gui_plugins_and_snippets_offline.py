"""Offline unit tests for e2e/test_gui_plugins_and_snippets.py (no live display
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

from e2e.plugins.test_gui_plugins_and_snippets import (  # noqa: E402
    create_temp_lua_workspace,
    detect_hot_reload_banner,
    verify_declarative_surface_markers,
    verify_plugins_menu_accessible,
    verify_snippet_expansion_result,
    verify_snippet_in_toml,
    write_declarative_ui_surfaces_c99_source,
    write_layered_snippet_packs,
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


class TestGuiPluginsAndSnippetsOffline(unittest.TestCase):
    """Validates temp Lua/snippet workspace creation, Plugins submenu check, and
    Hot-Reload banner detection.
    """

    def test_create_temp_lua_workspace_writes_valid_and_malformed_lua(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-lua-ws-") as tmp:
            ws = create_temp_lua_workspace(tmp, valid=True)
            self.assertTrue(ws["config_dir"].is_dir())
            self.assertTrue(ws["workspace_dir"].is_dir())
            self.assertTrue(ws["init_lua"].is_file())
            self.assertTrue(ws["snippets_toml"].is_file())
            self.assertTrue(ws["source_file"].is_file())
            valid_lua = ws["init_lua"].read_text(encoding="utf-8")
            self.assertIn("gridlock", valid_lua.lower())
            self.assertNotIn("{{{", valid_lua)

            bad = create_temp_lua_workspace(tmp, valid=False)
            bad_lua = bad["init_lua"].read_text(encoding="utf-8")
            self.assertIn("{{{", bad_lua)

    def test_verify_plugins_menu_accessible_passes_and_rejects_missing_manage_item(self) -> None:
        plugins_sub = _MockNode(
            "Plugins",
            "menu item",
            [
                _MockNode(
                    "",
                    "popup menu",
                    [
                        _MockNode("Manage / Install Plugins...", "menu item"),
                    ],
                )
            ],
        )
        info = verify_plugins_menu_accessible(plugins_sub)
        self.assertEqual(info["manage_plugins"].name, "Manage / Install Plugins...")

        broken = _MockNode("Plugins", "menu item", [_MockNode("", "popup menu", [])])
        with self.assertRaises(AssertionError):
            verify_plugins_menu_accessible(broken)

        with self.assertRaises(AssertionError):
            verify_plugins_menu_accessible(None)

    def test_detect_hot_reload_banner_returns_only_hot_reload_button(self) -> None:
        sb_with_banner = _MockNode(
            "",
            "status bar",
            [
                _MockNode("Hot-Reload Now", "button"),
                _MockNode("Restart GridLock Now", "button"),
            ],
        )
        btn = detect_hot_reload_banner(sb_with_banner)
        self.assertIsNotNone(btn)
        assert btn is not None
        self.assertEqual(btn.name, "Hot-Reload Now")

        sb_only_restart = _MockNode(
            "",
            "status bar",
            [
                _MockNode("Restart GridLock Now", "button"),
            ],
        )
        self.assertIsNone(detect_hot_reload_banner(sb_only_restart))

        sb_empty = _MockNode("", "status bar", [])
        self.assertIsNone(detect_hot_reload_banner(sb_empty))

    def test_snippet_toml_and_expansion_verifiers(self) -> None:
        sample_toml = '[[snippets]]\ntrigger = "gle2ex"\nname = "Custom"\nbody = "int v = 4242;"\n'
        self.assertTrue(verify_snippet_in_toml(sample_toml, "gle2ex"))
        self.assertFalse(verify_snippet_in_toml(sample_toml, "other_trig"))

        self.assertTrue(verify_snippet_expansion_result("int main() {\n  int e2e_expanded_var = 4242;\n}\n", "e2e_expanded_var = 4242"))
        self.assertFalse(verify_snippet_expansion_result("int main() { return 0; }\n", "e2e_expanded_var = 4242"))

    def test_declarative_ui_surfaces_probe_generator_and_marker_verifier(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-surf-c99-") as tmp:
            root = Path(tmp)
            event_log = root / "surface_events.log"
            src_path = write_declarative_ui_surfaces_c99_source(root, event_log)
            self.assertTrue(src_path.is_file())
            src = src_path.read_text(encoding="utf-8")
            for needle in (
                "GRIDLOCK_PANEL_DOCK_BOTTOM",
                "GRIDLOCK_PANEL_DOCK_RIGHT",
                "GRIDLOCK_PANEL_DOCK_POPUP",
                "GRIDLOCK_PANEL_CANVAS",
                "canvas_submit_commands",
                "canvas_blit_scalar_grid",
                "set_status_segment",
                "register_command",
                "E2E Bottom Panel",
                "E2E Right Panel",
                "E2E Popup Panel",
                "E2E 2D Canvas",
                "E2E-SURF-SEG",
                "E2E Surface Action",
                "MENU_CMD_CLICKED|ok=1",
                str(event_log.resolve()),
            ):
                self.assertIn(needle, src, f"Declarative UI surface C99 probe missing '{needle}'")

        missing_none = verify_declarative_surface_markers(
            ["E2E Bottom Panel", "E2E Right Panel", "E2E Popup Panel", "E2E 2D Canvas", "E2E-SURF-SEG"],
            ("E2E Bottom Panel", "E2E Right Panel", "E2E Popup Panel", "E2E 2D Canvas", "E2E-SURF-SEG"),
        )
        self.assertEqual(missing_none, [])

        missing_two = verify_declarative_surface_markers(
            ["E2E Bottom Panel", "E2E-SURF-SEG"],
            ("E2E Bottom Panel", "E2E Right Panel", "E2E Popup Panel"),
        )
        self.assertEqual(missing_two, ["E2E Right Panel", "E2E Popup Panel"])

    def test_write_layered_snippet_packs_creates_global_and_workspace_snippets_d(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-snip-layer-") as tmp:
            root = Path(tmp)
            cfg = root / "cfg"
            ws = root / "ws"
            packs = write_layered_snippet_packs(cfg, ws)
            g_text = packs["global_pack"].read_text(encoding="utf-8")
            w_text = packs["workspace_pack"].read_text(encoding="utf-8")
            self.assertEqual(packs["global_pack"].parent, cfg / "snippets.d")
            self.assertEqual(packs["workspace_pack"].parent, ws / ".gridlock" / "snippets.d")
            self.assertIn("${1:def_type} ${2:var_name} = $0;", g_text)
            self.assertIn("from_global_layer", g_text)
            self.assertIn("from_workspace_layer", w_text)


if __name__ == "__main__":
    unittest.main()
