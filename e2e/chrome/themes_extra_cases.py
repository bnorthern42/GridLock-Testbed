"""Additional live test case mixin for e2e/chrome/test_gui_themes.py."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _capture_window_screenshot,
    _find_x11_window_id,
    _resize_x11_window,
    _run_tesseract_ocr,
    detect_capture_and_ocr_tools,
)
from e2e.chrome.themes_helpers import (  # noqa: E402
    _verify_core_chrome_visible,
    _verify_theme_applied,
    _write_theme_config,
    analyze_image_contrast,
    audit_qss_widget_wcag,
    check_contrast_stats,
    COLOR_SCHEME_MODE_CASES,
    evaluate_theme_ocr,
    find_compiled_qss_for_theme_or_alias,
    find_compiled_qss_path,
    find_legacy_theme_artifacts,
    HIDDEN_BUILTIN_THEMES,
    LEGACY_ALIAS_EXPECTED_SWATCHES,
    LEGACY_THEME_ALIASES,
    THEME_OCR_ANCHORS,
    WCAG_AA_MIN_RATIO,
    write_appearance_config_toml,
)
from e2e.common.pyatspi_harness import GridLockSession  # noqa: E402
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


class ThemesExtraCasesMixin:
    """Additional live test cases mixed into TestGuiThemesLive."""

    def test_03_color_scheme_mode_and_palette_overrides_in_config_toml(self) -> None:
        """Verify color_scheme_mode and [appearance.palette_overrides.<theme>] in
        isolated config.toml.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        tools = detect_capture_and_ocr_tools()
        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "themes"
        out_dir.mkdir(parents=True, exist_ok=True)

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            # 1. Verify matched AND mismatched color_scheme_mode overrides
            # start cleanly with WCAG AA QSS
            for mode, theme_id in COLOR_SCHEME_MODE_CASES:
                with tempfile.TemporaryDirectory(prefix=f"gridlock-csm-{mode}-{theme_id}-") as tmp:
                    cfg_dir = Path(tmp) / "cfg"
                    ws_dir = Path(tmp) / "ws"
                    _write_theme_config(cfg_dir, ws_dir, theme_id, color_scheme_mode=mode)

                    with GridLockSession(
                        gridlock_bin=gridlock_bin,
                        workspace=ws_dir,
                        extra_args=["--config-dir", str(cfg_dir)],
                        timeout=15.0,
                        artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                    ) as sess:
                        applied_ok, applied_label = _verify_theme_applied(cfg_dir, theme_id)
                        self.assertTrue(
                            applied_ok,
                            f"Theme '{theme_id}' failed to apply under color_scheme_mode='{mode}': {applied_label}",
                        )
                        legacy_artifacts = find_legacy_theme_artifacts(cfg_dir, ws_dir)
                        self.assertEqual(
                            legacy_artifacts,
                            [],
                            f"Forbidden legacy artifacts created for ({mode}, {theme_id}): {legacy_artifacts}",
                        )
                        qss_path = find_compiled_qss_path(cfg_dir, theme_id)
                        self.assertIsNotNone(qss_path, f"Compiled QSS missing for ({mode}, {theme_id})")
                        assert qss_path is not None
                        wcag_audit = audit_qss_widget_wcag(
                            qss_path.read_text(encoding="utf-8", errors="replace"),
                            min_ratio=WCAG_AA_MIN_RATIO,
                        )
                        self.assertTrue(
                            wcag_audit["ok"],
                            f"color_scheme_mode='{mode}' + theme='{theme_id}' failed WCAG AA QSS audit: "
                            f"{wcag_audit['failures']}",
                        )
                        chrome_issues = _verify_core_chrome_visible(sess.frame)
                        self.assertEqual(
                            chrome_issues,
                            [],
                            f"Chrome visibility issues under color_scheme_mode='{mode}' + '{theme_id}': {chrome_issues}",
                        )

            # 2. Verify [appearance.palette_overrides.<theme>] applies all 5
            # custom hex swatches into QSS
            custom_swatches = {
                "canvas": "#101820",
                "header": "#1b2836",
                "border": "#3a4f63",
                "accent": "#ffaa00",
                "text": "#f5f7fa",
            }
            with tempfile.TemporaryDirectory(prefix="gridlock-pal-override-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                ws_dir.mkdir(parents=True, exist_ok=True)
                write_appearance_config_toml(
                    cfg_dir,
                    theme_id="gridlock_slate",
                    color_scheme_mode="dark",
                    palette_overrides=custom_swatches,
                )

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    wid = _find_x11_window_id(sess.pid) if use_xcb else None
                    if wid:
                        _resize_x11_window(wid, 1440, 900)
                        time.sleep(0.25)

                    legacy_artifacts = find_legacy_theme_artifacts(cfg_dir, ws_dir)
                    self.assertEqual(
                        legacy_artifacts,
                        [],
                        f"Forbidden legacy artifacts created with palette_overrides: {legacy_artifacts}",
                    )
                    qss_path = find_compiled_qss_path(cfg_dir, "gridlock_slate")
                    self.assertIsNotNone(qss_path, "Compiled QSS missing when palette_overrides configured")
                    assert qss_path is not None
                    qss_text = qss_path.read_text(encoding="utf-8", errors="replace").lower()
                    for role_name, hex_val in custom_swatches.items():
                        self.assertIn(
                            hex_val.lower(),
                            qss_text,
                            f"palette_overrides.{role_name}={hex_val} was not applied to {qss_path.name}",
                        )

                    wcag_audit = audit_qss_widget_wcag(qss_text, min_ratio=WCAG_AA_MIN_RATIO)
                    self.assertTrue(
                        wcag_audit["ok"],
                        f"Custom palette_overrides failed WCAG AA QSS audit: {wcag_audit['failures']}",
                    )

                    chrome_issues = _verify_core_chrome_visible(sess.frame)
                    self.assertEqual(chrome_issues, [], f"Chrome issues with palette_overrides: {chrome_issues}")

                    png_path = out_dir / "theme_palette_overrides.png"
                    if tools.get("ocr_bin"):
                        cap_ok, _ = _capture_window_screenshot(png_path, wid=wid, tools=tools)
                        if cap_ok:
                            ccheck = check_contrast_stats(analyze_image_contrast(png_path))
                            self.assertTrue(ccheck["ok"], f"palette_overrides screenshot blank: {ccheck}")
                            t_ok, ocr_text = _run_tesseract_ocr(png_path, str(tools["ocr_bin"]))
                            if t_ok:
                                ev = evaluate_theme_ocr(ocr_text, THEME_OCR_ANCHORS)
                                self.assertTrue(
                                    ev["ok"],
                                    f"palette_overrides missing OCR anchors: {ev['missing']}",
                                )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

    def test_04_hidden_builtin_themes_and_legacy_aliases_wcag(self) -> None:
        """Sweep all 7 hidden built-in themes and 4 legacy aliases, asserting QSS
        WCAG AA >= 4.5:1 and zero legacy files.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        targets: list[tuple[str, str, str | None]] = [
            (tid, "hidden", None) for tid in HIDDEN_BUILTIN_THEMES
        ] + [
            (alias, f"alias->{canonical}", canonical)
            for alias, canonical in LEGACY_THEME_ALIASES.items()
        ]

        rows: list[str] = []
        failures: list[str] = []
        try:
            for requested_id, kind, canonical_id in targets:
                with tempfile.TemporaryDirectory(prefix=f"gridlock-hidden-{requested_id}-") as tmp:
                    cfg_dir = Path(tmp) / "cfg"
                    ws_dir = Path(tmp) / "ws"
                    _write_theme_config(cfg_dir, ws_dir, requested_id)

                    with GridLockSession(
                        gridlock_bin=gridlock_bin,
                        workspace=ws_dir,
                        extra_args=["--config-dir", str(cfg_dir)],
                        timeout=15.0,
                        artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                    ) as sess:
                        legacy_artifacts = find_legacy_theme_artifacts(cfg_dir, ws_dir)
                        qss_path = find_compiled_qss_for_theme_or_alias(cfg_dir, requested_id, canonical_id)
                        chrome_issues = _verify_core_chrome_visible(sess.frame)

                        qss_name = qss_path.name if qss_path is not None else "MISSING"
                        min_wcag = 0.0
                        status = "PASS"

                        if legacy_artifacts:
                            status = "FAIL (legacy artifacts)"
                            failures.append(f"{requested_id} ({kind}): forbidden legacy artifacts: {legacy_artifacts}")
                        elif qss_path is None:
                            status = "FAIL (no QSS)"
                            failures.append(f"{requested_id} ({kind}): compiled QSS missing under cfg/cache/acss/")
                        elif chrome_issues:
                            status = "FAIL (chrome hidden)"
                            failures.append(f"{requested_id} ({kind}): chrome issues: {chrome_issues}")
                        else:
                            qss_text = qss_path.read_text(encoding="utf-8", errors="replace")
                            qss_lower = qss_text.lower()
                            missing_swatches = [
                                hx
                                for hx in LEGACY_ALIAS_EXPECTED_SWATCHES.get(requested_id, ())
                                if hx.lower() not in qss_lower
                            ]
                            wcag_audit = audit_qss_widget_wcag(qss_text, min_ratio=WCAG_AA_MIN_RATIO)
                            min_wcag = float(wcag_audit["min_ratio"])
                            if missing_swatches:
                                status = "FAIL (alias swatches)"
                                failures.append(
                                    f"{requested_id} ({kind}): expected canonical swatches {missing_swatches} "
                                    f"not found in {qss_name}"
                                )
                            elif not wcag_audit["ok"]:
                                status = "FAIL (WCAG QSS)"
                                failures.append(
                                    f"{requested_id} ({kind}): WCAG AA (< {WCAG_AA_MIN_RATIO:.1f}:1) failures: "
                                    f"{wcag_audit['failures']}"
                                )

                        rows.append(
                            f"  {requested_id:<20} | {kind:<19} | {qss_name:<30} | {min_wcag:>5.2f}:1 | {status}"
                        )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

        header = (
            f"  {'theme':<20} | {'kind':<19} | {'qss_file':<30} | {'min_wcag':<7} | status\n"
            f"  {'-' * 20}-+-{'-' * 19}-+-{'-' * 30}-+-{'-' * 7}-+-{'-' * 16}"
        )
        print(
            "\n[themes_hidden_aliases] Hidden Built-in Themes & Legacy Aliases WCAG AA Audit:\n"
            + header
            + "\n"
            + "\n".join(rows)
            + "\n",
            flush=True,
        )
        self.assertEqual(
            failures,
            [],
            "Hidden theme / legacy alias audit failed:\n  - " + "\n  - ".join(failures),
        )
