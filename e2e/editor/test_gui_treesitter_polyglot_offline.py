"""Offline unit tests for e2e/test_gui_treesitter_polyglot.py (no display or
GridLock binary required).
"""

from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

from e2e.editor.test_gui_treesitter_polyglot import (  # noqa: E402
    discover_polyglot_source_files,
    format_treesitter_report,
    generate_oversized_source,
    REQUIRED_LANGUAGES,
    write_treesitter_config,
)


class TestGuiTreesitterPolyglotOffline(unittest.TestCase):
    """Verify source discovery, TOML config generation, oversized fixture builder,
    and summary table.
    """

    def test_discover_polyglot_source_files_covers_all_required_languages(self) -> None:
        discovered = discover_polyglot_source_files(REPO_ROOT)
        self.assertEqual(set(discovered.keys()), set(REQUIRED_LANGUAGES))
        for lang, src_path in discovered.items():
            self.assertIsInstance(src_path, Path, f"Expected Path for {lang}")
            self.assertTrue(src_path.is_file(), f"Missing discovered source for {lang}: {src_path}")
            self.assertGreater(src_path.stat().st_size, 0, f"Empty source file for {lang}: {src_path}")

    def test_write_treesitter_config_emits_valid_toml_with_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            written = write_treesitter_config(
                cfg_path,
                enabled=True,
                lang_overrides={
                    "c": {"enabled": False, "highlight": False},
                    "rust": {"enabled": True, "highlight": True, "folds": True},
                },
                on_missing_grammar="plain",
                max_file_size_kb=64,
            )
            self.assertEqual(written, cfg_path.resolve())
            parsed = tomllib.loads(written.read_text(encoding="utf-8"))
            self.assertEqual(parsed["treesitter"]["enabled"], True)
            self.assertEqual(parsed["treesitter"]["on_missing_grammar"], "plain")
            self.assertEqual(parsed["treesitter"]["max_file_size_kb"], 64)
            self.assertEqual(parsed["treesitter"]["languages"]["c"]["enabled"], False)
            self.assertEqual(parsed["treesitter"]["languages"]["c"]["highlight"], False)
            self.assertEqual(parsed["treesitter"]["languages"]["rust"]["enabled"], True)
            self.assertEqual(parsed["treesitter"]["languages"]["rust"]["folds"], True)

            # Fallback normalization check
            written_fb = write_treesitter_config(
                Path(tmp),
                enabled=False,
                lang_overrides={},
                on_missing_grammar="fallback",
                max_file_size_kb=512,
            )
            parsed_fb = tomllib.loads(written_fb.read_text(encoding="utf-8"))
            self.assertEqual(parsed_fb["treesitter"]["enabled"], False)
            self.assertEqual(parsed_fb["treesitter"]["on_missing_grammar"], "fallback")
            self.assertEqual(parsed_fb["treesitter"]["max_file_size_kb"], 512)

    def test_generate_oversized_source_exceeds_size_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            size_kb = 48
            out_file = generate_oversized_source(Path(tmp), size_kb)
            self.assertTrue(out_file.is_file())
            self.assertGreater(out_file.stat().st_size, size_kb * 1024)
            text = out_file.read_text(encoding="utf-8")
            self.assertIn("int main(", text)

    def test_format_treesitter_report_renders_required_columns(self) -> None:
        table = format_treesitter_report(
            [
                {
                    "lang": "c",
                    "opened": "yes",
                    "ast_outline": "3 syms",
                    "folding": "ok",
                    "ts_toggle": "ok",
                    "status": "PASS",
                },
                {
                    "lang": "rust",
                    "opened": "yes",
                    "ast_outline": "2 syms",
                    "folding": "ok",
                    "ts_toggle": "n/a",
                    "status": "PASS",
                },
            ]
        )
        for col in ("lang", "opened", "ast_outline", "folding", "ts_toggle", "status"):
            self.assertIn(col, table)
        self.assertIn("c", table)
        self.assertIn("rust", table)


if __name__ == "__main__":
    unittest.main()
