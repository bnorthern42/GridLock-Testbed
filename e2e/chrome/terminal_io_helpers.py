"""Additional helper utilities for e2e/chrome/test_gui_resolutions_and_ocr.py."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.resolutions_ocr_helpers import _safe_role_name  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
)


DEFAULT_TERMINAL_LOAD_TIMEOUT = 6.0

SHELL_BASENAMES: frozenset[str] = frozenset({"bash", "zsh", "sh", "fish", "dash", "ksh", "tcsh", "csh"})


def _list_child_shell_pids(pid: int | None) -> list[tuple[int, str]]:
    """Return list of (child_pid, args) for live shell processes spawned directly
    under pid.
    """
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
    """Detect whether gridlock_bin links QTermWidget6 ('qtermwidget6') or uses
    fallback ('fallback').
    """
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
    """Parse '<rows> <cols>' output from `stty size`, returning None on non-PTY or
    invalid text.
    """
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
    """Verify terminal viewport resized and (for QTermWidget6 PTY) SIGWINCH
    updated rows/cols.
    """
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
    """Verify original shell PID exited cleanly and a distinct new shell PID
    respawned.
    """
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


def _find_terminal_container_and_surface(
    frame: Any,
    *,
    backend: str = "fallback",
) -> tuple[Any | None, Any | None]:
    """Locate (terminal_container, interactive_surface_node) inside the active
    Terminal tab.
    """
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
        # QTermWidget6 exposes its hidden search bar as role='text' while
        # TerminalDisplay is a large
        # showing filler/layered pane (or terminal role if accessibility plugin
        # provides it).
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


def _probe_terminal_state(
    frame: Any,
    *,
    backend: str = "fallback",
) -> dict[str, Any]:
    """Inspect the active Terminal dock widget via AT-SPI2 for visibility and
    rendered text.
    """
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
            # Best-effort AT-SPI2/UI probe; continue on transient error.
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
    """Wait up to timeout seconds for the Terminal widget to appear and render
    initial prompt/output.
    """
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
