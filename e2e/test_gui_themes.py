"""Live pyatspi theme sweep verifying widget visibility, contrast, and OCR legibility across all GridLock themes."""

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

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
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
    _select_bottom_tab_with_category,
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

HIDDEN_BUILTIN_THEMES: tuple[str, ...] = (
    "gridlock_obsidian",
    "gridlock_cobalt",
    "monokai_pro",
    "solarized_dark",
    "terminal_amber",
    "github_light",
    "paper_nord",
)

LEGACY_THEME_ALIASES: dict[str, str] = {
    "obsidian_teal": "dark_teal",
    "dracula": "dracula_dark",
    "bluloco": "bluloco_dark",
    "adwaita": "adwaita_dark",
}

LEGACY_ALIAS_EXPECTED_SWATCHES: dict[str, tuple[str, ...]] = {
    "obsidian_teal": ("#11161a", "#00d2b4"),
    "dracula": ("#282a36", "#bd93f9"),
    "bluloco": ("#21242b", "#3691ff"),
    "adwaita": ("#1e1e1e", "#3584e4"),
}

COLOR_SCHEME_MODE_CASES: tuple[tuple[str, str], ...] = (
    ("light", "solarized_light"),
    ("dark", "gridlock_slate"),
    ("auto", "tokyo_night"),
    # Mismatched color_scheme_mode overrides: must keep theme polarity and WCAG AA >= 4.5:1
    ("dark", "solarized_light"),
    ("light", "gridlock_slate"),
)


def require_pillow_for_crop_audit(
    *,
    require_strict: bool = False,
    import_fn: Callable[[str], Any] | None = None,
) -> None:
    """Ensure Pillow is available before running rendered pixel WCAG widget crop checks."""
    loader = import_fn or importlib.import_module
    try:
        loader("PIL.Image")
    except Exception as exc:
        msg = f"Pillow (PIL.Image) is required for rendered pixel WCAG widget crop audit: {exc}"
        if require_strict:
            raise AssertionError(msg) from exc
        raise unittest.SkipTest(msg) from exc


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


WCAG_AA_MIN_RATIO = 4.5
WCAG_RENDERED_CROP_MIN_RATIO = 3.0


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    """Parse '#rgb' or '#rrggbb' into an (r, g, b) 0..255 tuple."""
    raw = str(hex_color or "").strip().lstrip("#")
    if len(raw) == 3 and all(ch in "0123456789abcdefABCDEF" for ch in raw):
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6 or not all(ch in "0123456789abcdefABCDEF" for ch in raw):
        raise ValueError(f"Invalid hex color: {hex_color!r}")
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    """Compute WCAG 2.1 relative luminance for an 8-bit sRGB tuple."""
    r, g, b = (max(0, min(255, int(c))) / 255.0 for c in rgb)

    def _lin(ch: float) -> float:
        return ch / 12.92 if ch <= 0.03928 else ((ch + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def wcag_contrast_ratio(
    fg: str | tuple[int, int, int],
    bg: str | tuple[int, int, int],
) -> float:
    """Compute WCAG 2.1 contrast ratio in [1.0, 21.0] between two hex or RGB colors."""
    fg_rgb = hex_to_rgb(fg) if isinstance(fg, str) else fg
    bg_rgb = hex_to_rgb(bg) if isinstance(bg, str) else bg
    l1 = relative_luminance(fg_rgb)
    l2 = relative_luminance(bg_rgb)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def audit_qss_widget_wcag(
    qss_text: str,
    *,
    min_ratio: float = WCAG_AA_MIN_RATIO,
) -> dict[str, Any]:
    """Audit compiled QSS foreground/background WCAG 2.1 ratios for inputs, tables, selected rows, and headers."""
    cleaned = re.sub(r"/\*.*?\*/", "", str(qss_text or ""), flags=re.S)
    blocks = re.findall(r"([^{}]+)\{([^{}]*)\}", cleaned, flags=re.S)

    pairs: dict[str, tuple[str, str]] = {}
    for sel, body in blocks:
        s = " ".join(sel.split())
        bg = re.findall(r"(?:^|;)\s*background(?:-color)?\s*:\s*(#[0-9a-fA-F]{3,6})\b", body)
        fg = re.findall(r"(?:^|;)\s*color\s*:\s*(#[0-9a-fA-F]{3,6})\b", body)
        sbg = re.findall(r"selection-background-color\s*:\s*(#[0-9a-fA-F]{3,6})\b", body)
        sfg = re.findall(r"selection-color\s*:\s*(#[0-9a-fA-F]{3,6})\b", body)

        if "QLineEdit" in s and ":disabled" not in s and ":focus" not in s and bg and fg:
            pairs["input"] = (fg[-1], bg[-1])
        if ("QTableView" in s or "QTableWidget" in s or "QTreeView" in s) and "::item" not in s and "QHeaderView" not in s and bg and fg:
            pairs["table"] = (fg[-1], bg[-1])
        if ("QTableView" in s or "QTableWidget" in s or "QTreeView" in s) and sbg and sfg:
            pairs["selected_row"] = (sfg[-1], sbg[-1])
        if "::item:selected" in s and bg and fg:
            pairs["item_selected"] = (fg[-1], bg[-1])
        if "QHeaderView::section" in s and bg and fg:
            pairs["header"] = (fg[-1], bg[-1])

    ratios: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, Any]] = []
    for key, (fg_hex, bg_hex) in pairs.items():
        ratio = round(wcag_contrast_ratio(fg_hex, bg_hex), 2)
        entry = {"widget": key, "fg": fg_hex, "bg": bg_hex, "ratio": ratio}
        ratios[key] = entry
        if ratio < float(min_ratio):
            failures.append(entry)

    min_found = min((e["ratio"] for e in ratios.values()), default=0.0)
    return {
        "ok": len(ratios) > 0 and len(failures) == 0,
        "min_ratio": min_found,
        "ratios": ratios,
        "failures": failures,
    }


def compute_pixel_crop_wcag(rgb_pixels: Sequence[tuple[int, int, int]]) -> dict[str, Any]:
    """Estimate foreground-vs-background WCAG 2.1 contrast ratio from rendered RGB pixels in a widget crop."""
    if not rgb_pixels:
        return {"bg_rgb": (0, 0, 0), "fg_rgb": (0, 0, 0), "contrast_ratio": 1.0}

    lums = sorted((relative_luminance(px), px) for px in rgb_pixels)
    n = len(lums)
    # Background is approximated by the median luminance pixel (dominant fill in a text widget crop).
    bg_lum, bg_rgb = lums[n // 2]
    # Sparse wide widgets (such as QLineEdit or QTreeView tables) can have < 1% glyph ink pixels;
    # sample the 0.3rd / 99.7th percentile (trimming single-pixel outliers while capturing real glyph ink).
    low_idx = max(0, min(n - 1, int(n * 0.003)))
    high_idx = max(0, min(n - 1, int(n * 0.997)))
    low_lum, low_rgb = lums[low_idx]
    high_lum, high_rgb = lums[high_idx]

    ratio_dark_fg = (max(bg_lum, low_lum) + 0.05) / (min(bg_lum, low_lum) + 0.05)
    ratio_light_fg = (max(bg_lum, high_lum) + 0.05) / (min(bg_lum, high_lum) + 0.05)
    if ratio_dark_fg >= ratio_light_fg:
        best_ratio = ratio_dark_fg
        fg_rgb = low_rgb
    else:
        best_ratio = ratio_light_fg
        fg_rgb = high_rgb

    return {
        "bg_rgb": bg_rgb,
        "fg_rgb": fg_rgb,
        "contrast_ratio": round(float(best_ratio), 2),
    }


def measure_region_wcag_contrast(
    png_path: Path,
    box: tuple[int, int, int, int],
) -> dict[str, Any] | None:
    """Crop (x, y, w, h) inside png_path and compute its rendered WCAG 2.1 contrast ratio via Pillow."""
    if not png_path.is_file():
        return None
    try:
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError:
        return None

    x, y, w, h = (int(v) for v in box)
    if w <= 2 or h <= 2:
        return None
    try:
        with Image.open(png_path) as img:
            rgb_img = img.convert("RGB")
            iw, ih = rgb_img.size
            # Trim 2px border inset so widget frame outlines do not skew interior text contrast
            inset = 2 if w > 8 and h > 8 else 0
            x1 = max(0, min(iw - 1, x + inset))
            y1 = max(0, min(ih - 1, y + inset))
            x2 = max(x1 + 1, min(iw, x + w - inset))
            y2 = max(y1 + 1, min(ih, y + h - inset))
            crop = rgb_img.crop((x1, y1, x2, y2))
            get_pixels = getattr(crop, "get_flattened_data", crop.getdata)
            pixels = list(get_pixels())
            if not pixels:
                return None
            return compute_pixel_crop_wcag(pixels)
    except Exception:
        return None


def write_appearance_config_toml(
    cfg_dir: Path,
    *,
    theme_id: str,
    color_scheme_mode: str = "auto",
    palette_overrides: dict[str, str] | None = None,
) -> Path:
    """Write an isolated config.toml configuring [appearance] theme, color_scheme_mode, and palette_overrides."""
    cfg_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        "schema_version = 1",
        "",
        "[appearance]",
        f'theme = "{theme_id}"',
        f'color_scheme_mode = "{color_scheme_mode}"',
    ]
    if palette_overrides:
        lines.append("")
        lines.append(f"[appearance.palette_overrides.{theme_id}]")
        for key in ("canvas", "header", "border", "accent", "text"):
            val = palette_overrides.get(key)
            if val:
                lines.append(f'{key} = "{val}"')
    lines.append("")
    out = cfg_dir / "config.toml"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def find_compiled_qss_path(cfg_dir: Path, theme_id: str) -> Path | None:
    """Locate compiled <theme_id>-*.qss strictly under cfg_dir/cache/acss."""
    acss_dir = cfg_dir / "cache" / "acss"
    if not acss_dir.is_dir():
        return None
    for p in sorted(acss_dir.glob("*.qss")):
        if p.name.startswith(f"{theme_id}-") or p.name == f"{theme_id}.qss":
            return p
    return None


def find_compiled_qss_for_theme_or_alias(
    cfg_dir: Path,
    requested_id: str,
    canonical_id: str | None = None,
) -> Path | None:
    """Locate compiled QSS under cfg_dir/cache/acss matching either requested_id or its canonical alias target."""
    qss = find_compiled_qss_path(cfg_dir, requested_id)
    if qss is not None:
        return qss
    if canonical_id and canonical_id != requested_id:
        return find_compiled_qss_path(cfg_dir, canonical_id)
    return None


def find_legacy_theme_artifacts(cfg_dir: Path, ws_dir: Path | None = None) -> list[str]:
    """Return paths of any forbidden legacy artifacts (workstation.conf or non-cache <cfg>/acss/)."""
    found: list[str] = []
    for candidate in (cfg_dir / "workstation.conf", cfg_dir / "acss"):
        if candidate.exists() or candidate.is_symlink():
            found.append(str(candidate))
    if ws_dir is not None:
        ws_conf = ws_dir / ".gridlock" / "workstation.conf"
        if ws_conf.exists() or ws_conf.is_symlink():
            found.append(str(ws_conf))
    return sorted(found)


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


def _write_theme_config(
    cfg_dir: Path,
    ws_dir: Path,
    theme_id: str,
    *,
    color_scheme_mode: str = "auto",
    palette_overrides: dict[str, str] | None = None,
) -> Path:
    """Write canonical schema_version = 1 config.toml only (zero legacy conf or v0 workspace.toml writes)."""
    cfg_dir.mkdir(parents=True, exist_ok=True)
    ws_dir.mkdir(parents=True, exist_ok=True)
    return write_appearance_config_toml(
        cfg_dir,
        theme_id=theme_id,
        color_scheme_mode=color_scheme_mode,
        palette_overrides=palette_overrides,
    )


def _verify_theme_applied(cfg_dir: Path, theme_id: str) -> tuple[bool, str]:
    qss_path = find_compiled_qss_path(cfg_dir, theme_id)
    if qss_path is not None:
        return True, f"yes ({theme_id})"
    acss_dir = cfg_dir / "cache" / "acss"
    found_any = sorted(p.name for p in acss_dir.glob("*.qss")) if acss_dir.is_dir() else []
    return False, f"no (qss={found_any or ['none']})"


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
        """Verify WCAG 2.1 contrast on input boxes, tables, selected rows, and diagnostic badges."""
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

                        # 1. Compiled QSS WCAG AA check across input, table, selected_row, item_selected, header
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

                        # 2. Activate Find in Files (exact FindInFilesDockWidget solarized_light bug class)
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
                                pass
                        invoke_action(search_btn, "Press")

                        # Select a populated match row so selected-row styling is rendered on screen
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

                        # 3. Capture screenshot and measure rendered pixel WCAG contrast on each widget crop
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
        """Verify color_scheme_mode and [appearance.palette_overrides.<theme>] in isolated config.toml."""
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
            # 1. Verify matched AND mismatched color_scheme_mode overrides start cleanly with WCAG AA QSS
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

            # 2. Verify [appearance.palette_overrides.<theme>] applies all 5 custom hex swatches into QSS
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
        """Sweep all 7 hidden built-in themes and 4 legacy aliases, asserting QSS WCAG AA >= 4.5:1 and zero legacy files."""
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
