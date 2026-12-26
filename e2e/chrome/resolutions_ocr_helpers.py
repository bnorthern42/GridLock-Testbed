"""Helper utilities for e2e/chrome/test_gui_resolutions_and_ocr.py."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.resolutions_ocr_core import (  # noqa: E402, F401
    _fold_confusables,
    _safe_role_name,
    audit_widget_geometry,
    build_tab_ocr_targets,
    CENTER_MIN_HEIGHT,
    CENTER_MIN_WIDTH,
    check_dock_header_overlap,
    check_ocr_anchors,
    classify_dock_geometry,
    DEFAULT_RESOLUTIONS,
    detect_capture_and_ocr_tools,
    DOCK_MIN_HEIGHT,
    DOCK_MIN_WIDTH,
    format_dock_matrix,
    format_resolution_report,
    format_tab_ocr_report,
    INTERACTIVE_ROLES,
    KNOWN_DOCKS,
    normalize_ocr_text,
    OCR_ANCHORS,
    parse_resolutions,
    SCREENSHOT_CANDIDATES,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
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
    """Capture a window screenshot into out_png using available host tools
    (shell=False).
    """
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if out_png.exists():
        out_png.unlink()

    # Prefer window-exact ImageMagick `import -window <wid>` when an X11 window
    # ID is available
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
            # Best-effort filesystem cleanup; ignore missing/closed handle.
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


def _collect_showing_interactive_widgets(
    frame: Any,
    pyatspi_mod: Any,
) -> tuple[tuple[int, int, int, int], list[dict[str, Any]]]:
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
            # Best-effort AT-SPI2/UI probe; continue on transient error.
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


def _collect_central_split_snapshot(
    frame: Any,
    pyatspi_mod: Any,
) -> dict[str, Any] | None:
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


def _select_bottom_tab_with_category(
    frame: Any,
    tab_name: str,
    category_name: str | None = None,
) -> None:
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
