"""Live pyatspi GUI audit across all 17 menu-launched dialogs in GridLock."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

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


def count_interactive_controls(dialog_node: Any, *, max_depth: int = 8) -> dict[str, int]:
    """Count interactive widgets across the six target AT-SPI2 roles inside dialog_node."""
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
    """Return a safe non-destructive dismiss button preferring Cancel > Close > OK > ESC."""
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


def _trigger_menu_subprocess(target_pid: int, menu_name: str, item_name: str) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.pyatspi_harness import find_first, invoke_action",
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


def _exercise_dialog_safely(dialog_node: Any, item_name: str) -> None:
    """Exercise safe inputs/tabs inside dialog_node without clicking destructive buttons."""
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
                pass
        return

    if item_name == "Programmer's Calculator...":
        edits = find_all(dialog_node, role="text", max_depth=6)
        if edits:
            try:
                set_text(edits[0], "0x10 + 16")
            except Exception:
                pass
        eval_btn = find_first(dialog_node, role="button", name="Evaluate Expression", max_depth=6)
        if eval_btn is not None and is_enabled(eval_btn):
            invoke_action(eval_btn)
            time.sleep(0.15)
        return

    # For general dialogs with an editable text field, type and clear a harmless string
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


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiAllDialogsLive(unittest.TestCase):
    """Live AT-SPI2 audit opening, inspecting, exercising, and closing all 17 menu dialogs."""

    def test_audit_all_menu_dialogs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-dialogs-cfg-") as tmp:
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=REPO_ROOT,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                assert session.pid is not None
                coverage_rows: list[dict[str, Any]] = []

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb)

                for menu_name, item_name in TARGET_DIALOG_MENUS:
                    label = f"{menu_name} -> {item_name}"
                    top_m = find_first(mb, role="menu item", name=menu_name, max_depth=2)
                    act_node = find_first(top_m, role="menu item", name=item_name, max_depth=5) if top_m else None
                    self.assertIsNotNone(act_node, f"Menu action '{label}' not found in menu bar")

                    # Hidden dev-only actions (e.g. Tools -> UI Control Showcase with setVisible(false))
                    # expose an empty AT-SPI2 state set and cannot be triggered via QMenu.
                    if not get_state_names(act_node):
                        coverage_rows.append(
                            {
                                "dialog_name": label,
                                "opened": "HIDDEN",
                                "controls": 0,
                                "closed": "N/A",
                            }
                        )
                        continue

                    before_count = len(_showing_dialogs(session.app, session.frame))
                    helper = _trigger_menu_subprocess(session.pid, menu_name, item_name)
                    target_node: Any = None
                    is_dock_panel = False
                    is_embedded_view = False

                    try:
                        def _detect_opened() -> Any:
                            nonlocal is_dock_panel, is_embedded_view
                            showing = _showing_dialogs(session.app, session.frame)
                            if len(showing) > before_count:
                                return showing[-1]
                            if item_name == "Execution Control Center...":
                                ecc = find_first(
                                    session.frame,
                                    role="panel",
                                    name="Execution Control Center",
                                    max_depth=4,
                                )
                                if ecc is not None and _is_showing(ecc):
                                    is_dock_panel = True
                                    return ecc
                            if item_name == "Compare Ranks in Memory...":
                                rd = find_first(
                                    session.frame, role="check box", name="RANK DIFF", max_depth=9
                                )
                                if rd is not None and _is_showing(rd):
                                    root = getattr(rd, "parent", None)
                                    while root is not None and find_first(
                                        root, role="button", name="Diff Ranks", max_depth=4
                                    ) is None:
                                        root = getattr(root, "parent", None)
                                    if root is not None:
                                        is_embedded_view = True
                                        return root
                            return None

                        target_node = wait_for(
                            _detect_opened,
                            timeout=6.0,
                            interval=0.1,
                            description=f"dialog/panel for '{label}'",
                        )

                        counts = count_interactive_controls(target_node)
                        self.assertGreater(
                            counts["total"],
                            0,
                            f"Expected interactive controls in '{label}'",
                        )

                        _exercise_dialog_safely(target_node, item_name)

                        if is_embedded_view:
                            hex_chk = find_first(target_node, role="check box", name="HEX DUMP", max_depth=5)
                            if hex_chk is not None and is_enabled(hex_chk):
                                invoke_action(hex_chk, "Press")
                            closed_ok = True
                        else:
                            dismiss_btn = find_dismiss_button(target_node)
                            self.assertIsNotNone(
                                dismiss_btn,
                                f"No safe dismiss button (Cancel/Close/OK) found in '{label}'",
                            )
                            invoke_action(dismiss_btn)

                            if is_dock_panel:
                                wait_for(
                                    lambda n=target_node: not _is_showing(n),
                                    timeout=4.0,
                                    interval=0.1,
                                    description=f"dock panel '{label}' closed",
                                )
                            else:
                                wait_for(
                                    lambda: len(_showing_dialogs(session.app, session.frame)) <= before_count,
                                    timeout=4.0,
                                    interval=0.1,
                                    description=f"dialog '{label}' closed",
                                )
                            closed_ok = True

                        coverage_rows.append(
                            {
                                "dialog_name": label,
                                "opened": True,
                                "controls": counts["total"],
                                "closed": closed_ok,
                            }
                        )
                    finally:
                        _finish_helper(helper)
                        time.sleep(0.1)

                # Main GridLock frame must remain responsive after auditing all 17 dialogs
                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

                report = format_dialog_coverage_report(coverage_rows)
                print(f"\n{report}\n", flush=True)
                self.assertEqual(len(coverage_rows), len(TARGET_DIALOG_MENUS))


if __name__ == "__main__":
    unittest.main()
