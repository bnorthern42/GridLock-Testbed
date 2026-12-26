"""Live pyatspi theme sweep verifying widget visibility, contrast, and OCR
legibility across all GridLock themes.
"""

from __future__ import annotations

import importlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Callable, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _capture_window_screenshot,
    _find_x11_window_id,
    _resize_x11_window,
    _run_tesseract_ocr,
    _select_bottom_tab_with_category,
    check_ocr_anchors,
    detect_capture_and_ocr_tools,
)
from e2e.chrome.themes_helpers import (  # noqa: E402, F401
    _enumerate_themes_from_preferences,
    _live_prereqs,
    _verify_core_chrome_visible,
    _verify_theme_applied,
    _write_theme_config,
    analyze_image_contrast,
    audit_qss_widget_wcag,
    check_contrast_stats,
    COLOR_SCHEME_MODE_CASES,
    compute_pixel_crop_wcag,
    DISPLAY_NAME_TO_THEME_ID,
    evaluate_theme_ocr,
    find_compiled_qss_for_theme_or_alias,
    find_compiled_qss_path,
    find_legacy_theme_artifacts,
    format_theme_report,
    hex_to_rgb,
    HIDDEN_BUILTIN_THEMES,
    LEGACY_ALIAS_EXPECTED_SWATCHES,
    LEGACY_THEME_ALIASES,
    measure_region_wcag_contrast,
    relative_luminance,
    require_pillow_for_crop_audit,
    resolve_theme_id,
    slugify_theme_name,
    THEME_OCR_ANCHORS,
    WCAG_AA_MIN_RATIO,
    wcag_contrast_ratio,
    WCAG_RENDERED_CROP_MIN_RATIO,
    write_appearance_config_toml,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiThemesLive(unittest.TestCase):
    """Live AT-SPI2 + Tesseract OCR theme visibility sweep across every theme in
    GridLock.
    """

    def test_all_themes_visibility_and_ocr(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        tools = detect_capture_and_ocr_tools()
        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "themes"
        out_dir.mkdir(parents=True, exist_ok=True)

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        rows: list[dict[str, Any]] = []
        failures: list[str] = []
        try:
            # 1. Enumerate every available theme directly from Edit ->
            # Preferences...
            with tempfile.TemporaryDirectory(prefix="gridlock-theme-enum-") as enum_tmp:
                enum_cfg = Path(enum_tmp) / "cfg"
                enum_ws = Path(enum_tmp) / "ws"
                enum_cfg.mkdir(parents=True, exist_ok=True)
                enum_ws.mkdir(parents=True, exist_ok=True)
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=enum_ws,
                    extra_args=["--config-dir", str(enum_cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as enum_sess:
                    discovered_themes = _enumerate_themes_from_preferences(enum_sess)

            self.assertGreaterEqual(
                len(discovered_themes),
                5,
                f"Expected >= 5 themes in Preferences, discovered: {discovered_themes}",
            )

            # Optional explicit filter for targeted debugging; default sweeps
            # every discovered theme
            raw_filter = os.environ.get("GRIDLOCK_THEME_FILTER", "").strip()
            if raw_filter:
                wanted = {tok.strip().lower() for tok in raw_filter.split(",") if tok.strip()}
                themes_to_test = [
                    t
                    for t in discovered_themes
                    if t.lower() in wanted or resolve_theme_id(t).lower() in wanted
                ]
                self.assertTrue(
                    themes_to_test,
                    f"GRIDLOCK_THEME_FILTER={raw_filter!r} matched none of {discovered_themes}",
                )
            else:
                themes_to_test = discovered_themes

            # 2. Launch each theme in an isolated temp --config-dir and audit
            # visibility + OCR + contrast
            for display_name in themes_to_test:
                theme_id = resolve_theme_id(display_name)
                slug = slugify_theme_name(display_name)
                png_path = out_dir / f"theme_{slug}.png"

                with tempfile.TemporaryDirectory(prefix=f"gridlock-theme-{slug}-") as tmp:
                    cfg_dir = Path(tmp) / "cfg"
                    ws_dir = Path(tmp) / "ws"
                    _write_theme_config(cfg_dir, ws_dir, theme_id)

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

                        applied_ok, applied_label = _verify_theme_applied(cfg_dir, theme_id)
                        chrome_issues = _verify_core_chrome_visible(sess.frame)
                        legacy_artifacts = find_legacy_theme_artifacts(cfg_dir, ws_dir)

                        qss_wcag_ok = True
                        qss_wcag_note = ""
                        qss_file = find_compiled_qss_path(cfg_dir, theme_id)
                        if qss_file is not None:
                            wcag_audit = audit_qss_widget_wcag(
                                qss_file.read_text(encoding="utf-8", errors="replace"),
                                min_ratio=WCAG_AA_MIN_RATIO,
                            )
                            qss_wcag_ok = bool(wcag_audit["ok"])
                            if not qss_wcag_ok:
                                qss_wcag_note = f"WCAG QSS failures: {wcag_audit['failures']}"

                        shot_label = "SKIP"
                        ocr_label = "SKIP"
                        ocr_ok = True
                        contrast_ok = True
                        contrast_note = ""
                        missing_anchors: list[str] = []

                        if not tools.get("ocr_bin"):
                            ocr_label = "SKIP (no tesseract)"
                        else:
                            cap_ok, cap_note = _capture_window_screenshot(png_path, wid=wid, tools=tools)
                            if not cap_ok:
                                shot_label = f"SKIP ({cap_note[:14]})"
                                ocr_label = "SKIP (no capture)"
                            else:
                                shot_label = png_path.name
                                stats = analyze_image_contrast(png_path)
                                ccheck = check_contrast_stats(stats)
                                contrast_ok = bool(ccheck["ok"])
                                contrast_note = str(ccheck["reason"])

                                t_ok, ocr_text = _run_tesseract_ocr(png_path, str(tools["ocr_bin"]))
                                if not t_ok:
                                    ocr_label = f"ERR ({ocr_text[:12]})"
                                    ocr_ok = False
                                else:
                                    ev = evaluate_theme_ocr(ocr_text, THEME_OCR_ANCHORS)
                                    ocr_label = f"{ev['matched_count']}/{ev['total']} ({ev['hit_rate']:.0f}%)"
                                    missing_anchors = list(ev["missing"])
                                    ocr_ok = bool(ev["ok"])

                        if not applied_ok:
                            status = "FAIL (theme not applied)"
                            failures.append(f"{display_name}: theme_id={theme_id} not applied ({applied_label})")
                        elif legacy_artifacts:
                            status = "FAIL (legacy artifacts)"
                            failures.append(f"{display_name}: forbidden legacy artifacts created: {legacy_artifacts}")
                        elif chrome_issues:
                            status = "FAIL (chrome hidden)"
                            failures.append(f"{display_name}: chrome issues: {chrome_issues}")
                        elif not qss_wcag_ok:
                            status = "FAIL (WCAG QSS)"
                            failures.append(f"{display_name}: {qss_wcag_note}")
                        elif not contrast_ok:
                            status = "FAIL (blank/flat)"
                            failures.append(f"{display_name}: {contrast_note} ({png_path})")
                        elif not ocr_ok:
                            status = "FAIL (OCR)"
                            failures.append(
                                f"{display_name}: missing OCR anchors {missing_anchors} ({png_path})"
                            )
                        elif ocr_label.startswith("SKIP"):
                            status = "PASS (OCR SKIP)"
                        else:
                            status = "PASS"

                        rows.append(
                            {
                                "theme": display_name,
                                "applied": applied_label,
                                "screenshot": shot_label,
                                "ocr_hits": ocr_label,
                                "status": status,
                            }
                        )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

        print(
            f"\n[themes] Swept {len(rows)} GridLock theme(s) (1440x900):\n{format_theme_report(rows)}\n",
            flush=True,
        )
        self.assertEqual(
            failures,
            [],
            "Theme visibility/OCR sweep failed for:\n  - " + "\n  - ".join(failures),
        )

    def test_02_wcag_widget_contrast_inputs_tables_selection_and_badges(self) -> None:
        """Verify WCAG 2.1 contrast on input boxes, tables, selected rows, and
        diagnostic badges.
        """
        import pyatspi  # type: ignore[import-not-found]

        require_strict_pillow = os.environ.get("GRIDLOCK_REQUIRE_PILLOW") == "1"
        require_pillow_for_crop_audit(require_strict=require_strict_pillow)

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        tools = detect_capture_and_ocr_tools()
        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "themes"
        out_dir.mkdir(parents=True, exist_ok=True)

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        target_themes = ("solarized_light", "gridlock_slate", "high_contrast_light")
        report_lines: list[str] = []
        failures: list[str] = []

        try:
            for theme_id in target_themes:
                with tempfile.TemporaryDirectory(prefix=f"gridlock-wcag-{theme_id}-") as tmp:
                    cfg_dir = Path(tmp) / "cfg"
                    ws_dir = Path(tmp) / "ws"
                    _write_theme_config(cfg_dir, ws_dir, theme_id)
                    (ws_dir / "wcag_probe.c").write_text(
                        "int wcag_sample(void) {\n"
                        "    int GRIDLOCK_WCAG_TOKEN = 42;\n"
                        "    return GRIDLOCK_WCAG_TOKEN;\n"
                        "}\n",
                        encoding="utf-8",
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

                        # 1. Compiled QSS WCAG AA check across input, table,
                        # selected_row, item_selected, header
                        legacy_artifacts = find_legacy_theme_artifacts(cfg_dir, ws_dir)
                        self.assertEqual(
                            legacy_artifacts,
                            [],
                            f"{theme_id}: forbidden legacy artifacts created: {legacy_artifacts}",
                        )
                        qss_file = find_compiled_qss_path(cfg_dir, theme_id)
                        self.assertIsNotNone(qss_file, f"Compiled QSS missing for theme '{theme_id}'")
                        assert qss_file is not None
                        qss_audit = audit_qss_widget_wcag(
                            qss_file.read_text(encoding="utf-8", errors="replace"),
                            min_ratio=WCAG_AA_MIN_RATIO,
                        )
                        if not qss_audit["ok"]:
                            failures.append(f"{theme_id}: QSS WCAG AA failures: {qss_audit['failures']}")

                        # 2. Activate Find in Files (exact
                        # FindInFilesDockWidget solarized_light bug class)
                        _select_bottom_tab_with_category(sess.frame, "Find in Files", "Build")

                        def _locate_find_in_files() -> dict[str, Any] | None:
                            f_btn = find_first(sess.frame, role="button", name="Find", max_depth=8)
                            if f_btn is None or "showing" not in get_state_names(f_btn):
                                return None
                            root = getattr(f_btn, "parent", None)
                            while root is not None and find_first(root, role="tree", max_depth=4) is None:
                                root = getattr(root, "parent", None)
                            if root is None:
                                return None
                            texts = find_all(root, role="text", max_depth=4)
                            tree = find_first(root, role="tree", max_depth=4)
                            if not texts or tree is None:
                                return None
                            if "showing" not in get_state_names(texts[0]) or "showing" not in get_state_names(tree):
                                return None
                            return {
                                "root": root,
                                "query_edit": texts[0],
                                "find_btn": f_btn,
                                "match_case": find_first(root, role="check box", name="Match Case", max_depth=4),
                                "tree": tree,
                            }

                        fif = wait_for(
                            _locate_find_in_files,
                            timeout=5.0,
                            interval=0.1,
                            description=f"Find in Files controls ({theme_id})",
                        )
                        search_edit = fif["query_edit"]
                        search_btn = fif["find_btn"]
                        case_btn = fif["match_case"]
                        results_tree = fif["tree"]

                        set_text(search_edit, "GRIDLOCK_WCAG_TOKEN")
                        if case_btn is not None and is_enabled(case_btn) and not is_checked(case_btn):
                            try:
                                invoke_action(case_btn, "Press")
                            except Exception:
                                # Best-effort AT-SPI2/UI probe; continue on
                                # transient error.
                                pass
                        invoke_action(search_btn, "Press")

                        # Select a populated match row so selected-row styling
                        # is rendered on screen
                        match_cell = wait_for(
                            lambda: next(
                                (
                                    c
                                    for c in find_all(results_tree, max_depth=4)
                                    if "showing" in get_state_names(c)
                                    and (
                                        "GRIDLOCK_WCAG_TOKEN" in _safe_node_name(c)
                                        or "wcag_probe.c" in _safe_node_name(c)
                                    )
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.15,
                            description=f"match row inside Find in Files results ({theme_id})",
                        )
                        fext = sess.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        if wid and match_cell is not None:
                            cext = match_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                            if cext.width > 4 and cext.height > 4:
                                rx = int((cext.x - fext.x) + min(40, cext.width // 2))
                                ry = int((cext.y - fext.y) + cext.height // 2)
                                subprocess.run(
                                    ["xdotool", "windowactivate", "--sync", wid],
                                    capture_output=True,
                                    timeout=4.0,
                                    shell=False,
                                    check=False,
                                )
                                subprocess.run(
                                    ["xdotool", "mousemove", "--window", wid, str(max(8, rx)), str(max(8, ry))],
                                    capture_output=True,
                                    timeout=4.0,
                                    shell=False,
                                    check=False,
                                )
                                subprocess.run(
                                    ["xdotool", "click", "1"],
                                    capture_output=True,
                                    timeout=4.0,
                                    shell=False,
                                    check=False,
                                )
                                time.sleep(0.2)

                        diag_badge = find_first(
                            sess.frame, role="button", name_regex=r"Errors.*Warnings", max_depth=6
                        )

                        # 3. Capture screenshot and measure rendered pixel WCAG
                        # contrast on each widget crop
                        png_path = out_dir / f"wcag_widgets_{theme_id}.png"
                        cap_ok, cap_note = _capture_window_screenshot(png_path, wid=wid, tools=tools)
                        if not cap_ok:
                            msg = (
                                f"Screenshot capture unavailable for {theme_id} WCAG widget crop audit "
                                f"({cap_note})"
                            )
                            if require_strict_pillow:
                                self.fail(msg)
                            raise unittest.SkipTest(msg)

                        crop_scores: dict[str, float] = {}
                        table_hdr = find_first(results_tree, role="table column header", max_depth=4)
                        widget_nodes: list[tuple[str, Any]] = [
                            ("input_box", search_edit),
                            ("results_table", results_tree),
                            ("table_header", table_hdr),
                            ("selected_row", match_cell),
                            ("active_filter_badge", case_btn),
                            ("diagnostic_badge", diag_badge),
                        ]
                        for label, node in widget_nodes:
                            if node is None:
                                continue
                            try:
                                ne = node.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                            except Exception:
                                continue
                            rel_box = (
                                int(ne.x - fext.x),
                                int(ne.y - fext.y),
                                int(ne.width),
                                int(ne.height),
                            )
                            measured = measure_region_wcag_contrast(png_path, rel_box)
                            if measured is None:
                                continue
                            ratio = float(measured["contrast_ratio"])
                            crop_scores[label] = ratio
                            if ratio < WCAG_RENDERED_CROP_MIN_RATIO:
                                failures.append(
                                    f"{theme_id}/{label}: rendered WCAG contrast {ratio:.2f}:1 "
                                    f"< {WCAG_RENDERED_CROP_MIN_RATIO:.1f}:1 "
                                    f"(fg={measured['fg_rgb']} bg={measured['bg_rgb']}, {png_path})"
                                )

                        self.assertGreaterEqual(
                            len(crop_scores),
                            3,
                            f"{theme_id}: expected >= 3 rendered widget WCAG crop measurements, got {crop_scores}",
                        )

                        report_lines.append(
                            f"  {theme_id:<20} qss_min={qss_audit['min_ratio']:.2f}:1 "
                            f"crops={crop_scores}"
                        )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

        print("\n[themes_wcag] Per-Widget WCAG 2.1 Contrast Audit:\n" + "\n".join(report_lines) + "\n", flush=True)
        self.assertEqual(
            failures,
            [],
            "Per-widget WCAG contrast audit failed:\n  - " + "\n  - ".join(failures),
        )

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


if __name__ == "__main__":
    unittest.main()
