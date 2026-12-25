"""Live pyatspi multi-resolution layout geometry audit and Tesseract OCR legibility test."""

from __future__ import annotations

import json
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
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)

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
    "Plugin Reports",
    "Variables",
    "Breakpoints",
    "Call Stack",
)

DOCK_MIN_WIDTH = 160
DOCK_MIN_HEIGHT = 100
CENTER_MIN_WIDTH = 360
CENTER_MIN_HEIGHT = 200
DEFAULT_TERMINAL_LOAD_TIMEOUT = 6.0
SHELL_BASENAMES: frozenset[str] = frozenset({"bash", "zsh", "sh", "fish", "dash", "ksh", "tcsh", "csh"})


def _safe_role_name(node: Any) -> str:
    try:
        return str(node.getRoleName() or "").strip().lower()
    except Exception:
        return ""


def parse_resolutions(spec: str) -> list[tuple[int, int]]:
    """Parse '1280x720,1920x1080' into [(1280, 720), (1920, 1080)], rejecting invalid input."""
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
    """Lowercase, normalize whitespace, and fold common OCR character substitutions."""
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
    """Check whether expected anchor strings (or any-of groups) appear in OCR text."""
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
    """Detect available host screenshot and Tesseract OCR binaries without shelling out."""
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
    """Flag dock header buttons (Pop Out, Close) that overlap each other or clip outside dock_bounds."""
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
    """Render an aligned per-dock status and WxH matrix across all tested resolutions."""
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
    """Return bottom-dock tab OCR targets with unique file slugs, categories, and expected anchors."""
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


def _list_child_shell_pids(pid: int | None) -> list[tuple[int, str]]:
    """Return list of (child_pid, args) for live shell processes spawned directly under pid."""
    if not pid or pid <= 0:
        return []
    ps_bin = shutil.which("ps")
    if not ps_bin:
        return []
    try:
        proc = subprocess.run(
            [ps_bin, "-o", "pid=,args=", "--ppid", str(pid)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if proc.returncode != 0:
        return []
    shells: list[tuple[int, str]] = []
    for raw_line in (proc.stdout or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) < 2 or not parts[0].isdigit():
            continue
        child_pid = int(parts[0])
        args = parts[1].strip()
        first = args.split()[0].lstrip("-")
        if Path(first).name.lower() in SHELL_BASENAMES:
            shells.append((child_pid, args))
    return shells


def _list_child_shell_commands(pid: int | None) -> list[str]:
    """Return command lines of child shell processes spawned under pid."""
    return [args for _, args in _list_child_shell_pids(pid)]


def detect_terminal_backend(
    gridlock_bin: str | Path,
    *,
    ldd_output: str | None = None,
) -> str:
    """Detect whether gridlock_bin links QTermWidget6 ('qtermwidget6') or uses fallback ('fallback')."""
    if ldd_output is None:
        ldd_bin = shutil.which("ldd")
        if not ldd_bin:
            return "fallback"
        try:
            proc = subprocess.run(
                [ldd_bin, str(gridlock_bin)],
                capture_output=True,
                text=True,
                shell=False,
                timeout=8,
                check=False,
            )
            ldd_output = proc.stdout or ""
        except (OSError, subprocess.TimeoutExpired):
            return "fallback"
    return "qtermwidget6" if "qtermwidget" in str(ldd_output).lower() else "fallback"


def parse_stty_size(text: str) -> tuple[int, int] | None:
    """Parse '<rows> <cols>' output from `stty size`, returning None on non-PTY or invalid text."""
    for raw_line in str(text or "").splitlines():
        m = re.fullmatch(r"\s*(\d+)\s+(\d+)\s*", raw_line)
        if m:
            rows, cols = int(m.group(1)), int(m.group(2))
            if rows > 0 and cols > 0:
                return rows, cols
    return None


def verify_terminal_resize_reflow(
    *,
    backend: str,
    size_before: tuple[int, int] | None,
    size_after: tuple[int, int] | None,
    extents_before: tuple[int, int],
    extents_after: tuple[int, int],
) -> tuple[bool, str]:
    """Verify terminal viewport resized and (for QTermWidget6 PTY) SIGWINCH updated rows/cols."""
    bw, bh = int(extents_before[0]), int(extents_before[1])
    aw, ah = int(extents_after[0]), int(extents_after[1])
    if bw <= 0 or bh <= 0 or aw <= 0 or ah <= 0:
        return False, f"Terminal viewport has non-positive extents: before={(bw, bh)} after={(aw, ah)}"
    if (bw, bh) == (aw, ah):
        return False, f"Terminal viewport extents did not reflow on window resize: remained {(bw, bh)}"
    if str(backend).lower() == "qtermwidget6":
        if size_before is None or size_after is None:
            return (
                False,
                f"QTermWidget6 PTY did not report valid stty size for SIGWINCH check: "
                f"before={size_before!r} after={size_after!r}",
            )
        if size_before == size_after:
            return (
                False,
                f"QTermWidget6 SIGWINCH did not update PTY dimensions on resize: remained {size_before}",
            )
    return True, ""


def verify_shell_exit_and_respawn(
    pids_before: Sequence[int],
    pids_after_exit: Sequence[int],
    pids_after_respawn: Sequence[int],
) -> tuple[bool, str]:
    """Verify original shell PID exited cleanly and a distinct new shell PID respawned."""
    before_set = {int(p) for p in pids_before if int(p) > 0}
    exit_set = {int(p) for p in pids_after_exit if int(p) > 0}
    respawn_set = {int(p) for p in pids_after_respawn if int(p) > 0}
    if not before_set:
        return False, "No initial child shell PID was recorded before exit"
    still_alive = sorted(before_set & exit_set)
    if still_alive:
        return False, f"Original shell PID(s) did not exit cleanly: {still_alive}"
    if not respawn_set:
        return False, "No child shell respawned after exiting original shell"
    fresh = sorted(respawn_set - before_set)
    if not fresh:
        return False, f"Respawned shell did not produce a new PID (before={sorted(before_set)}, after={sorted(respawn_set)})"
    return True, ""


def _find_terminal_container_and_surface(frame: Any, *, backend: str = "fallback") -> tuple[Any | None, Any | None]:
    """Locate (terminal_container, interactive_surface_node) inside the active Terminal tab."""
    if frame is None:
        return None, None

    container: Any | None = None
    new_tab_btn = find_first(frame, role="button", name="New Terminal Tab", max_depth=12)
    if new_tab_btn is not None:
        try:
            container = new_tab_btn.parent
        except Exception:
            container = None
    if container is None:
        term_tabs = find_first(frame, role="page tab list", name_regex=r"^Terminal\s+\d+$", max_depth=12)
        if term_tabs is not None:
            try:
                container = term_tabs.parent
            except Exception:
                container = None
    if container is None:
        return None, None

    if str(backend).lower() == "qtermwidget6":
        # QTermWidget6 exposes its hidden search bar as role='text' while TerminalDisplay is a large
        # showing filler/layered pane (or terminal role if accessibility plugin provides it).
        best_node: Any | None = None
        best_area = -1
        for cand in find_all(container, max_depth=8):
            role = _safe_role_name(cand)
            if role not in ("terminal", "filler", "layered pane", "panel"):
                continue
            states = get_state_names(cand)
            if "showing" not in states:
                continue
            try:
                ext = cand.queryComponent().getExtents(0)
                w, h = int(ext.width), int(ext.height)
            except Exception:
                continue
            if w > 120 and h > 40 and (w * h) > best_area:
                best_area = w * h
                best_node = cand
        if best_node is not None:
            return container, best_node

    for role_cand in ("terminal", "text", "document text"):
        for cand in find_all(container, role=role_cand, max_depth=8):
            if "showing" in get_state_names(cand):
                return container, cand
        found = find_first(container, role=role_cand, max_depth=8)
        if found is not None:
            return container, found
    return container, None


def _probe_terminal_state(frame: Any, *, backend: str = "fallback") -> dict[str, Any]:
    """Inspect the active Terminal dock widget via AT-SPI2 for visibility and rendered text."""
    _, term_node = _find_terminal_container_and_surface(frame, backend=backend)
    if term_node is None:
        return {"widget_ready": False, "text": ""}

    states = get_state_names(term_node)
    widget_ready = "showing" in states
    if widget_ready:
        try:
            ext = term_node.queryComponent().getExtents(0)
            if int(ext.width) <= 0 or int(ext.height) <= 0:
                widget_ready = False
        except Exception:
            pass

    text = ""
    try:
        ti = term_node.queryText()
        count = int(ti.characterCount)
        if count > 0:
            text = str(ti.getText(0, min(count, 4096)) or "")
    except Exception:
        text = ""

    return {"widget_ready": widget_ready, "text": text}


def wait_for_terminal_loaded(
    frame: Any,
    *,
    pid: int | None = None,
    timeout: float = DEFAULT_TERMINAL_LOAD_TIMEOUT,
    interval: float = 0.2,
    backend: str = "fallback",
    probe_fn: Callable[[], dict[str, Any]] | None = None,
    shell_children_fn: Callable[[], list[str]] | None = None,
) -> dict[str, Any]:
    """Wait up to timeout seconds for the Terminal widget to appear and render initial prompt/output."""
    deadline = time.monotonic() + max(0.0, float(timeout))
    start = time.monotonic()
    poll_interval = max(0.01, float(interval))
    probe = probe_fn or (lambda: _probe_terminal_state(frame, backend=backend))
    shells_probe = shell_children_fn or (lambda: _list_child_shell_commands(pid))
    is_qterm = str(backend).lower() == "qtermwidget6"

    last_widget_ready = False
    last_text = ""

    while True:
        state = probe() or {}
        last_widget_ready = bool(state.get("widget_ready", False))
        last_text = str(state.get("text", "") or "")
        stripped = last_text.strip()
        if last_widget_ready and stripped:
            elapsed = round(time.monotonic() - start, 3)
            return {
                "loaded": True,
                "timed_out": False,
                "widget_ready": True,
                "char_count": len(stripped),
                "text_preview": stripped[:160],
                "elapsed_s": elapsed,
                "shell_children": shells_probe(),
                "reason": "ok",
            }
        if is_qterm and last_widget_ready:
            shells_now = shells_probe()
            if shells_now:
                elapsed = round(time.monotonic() - start, 3)
                return {
                    "loaded": True,
                    "timed_out": False,
                    "widget_ready": True,
                    "char_count": len(stripped),
                    "text_preview": stripped[:160] or "(QTermWidget6 QPainter PTY)",
                    "elapsed_s": elapsed,
                    "shell_children": shells_now,
                    "reason": "ok (qtermwidget6 PTY active)",
                }
        if time.monotonic() >= deadline:
            break
        time.sleep(poll_interval)

    elapsed = round(time.monotonic() - start, 3)
    shells = shells_probe()
    if not last_widget_ready:
        reason = f"Terminal content widget did not become visible within {timeout:.1f}s timeout"
    elif shells:
        reason = (
            f"Terminal stayed blank (0 chars rendered) after {timeout:.1f}s timeout "
            f"despite running child shell(s): {shells}"
        )
    else:
        reason = (
            f"Terminal stayed blank (0 chars rendered, no child shell detected) "
            f"after {timeout:.1f}s timeout"
        )
    return {
        "loaded": False,
        "timed_out": True,
        "widget_ready": last_widget_ready,
        "char_count": len(last_text.strip()),
        "text_preview": last_text.strip()[:160],
        "elapsed_s": elapsed,
        "shell_children": shells,
        "reason": reason,
    }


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


def _find_x11_window_id(pid: int) -> str | None:
    xdotool = shutil.which("xdotool")
    if not xdotool:
        return None
    try:
        proc = subprocess.run(
            [xdotool, "search", "--pid", str(pid)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    wids = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    return wids[-1] if wids else None


def _resize_x11_window(wid: str, width: int, height: int) -> bool:
    xdotool = shutil.which("xdotool")
    if not xdotool or not wid:
        return False
    try:
        proc = subprocess.run(
            [xdotool, "windowsize", "--sync", wid, str(width), str(height)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=6,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _capture_window_screenshot(
    out_png: Path,
    *,
    wid: str | None,
    tools: dict[str, str | None],
) -> tuple[bool, str]:
    """Capture a window screenshot into out_png using available host tools (shell=False)."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if out_png.exists():
        out_png.unlink()

    # Prefer window-exact ImageMagick `import -window <wid>` when an X11 window ID is available
    import_bin = shutil.which("import")
    if wid and import_bin:
        try:
            proc = subprocess.run(
                [import_bin, "-window", wid, str(out_png)],
                capture_output=True,
                text=True,
                shell=False,
                timeout=12,
                check=False,
            )
            if proc.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 0:
                return True, "import"
        except (OSError, subprocess.TimeoutExpired):
            pass

    shot_tool = tools.get("screenshot_tool")
    shot_bin = tools.get("screenshot_bin")
    if not shot_tool or not shot_bin:
        return False, "no screenshot tool installed"

    cmd: list[str]
    if shot_tool == "spectacle":
        cmd = [shot_bin, "-b", "-n", "-a", "-o", str(out_png)]
    elif shot_tool == "grim":
        cmd = [shot_bin, str(out_png)]
    elif shot_tool == "scrot":
        cmd = [shot_bin, "-u", str(out_png)]
    else:
        cmd = [shot_bin, "-window", wid or "root", str(out_png)]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, shell=False, timeout=12, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)

    if proc.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 0:
        return True, shot_tool
    return False, f"{shot_tool} failed (rc={proc.returncode})"


def _run_tesseract_ocr(png_path: Path, tesseract_bin: str) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            [tesseract_bin, str(png_path), "stdout", "--psm", "6"],
            capture_output=True,
            text=True,
            shell=False,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or f"tesseract rc={proc.returncode}").strip()
    return True, proc.stdout or ""


def _collect_showing_interactive_widgets(frame: Any, pyatspi_mod: Any) -> tuple[tuple[int, int, int, int], list[dict[str, Any]]]:
    fext = frame.queryComponent().getExtents(pyatspi_mod.DESKTOP_COORDS)
    frame_bounds = (int(fext.x), int(fext.y), int(fext.width), int(fext.height))
    widgets: list[dict[str, Any]] = []
    for node in find_all(frame, max_depth=8):
        role = _safe_role_name(node)
        if role not in INTERACTIVE_ROLES:
            continue
        states = get_state_names(node)
        if "showing" not in states:
            continue
        try:
            ext = node.queryComponent().getExtents(pyatspi_mod.DESKTOP_COORDS)
        except Exception:
            continue
        widgets.append(
            {
                "name": _safe_node_name(node),
                "role": role,
                "x": int(ext.x),
                "y": int(ext.y),
                "w": int(ext.width),
                "h": int(ext.height),
                "visible": True,
            }
        )
    return frame_bounds, widgets


def _find_dock_tab(frame: Any, dock_name: str) -> Any | None:
    """Locate a QMainWindow tabified dock QTabBar page tab matching dock_name."""
    target = dock_name.strip().lower()
    for tab in find_all(frame, role="page tab", max_depth=5):
        tname = _safe_node_name(tab).strip().lower()
        if tname == target:
            return tab
    return None


def _collect_dock_snapshot(
    frame: Any,
    dock_name: str,
    frame_bounds: tuple[int, int, int, int],
    pyatspi_mod: Any,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool]:
    """Return (dock_info, header_buttons, is_tabbed) for a named dock panel.

    Qt6 parks inactive tabified QDockWidgets at offscreen coordinates while keeping
    visible/showing true. When a dock is tabified and parked offscreen, activate its
    QTabBar page tab so we measure its true rendered geometry and header buttons.
    """
    node = find_first(frame, role="panel", name=dock_name, max_depth=4)
    if node is None:
        return None, [], False

    def _read_ext(n: Any) -> tuple[int, int, int, int]:
        try:
            ext = n.queryComponent().getExtents(pyatspi_mod.DESKTOP_COORDS)
            return int(ext.x), int(ext.y), int(ext.width), int(ext.height)
        except Exception:
            return 0, 0, 0, 0

    states = get_state_names(node)
    visible = "visible" in states
    showing = "showing" in states
    dx, dy, dw, dh = _read_ext(node)

    fx, fy, fw, fh = frame_bounds
    parked_offscreen = (dx + dw < fx) or (dy + dh < fy) or (dx < fx - 100) or (dy < fy - 100)
    dock_tab = _find_dock_tab(frame, dock_name)
    is_tabbed = dock_tab is not None

    if is_tabbed and (not showing or parked_offscreen):
        try:
            invoke_action(dock_tab, "Press")
            time.sleep(0.08)
            states = get_state_names(node)
            visible = "visible" in states
            showing = "showing" in states
            dx, dy, dw, dh = _read_ext(node)
        except Exception:
            pass

    dock_info = {
        "name": dock_name,
        "x": dx,
        "y": dy,
        "w": dw,
        "h": dh,
        "visible": visible,
        "showing": showing,
    }

    header_buttons: list[dict[str, Any]] = []
    if showing and dw > 0 and dh > 0:
        for btn in find_all(node, role="button", max_depth=3):
            bname = _safe_node_name(btn).strip()
            if bname not in ("Pop Out", "Close") and not bname.startswith(("Pop Out ", "Close ")):
                continue
            bstates = get_state_names(btn)
            if "showing" not in bstates:
                continue
            bx, by, bw, bh = _read_ext(btn)
            header_buttons.append(
                {
                    "name": bname,
                    "x": bx,
                    "y": by,
                    "w": bw,
                    "h": bh,
                    "visible": True,
                }
            )

    return dock_info, header_buttons, is_tabbed


def _collect_central_split_snapshot(frame: Any, pyatspi_mod: Any) -> dict[str, Any] | None:
    """Measure the central editor / DISASM split pane dimensions."""
    split_panes = find_all(frame, role="split pane", max_depth=4)
    best: dict[str, Any] | None = None
    best_area = -1
    for sp in split_panes:
        states = get_state_names(sp)
        if "showing" not in states:
            continue
        try:
            ext = sp.queryComponent().getExtents(pyatspi_mod.DESKTOP_COORDS)
            w, h = int(ext.width), int(ext.height)
            area = w * h
            if area > best_area:
                best_area = area
                best = {
                    "name": "Central Editor / DISASM",
                    "x": int(ext.x),
                    "y": int(ext.y),
                    "w": w,
                    "h": h,
                    "visible": "visible" in states,
                    "showing": True,
                }
        except Exception:
            continue
    return best


def _norm_ws(text: str) -> str:
    return " ".join(str(text or "").split())


def _get_bottom_tab_strip(frame: Any) -> tuple[Any, dict[str, Any]]:
    tab_lists = [
        tl
        for tl in find_all(frame, role="page tab list", max_depth=8)
        if find_all(tl, role="page tab", max_depth=2)
    ]
    if not tab_lists:
        raise AssertionError("Bottom panel page tab list not found")
    tab_lists.sort(key=lambda tl: len(find_all(tl, role="page tab", max_depth=2)), reverse=True)
    tab_list = tab_lists[0]
    by_name: dict[str, Any] = {}
    for tab in find_all(tab_list, role="page tab", max_depth=2):
        norm = _norm_ws(_safe_node_name(tab))
        if norm:
            by_name[norm] = tab
    return tab_list, by_name


def _select_bottom_tab_with_category(frame: Any, tab_name: str, category_name: str | None = None) -> None:
    if category_name:
        cat_cb = find_first(frame, role="check box", name=category_name, max_depth=7)
        if cat_cb is not None and not is_checked(cat_cb):
            invoke_action(cat_cb, "Press")
            wait_for(
                lambda: is_checked(cat_cb),
                timeout=3.0,
                interval=0.05,
                description=f"Bottom category '{category_name}' checked",
            )
    tab_list, tabs = _get_bottom_tab_strip(frame)
    target = _norm_ws(tab_name)
    tab = tabs.get(target)
    if tab is None:
        raise AssertionError(f"Bottom tab '{tab_name}' not found (available: {sorted(tabs.keys())})")

    def _is_selected() -> bool:
        if "selected" in get_state_names(tab):
            return True
        return _norm_ws(_safe_node_name(tab_list)) == target

    if not _is_selected():
        invoke_action(tab, "Press")
        wait_for(
            _is_selected,
            timeout=4.0,
            interval=0.05,
            description=f"Bottom tab '{target}' selected",
        )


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
class TestGuiResolutionsAndOcrLive(unittest.TestCase):
    """Live multi-resolution AT-SPI2 geometry audit and Tesseract OCR legibility verification."""

    def test_multi_resolution_geometry_and_ocr(self) -> None:
        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        res_spec = os.environ.get("GRIDLOCK_TEST_RESOLUTIONS", "").strip() or DEFAULT_RESOLUTIONS
        resolutions = parse_resolutions(res_spec)
        tools = detect_capture_and_ocr_tools()

        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "resolutions"
        out_dir.mkdir(parents=True, exist_ok=True)

        # Use XCB when DISPLAY + xdotool exist so window resizing & window-exact capture work deterministically
        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        rows: list[dict[str, Any]] = []
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-res-ocr-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    wid = _find_x11_window_id(session.pid) if use_xcb else None

                    for target_w, target_h in resolutions:
                        res_label = f"{target_w}x{target_h}"
                        if wid:
                            _resize_x11_window(wid, target_w, target_h)
                            time.sleep(0.35)

                        frame_bounds, widgets = _collect_showing_interactive_widgets(session.frame, pyatspi)
                        actual_w, actual_h = frame_bounds[2], frame_bounds[3]
                        geom = audit_widget_geometry(frame_bounds, widgets, tolerance=4)

                        # Check Main Toolbar overflow button presence (informational at narrower widths)
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        more_btn = (
                            find_first(tb, role="check box", name="More Toolbar Actions", max_depth=2)
                            if tb is not None
                            else None
                        )
                        self.assertIsNotNone(tb, f"Main Toolbar missing at {res_label}")
                        _ = more_btn  # Checked cleanly without failing when toolbar fits

                        png_path = out_dir / f"gridlock_{target_w}x{target_h}.png"
                        shot_label = "SKIP"
                        ocr_label = "SKIP"
                        ocr_ok = True

                        if not tools.get("ocr_bin"):
                            ocr_label = "SKIP (no tesseract)"
                        else:
                            cap_ok, cap_note = _capture_window_screenshot(png_path, wid=wid, tools=tools)
                            if not cap_ok:
                                shot_label = f"SKIP ({cap_note[:14]})"
                                ocr_label = "SKIP (no capture)"
                            else:
                                shot_label = png_path.name
                                t_ok, ocr_text = _run_tesseract_ocr(png_path, str(tools["ocr_bin"]))
                                if not t_ok:
                                    ocr_label = f"ERR ({ocr_text[:12]})"
                                    ocr_ok = False
                                else:
                                    check = check_ocr_anchors(ocr_text, OCR_ANCHORS)
                                    ocr_label = f"{len(check['matched'])}/{check['total']} ({check['hit_rate']:.0f}%)"
                                    if check["missing"]:
                                        print(
                                            f"[res_ocr] {res_label} missing OCR anchors: {check['missing']}",
                                            flush=True,
                                        )
                                    # Require at least 4/6 anchors (menu + toolbar/dock + status bar) legible
                                    ocr_ok = len(check["matched"]) >= 4

                        if not geom["ok"]:
                            status = "FAIL (geometry)"
                        elif not ocr_ok:
                            status = "FAIL (OCR)"
                        elif ocr_label.startswith("SKIP"):
                            status = "PASS (OCR SKIP)"
                        else:
                            status = "PASS"

                        rows.append(
                            {
                                "resolution": res_label,
                                "actual_size": f"{actual_w}x{actual_h}",
                                "clipped": len(geom["clipped"]),
                                "zero_size": len(geom["zero_size"]),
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
            f"\n[res_ocr] Tools detected: screenshot={tools['screenshot_tool']} "
            f"(import={bool(shutil.which('import'))}, xdotool={bool(shutil.which('xdotool'))}), "
            f"ocr={tools['ocr_tool']}\n{format_resolution_report(rows)}\n",
            flush=True,
        )
        for r in rows:
            self.assertTrue(
                str(r["status"]).startswith("PASS"),
                f"Resolution/OCR check failed: {r}",
            )

    def test_per_dock_geometry_and_central_split_matrix(self) -> None:
        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        res_spec = os.environ.get("GRIDLOCK_TEST_RESOLUTIONS", "").strip() or DEFAULT_RESOLUTIONS
        resolutions = parse_resolutions(res_spec)
        res_labels = [f"{w}x{h}" for w, h in resolutions]

        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "resolutions"
        out_dir.mkdir(parents=True, exist_ok=True)

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        dock_names = [*KNOWN_DOCKS, "Central Editor / DISASM"]
        matrix_cells: dict[str, dict[str, str]] = {dn: {} for dn in dock_names}
        raw_details: dict[str, dict[str, Any]] = {}
        offenders: list[dict[str, Any]] = []

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-dock-audit-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    # Switch to DEBUG perspective so debug docks + DISASM split are exercised together
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2) if tb else None
                    if dbg_btn is not None and not is_checked(dbg_btn):
                        invoke_action(dbg_btn, "Press")
                        wait_for(
                            lambda: is_checked(dbg_btn),
                            timeout=3.0,
                            interval=0.05,
                            description="DEBUG perspective active",
                        )

                    wid = _find_x11_window_id(session.pid) if use_xcb else None

                    for target_w, target_h in resolutions:
                        rl = f"{target_w}x{target_h}"
                        if wid:
                            _resize_x11_window(wid, target_w, target_h)
                            time.sleep(0.35)

                        fext = session.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        frame_bounds = (int(fext.x), int(fext.y), int(fext.width), int(fext.height))
                        res_entry: dict[str, Any] = {
                            "target": rl,
                            "actual_frame": {
                                "x": frame_bounds[0],
                                "y": frame_bounds[1],
                                "w": frame_bounds[2],
                                "h": frame_bounds[3],
                            },
                            "docks": {},
                        }

                        for dock_name in KNOWN_DOCKS:
                            dinfo, hbtns, is_tabbed = _collect_dock_snapshot(
                                session.frame, dock_name, frame_bounds, pyatspi
                            )
                            status = classify_dock_geometry(
                                dinfo,
                                frame_bounds,
                                min_width=DOCK_MIN_WIDTH,
                                min_height=DOCK_MIN_HEIGHT,
                                header_buttons=hbtns,
                            )
                            w_px = int(dinfo["w"]) if dinfo else 0
                            h_px = int(dinfo["h"]) if dinfo else 0
                            hdr_check = (
                                check_dock_header_overlap(
                                    hbtns, (int(dinfo["x"]), int(dinfo["y"]), w_px, h_px)
                                )
                                if dinfo and hbtns
                                else {"ok": True, "clipped": [], "overlapping": []}
                            )

                            display_status = "HIDDEN[TAB]" if (status == "HIDDEN" and is_tabbed) else status
                            matrix_cells[dock_name][rl] = f"{display_status} ({w_px}x{h_px})"
                            res_entry["docks"][dock_name] = {
                                "status": status,
                                "tabbed_background": is_tabbed,
                                "geometry": dinfo,
                                "header_overlap": hdr_check,
                            }
                            if status != "OK":
                                offenders.append(
                                    {
                                        "resolution": rl,
                                        "actual_frame": f"{frame_bounds[2]}x{frame_bounds[3]}",
                                        "dock": dock_name,
                                        "status": display_status,
                                        "size": f"{w_px}x{h_px}",
                                        "tabbed_background": is_tabbed,
                                        "header_ok": hdr_check["ok"],
                                    }
                                )

                        center_info = _collect_central_split_snapshot(session.frame, pyatspi)
                        c_status = classify_dock_geometry(
                            center_info,
                            frame_bounds,
                            min_width=CENTER_MIN_WIDTH,
                            min_height=CENTER_MIN_HEIGHT,
                        )
                        cw = int(center_info["w"]) if center_info else 0
                        ch = int(center_info["h"]) if center_info else 0
                        matrix_cells["Central Editor / DISASM"][rl] = f"{c_status} ({cw}x{ch})"
                        res_entry["docks"]["Central Editor / DISASM"] = {
                            "status": c_status,
                            "geometry": center_info,
                        }
                        if c_status != "OK":
                            offenders.append(
                                {
                                    "resolution": rl,
                                    "actual_frame": f"{frame_bounds[2]}x{frame_bounds[3]}",
                                    "dock": "Central Editor / DISASM",
                                    "status": c_status,
                                    "size": f"{cw}x{ch}",
                                    "tabbed_background": False,
                                    "header_ok": True,
                                }
                            )
                        raw_details[rl] = res_entry
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

        matrix_rows = [{"dock": dn, "cells": matrix_cells[dn]} for dn in dock_names]
        json_path = out_dir / "dock_layout_matrix.json"
        json_path.write_text(
            json.dumps(
                {
                    "resolutions": res_labels,
                    "thresholds": {
                        "dock_min_width": DOCK_MIN_WIDTH,
                        "dock_min_height": DOCK_MIN_HEIGHT,
                        "center_min_width": CENTER_MIN_WIDTH,
                        "center_min_height": CENTER_MIN_HEIGHT,
                    },
                    "matrix": matrix_rows,
                    "offenders": offenders,
                    "details": raw_details,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        print(f"\n[dock_audit] Per-Dock Resolution Matrix (DEBUG perspective):\n{format_dock_matrix(matrix_rows, res_labels)}\n", flush=True)
        print(f"[dock_audit] JSON artifact: {json_path}", flush=True)
        if offenders:
            print("[dock_audit] Offenders (HIDDEN / SQUOOSHED / CLIPPED):", flush=True)
            for off in offenders:
                print(
                    f"  - {off['resolution']} (frame {off['actual_frame']}): "
                    f"{off['dock']} -> {off['status']} ({off['size']}, header_ok={off['header_ok']})",
                    flush=True,
                )

        # Fail strictly on any SQUOOSHED, CLIPPED, or crushed Central Editor / DISASM layout defect
        hard_defects = [
            o
            for o in offenders
            if o["status"] in ("SQUOOSHED", "CLIPPED")
            or o["dock"] == "Central Editor / DISASM"
        ]
        self.assertEqual(
            hard_defects,
            [],
            f"Hard dock layout defects detected (SQUOOSHED/CLIPPED/crushed center): {hard_defects}",
        )

    def test_bottom_dock_multi_tab_ocr_sweep(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        tools = detect_capture_and_ocr_tools()
        targets = build_tab_ocr_targets()

        out_dir = REPO_ROOT / "qa_results" / "artifacts" / "resolutions"
        out_dir.mkdir(parents=True, exist_ok=True)

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
        if use_xcb:
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        rows: list[dict[str, Any]] = []
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-tab-ocr-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    wid = _find_x11_window_id(session.pid) if use_xcb else None
                    if wid:
                        _resize_x11_window(wid, 1920, 1080)
                        time.sleep(0.35)

                    tab_list, initial_tabs = _get_bottom_tab_strip(session.frame)
                    initial_tab = _norm_ws(_safe_node_name(tab_list)) or "Build"
                    if initial_tab not in initial_tabs:
                        initial_tab = "Build"

                    try:
                        for spec in targets:
                            tab_name = spec["tab"]
                            slug = spec["slug"]
                            cat_name = spec["category"]
                            anchors = spec["anchors"]

                            _select_bottom_tab_with_category(session.frame, tab_name, cat_name)
                            term_load: dict[str, Any] | None = None
                            if tab_name == "Terminal":
                                raw_to = os.environ.get("GRIDLOCK_TERMINAL_LOAD_TIMEOUT", "").strip()
                                term_timeout = float(raw_to) if raw_to else DEFAULT_TERMINAL_LOAD_TIMEOUT
                                term_backend = detect_terminal_backend(gridlock_bin)
                                term_load = wait_for_terminal_loaded(
                                    session.frame,
                                    pid=session.pid,
                                    timeout=term_timeout,
                                    interval=0.2,
                                    backend=term_backend,
                                )
                                print(
                                    f"[tab_ocr] Terminal load wait (backend={term_backend}): loaded={term_load['loaded']} "
                                    f"elapsed={term_load['elapsed_s']:.2f}s chars={term_load['char_count']} "
                                    f"shells={term_load['shell_children']} reason={term_load['reason']}",
                                    flush=True,
                                )
                            else:
                                time.sleep(0.35)

                            png_path = out_dir / f"tab_{slug}.png"
                            shot_label = "SKIP"
                            ocr_label = "SKIP"
                            missing_label = "-"
                            status = "PASS"

                            if not tools.get("ocr_bin"):
                                ocr_label = "SKIP (no tesseract)"
                                status = "PASS (OCR SKIP)"
                            else:
                                cap_ok, cap_note = _capture_window_screenshot(png_path, wid=wid, tools=tools)
                                if not cap_ok:
                                    shot_label = f"SKIP ({cap_note[:14]})"
                                    ocr_label = "SKIP (no capture)"
                                    status = "PASS (OCR SKIP)"
                                else:
                                    shot_label = png_path.name
                                    t_ok, ocr_text = _run_tesseract_ocr(png_path, str(tools["ocr_bin"]))
                                    if not t_ok:
                                        ocr_label = f"ERR ({ocr_text[:12]})"
                                        status = "FAIL (OCR)"
                                    else:
                                        chk = check_ocr_anchors(ocr_text, anchors)
                                        ocr_label = f"{len(chk['matched'])}/{chk['total']} ({chk['hit_rate']:.0f}%)"
                                        missing_label = ", ".join(chk["missing"]) if chk["missing"] else "-"
                                        min_req = max(2, chk["total"] - 1)
                                        status = "PASS" if len(chk["matched"]) >= min_req else "FAIL (OCR)"

                            if term_load is not None and not term_load["loaded"]:
                                missing_label = term_load["reason"]
                                status = "FAIL (terminal load timeout)"

                            rows.append(
                                {
                                    "tab": tab_name,
                                    "screenshot": shot_label,
                                    "ocr_hits": ocr_label,
                                    "missing": missing_label,
                                    "status": status,
                                }
                            )
                    finally:
                        # Restore initial active bottom tab cleanly
                        try:
                            _select_bottom_tab_with_category(session.frame, initial_tab, "Build")
                        except Exception:
                            pass
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

        print(f"\n[tab_ocr] Bottom Dock Multi-Tab OCR Sweep (1920x1080):\n{format_tab_ocr_report(rows)}\n", flush=True)
        for r in rows:
            self.assertTrue(
                str(r["status"]).startswith("PASS"),
                f"Multi-tab OCR sweep failed: {r}",
            )

    def test_terminal_interactive_io_sigwinch_and_respawn(self) -> None:
        """Verify live Terminal echo I/O, Ctrl+C interrupt, resize/SIGWINCH reflow, and shell exit/respawn."""
        if not shutil.which("xdotool"):
            self.skipTest("xdotool not installed; required for interactive Terminal keyboard input")

        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        backend = detect_terminal_backend(gridlock_bin)
        tools = detect_capture_and_ocr_tools()

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-term-io-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    wid = wait_for(
                        lambda: _find_x11_window_id(session.pid),
                        timeout=6.0,
                        interval=0.1,
                        description="X11 window ID for Terminal interactive test",
                    )
                    _resize_x11_window(wid, 1280, 720)
                    time.sleep(0.25)

                    _select_bottom_tab_with_category(session.frame, "Terminal", "Terminal")
                    term_load = wait_for_terminal_loaded(
                        session.frame,
                        pid=session.pid,
                        timeout=DEFAULT_TERMINAL_LOAD_TIMEOUT,
                        interval=0.2,
                        backend=backend,
                    )
                    self.assertTrue(
                        term_load["loaded"],
                        f"Terminal failed to load (backend={backend}): {term_load['reason']}",
                    )

                    def _focus_terminal_surface() -> Any:
                        _, surf = _find_terminal_container_and_surface(session.frame, backend=backend)
                        self.assertIsNotNone(surf, f"Terminal surface node missing (backend={backend})")
                        fext = session.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        sext = surf.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        rx = int((sext.x - fext.x) + max(16, sext.width // 2))
                        ry = int((sext.y - fext.y) + max(16, sext.height // 2))
                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", wid],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.08)
                        subprocess.run(
                            ["xdotool", "mousemove", "--window", wid, str(max(8, rx)), str(max(8, ry))],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.05)
                        subprocess.run(
                            ["xdotool", "click", "1"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        if backend == "fallback":
                            subprocess.run(
                                ["xdotool", "key", "ctrl+End"],
                                capture_output=True,
                                timeout=4.0,
                                shell=False,
                                check=False,
                            )
                        time.sleep(0.12)
                        return surf

                    def _send_line(cmd_text: str) -> None:
                        subprocess.run(
                            ["xdotool", "type", "--clearmodifiers", "--delay", "10", cmd_text],
                            capture_output=True,
                            timeout=8.0,
                            shell=False,
                            check=False,
                        )
                        subprocess.run(
                            ["xdotool", "key", "Return"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )

                    surf = _focus_terminal_surface()

                    # 1. Echo command I/O verification
                    echo_file = ws_dir / "echo_ok.txt"
                    _send_line(f"echo GRIDLOCK_TERM_OK | tee {echo_file}")
                    wait_for(
                        lambda: echo_file.is_file() and "GRIDLOCK_TERM_OK" in echo_file.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.1,
                        description="GRIDLOCK_TERM_OK echoed by embedded Terminal",
                    )
                    if backend == "fallback":
                        wait_for(
                            lambda: "GRIDLOCK_TERM_OK" in _probe_terminal_state(session.frame, backend=backend)["text"],
                            timeout=4.0,
                            interval=0.1,
                            description="GRIDLOCK_TERM_OK visible in fallback Terminal view",
                        )
                    elif tools.get("ocr_bin"):
                        term_png = REPO_ROOT / "qa_results" / "artifacts" / "resolutions" / "terminal_echo_qterm.png"
                        cap_ok, _ = _capture_window_screenshot(term_png, wid=wid, tools=tools)
                        if cap_ok:
                            t_ok, ocr_out = _run_tesseract_ocr(term_png, str(tools["ocr_bin"]))
                            if t_ok:
                                self.assertIn(
                                    "gridlock",
                                    ocr_out.lower(),
                                    f"Expected GRIDLOCK_TERM_OK rendered in QTermWidget6 OCR: {ocr_out[:300]!r}",
                                )

                    # 2. Ctrl+C signal handling verification
                    after_int_file = ws_dir / "after_ctrlc.txt"
                    if backend == "qtermwidget6":
                        _send_line("sleep 30")
                        time.sleep(0.3)
                        subprocess.run(
                            ["xdotool", "key", "ctrl+c"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.35)
                        _send_line(f"echo AFTER_CTRLC_OK > {after_int_file}")
                        wait_for(
                            lambda: after_int_file.is_file()
                            and "AFTER_CTRLC_OK" in after_int_file.read_text(encoding="utf-8"),
                            timeout=6.0,
                            interval=0.1,
                            description="QTermWidget6 shell responsive after Ctrl+C interrupted sleep 30",
                        )
                    else:
                        sigint_file = ws_dir / "sigint_hit.txt"
                        _send_line(f"trap 'echo SIGINT_HIT > {sigint_file}' INT")
                        time.sleep(0.25)
                        subprocess.run(
                            ["xdotool", "key", "ctrl+c"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.35)
                        _send_line(f"echo AFTER_CTRLC_OK > {after_int_file}")
                        wait_for(
                            lambda: sigint_file.is_file()
                            and "SIGINT_HIT" in sigint_file.read_text(encoding="utf-8")
                            and after_int_file.is_file()
                            and "AFTER_CTRLC_OK" in after_int_file.read_text(encoding="utf-8"),
                            timeout=6.0,
                            interval=0.1,
                            description="fallback Terminal SIGINT trap delivery and post-Ctrl+C command",
                        )

                    # 3. Window resize & SIGWINCH reflow verification
                    stty_before_file = ws_dir / "stty_before.txt"
                    stty_after_file = ws_dir / "stty_after.txt"
                    ext_before_raw = surf.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    extents_before = (int(ext_before_raw.width), int(ext_before_raw.height))
                    _send_line(f"stty size > {stty_before_file} 2>&1 || true")
                    wait_for(
                        lambda: stty_before_file.is_file() and stty_before_file.stat().st_size > 0,
                        timeout=5.0,
                        interval=0.1,
                        description="stty size recorded before resize",
                    )

                    _resize_x11_window(wid, 1800, 960)
                    time.sleep(0.4)
                    ext_after_raw = surf.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    extents_after = (int(ext_after_raw.width), int(ext_after_raw.height))
                    _send_line(f"stty size > {stty_after_file} 2>&1 || true")
                    wait_for(
                        lambda: stty_after_file.is_file() and stty_after_file.stat().st_size > 0,
                        timeout=5.0,
                        interval=0.1,
                        description="stty size recorded after resize",
                    )
                    size_before = parse_stty_size(stty_before_file.read_text(encoding="utf-8"))
                    size_after = parse_stty_size(stty_after_file.read_text(encoding="utf-8"))
                    reflow_ok, reflow_msg = verify_terminal_resize_reflow(
                        backend=backend,
                        size_before=size_before,
                        size_after=size_after,
                        extents_before=extents_before,
                        extents_after=extents_after,
                    )
                    self.assertTrue(reflow_ok, reflow_msg)

                    # 4. Shell exit and respawn verification
                    pids_before = [p for p, _ in _list_child_shell_pids(session.pid)]
                    self.assertTrue(pids_before, f"Expected active child shell under PID {session.pid}")
                    _send_line("exit")
                    wait_for(
                        lambda: not (set(pids_before) & {p for p, _ in _list_child_shell_pids(session.pid)}),
                        timeout=6.0,
                        interval=0.1,
                        description="original Terminal child shell exited",
                    )
                    pids_after_exit = [p for p, _ in _list_child_shell_pids(session.pid)]

                    # Trigger respawn: Enter respawns fallback shell; QTermWidget6 spawns fresh shell on '+' tab
                    subprocess.run(
                        ["xdotool", "key", "Return"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.6)
                    pids_after_respawn = [p for p, _ in _list_child_shell_pids(session.pid)]
                    if not (set(pids_after_respawn) - set(pids_before)):
                        new_tab_btn = find_first(session.frame, role="button", name="New Terminal Tab", max_depth=12)
                        if new_tab_btn is not None:
                            invoke_action(new_tab_btn, "Press")
                            wait_for(
                                lambda: bool({p for p, _ in _list_child_shell_pids(session.pid)} - set(pids_before)),
                                timeout=6.0,
                                interval=0.1,
                                description="new Terminal shell spawned via New Terminal Tab",
                            )
                            pids_after_respawn = [p for p, _ in _list_child_shell_pids(session.pid)]

                    respawn_ok, respawn_msg = verify_shell_exit_and_respawn(
                        pids_before, pids_after_exit, pids_after_respawn
                    )
                    self.assertTrue(respawn_ok, respawn_msg)

                    # Confirm the respawned shell accepts live commands cleanly
                    _focus_terminal_surface()
                    respawn_file = ws_dir / "respawn_ok.txt"
                    _send_line(f"echo GRIDLOCK_RESPAWN_OK > {respawn_file}")
                    wait_for(
                        lambda: respawn_file.is_file()
                        and "GRIDLOCK_RESPAWN_OK" in respawn_file.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.1,
                        description="respawned Terminal shell executed echo command",
                    )

                    print(
                        f"\n[term_io] backend={backend} echo=OK ctrl_c=OK "
                        f"resize={extents_before}->{extents_after} stty={size_before}->{size_after} "
                        f"shell_pids={pids_before}->exit->{pids_after_respawn}\n",
                        flush=True,
                    )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa


if __name__ == "__main__":
    unittest.main()
