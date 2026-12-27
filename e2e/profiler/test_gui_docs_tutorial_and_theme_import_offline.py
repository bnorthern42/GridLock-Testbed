#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_docs_tutorial_and_theme_import.py.

Verifies Base16 YAML, Vim (.vim), and Emacs (*-theme.el) theme fixture generation
(valid and malformed), canonical [appearance] config generation, imported TOML /
compiled QSS validation, and About dialog metadata verification.
"""

from __future__ import annotations

import re
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.profiler.test_gui_docs_tutorial_and_theme_import import (  # noqa: E402
    binary_supports_qt_sql,
    build_appearance_theme_config_toml,
    build_isolated_docset_env,
    create_disposable_sqlite_docset,
    find_compiled_imported_qss,
    PLUGIN_ABI_V22_HEX,
    stage_isolated_tutorial_tree,
    validate_imported_theme_toml,
    verify_about_abi_and_features,
    verify_about_metadata,
    verify_sqlite_docset_bundle,
    verify_system_info_markdown,
    write_sample_base16_yaml,
    write_sample_emacs_theme,
    write_sample_vim_theme,
)


class DocsTutorialAndThemeImportOfflineTests(unittest.TestCase):
    def test_write_sample_base16_yaml_valid_and_malformed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_theme_b16_") as td:
            valid_path = write_sample_base16_yaml(td, valid=True)
            self.assertTrue(valid_path.is_file())
            self.assertIn(valid_path.suffix, (".yaml", ".yml"))
            valid_txt = valid_path.read_text(encoding="utf-8")
            self.assertIn("scheme:", valid_txt)
            self.assertRegex(valid_txt, r'(?m)^base00:\s*["\']?#?[0-9a-fA-F]{6}["\']?')
            self.assertRegex(valid_txt, r'(?m)^base05:\s*["\']?#?[0-9a-fA-F]{6}["\']?')
            self.assertRegex(valid_txt, r'(?m)^base0D:\s*["\']?#?[0-9a-fA-F]{6}["\']?')

            bad_path = write_sample_base16_yaml(td, valid=False)
            self.assertTrue(bad_path.is_file())
            self.assertIn(bad_path.suffix, (".yaml", ".yml"))
            bad_txt = bad_path.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r'(?m)^base00:\s*["\']?#?[0-9a-fA-F]{6}["\']?\s*$', bad_txt))
            self.assertIsNone(re.search(r'(?m)^base05:\s*["\']?#?[0-9a-fA-F]{6}["\']?\s*$', bad_txt))

    def test_write_sample_vim_theme_valid_and_malformed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_theme_vim_") as td:
            valid_path = write_sample_vim_theme(td, valid=True)
            self.assertTrue(valid_path.is_file())
            self.assertEqual(valid_path.suffix, ".vim")
            valid_txt = valid_path.read_text(encoding="utf-8")
            self.assertIn("g:colors_name", valid_txt)
            self.assertRegex(valid_txt, r"(?m)^hi\s+Normal\s+.*guifg=#[0-9a-fA-F]{6}.*guibg=#[0-9a-fA-F]{6}")

            bad_path = write_sample_vim_theme(td, valid=False)
            self.assertTrue(bad_path.is_file())
            self.assertEqual(bad_path.suffix, ".vim")
            bad_txt = bad_path.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"gui(?:fg|bg)=#[0-9a-fA-F]{3,6}\b", bad_txt))

    def test_write_sample_emacs_theme_valid_and_malformed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_theme_el_") as td:
            valid_path = write_sample_emacs_theme(td, valid=True)
            self.assertTrue(valid_path.is_file())
            self.assertTrue(valid_path.name.endswith("-theme.el"))
            valid_txt = valid_path.read_text(encoding="utf-8")
            self.assertIn("(deftheme ", valid_txt)
            self.assertIn("custom-theme-set-faces", valid_txt)
            self.assertRegex(valid_txt, r'"#[0-9a-fA-F]{6}"')

            bad_path = write_sample_emacs_theme(td, valid=False)
            self.assertTrue(bad_path.is_file())
            self.assertTrue(bad_path.name.endswith("-theme.el"))
            bad_txt = bad_path.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r'"#[0-9a-fA-F]{3,6}"', bad_txt))

    def test_canonical_appearance_config_and_imported_toml_and_qss_validators(self) -> None:
        cfg_toml = build_appearance_theme_config_toml("imported_e2e_base16_aurora")
        parsed = tomllib.loads(cfg_toml)
        self.assertEqual(parsed.get("schema_version"), 1)
        self.assertNotIn("ui", parsed)
        self.assertEqual(parsed.get("appearance", {}).get("theme"), "imported_e2e_base16_aurora")

        with tempfile.TemporaryDirectory(prefix="gl_theme_val_") as td:
            cfg = Path(td) / "cfg"
            themes_dir = cfg / "themes"
            acss_dir = cfg / "cache" / "acss"
            themes_dir.mkdir(parents=True)
            acss_dir.mkdir(parents=True)

            good_toml = themes_dir / "imported_e2e_base16_aurora.toml"
            good_toml.write_text(
                '[theme]\n'
                'id = "imported_e2e_base16_aurora"\n'
                'display_name = "E2E Base16 Aurora"\n'
                'source_format = "base16"\n'
                'is_dark = true\n\n'
                '[swatches]\n'
                'canvas = "#11161f"\n'
                'header = "#18202d"\n'
                'border = "#253145"\n'
                'accent = "#528bff"\n'
                'text = "#e2eaf5"\n',
                encoding="utf-8",
            )
            validated = validate_imported_theme_toml(
                good_toml,
                expected_id="imported_e2e_base16_aurora",
                expected_display_name="E2E Base16 Aurora",
                expected_source_format="base16",
            )
            self.assertEqual(validated["theme"]["source_format"], "base16")
            self.assertEqual(validated["swatches"]["canvas"], "#11161f")

            with self.assertRaises(AssertionError):
                validate_imported_theme_toml(
                    good_toml,
                    expected_id="imported_e2e_base16_aurora",
                    expected_display_name="E2E Base16 Aurora",
                    expected_source_format="vim",
                )

            qss_path = acss_dir / "imported_e2e_base16_aurora-0.18.1.qss"
            qss_path.write_text("QWidget { color: #e2eaf5; }\n", encoding="utf-8")
            self.assertEqual(find_compiled_imported_qss(cfg, "imported_e2e_base16_aurora"), qss_path)
            self.assertIsNone(find_compiled_imported_qss(cfg, "imported_missing_theme"))

    def test_verify_about_metadata_checks_name_and_version(self) -> None:
        info = verify_about_metadata("GridLock Workstation v0.18.2\nMIT License\nQt 6.10")
        self.assertEqual(info["app"], "GridLock")
        self.assertEqual(info["version"], "0.18.2")

        info2 = verify_about_metadata("About GridLock\nVersion 1.2.3-rc1\nCopyright 2026")
        self.assertEqual(info2["version"], "1.2.3")

        with self.assertRaises(AssertionError):
            verify_about_metadata("Unknown App v0.18.2")

        with self.assertRaises(AssertionError):
            verify_about_metadata("GridLock Workstation (no version string)")

        with self.assertRaises(AssertionError):
            verify_about_metadata("")

    def test_create_and_verify_disposable_sqlite_docset(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_docset_off_") as td:
            docset_dir = create_disposable_sqlite_docset(td, bundle_name="GridLockOffline")
            self.assertEqual(docset_dir.name, "GridLockOffline.docset")
            rows = verify_sqlite_docset_bundle(docset_dir)
            names = [row[0] for row in rows]
            self.assertIn("GridlockE2eSolverInit", names)
            self.assertIn("GridlockE2eMeshPartition", names)

            # Removing a referenced HTML page must fail validation.
            (docset_dir / "Contents" / "Resources" / "Documents" / "gl_e2e_solver.html").unlink()
            with self.assertRaises(AssertionError):
                verify_sqlite_docset_bundle(docset_dir)

            with self.assertRaises(ValueError):
                create_disposable_sqlite_docset(td, bundle_name="../escape")

    def test_build_isolated_docset_env_and_qt_sql_probe(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_env_off_") as td:
            root = Path(td)
            fake_home = root / "home"
            real_home = root / "real_home"
            real_home.mkdir(parents=True)
            xauth_file = real_home / ".Xauthority"
            xauth_file.write_text("dummy", encoding="utf-8")

            env = build_isolated_docset_env(
                fake_home,
                fake_home / ".local" / "share",
                base_env={"HOME": str(real_home)},
            )
            self.assertEqual(env["HOME"], str(fake_home.resolve()))
            self.assertEqual(env["XDG_DATA_HOME"], str((fake_home / ".local" / "share").resolve()))
            self.assertEqual(env["XAUTHORITY"], str(xauth_file))
            self.assertFalse(binary_supports_qt_sql(root / "nonexistent_gridlock_bin"))

    def test_verify_about_abi_v22_and_system_info_markdown(self) -> None:
        self.assertEqual(PLUGIN_ABI_V22_HEX, 0x00020002)
        sample_md = (
            "### GridLock System Information\n"
            "- **GridLock Version:** v0.18.1 (Plugin C99 ABI v2.2)\n"
            "- **Qt Version:** 6.10.2 (built against 6.10.2, Release)\n"
            "- **C++ Standard:** C++23\n"
            "- **Compiler:** GCC 15.2.1\n"
            "- **OS & Architecture:** Linux (x86_64, linux 6.18)\n"
            "- **Windowing Platform:** wayland\n"
            "- **Compiled Features:** SQL, SVG, DWARF/ELF, OpenMP/OMPD, STAT Stack Trie\n"
        )
        parsed = verify_system_info_markdown(sample_md)
        self.assertEqual(parsed["version"], "0.18.1")
        self.assertEqual(parsed["abi"], "v2.2")
        self.assertEqual(parsed["abi_hex"], "0x00020002u")
        self.assertIn("DWARF/ELF", parsed["features"])

        with self.assertRaises(AssertionError):
            verify_about_abi_and_features(
                "GridLock v0.18.1 (Plugin C99 ABI v2.1)\n"
                "Compiled Features: DWARF/ELF, OpenMP/OMPD, STAT Stack Trie"
            )
        with self.assertRaises(AssertionError):
            verify_system_info_markdown("GridLock v0.18.1 without markdown header")

    def test_stage_isolated_tutorial_tree_uses_no_symlinks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_tut_stage_") as td:
            root = Path(td)
            fake_bin = root / "src_bin" / "gridlock"
            fake_bin.parent.mkdir(parents=True)
            fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            stage_root = root / "stage"
            staged_bin, title, filename, expected_bps = stage_isolated_tutorial_tree(
                stage_root, fake_bin
            )
            self.assertTrue(staged_bin.is_file())
            self.assertFalse(staged_bin.is_symlink())
            self.assertTrue((stage_root / "tutorial" / filename).is_file())
            self.assertTrue(title)
            self.assertTrue(expected_bps)


if __name__ == "__main__":
    unittest.main()
