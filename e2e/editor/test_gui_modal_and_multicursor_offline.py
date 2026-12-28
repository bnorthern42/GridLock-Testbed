"""Offline unit tests for e2e/test_gui_modal_and_multicursor.py (no live display
required).
"""

from __future__ import annotations

import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.editor.test_gui_modal_and_multicursor import (  # noqa: E402
    DEFAULT_SEVEN_WIRED_CHORDS,
    format_modal_report,
    validate_keybindings_config,
    verify_batch_edit_and_undo,
    verify_emacs_advanced_disk_state,
    verify_vim_advanced_disk_state,
    write_modal_config,
)


class TestGuiModalAndMulticursorOffline(unittest.TestCase):
    """Covers modal config generation, multi-cursor batch edit + atomic undo
    assertions, and report formatting.
    """

    def test_write_modal_config_writes_valid_toml_for_vim_emacs_and_default(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-modal-cfg-") as tmp:
            root = Path(tmp)

            vim_path = write_modal_config(
                root / "vim_cfg",
                vim_mode=True,
                emacs_mode=False,
                leader_key="Space",
                which_key_delay_ms=150,
            )
            self.assertTrue(vim_path.is_file())
            vim_data = tomllib.loads(vim_path.read_text(encoding="utf-8"))
            self.assertEqual(vim_data["schema_version"], 1)
            self.assertEqual(vim_data["editor"]["input_mode"], "vim")
            self.assertEqual(vim_data["editor"]["leader_key"], "Space")
            self.assertEqual(vim_data["editor"]["which_key_delay_ms"], 150)
            for legacy_key in ("vim_mode", "emacs_mode", "what_key_delay_ms"):
                self.assertNotIn(legacy_key, vim_data["editor"])

            emacs_path = write_modal_config(
                root / "emacs_cfg",
                vim_mode=False,
                emacs_mode=True,
                leader_key="Space",
                which_key_delay_ms=150,
            )
            emacs_data = tomllib.loads(emacs_path.read_text(encoding="utf-8"))
            self.assertEqual(emacs_data["schema_version"], 1)
            self.assertEqual(emacs_data["editor"]["input_mode"], "emacs")
            for legacy_key in ("vim_mode", "emacs_mode", "what_key_delay_ms"):
                self.assertNotIn(legacy_key, emacs_data["editor"])

            def_path = write_modal_config(
                root / "def_cfg",
                vim_mode=False,
                emacs_mode=False,
                leader_key="Space",
                which_key_delay_ms=200,
            )
            def_data = tomllib.loads(def_path.read_text(encoding="utf-8"))
            self.assertEqual(def_data["schema_version"], 1)
            self.assertEqual(def_data["editor"]["input_mode"], "default")
            self.assertEqual(def_data["editor"]["which_key_delay_ms"], 200)
            for legacy_key in ("vim_mode", "emacs_mode", "what_key_delay_ms"):
                self.assertNotIn(legacy_key, def_data["editor"])

    def test_verify_batch_edit_and_undo_checks_all_lines_and_atomicity(self) -> None:
        before = ["alpha FOO_TOKEN 1", "beta FOO_TOKEN 2", "gamma FOO_TOKEN 3"]
        after = ["alpha BAR_EDIT 1", "beta BAR_EDIT 2", "gamma BAR_EDIT 3"]
        undone = list(before)
        redone = list(after)

        res = verify_batch_edit_and_undo(before, after, undone, "BAR_EDIT", redone_lines=redone)
        self.assertEqual(res["updated_lines"], 3)
        self.assertTrue(res["atomic_undo"])
        self.assertTrue(res["atomic_redo"])

        # Partial edit (only 2 of 3 lines updated) must fail
        partial_after = ["alpha BAR_EDIT 1", "beta BAR_EDIT 2", "gamma FOO_TOKEN 3"]
        with self.assertRaises(AssertionError):
            verify_batch_edit_and_undo(before, partial_after, undone, "BAR_EDIT")

        # Non-atomic undo (left 1 line modified) must fail
        partial_undo = ["alpha FOO_TOKEN 1", "beta BAR_EDIT 2", "gamma FOO_TOKEN 3"]
        with self.assertRaises(AssertionError):
            verify_batch_edit_and_undo(before, after, partial_undo, "BAR_EDIT")

        # Broken redo must fail
        bad_redo = ["alpha FOO_TOKEN 1", "beta BAR_EDIT 2", "gamma BAR_EDIT 3"]
        with self.assertRaises(AssertionError):
            verify_batch_edit_and_undo(before, after, undone, "BAR_EDIT", redone_lines=bad_redo)

    def test_format_modal_report_renders_aligned_table(self) -> None:
        rows = [
            {
                "feature": "Vim Modal Editing",
                "mode": "vim",
                "verified": "NORMAL->INSERT->NORMAL, j/w/x/dd, u/Ctrl+R",
                "status": "PASS",
            },
            {
                "feature": "Which-Key Leader Popup",
                "mode": "vim (Space, 150ms)",
                "verified": "Popup rendered & dismissed via Escape",
                "status": "PASS",
            },
            {
                "feature": "Emacs Chords",
                "mode": "emacs",
                "verified": "Ctrl+A/E/K/Y verified",
                "status": "PASS",
            },
            {
                "feature": "Multi-Cursor Batch + Atomic Undo/Redo",
                "mode": "default (Ctrl+D)",
                "verified": "3/3 lines replaced, undone & redone atomically",
                "status": "PASS",
            },
        ]
        table = format_modal_report(rows)
        for col in ("feature", "mode", "verified", "status"):
            self.assertIn(col, table)
        self.assertIn("Vim Modal Editing", table)
        self.assertIn("Which-Key Leader Popup", table)
        self.assertIn("Multi-Cursor Batch + Atomic Undo/Redo", table)
        self.assertEqual(len(table.splitlines()), 6)

    def test_validate_keybindings_and_advanced_modal_helpers(self) -> None:
        self.assertEqual(len(DEFAULT_SEVEN_WIRED_CHORDS), 7)
        with tempfile.TemporaryDirectory(prefix="gl-kb-off-") as tmp:
            cfg = Path(tmp) / "config.toml"
            cfg.write_text(
                "schema_version = 1\n\n"
                "[keybindings]\n"
                '"view.toggle_zen_mode" = "Ctrl+Alt+Shift+K"\n',
                encoding="utf-8",
            )
            ok, errs, kb = validate_keybindings_config(
                cfg,
                expected_shortcut="Ctrl+Alt+Shift+K",
                expected_action_substr="zen",
            )
            self.assertTrue(ok, f"Unexpected errors: {errs}")
            self.assertEqual(kb["view.toggle_zen_mode"], "Ctrl+Alt+Shift+K")

            bad_ok, _, _ = validate_keybindings_config(
                cfg, expected_shortcut="Ctrl+Shift+X", expected_action_substr="zen"
            )
            self.assertFalse(bad_ok)

        ok_v, errs_v = verify_vim_advanced_disk_state(
            after_block=["BLK_one foo", "BLK_two foo", "BLK_three foo", "four end"],
            after_register_put=[
                "BLK_one foo",
                "BLK_two foo",
                "BLK_three foo",
                "four end",
                "BLK_one foo",
            ],
            after_macro=["BLK_one foo_MAC", "BLK_two foo_MAC", "BLK_three foo"],
            after_substitute="BLK_one BAR\nBLK_two BAR\n",
            after_dif="int alpha_fn(void) {\n}\n",
            after_daf="int alpha_fn(void) {\n}\n",
        )
        self.assertTrue(ok_v, f"Unexpected Vim errors: {errs_v}")

        ok_e, errs_e = verify_emacs_advanced_disk_state(
            "B_alpha_F beta\nFIRST_KILL\n",
            "ALL_REPLACED\n",
        )
        self.assertTrue(ok_e, f"Unexpected Emacs errors: {errs_e}")


if __name__ == "__main__":
    unittest.main()
