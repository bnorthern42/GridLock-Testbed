"""Helper utilities for e2e/chrome/test_gui_themes.py."""

from __future__ import annotations

import importlib
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any, Callable, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    check_ocr_anchors,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    is_enabled,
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
    # Mismatched color_scheme_mode overrides: must keep theme polarity and WCAG
    # AA >= 4.5:1
    ("dark", "solarized_light"),
    ("light", "gridlock_slate"),
)


def require_pillow_for_crop_audit(
    *,
    require_strict: bool = False,
    import_fn: Callable[[str], Any] | None = None,
) -> None:
    """Ensure Pillow is available before running rendered pixel WCAG widget crop
    checks.
    """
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
    """Map a GridLock Preferences theme display name to its canonical serialized
    theme_id.
    """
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
    """Compute grayscale mean/stddev luminance using Pillow or ImageMagick
    (graceful None fallback).
    """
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
        # Best-effort AT-SPI2/UI probe; continue on transient error.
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
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    return None


def check_contrast_stats(
    stats: dict[str, float] | None,
    *,
    min_stddev: float = 5.0,
) -> dict[str, Any]:
    """Flag near-blank or single-color screenshots based on grayscale luminance
    stddev.
    """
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
    """Render an aligned summary table: theme | applied | screenshot | ocr_hits |
    status.
    """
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
    """Compute WCAG 2.1 contrast ratio in [1.0, 21.0] between two hex or RGB
    colors.
    """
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
    """Audit compiled QSS foreground/background WCAG 2.1 ratios for inputs,
    tables, selected rows, and headers.
    """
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


def compute_pixel_crop_wcag(
    rgb_pixels: Sequence[tuple[int, int, int]],
) -> dict[str, Any]:
    """Estimate foreground-vs-background WCAG 2.1 contrast ratio from rendered RGB
    pixels in a widget crop.
    """
    if not rgb_pixels:
        return {"bg_rgb": (0, 0, 0), "fg_rgb": (0, 0, 0), "contrast_ratio": 1.0}

    lums = sorted((relative_luminance(px), px) for px in rgb_pixels)
    n = len(lums)
    # Background is approximated by the median luminance pixel (dominant fill
    # in a text widget crop).
    bg_lum, bg_rgb = lums[n // 2]
    # Sparse wide widgets (such as QLineEdit or QTreeView tables) can have < 1%
    # glyph ink pixels;
    # sample the 0.3rd / 99.7th percentile (trimming single-pixel outliers
    # while capturing real glyph ink).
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
    """Crop (x, y, w, h) inside png_path and compute its rendered WCAG 2.1
    contrast ratio via Pillow.
    """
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
            # Trim 2px border inset so widget frame outlines do not skew
            # interior text contrast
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
    """Write an isolated config.toml configuring [appearance] theme,
    color_scheme_mode, and palette_overrides.
    """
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
    """Locate compiled QSS under cfg_dir/cache/acss matching either requested_id
    or its canonical alias target.
    """
    qss = find_compiled_qss_path(cfg_dir, requested_id)
    if qss is not None:
        return qss
    if canonical_id and canonical_id != requested_id:
        return find_compiled_qss_path(cfg_dir, canonical_id)
    return None


def find_legacy_theme_artifacts(
    cfg_dir: Path,
    ws_dir: Path | None = None,
) -> list[str]:
    """Return paths of any forbidden legacy artifacts (workstation.conf or
    non-cache <cfg>/acss/).
    """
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
    """Open Edit -> Preferences... and enumerate every theme listed in the theme
    combo box.
    """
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
    """Write canonical schema_version = 1 config.toml only (zero legacy conf or v0
    workspace.toml writes).
    """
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
    """Verify menu bar, Main Toolbar, and status bar are present and visible via
    AT-SPI2.
    """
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
