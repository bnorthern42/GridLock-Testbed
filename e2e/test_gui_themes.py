"""Live pyatspi theme sweep verifying widget visibility, contrast, and OCR legibility across all GridLock themes."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    is_enabled,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)
from e2e.test_gui_resolutions_and_ocr import (  # noqa: E402
    _capture_window_screenshot,
    _find_x11_window_id,
    _resize_x11_window,
    _run_tesseract_ocr,
    check_ocr_anchors,
    detect_capture_and_ocr_tools,
)
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
)

THEME_OCR_ANCHORS: tuple[str | tuple[str, ...], ...] = (
    "File",
    "Edit",
    "View",
    "Debug",
    ("ARCH:", "GIT:", "IDLE"),
)

DISPLAY_NAME_TO_THEME_ID: dict[str, str] = {
    "gridlock slate": "gridlock_slate",
    "obsidian teal": "dark_teal",
    "tokyo night": "tokyo_night",
    "catppuccin mocha": "catppuccin_mocha",
    "gruvbox industrial": "gruvbox_dark",
    "nord": "nord_dark",
    "one dark": "one_dark",
    "one dark pro": "one_dark_pro",
    "dracula": "dracula_dark",
    "miasma": "miasma",
    "bluloco dark": "bluloco_dark",
    "adwaita dark": "adwaita_dark",
    "tango dark": "tango_dark",
    "daylight paper (light)": "daylight_light",
    "solarized warm (light)": "solarized_light",
    "catppuccin latte (light)": "catppuccin_latte",
    "one light (light)": "one_light",
    "bluloco light (light)": "bluloco_light",
    "adwaita light (light)": "adwaita_light",
    "high contrast dark": "high_contrast_dark",
    "high contrast light (light)": "high_contrast_light",
    "gridlock obsidian": "gridlock_obsidian",
    "gridlock cobalt": "gridlock_cobalt",
    "monokai pro": "monokai_pro",
    "solarized dark": "solarized_dark",
    "terminal amber": "terminal_amber",
    "github light (light)": "github_light",
    "paper nord (light)": "paper_nord",
}


def slugify_theme_name(name: str) -> str:
    """Convert a theme display name into a safe lowercase filename slug."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    if not cleaned:
        raise ValueError(f"Cannot build theme slug from empty/invalid name: {name!r}")
    return cleaned


def resolve_theme_id(display_name: str) -> str:
    """Map a GridLock Preferences theme display name to its canonical serialized theme_id."""
    key = " ".join(str(display_name or "").strip().lower().split())
    if key in DISPLAY_NAME_TO_THEME_ID:
        return DISPLAY_NAME_TO_THEME_ID[key]
    stripped = re.sub(r"\s*\((?:light|dark)\)\s*$", "", key).strip()
    if stripped in DISPLAY_NAME_TO_THEME_ID:
        return DISPLAY_NAME_TO_THEME_ID[stripped]
    return slugify_theme_name(stripped or key)


def evaluate_theme_ocr(
    ocr_text: str,
    anchors: Sequence[str | Sequence[str]] = THEME_OCR_ANCHORS,
) -> dict[str, Any]:
    """Evaluate OCR legibility of expected UI anchors for a theme screenshot."""
    res = check_ocr_anchors(ocr_text, anchors)
    matched_count = len(res["matched"])
    total = int(res["total"])
    return {
        "matched": res["matched"],
        "matched_count": matched_count,
        "missing": res["missing"],
        "total": total,
        "hit_rate": res["hit_rate"],
        "ok": total > 0 and len(res["missing"]) == 0,
    }


def analyze_image_contrast(png_path: Path) -> dict[str, float] | None:
    """Compute grayscale mean/stddev luminance using Pillow or ImageMagick (graceful None fallback)."""
    if not png_path.is_file():
        return None
    try:
        from PIL import Image, ImageStat  # type: ignore[import-not-found]

        with Image.open(png_path) as img:
            gray = img.convert("L")
            stat = ImageStat.Stat(gray)
            return {
                "mean": round(float(stat.mean[0]), 2),
                "stddev": round(float(stat.stddev[0]), 2),
            }
    except Exception:
        pass

    magick = shutil.which("magick") or shutil.which("identify")
    if not magick:
        return None
    cmd = (
        [magick, "identify", "-format", "%[fx:mean*255] %[fx:standard_deviation*255]", str(png_path)]
        if Path(magick).name == "magick"
        else [magick, "-format", "%[fx:mean*255] %[fx:standard_deviation*255]", str(png_path)]
    )
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, shell=False, timeout=10, check=False)
        if proc.returncode == 0:
            parts = (proc.stdout or "").strip().split()
            if len(parts) >= 2:
                return {"mean": round(float(parts[0]), 2), "stddev": round(float(parts[1]), 2)}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def check_contrast_stats(
    stats: dict[str, float] | None,
    *,
    min_stddev: float = 5.0,
) -> dict[str, Any]:
    """Flag near-blank or single-color screenshots based on grayscale luminance stddev."""
    if stats is None:
        return {"ok": True, "reason": "pixel-stats skipped"}
    stddev = float(stats.get("stddev", 0.0))
    mean = float(stats.get("mean", 0.0))
    if stddev < float(min_stddev):
        return {
            "ok": False,
            "reason": f"near-blank/single-color screenshot (mean={mean:.1f}, stddev={stddev:.2f} < {min_stddev:.1f})",
        }
    return {"ok": True, "reason": f"mean={mean:.1f} stddev={stddev:.1f}"}


def format_theme_report(rows: Sequence[dict[str, Any]]) -> str:
    """Render an aligned summary table: theme | applied | screenshot | ocr_hits | status."""
    cols = ("theme", "applied", "screenshot", "ocr_hits", "status")
    widths = {
        c: max(len(c), max((len(str(r.get(c, "-"))) for r in rows), default=len(c)))
        for c in cols
    }
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _enumerate_themes_from_preferences(session: GridLockSession) -> list[str]:
    """Open Edit -> Preferences... and enumerate every theme listed in the theme combo box."""
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Edit",
        "Preferences...",
        title_contains="Preferences",
        timeout=6.0,
        retries=2,
    )
    try:
        combos = find_all(dlg, role="combo box", max_depth=10)
        best_items: list[str] = []
        for cb in combos:
            raw_items = [
                _safe_node_name(it).strip()
                for it in find_all(cb, role="list item", max_depth=4)
                if _safe_node_name(it).strip()
            ]
            if any("slate" in nm.lower() or "tokyo night" in nm.lower() for nm in raw_items):
                best_items = raw_items
                break
            if len(raw_items) > len(best_items):
                best_items = raw_items

        seen: set[str] = set()
        themes: list[str] = []
        for nm in best_items:
            if nm not in seen:
                seen.add(nm)
                themes.append(nm)
        return themes
    finally:
        _dismiss_dialogs(session.app, session.frame)
        _finish_helper(helper)


def _write_theme_config(cfg_dir: Path, ws_dir: Path, theme_id: str) -> None:
    cfg_dir.mkdir(parents=True, exist_ok=True)
    gl_dir = ws_dir / ".gridlock"
    gl_dir.mkdir(parents=True, exist_ok=True)
    ini_body = f"[appearance]\ntheme_id={theme_id}\ntheme={theme_id}\n"
    (cfg_dir / "workstation.conf").write_text(ini_body, encoding="utf-8")
    (cfg_dir / "debugger.conf").write_text(ini_body, encoding="utf-8")
    (gl_dir / "workspace.toml").write_text(
        f'[appearance]\ntheme_id = "{theme_id}"\n',
        encoding="utf-8",
    )


def _verify_theme_applied(cfg_dir: Path, theme_id: str) -> tuple[bool, str]:
    acss_dir = cfg_dir / "acss"
    if not acss_dir.is_dir():
        return False, "no acss/ dir"
    qss_files = sorted(p.name for p in acss_dir.glob("*.qss"))
    expected_prefix = f"{theme_id}-"
    if any(name.startswith(expected_prefix) or name == f"{theme_id}.qss" for name in qss_files):
        return True, f"yes ({theme_id})"
    return False, f"no (qss={qss_files or ['none']})"


def _verify_core_chrome_visible(frame: Any) -> list[str]:
    """Verify menu bar, Main Toolbar, and status bar are present and visible via AT-SPI2."""
    issues: list[str] = []
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        issues.append("menu bar missing")
    else:
        for menu_name in ("File", "Edit", "View", "Debug"):
            item = find_first(mb, role="menu item", name=menu_name, max_depth=2)
            if item is None or not is_enabled(item):
                issues.append(f"menu '{menu_name}' missing/disabled")
    tb = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if tb is None or "showing" not in get_state_names(tb):
        issues.append("Main Toolbar not showing")
    sb = find_first(frame, role="status bar", max_depth=3)
    if sb is None or "showing" not in get_state_names(sb):
        issues.append("status bar not showing")
    return issues


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiThemesLive(unittest.TestCase):
    """Live AT-SPI2 + Tesseract OCR theme visibility sweep across every theme in GridLock."""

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
            # 1. Enumerate every available theme directly from Edit -> Preferences...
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

            # Optional explicit filter for targeted debugging; default sweeps every discovered theme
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

            # 2. Launch each theme in an isolated temp --config-dir and audit visibility + OCR + contrast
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
                        elif chrome_issues:
                            status = "FAIL (chrome hidden)"
                            failures.append(f"{display_name}: chrome issues: {chrome_issues}")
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


if __name__ == "__main__":
    unittest.main()
