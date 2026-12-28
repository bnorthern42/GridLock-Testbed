"""Helper utilities for e2e/chrome/test_gui_all_dialogs.py."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


INTERACTIVE_ROLES: tuple[str, ...] = (
    "text",
    "check box",
    "combo box",
    "spin button",
    "button",
    "page tab",
)

DIALOG_ROLES: tuple[str, ...] = ("dialog", "alert", "frame", "window")

DESTRUCTIVE_BUTTON_WORDS: tuple[str, ...] = (
    "delete",
    "reset",
    "apply",
    "save",
    "restart",
    "remove",
    "clear",
    "clean",
)

TARGET_DIALOG_MENUS: tuple[tuple[str, str], ...] = (
    ("File", "Project Settings..."),
    ("Edit", "Preferences..."),
    ("View", "Docks & Panels..."),
    ("Debug", "Run / Debug Configurations..."),
    ("Debug", "Execution Control Center..."),
    ("Debug", "Process Checkpoints..."),
    ("Debug", "Signals & Catchpoints..."),
    ("Debug", "Add Function Breakpoint..."),
    ("Debug", "Break on Function Regex (rbreak)..."),
    ("Tools", "Pointer & Struct Graph Visualizer..."),
    ("Tools", "Array & Field Plotter..."),
    ("Tools", "Compare Ranks in Memory..."),
    ("Tools", "Struct Layout & Cache-Line Inspector..."),
    ("Tools", "Programmer's Calculator..."),
    ("Tools", "UI Control Showcase"),
    ("Help", "Interactive Tutorials..."),
    ("Help", "About GridLock"),
)


def count_interactive_controls(
    dialog_node: Any,
    *,
    max_depth: int = 8,
) -> dict[str, int]:
    """Count interactive widgets across the six target AT-SPI2 roles inside
    dialog_node.
    """
    counts: dict[str, int] = {role: 0 for role in INTERACTIVE_ROLES}
    if dialog_node is None:
        counts["total"] = 0
        return counts

    for node in find_all(dialog_node, max_depth=max_depth):
        role = _safe_node_role(node).lower()
        if role in counts:
            counts[role] += 1

    counts["total"] = sum(counts[role] for role in INTERACTIVE_ROLES)
    return counts


def find_dismiss_button(dialog_node: Any, *, max_depth: int = 8) -> Any | None:
    """Return a safe non-destructive dismiss button preferring Cancel > Close > OK
    > ESC.
    """
    if dialog_node is None:
        return None

    buttons = [
        b
        for b in find_all(dialog_node, role="button", max_depth=max_depth)
        if is_enabled(b)
    ]

    def _is_destructive(name: str) -> bool:
        low = name.strip().lower()
        return any(word in low for word in DESTRUCTIVE_BUTTON_WORDS)

    for preferred in ("cancel", "close", "ok", "esc"):
        for btn in buttons:
            nm = _safe_node_name(btn).strip()
            if nm.lower() == preferred and not _is_destructive(nm):
                return btn

    # Fallback for dock headers like "Close EXECUTION CONTROL CENTER"
    for btn in buttons:
        nm = _safe_node_name(btn).strip()
        if nm.lower().startswith("close ") and not _is_destructive(nm):
            return btn

    return None


def format_dialog_coverage_report(rows: list[dict[str, Any]]) -> str:
    """Format a concise per-dialog coverage table."""
    header = f"{'dialog_name':<46} | {'opened':<6} | {'controls':>8} | {'closed':<6}"
    sep = f"{'-' * 46}-+-{'-' * 6}-+-{'-' * 8}-+-{'-' * 6}"
    lines = [header, sep]
    for row in rows:
        name = str(row.get("dialog_name", ""))
        raw_opened = row.get("opened")
        opened = raw_opened if isinstance(raw_opened, str) else ("YES" if raw_opened else "NO")
        controls = int(row.get("controls", 0))
        raw_closed = row.get("closed")
        closed = raw_closed if isinstance(raw_closed, str) else ("YES" if raw_closed else "NO")
        lines.append(f"{name:<46} | {opened:<6} | {controls:>8} | {closed:<6}")
    return "\n".join(lines)


VALIDATION_ERROR_TOKENS: tuple[str, ...] = (
    "invalid",
    "cannot be empty",
    "must be",
    "expected ",
    "does not exist",
    "not writable",
    "already exists",
    "syntax error",
    "parse error",
    "unexpected",
)


def verify_setting_cancel_vs_persist(
    initial: Any,
    after_cancel: Any,
    expected_changed: Any,
    after_restart: Any,
) -> tuple[bool, str]:
    """Verify Preferences Cancel rolled back to initial and OK persisted
    expected_changed across restart.
    """
    if after_cancel != initial:
        return (
            False,
            f"Cancel rollback failed: expected {initial!r} after Cancel, got {after_cancel!r}",
        )
    if expected_changed == initial:
        return (
            False,
            f"Test precondition invalid: expected_changed ({expected_changed!r}) equals initial ({initial!r})",
        )
    if after_restart != expected_changed:
        return (
            False,
            f"OK persistence across restart failed: expected {expected_changed!r}, got {after_restart!r}",
        )
    return True, ""


def _safe_query_text(node: Any) -> str:
    try:
        txt = node.queryText()
        if txt is not None:
            return str(txt.getText(0, -1) or "")
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    return ""


def collect_dialog_label_texts(
    dialog_node: Any,
    *,
    max_depth: int = 8,
) -> list[str]:
    """Collect visible/accessible text strings from labels, alerts, and status
    bars inside dialog_node.
    """
    if dialog_node is None:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for node in find_all(dialog_node, max_depth=max_depth):
        role = _safe_node_role(node).lower()
        if role not in ("label", "status bar", "alert"):
            continue
        for candidate in (_safe_node_name(node).strip(), _safe_query_text(node).strip()):
            if candidate and candidate not in seen:
                seen.add(candidate)
                out.append(candidate)
    return out


def detect_validation_error_text(texts: Sequence[str]) -> str | None:
    """Return the first diagnostic string matching known validation error cues, or
    None.
    """
    for raw in texts:
        text = str(raw or "").strip()
        if not text:
            continue
        low = text.lower()
        if any(tok in low for tok in VALIDATION_ERROR_TOKENS):
            return text
    return None


def _find_x11_window_id(pid: int, timeout: float = 5.0) -> str | None:
    """Return the active X11 window ID belonging to pid via xdotool, or None."""
    if not shutil.which("xdotool"):
        return None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        proc = subprocess.run(
            ["xdotool", "search", "--onlyvisible", "--pid", str(pid)],
            capture_output=True,
            text=True,
            timeout=3.0,
            shell=False,
            check=False,
        )
        wids = [line.strip() for line in proc.stdout.splitlines() if line.strip().isdigit()]
        if wids:
            return wids[-1]
        time.sleep(0.1)
    return None


def _open_dialog_via_menu(
    session: GridLockSession,
    menu_name: str,
    item_name: str,
    *,
    timeout: float = 6.0,
) -> tuple[Any, subprocess.Popen[str]]:
    assert session.pid is not None
    before_count = len(_showing_dialogs(session.app, session.frame))
    helper = _trigger_menu_subprocess(session.pid, menu_name, item_name)
    try:
        dlg = wait_for(
            lambda: (
                _showing_dialogs(session.app, session.frame)[-1]
                if len(_showing_dialogs(session.app, session.frame)) > before_count
                else None
            ),
            timeout=timeout,
            interval=0.1,
            description=f"dialog for '{menu_name} -> {item_name}'",
        )
        return dlg, helper
    except Exception:
        _finish_helper(helper)
        raise


def _close_dialog_with_button(
    session: GridLockSession,
    dlg: Any,
    button_name: str,
    before_count: int,
    *,
    timeout: float = 5.0,
) -> None:
    btn = find_first(dlg, role="button", name=button_name, max_depth=8)
    if btn is None:
        raise AssertionError(f"Button '{button_name}' not found in dialog '{_safe_node_name(dlg)}'")
    invoke_action(btn, "Press")
    wait_for(
        lambda: len(_showing_dialogs(session.app, session.frame)) <= before_count,
        timeout=timeout,
        interval=0.1,
        description=f"dialog closed via '{button_name}'",
    )


def _is_showing(node: Any) -> bool:
    states = get_state_names(node)
    return "showing" in states or "visible" in states


def _showing_dialogs(app_node: Any, main_frame: Any) -> list[Any]:
    out: list[Any] = []
    for child in _safe_children(app_node):
        if child == main_frame:
            continue
        if _safe_node_role(child).lower() in DIALOG_ROLES and _is_showing(child):
            out.append(child)
    return out


def _trigger_menu_subprocess(
    target_pid: int,
    menu_name: str,
    item_name: str,
) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.common.pyatspi_harness import find_first, invoke_action",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "mb = find_first(app[0], role='menu bar', max_depth=3)",
            "m = find_first(mb, role='menu item', name=sys.argv[2], max_depth=2)",
            "it = find_first(m, role='menu item', name=sys.argv[3], max_depth=5)",
            "if it is None:",
            "    sys.exit(3)",
            "invoke_action(it)",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), menu_name, item_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _finish_helper(proc: subprocess.Popen[str]) -> None:
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2.0)


def _read_edit_text(node: Any) -> str:
    """Safely read text from an AT-SPI2 text/QLineEdit node."""
    try:
        ti = node.queryText()
        n = int(getattr(ti, "characterCount", 0))
        if n > 0:
            return str(ti.getText(0, min(n, 4096)) or "")
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    return ""


def _find_calculator_fields(dialog_node: Any) -> dict[str, Any]:
    """Locate HEX/DEC/OCT/BIN and Expression inputs inside
    ProgrammerCalculatorDialog.
    """
    fields: dict[str, Any] = {}
    bases_panel = find_first(
        dialog_node,
        role="panel",
        name_regex=r"Synchronized Base Conversion",
        max_depth=6,
    )
    if bases_panel is not None:
        base_edits = [e for e in find_all(bases_panel, role="text", max_depth=4) if is_enabled(e)]
        for key, idx in (("hex", 0), ("dec", 1), ("oct", 2), ("bin", 3)):
            if idx < len(base_edits):
                fields[key] = base_edits[idx]

    expr_panel = find_first(
        dialog_node,
        role="panel",
        name_regex=r"Expression Evaluator",
        max_depth=6,
    )
    if expr_panel is not None:
        expr_edits = [e for e in find_all(expr_panel, role="text", max_depth=4) if is_enabled(e)]
        if expr_edits:
            fields["expr"] = expr_edits[0]

    # Fallback to ordered QLineEdit traversal (HEX, DEC, OCT, BIN, Expr)
    all_edits = [e for e in find_all(dialog_node, role="text", max_depth=8) if is_enabled(e)]
    if len(all_edits) >= 5:
        fields.setdefault("hex", all_edits[0])
        fields.setdefault("dec", all_edits[1])
        fields.setdefault("oct", all_edits[2])
        fields.setdefault("bin", all_edits[3])
        fields.setdefault("expr", all_edits[4])
    return fields


def _exercise_dialog_safely(dialog_node: Any, item_name: str) -> None:
    """Exercise safe inputs/tabs inside dialog_node without clicking destructive
    buttons.
    """
    if item_name == "Preferences...":
        cat_tree = find_first(dialog_node, role="tree", name="Preferences categories", max_depth=6)
        if cat_tree is not None:
            cells = find_all(cat_tree, role="table cell", max_depth=4)
            try:
                sel = cat_tree.querySelection()
                for idx in range(min(3, len(cells))):
                    sel.selectChild(idx)
                    time.sleep(0.05)
            except Exception:
                # Best-effort AT-SPI2/UI probe; continue on transient error.
                pass
        return

    if item_name == "Programmer's Calculator...":
        fields = _find_calculator_fields(dialog_node)
        expr_edit = fields.get("expr")
        dec_edit = fields.get("dec")
        hex_edit = fields.get("hex")
        if expr_edit is None or dec_edit is None or hex_edit is None:
            raise AssertionError(
                f"Programmer's Calculator missing expected inputs (found keys: {sorted(fields.keys())})"
            )
        eval_btn = find_first(dialog_node, role="button", name="Evaluate Expression", max_depth=8)
        if eval_btn is None or not is_enabled(eval_btn):
            raise AssertionError("Programmer's Calculator missing enabled 'Evaluate Expression' button")

        set_text(expr_edit, "0x10 + 16")
        invoke_action(eval_btn, "Press")

        wait_for(
            lambda: _read_edit_text(dec_edit).strip() == "32",
            timeout=4.0,
            interval=0.1,
            description="Programmer's Calculator DEC readout == '32' for '0x10 + 16'",
        )
        dec_val = _read_edit_text(dec_edit).strip()
        hex_val = _read_edit_text(hex_edit).strip()
        if dec_val != "32":
            raise AssertionError(f"Expected DEC == '32' for '0x10 + 16', got {dec_val!r}")
        if hex_val.lower() not in ("0x20", "20"):
            raise AssertionError(f"Expected HEX == '0x20' for '0x10 + 16', got {hex_val!r}")
        labels = collect_dialog_label_texts(dialog_node)
        if not any("32" in lbl and "0x20" in lbl.lower() for lbl in labels):
            raise AssertionError(f"Expected 'Result = 0x20 (32)' status label, saw: {labels!r}")
        return

    # For general dialogs with an editable text field, type and clear a
    # harmless string
    for edit in find_all(dialog_node, role="text", max_depth=6):
        if not is_enabled(edit):
            continue
        try:
            edit.queryEditableText()
            set_text(edit, "e2e_probe")
            set_text(edit, "")
            break
        except Exception:
            continue


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""


REMAINING_ELEVEN_PREFS_PAGES: tuple[str, ...] = (
    "Toolbar",
    "Docks & Panels",
    "Refactor",
    "Git",
    "Behavior",
    "Keybindings",
    "Debugger",
    "HPC / Cluster",
    "HPC Integration",
    "Terminal",
    "Docsets",
)


def audit_prefs_pages_coverage(
    visited_counts: Mapping[str, int],
    *,
    skipped_optional: Sequence[str] = (),
) -> tuple[bool, list[str]]:
    """Verify all 11 remaining Preferences pages were visited with controls.

    Args:
        visited_counts: Mapping of visited Preferences page name to showing
            interactive control count.
        skipped_optional: Optional pages skipped when compiled out (only
            ``"Docsets"`` is allowed when Qt SQLite indexing is absent).

    Returns:
        Tuple ``(ok, errors)``.
    """
    errors: list[str] = []
    optional_set = set(skipped_optional)
    for page in REMAINING_ELEVEN_PREFS_PAGES:
        if page in optional_set and page == "Docsets":
            continue
        if page not in visited_counts:
            errors.append(f"Preferences page {page!r} was not visited")
        elif int(visited_counts[page]) <= 0:
            errors.append(
                f"Preferences page {page!r} had {visited_counts[page]} showing controls"
            )
    return (len(errors) == 0, errors)
