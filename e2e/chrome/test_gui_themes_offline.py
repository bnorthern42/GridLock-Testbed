"""Offline unit tests for e2e/test_gui_themes.py (no live display required)."""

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

from e2e.chrome.test_gui_themes import (  # noqa: E402
    _write_theme_config,
    audit_qss_widget_wcag,
    check_contrast_stats,
    COLOR_SCHEME_MODE_CASES,
    compute_pixel_crop_wcag,
    evaluate_theme_ocr,
    find_compiled_qss_for_theme_or_alias,
    find_compiled_qss_path,
    find_legacy_theme_artifacts,
    format_theme_report,
    hex_to_rgb,
    HIDDEN_BUILTIN_THEMES,
    LEGACY_ALIAS_EXPECTED_SWATCHES,
    LEGACY_THEME_ALIASES,
    relative_luminance,
    require_pillow_for_crop_audit,
    resolve_theme_id,
    slugify_theme_name,
    THEME_OCR_ANCHORS,
    WCAG_AA_MIN_RATIO,
    wcag_contrast_ratio,
    write_appearance_config_toml,
)


class TestGuiThemesOffline(unittest.TestCase):
    """Covers theme slugification, theme ID resolution, OCR evaluation, contrast
    gating, and report formatting.
    """

    def test_slugify_theme_name_produces_safe_unique_lowercase_filenames(self) -> None:
        names = [
            "GridLock Slate",
            "Obsidian Teal",
            "Daylight Paper (Light)",
            "High Contrast Light (Light)",
            "Catppuccin Latte (Light)",
            "Custom / My: Theme! #1",
        ]
        slugs = [slugify_theme_name(n) for n in names]
        self.assertEqual(len(slugs), len(set(slugs)))
        for slug in slugs:
            self.assertRegex(slug, r"^[a-z0-9_]+$")
            self.assertNotIn(" ", slug)
            self.assertNotIn("/", slug)
            self.assertNotIn("\\", slug)
        self.assertEqual(slugify_theme_name("GridLock Slate"), "gridlock_slate")
        self.assertEqual(slugify_theme_name("Daylight Paper (Light)"), "daylight_paper_light")

    def test_resolve_theme_id_maps_known_display_names_and_fallbacks(self) -> None:
        self.assertEqual(resolve_theme_id("GridLock Slate"), "gridlock_slate")
        self.assertEqual(resolve_theme_id("Obsidian Teal"), "dark_teal")
        self.assertEqual(resolve_theme_id("Gruvbox Industrial"), "gruvbox_dark")
        self.assertEqual(resolve_theme_id("Nord"), "nord_dark")
        self.assertEqual(resolve_theme_id("Dracula"), "dracula_dark")
        self.assertEqual(resolve_theme_id("Daylight Paper (Light)"), "daylight_light")
        self.assertEqual(resolve_theme_id("Solarized Warm (Light)"), "solarized_light")
        self.assertEqual(resolve_theme_id("Catppuccin Latte (Light)"), "catppuccin_latte")
        self.assertEqual(resolve_theme_id("High Contrast Light (Light)"), "high_contrast_light")
        self.assertEqual(resolve_theme_id("Future Custom (Light)"), "future_custom")

    def test_evaluate_theme_ocr_returns_counts_and_missing_tokens(self) -> None:
        good_ocr = "File Edit Refactor View Debug VCS Tools Window Help\nARCH: x86_64 | MPI RANK: 0 | STATUS: IDLE\n"
        res = evaluate_theme_ocr(good_ocr, THEME_OCR_ANCHORS)
        self.assertEqual(res["total"], len(THEME_OCR_ANCHORS))
        self.assertEqual(res["matched_count"], len(THEME_OCR_ANCHORS))
        self.assertEqual(res["missing"], [])
        self.assertEqual(res["hit_rate"], 100.0)
        self.assertTrue(res["ok"])

        partial_ocr = "File Edit\nNothing else visible"
        partial = evaluate_theme_ocr(partial_ocr, ["File", "Edit", "View", "Debug", ("ARCH:", "GIT:")])
        self.assertEqual(partial["matched_count"], 2)
        self.assertEqual(partial["missing"], ["View", "Debug", "ARCH:/GIT:"])
        self.assertAlmostEqual(partial["hit_rate"], 40.0, places=1)
        self.assertFalse(partial["ok"])

    def test_check_contrast_stats_flags_blank_or_single_color_images(self) -> None:
        self.assertTrue(check_contrast_stats({"mean": 42.5, "stddev": 28.4})["ok"])
        self.assertTrue(check_contrast_stats({"mean": 244.0, "stddev": 21.1})["ok"])
        blank_dark = check_contrast_stats({"mean": 0.0, "stddev": 0.0})
        self.assertFalse(blank_dark["ok"])
        self.assertIn("blank", blank_dark["reason"].lower())
        flat_light = check_contrast_stats({"mean": 254.8, "stddev": 1.2})
        self.assertFalse(flat_light["ok"])
        skipped = check_contrast_stats(None)
        self.assertTrue(skipped["ok"])
        self.assertEqual(skipped["reason"], "pixel-stats skipped")

    def test_format_theme_report_renders_aligned_table(self) -> None:
        rows = [
            {
                "theme": "GridLock Slate",
                "applied": "yes (gridlock_slate)",
                "screenshot": "theme_gridlock_slate.png",
                "ocr_hits": "5/5 (100%)",
                "status": "PASS",
            },
            {
                "theme": "Daylight Paper (Light)",
                "applied": "yes (daylight_light)",
                "screenshot": "theme_daylight_paper_light.png",
                "ocr_hits": "5/5 (100%)",
                "status": "PASS",
            },
            {
                "theme": "Broken Theme",
                "applied": "yes (broken_theme)",
                "screenshot": "theme_broken_theme.png",
                "ocr_hits": "1/5 (20%)",
                "status": "FAIL (OCR)",
            },
        ]
        table = format_theme_report(rows)
        for col in ("theme", "applied", "screenshot", "ocr_hits", "status"):
            self.assertIn(col, table)
        self.assertIn("GridLock Slate", table)
        self.assertIn("theme_daylight_paper_light.png", table)
        self.assertIn("FAIL (OCR)", table)
        self.assertEqual(len(table.splitlines()), 5)

    def test_wcag_luminance_and_contrast_ratio_math(self) -> None:
        self.assertEqual(hex_to_rgb("#ffffff"), (255, 255, 255))
        self.assertEqual(hex_to_rgb("#000"), (0, 0, 0))
        self.assertAlmostEqual(relative_luminance((0, 0, 0)), 0.0, places=5)
        self.assertAlmostEqual(relative_luminance((255, 255, 255)), 1.0, places=5)
        self.assertAlmostEqual(wcag_contrast_ratio("#000000", "#ffffff"), 21.0, places=2)
        self.assertAlmostEqual(wcag_contrast_ratio("#777777", "#777777"), 1.0, places=2)
        # Solarized light text on cream canvas exceeds WCAG AA (4.5:1)
        self.assertGreater(wcag_contrast_ratio("#3f5359", "#fdf6e3"), 7.0)
        # Unreadable light-on-light (solarized regression class) fails WCAG AA
        self.assertLess(wcag_contrast_ratio("#eee8d5", "#fdf6e3"), 1.5)

    def test_audit_qss_widget_wcag_catches_low_contrast_selected_row_and_inputs(self) -> None:
        good_qss = """
        QLineEdit { background-color: #fdf6e3; color: #3f5359; }
        QTableView, QTreeView { background: #fdf6e3; color: #3f5359; selection-background-color: #2aa198; selection-color: #16181d; }
        QTreeView::item:selected { background-color: #dfead9; color: #3f5359; }
        QHeaderView::section { background-color: #eee8d5; color: #3f5359; }
        """
        res_ok = audit_qss_widget_wcag(good_qss, min_ratio=4.5)
        self.assertTrue(res_ok["ok"], res_ok)
        self.assertGreaterEqual(res_ok["min_ratio"], 4.5)

        bad_qss = """
        QLineEdit { background-color: #fdf6e3; color: #eee8d5; }
        QTableView, QTreeView { background: #fdf6e3; color: #3f5359; selection-background-color: #e6dfc8; selection-color: #fdf6e3; }
        QTreeView::item:selected { background-color: #fdf6e3; color: #eee8d5; }
        QHeaderView::section { background-color: #eee8d5; color: #3f5359; }
        """
        res_bad = audit_qss_widget_wcag(bad_qss, min_ratio=4.5)
        self.assertFalse(res_bad["ok"])
        failed_keys = {f["widget"] for f in res_bad["failures"]}
        self.assertIn("input", failed_keys)
        self.assertIn("selected_row", failed_keys)

    def test_compute_pixel_crop_wcag_distinguishes_legible_from_washed_out_crops(self) -> None:
        # 90% solarized cream background + 10% dark slate text pixels
        legible_pixels = [(253, 246, 227)] * 90 + [(63, 83, 89)] * 10
        legible = compute_pixel_crop_wcag(legible_pixels)
        self.assertGreater(legible["contrast_ratio"], 7.0)

        # 90% cream background + 10% near-white text (invisible light-on-light
        # bug)
        washed_pixels = [(253, 246, 227)] * 90 + [(238, 232, 213)] * 10
        washed = compute_pixel_crop_wcag(washed_pixels)
        self.assertLess(washed["contrast_ratio"], 1.5)

    def test_write_appearance_config_toml_and_find_compiled_qss_path(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-theme-cfg-") as tmp:
            cfg = Path(tmp) / "cfg"
            toml_path = write_appearance_config_toml(
                cfg,
                theme_id="gridlock_slate",
                color_scheme_mode="dark",
                palette_overrides={
                    "canvas": "#101820",
                    "header": "#1b2836",
                    "border": "#3a4f63",
                    "accent": "#ffaa00",
                    "text": "#f5f7fa",
                },
            )
            txt = toml_path.read_text(encoding="utf-8")
            self.assertIn('theme = "gridlock_slate"', txt)
            self.assertIn('color_scheme_mode = "dark"', txt)
            self.assertIn("[appearance.palette_overrides.gridlock_slate]", txt)
            self.assertIn('accent = "#ffaa00"', txt)

            # Only XDG-separated cfg/cache/acss is accepted (legacy cfg/acss is
            # rejected)
            legacy_qss = cfg / "acss" / "gridlock_slate-0.18.1.qss"
            legacy_qss.parent.mkdir(parents=True, exist_ok=True)
            legacy_qss.write_text("QLineEdit { color: #f5f7fa; background: #101820; }\n", encoding="utf-8")
            self.assertIsNone(find_compiled_qss_path(cfg, "gridlock_slate"))

            qss_file = cfg / "cache" / "acss" / "gridlock_slate-0.18.1.qss"
            qss_file.parent.mkdir(parents=True, exist_ok=True)
            qss_file.write_text("QLineEdit { color: #f5f7fa; background: #101820; }\n", encoding="utf-8")
            found = find_compiled_qss_path(cfg, "gridlock_slate")
            self.assertEqual(found, qss_file)

    def test_write_theme_config_writes_canonical_schema_v1_only_without_legacy_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-theme-canon-") as tmp:
            cfg = Path(tmp) / "cfg"
            ws = Path(tmp) / "ws"
            out = _write_theme_config(cfg, ws, "solarized_dark", color_scheme_mode="dark")
            self.assertEqual(out, cfg / "config.toml")
            self.assertTrue(out.is_file())

            parsed = tomllib.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(parsed.get("schema_version"), 1)
            self.assertEqual(parsed.get("appearance", {}).get("theme"), "solarized_dark")
            self.assertEqual(parsed.get("appearance", {}).get("color_scheme_mode"), "dark")

            # Legacy deleted config files must NEVER be created by
            # _write_theme_config
            self.assertFalse((cfg / "workstation.conf").exists())
            self.assertFalse((cfg / "debugger.conf").exists())
            self.assertFalse((ws / ".gridlock" / "workspace.toml").exists())
            self.assertEqual(find_legacy_theme_artifacts(cfg, ws), [])

    def test_find_legacy_theme_artifacts_flags_workstation_conf_and_legacy_acss_dir(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-theme-legacy-") as tmp:
            cfg = Path(tmp) / "cfg"
            ws = Path(tmp) / "ws"
            cfg.mkdir(parents=True)
            ws.mkdir(parents=True)
            self.assertEqual(find_legacy_theme_artifacts(cfg, ws), [])

            (cfg / "workstation.conf").write_text("[appearance]\ntheme=dark_teal\n", encoding="utf-8")
            (cfg / "acss").mkdir()
            (ws / ".gridlock").mkdir()
            (ws / ".gridlock" / "workstation.conf").write_text("legacy\n", encoding="utf-8")

            found = find_legacy_theme_artifacts(cfg, ws)
            self.assertEqual(len(found), 3)
            self.assertTrue(any(p.endswith("cfg/workstation.conf") for p in found))
            self.assertTrue(any(p.endswith("cfg/acss") for p in found))
            self.assertTrue(any(p.endswith(".gridlock/workstation.conf") for p in found))

    def test_hidden_builtin_themes_and_legacy_aliases_registry_and_qss_lookup(self) -> None:
        self.assertEqual(
            set(HIDDEN_BUILTIN_THEMES),
            {
                "gridlock_obsidian",
                "gridlock_cobalt",
                "monokai_pro",
                "solarized_dark",
                "terminal_amber",
                "github_light",
                "paper_nord",
            },
        )
        self.assertEqual(
            LEGACY_THEME_ALIASES,
            {
                "obsidian_teal": "dark_teal",
                "dracula": "dracula_dark",
                "bluloco": "bluloco_dark",
                "adwaita": "adwaita_dark",
            },
        )
        self.assertEqual(set(LEGACY_ALIAS_EXPECTED_SWATCHES.keys()), set(LEGACY_THEME_ALIASES.keys()))

        # Mismatched color_scheme_mode pairs must be covered explicitly
        self.assertIn(("dark", "solarized_light"), COLOR_SCHEME_MODE_CASES)
        self.assertIn(("light", "gridlock_slate"), COLOR_SCHEME_MODE_CASES)

        with tempfile.TemporaryDirectory(prefix="gridlock-alias-qss-") as tmp:
            cfg = Path(tmp) / "cfg"
            acss = cfg / "cache" / "acss"
            acss.mkdir(parents=True)
            alias_qss = acss / "obsidian_teal-0.18.1.qss"
            alias_qss.write_text(
                "/* #11161a #00d2b4 */\n"
                "QLineEdit { background-color: #11161a; color: #d8e6eb; }\n"
                "QTreeView { background: #11161a; color: #d8e6eb; "
                "selection-background-color: #00d2b4; selection-color: #11161a; }\n",
                encoding="utf-8",
            )
            matched = find_compiled_qss_for_theme_or_alias(cfg, "obsidian_teal", "dark_teal")
            self.assertEqual(matched, alias_qss)
            audit = audit_qss_widget_wcag(alias_qss.read_text(encoding="utf-8"), min_ratio=WCAG_AA_MIN_RATIO)
            self.assertTrue(audit["ok"], audit)
            self.assertGreaterEqual(audit["min_ratio"], WCAG_AA_MIN_RATIO)

    def test_require_pillow_for_crop_audit_never_silently_passes_when_missing(self) -> None:
        def _missing_import(_name: str) -> object:
            raise ImportError("No module named 'PIL'")

        with self.assertRaises(unittest.SkipTest):
            require_pillow_for_crop_audit(require_strict=False, import_fn=_missing_import)

        with self.assertRaises(AssertionError):
            require_pillow_for_crop_audit(require_strict=True, import_fn=_missing_import)

        # Succeeds cleanly when PIL.Image import succeeds
        require_pillow_for_crop_audit(require_strict=True, import_fn=lambda _name: object())


if __name__ == "__main__":
    unittest.main()
