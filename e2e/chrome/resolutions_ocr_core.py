"""Pure geometry, OCR anchor, dock matrix, and report helpers."""

from __future__ import annotations

import re
import shutil
from typing import Any, Callable, Sequence


DEFAULT_RESOLUTIONS = "1280x720,1440x900,1920x1080,2560x1440"


INTERACTIVE_ROLES: frozenset[str] = frozenset(
    {"button", "check box", "text", "combo box", "spin button", "push button menu"}
)


OCR_ANCHORS: tuple[str | tuple[str, ...], ...] = (
    "File",
    "Edit",
    "View",
    "Debug",
    ("Run", "Variables", "DISASM", "Build", "PROJECT"),
    ("ARCH:", "GIT:", "IDLE"),
)


SCREENSHOT_CANDIDATES: tuple[str, ...] = ("grim", "spectacle", "scrot", "import")


KNOWN_DOCKS: tuple[str, ...] = (
    "Project / Files",
    "Registers",
    "Watch",
    "Symbols",
    "Server Rack",
    "Variables",
    "Breakpoints",
    "Call Stack",
)


DOCK_MIN_WIDTH = 160


DOCK_MIN_HEIGHT = 100


CENTER_MIN_WIDTH = 360


CENTER_MIN_HEIGHT = 200


def _safe_role_name(node: Any) -> str:
    try:
        return str(node.getRoleName() or "").strip().lower()
    except Exception:
        return ""


def parse_resolutions(spec: str) -> list[tuple[int, int]]:
    """Parse '1280x720,1920x1080' into [(1280, 720), (1920, 1080)], rejecting
    invalid input.
    """
    raw = str(spec or "").strip()
    if not raw:
        raise ValueError("Resolution spec cannot be empty")
    parsed: list[tuple[int, int]] = []
    for part in raw.split(","):
        token = part.strip()
        m = re.fullmatch(r"(\d+)[xX](\d+)", token)
        if not m:
            raise ValueError(f"Invalid resolution token '{token}'; expected WxH")
        w, h = int(m.group(1)), int(m.group(2))
        if w <= 0 or h <= 0:
            raise ValueError(f"Resolution dimensions must be positive: '{token}'")
        parsed.append((w, h))
    return parsed


def audit_widget_geometry(
    frame_bounds: tuple[int, int, int, int],
    widgets: Sequence[dict[str, Any]],
    *,
    tolerance: int = 2,
) -> dict[str, Any]:
    """Detect zero-size or out-of-frame clipped visible interactive widgets."""
    fx, fy, fw, fh = (int(v) for v in frame_bounds)
    tol = max(0, int(tolerance))
    zero_size: list[dict[str, Any]] = []
    clipped: list[dict[str, Any]] = []
    checked = 0

    for w in widgets:
        if not w.get("visible", True):
            continue
        checked += 1
        x = int(w.get("x", 0))
        y = int(w.get("y", 0))
        width = int(w.get("w", 0))
        height = int(w.get("h", 0))
        if width <= 0 or height <= 0:
            zero_size.append(dict(w))
            continue
        if (
            x < fx - tol
            or y < fy - tol
            or (x + width) > (fx + fw + tol)
            or (y + height) > (fy + fh + tol)
        ):
            clipped.append(dict(w))

    return {
        "total_checked": checked,
        "zero_size": zero_size,
        "clipped": clipped,
        "ok": len(zero_size) == 0 and len(clipped) == 0,
    }


def normalize_ocr_text(text: str) -> str:
    """Lowercase, normalize whitespace, and fold common OCR character
    substitutions.
    """
    s = " ".join(str(text or "").lower().split())
    # Common OCR l/1/| confusion in UI tokens (e.g., Fi1e -> file)
    s = re.sub(r"\bfi[1|]e\b", "file", s)
    # 1 or | adjacent to letters usually represents 'i' (Ed1t -> edit, 1DLE -> idle, V1ew -> view)
    s = re.sub(r"(?<=[a-z])[1|](?=[a-z])", "i", s)
    s = re.sub(r"\b[1|](?=[a-z]{2,})", "i", s)
    # 0 between letters usually represents 'o'
    s = re.sub(r"(?<=[a-z])0(?=[a-z])", "o", s)
    return s


def _fold_confusables(text: str) -> str:
    s = normalize_ocr_text(text)
    s = re.sub(r"[1l|]", "i", s)
    s = s.replace("0", "o")
    return s


def check_ocr_anchors(
    ocr_text: str,
    anchors: Sequence[str | Sequence[str]],
) -> dict[str, Any]:
    """Check whether expected anchor strings (or any-of groups) appear in OCR
    text.
    """
    raw_low = " ".join(str(ocr_text or "").lower().split())
    norm = normalize_ocr_text(ocr_text)
    folded = _fold_confusables(ocr_text)

    matched: list[str] = []
    missing: list[str] = []

    def _token_present(tok: str) -> bool:
        t_low = tok.lower()
        t_norm = normalize_ocr_text(tok)
        t_fold = _fold_confusables(tok)
        return (t_low in raw_low) or (t_norm in norm) or (t_fold in folded)

    for anchor in anchors:
        if isinstance(anchor, str):
            if _token_present(anchor):
                matched.append(anchor)
            else:
                missing.append(anchor)
        else:
            group = [str(a) for a in anchor]
            hit = next((a for a in group if _token_present(a)), None)
            label = "/".join(group)
            if hit is not None:
                matched.append(hit)
            else:
                missing.append(label)

    total = len(anchors)
    hit_rate = round((len(matched) / total) * 100.0, 1) if total > 0 else 0.0
    return {
        "matched": matched,
        "missing": missing,
        "total": total,
        "hit_rate": hit_rate,
    }


def detect_capture_and_ocr_tools(
    which_fn: Callable[[str], str | None] | None = None,
) -> dict[str, str | None]:
    """Detect available host screenshot and Tesseract OCR binaries without
    shelling out.
    """
    resolver = which_fn or shutil.which
    shot_tool: str | None = None
    shot_bin: str | None = None
    for cand in SCREENSHOT_CANDIDATES:
        found = resolver(cand)
        if found:
            shot_tool = cand
            shot_bin = str(found)
            break

    tess_bin = resolver("tesseract")
    return {
        "screenshot_tool": shot_tool,
        "screenshot_bin": shot_bin,
        "ocr_tool": "tesseract" if tess_bin else None,
        "ocr_bin": str(tess_bin) if tess_bin else None,
    }


def check_dock_header_overlap(
    header_buttons: Sequence[dict[str, Any]],
    dock_bounds: tuple[int, int, int, int],
    *,
    tolerance: int = 2,
) -> dict[str, Any]:
    """Flag dock header buttons (Pop Out, Close) that overlap each other or clip
    outside dock_bounds.
    """
    dx, dy, dw, dh = (int(v) for v in dock_bounds)
    tol = max(0, int(tolerance))
    visible_btns = [dict(b) for b in header_buttons if b.get("visible", True)]
    clipped: list[dict[str, Any]] = []
    overlapping: list[tuple[str, str]] = []

    for b in visible_btns:
        bx, by, bw, bh = int(b.get("x", 0)), int(b.get("y", 0)), int(b.get("w", 0)), int(b.get("h", 0))
        if (
            bw <= 0
            or bh <= 0
            or bx < dx - tol
            or by < dy - tol
            or (bx + bw) > (dx + dw + tol)
            or (by + bh) > (dy + dh + tol)
        ):
            clipped.append(b)

    for i in range(len(visible_btns)):
        a = visible_btns[i]
        ax1, ay1 = int(a.get("x", 0)), int(a.get("y", 0))
        ax2, ay2 = ax1 + int(a.get("w", 0)), ay1 + int(a.get("h", 0))
        for j in range(i + 1, len(visible_btns)):
            b = visible_btns[j]
            bx1, by1 = int(b.get("x", 0)), int(b.get("y", 0))
            bx2, by2 = bx1 + int(b.get("w", 0)), by1 + int(b.get("h", 0))
            if ax1 < bx2 and bx1 < ax2 and ay1 < by2 and by1 < ay2:
                overlapping.append((str(a.get("name", "")), str(b.get("name", ""))))

    return {
        "ok": len(clipped) == 0 and len(overlapping) == 0,
        "clipped": clipped,
        "overlapping": overlapping,
    }


def classify_dock_geometry(
    dock_info: dict[str, Any] | None,
    frame_bounds: tuple[int, int, int, int],
    *,
    min_width: int = DOCK_MIN_WIDTH,
    min_height: int = DOCK_MIN_HEIGHT,
    tolerance: int = 4,
    header_buttons: Sequence[dict[str, Any]] | None = None,
) -> str:
    """Classify a dock at a given resolution as OK, SQUOOSHED, HIDDEN, or CLIPPED."""
    if dock_info is None:
        return "HIDDEN"
    visible = bool(dock_info.get("visible", True))
    showing = bool(dock_info.get("showing", True))
    x = int(dock_info.get("x", 0))
    y = int(dock_info.get("y", 0))
    w = int(dock_info.get("w", 0))
    h = int(dock_info.get("h", 0))

    if (not visible) or (not showing) or w <= 0 or h <= 0:
        return "HIDDEN"

    fx, fy, fw, fh = (int(v) for v in frame_bounds)
    tol = max(0, int(tolerance))
    if x < fx - tol or y < fy - tol or (x + w) > (fx + fw + tol) or (y + h) > (fy + fh + tol):
        return "CLIPPED"

    if w < int(min_width) or h < int(min_height):
        return "SQUOOSHED"

    if header_buttons:
        hdr = check_dock_header_overlap(header_buttons, (x, y, w, h))
        if not hdr["ok"]:
            return "SQUOOSHED"

    return "OK"


def format_dock_matrix(
    matrix_rows: Sequence[dict[str, Any]],
    resolutions: Sequence[str | tuple[int, int]],
) -> str:
    """Render an aligned per-dock status and WxH matrix across all tested
    resolutions.
    """
    res_labels = [
        f"{r[0]}x{r[1]}" if isinstance(r, tuple) else str(r) for r in resolutions
    ]
    dock_w = max(16, max((len(str(row.get("dock", ""))) for row in matrix_rows), default=16))
    col_widths: dict[str, int] = {}
    for rl in res_labels:
        max_cell = max(
            (len(str((row.get("cells") or {}).get(rl, "-"))) for row in matrix_rows),
            default=len(rl),
        )
        col_widths[rl] = max(len(rl), max_cell)

    header_parts = [f"{'dock':<{dock_w}}"] + [f"{rl:<{col_widths[rl]}}" for rl in res_labels]
    sep_parts = ["-" * dock_w] + ["-" * col_widths[rl] for rl in res_labels]
    lines = [" | ".join(header_parts), "-+-".join(sep_parts)]
    for row in matrix_rows:
        cells = row.get("cells") or {}
        parts = [f"{str(row.get('dock', '')):<{dock_w}}"] + [
            f"{str(cells.get(rl, '-')):<{col_widths[rl]}}" for rl in res_labels
        ]
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def build_tab_ocr_targets() -> list[dict[str, Any]]:
    """Return bottom-dock tab OCR targets with unique file slugs, categories, and
    expected anchors.
    """
    return [
        {
            "tab": "GDB Console",
            "slug": "gdb_console",
            "category": "Debug",
            "anchors": [
                "File",
                ("GDB Console", "GDB", "Console"),
                ("Rank", "Debug", "Send", "Clear", "Command", "gdb"),
                ("ARCH:", "GIT:", "IDLE"),
            ],
        },
        {
            "tab": "Memory View",
            "slug": "memory_view",
            "category": "Debug",
            "anchors": [
                "File",
                ("Memory View", "HEX DUMP", "LIBRARY MEMORY MAP", "RANK DIFF"),
                ("Read", "Export", "0x00000000", "memory"),
                ("ARCH:", "GIT:", "IDLE"),
            ],
        },
        {
            "tab": "Find in Files",
            "slug": "find_in_files",
            "category": "Build",
            "anchors": [
                "File",
                ("Find in Files", "Find", "Search"),
                ("Case", "Regex", "Replace", "Match", "Results", "Files"),
                ("ARCH:", "GIT:", "IDLE"),
            ],
        },
        {
            "tab": "Terminal",
            "slug": "terminal",
            "category": "Terminal",
            "anchors": [
                "File",
                ("Terminal", "Shell", "bash", "sh"),
                ("ARCH:", "GIT:", "IDLE"),
            ],
        },
    ]


def format_tab_ocr_report(rows: Sequence[dict[str, Any]]) -> str:
    """Render an aligned multi-tab bottom dock OCR summary table."""
    cols = ("tab", "screenshot", "ocr_hits", "missing", "status")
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


def format_resolution_report(rows: Sequence[dict[str, Any]]) -> str:
    """Format a concise per-resolution layout and OCR summary table."""
    header = (
        f"{'resolution':<10} | {'actual_size':<11} | {'clipped':>7} | {'zero_size':>9} | "
        f"{'screenshot':<24} | {'ocr_hits':<18} | {'status':<16}"
    )
    sep = (
        f"{'-' * 10}-+-{'-' * 11}-+-{'-' * 7}-+-{'-' * 9}-+-"
        f"{'-' * 24}-+-{'-' * 18}-+-{'-' * 16}"
    )
    lines = [header, sep]
    for r in rows:
        lines.append(
            f"{str(r.get('resolution', '')):<10} | "
            f"{str(r.get('actual_size', '')):<11} | "
            f"{int(r.get('clipped', 0)):>7} | "
            f"{int(r.get('zero_size', 0)):>9} | "
            f"{str(r.get('screenshot', '-')):<24} | "
            f"{str(r.get('ocr_hits', '-')):<18} | "
            f"{str(r.get('status', 'FAIL')):<16}"
        )
    return "\n".join(lines)
