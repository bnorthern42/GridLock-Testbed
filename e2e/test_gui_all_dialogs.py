"""Live pyatspi GUI audit across all 17 menu-launched dialogs in GridLock."""

from __future__ import annotations

import os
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
    invoke_action,
    is_checked,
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
    """Verify Preferences Cancel rolled back to initial and OK persisted expected_changed across restart."""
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
        pass
    return ""


def collect_dialog_label_texts(dialog_node: Any, *, max_depth: int = 8) -> list[str]:
    """Collect visible/accessible text strings from labels, alerts, and status bars inside dialog_node."""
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
    """Return the first diagnostic string matching known validation error cues, or None."""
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


def _read_edit_text(node: Any) -> str:
    """Safely read text from an AT-SPI2 text/QLineEdit node."""
    try:
        ti = node.queryText()
        n = int(getattr(ti, "characterCount", 0))
        if n > 0:
            return str(ti.getText(0, min(n, 4096)) or "")
    except Exception:
        pass
    return ""


def _find_calculator_fields(dialog_node: Any) -> dict[str, Any]:
    """Locate HEX/DEC/OCT/BIN and Expression inputs inside ProgrammerCalculatorDialog."""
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

    def test_02_preferences_cancel_rollback_and_ok_restart_persistence(self) -> None:
        """Verify Preferences Cancel rolls back edits while OK persists across full app restart."""
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-prefs-persist-") as tmp:
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            initial_state: bool
            after_cancel_state: bool
            expected_changed: bool

            # Phase 1: Toggle Reduced Motion -> Cancel -> verify rolled back -> Toggle -> OK
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=REPO_ROOT,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                before = len(_showing_dialogs(session.app, session.frame))
                dlg, helper = _open_dialog_via_menu(session, "Edit", "Preferences...")
                try:
                    rm_chk = wait_for(
                        lambda: find_first(dlg, role="check box", name_regex=r"Reduce motion", max_depth=8),
                        timeout=4.0,
                        interval=0.1,
                        description="Reduce motion checkbox in Preferences",
                    )
                    initial_state = is_checked(rm_chk)
                    expected_changed = not initial_state
                    invoke_action(rm_chk, "Press")
                    wait_for(
                        lambda: is_checked(rm_chk) == expected_changed,
                        timeout=3.0,
                        interval=0.05,
                        description="Reduce motion toggled before Cancel",
                    )
                    _close_dialog_with_button(session, dlg, "Cancel", before)
                finally:
                    _finish_helper(helper)
                    time.sleep(0.15)

                # Reopen Preferences and verify Cancel rolled back the staged edit
                dlg2, helper2 = _open_dialog_via_menu(session, "Edit", "Preferences...")
                try:
                    rm_chk2 = wait_for(
                        lambda: find_first(dlg2, role="check box", name_regex=r"Reduce motion", max_depth=8),
                        timeout=4.0,
                        interval=0.1,
                        description="Reduce motion checkbox after Cancel",
                    )
                    after_cancel_state = is_checked(rm_chk2)
                    self.assertEqual(
                        after_cancel_state,
                        initial_state,
                        "Preferences Cancel did not roll back Reduce motion checkbox",
                    )

                    # Now toggle and click OK to persist across restart
                    invoke_action(rm_chk2, "Press")
                    wait_for(
                        lambda: is_checked(rm_chk2) == expected_changed,
                        timeout=3.0,
                        interval=0.05,
                        description="Reduce motion toggled before OK",
                    )
                    _close_dialog_with_button(session, dlg2, "OK", before)
                finally:
                    _finish_helper(helper2)
                    time.sleep(0.2)

            # Confirm config.toml reflects the saved setting on disk
            cfg_toml = cfg_dir / "config.toml"
            self.assertTrue(cfg_toml.is_file(), f"Expected config.toml written in {cfg_dir}")
            cfg_text = cfg_toml.read_text(encoding="utf-8")
            expected_toml_val = "true" if expected_changed else "false"
            self.assertIn(
                f"reduced_motion = {expected_toml_val}",
                cfg_text,
                f"Expected reduced_motion = {expected_toml_val} persisted in config.toml",
            )

            # Phase 2: Full app restart against same --config-dir; reopen Preferences and verify persisted
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=REPO_ROOT,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as restarted:
                before = len(_showing_dialogs(restarted.app, restarted.frame))
                dlg3, helper3 = _open_dialog_via_menu(restarted, "Edit", "Preferences...")
                try:
                    rm_chk3 = wait_for(
                        lambda: find_first(dlg3, role="check box", name_regex=r"Reduce motion", max_depth=8),
                        timeout=4.0,
                        interval=0.1,
                        description="Reduce motion checkbox after restart",
                    )
                    after_restart_state = is_checked(rm_chk3)
                    _close_dialog_with_button(restarted, dlg3, "Cancel", before)
                finally:
                    _finish_helper(helper3)

            ok, reason = verify_setting_cancel_vs_persist(
                initial=initial_state,
                after_cancel=after_cancel_state,
                expected_changed=expected_changed,
                after_restart=after_restart_state,
            )
            self.assertTrue(ok, reason)

    def test_03_invalid_input_validation_in_numeric_and_path_dialogs(self) -> None:
        """Verify numeric and path/endpoint dialogs surface real validation errors on invalid input."""
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-dialogs-val-") as tmp:
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=REPO_ROOT,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                # 1. Numeric validation in Programmer's Calculator (invalid HEX input + recovery)
                before = len(_showing_dialogs(session.app, session.frame))
                calc_dlg, calc_helper = _open_dialog_via_menu(session, "Tools", "Programmer's Calculator...")
                try:
                    calc_fields = _find_calculator_fields(calc_dlg)
                    self.assertIn(
                        "hex",
                        calc_fields,
                        f"Expected HEX base input in Programmer's Calculator (got {sorted(calc_fields.keys())})",
                    )
                    self.assertIn("dec", calc_fields, "Expected DEC base input in Programmer's Calculator")
                    set_text(calc_fields["hex"], "ZZZZ_NOT_HEX")
                    calc_err = wait_for(
                        lambda: detect_validation_error_text(collect_dialog_label_texts(calc_dlg)),
                        timeout=4.0,
                        interval=0.1,
                        description="invalid HEX validation label in Programmer's Calculator",
                    )
                    self.assertIn("invalid", calc_err.lower())
                    # Recover with valid HEX input (0x2A == 42)
                    set_text(calc_fields["hex"], "2A")
                    wait_for(
                        lambda: _read_edit_text(calc_fields["dec"]).strip() == "42",
                        timeout=4.0,
                        interval=0.1,
                        description="DEC synchronized to 42 after valid HEX '2A'",
                    )
                    dismiss = find_dismiss_button(calc_dlg)
                    self.assertIsNotNone(dismiss)
                    assert dismiss is not None
                    invoke_action(dismiss, "Press")
                    wait_for(
                        lambda: len(_showing_dialogs(session.app, session.frame)) <= before,
                        timeout=4.0,
                        interval=0.1,
                        description="Programmer's Calculator closed",
                    )
                finally:
                    _finish_helper(calc_helper)
                    time.sleep(0.1)

                # 2. Remote endpoint / path-style validation in Attach to Process -> Remote Target
                before = len(_showing_dialogs(session.app, session.frame))
                attach_dlg, attach_helper = _open_dialog_via_menu(session, "Debug", "Attach to Process...")
                try:
                    remote_tab = wait_for(
                        lambda: find_first(attach_dlg, role="page tab", name_regex=r"Remote", max_depth=8),
                        timeout=4.0,
                        interval=0.1,
                        description="Remote Target tab in Attach to Process",
                    )
                    invoke_action(remote_tab, "Press")
                    time.sleep(0.2)
                    remote_edits = [
                        e
                        for e in find_all(attach_dlg, role="text", max_depth=8)
                        if is_enabled(e) and _is_showing(e)
                    ]
                    self.assertGreater(len(remote_edits), 0, "Expected endpoint input on Remote Target tab")
                    set_text(remote_edits[0], "not_a_valid_host_or_port")
                    remote_err = wait_for(
                        lambda: detect_validation_error_text(collect_dialog_label_texts(attach_dlg)),
                        timeout=4.0,
                        interval=0.1,
                        description="invalid endpoint validation label in Attach to Process",
                    )
                    self.assertIn("invalid", remote_err.lower())
                    connect_btn = find_first(
                        attach_dlg, role="button", name_regex=r"Connect Remote", max_depth=8
                    )
                    if connect_btn is not None:
                        self.assertFalse(
                            is_enabled(connect_btn),
                            "Connect Remote Target button must be disabled for invalid endpoint",
                        )
                    _close_dialog_with_button(session, attach_dlg, "Cancel", before)
                finally:
                    _finish_helper(attach_helper)
                    time.sleep(0.1)

                # 3. Path validation in File -> New Project... (nonexistent/empty location)
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                new_proj_item = find_first(file_menu, role="menu item", name="New Project...", max_depth=5)
                if new_proj_item is not None and get_state_names(new_proj_item):
                    before = len(_showing_dialogs(session.app, session.frame))
                    wiz_dlg, wiz_helper = _open_dialog_via_menu(session, "File", "New Project...")
                    try:
                        wiz_edits = [
                            e
                            for e in find_all(wiz_dlg, role="text", max_depth=8)
                            if is_enabled(e) and _is_showing(e)
                        ]
                        if len(wiz_edits) >= 3:
                            # Clear project name and set an unwritable/invalid workspace directory
                            set_text(wiz_edits[0], "")
                            set_text(wiz_edits[2], "/proc/nonexistent_gridlock_dir_999/sub")
                            wiz_err = wait_for(
                                lambda: detect_validation_error_text(collect_dialog_label_texts(wiz_dlg))
                                or (
                                    "disabled_create"
                                    if (
                                        (
                                            create_b := (
                                                find_first(wiz_dlg, role="button", name="Create Project", max_depth=8)
                                                or find_first(wiz_dlg, role="button", name="OK", max_depth=8)
                                            )
                                        )
                                        is not None
                                        and not is_enabled(create_b)
                                    )
                                    else None
                                ),
                                timeout=4.0,
                                interval=0.1,
                                description="New Project path/name validation error or disabled Create Project",
                            )
                            self.assertTrue(bool(wiz_err))
                        _close_dialog_with_button(session, wiz_dlg, "Cancel", before)
                    finally:
                        _finish_helper(wiz_helper)

                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

    def test_04_dialogs_opened_via_shortcuts_and_context_menu(self) -> None:
        """Verify dialogs open via keyboard shortcuts (Ctrl+,, Ctrl+Alt+C) and Breakpoints context menu."""
        if not shutil.which("xdotool"):
            self.skipTest("xdotool not installed; required for shortcut and context-menu input")

        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-dialogs-sc-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                cfg_dir.mkdir(parents=True, exist_ok=True)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=REPO_ROOT,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    wid = _find_x11_window_id(session.pid, timeout=6.0)
                    self.assertIsNotNone(wid, f"No visible X11 window found for PID {session.pid}")
                    assert wid is not None

                    def _activate_main() -> None:
                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", wid],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.15)

                    # 1. Open Preferences via Ctrl+, keyboard shortcut
                    _activate_main()
                    before = len(_showing_dialogs(session.app, session.frame))
                    subprocess.run(
                        ["xdotool", "key", "--window", wid, "ctrl+comma"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    pref_dlg = wait_for(
                        lambda: (
                            _showing_dialogs(session.app, session.frame)[-1]
                            if len(_showing_dialogs(session.app, session.frame)) > before
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Preferences dialog via Ctrl+, shortcut",
                    )
                    self.assertIn("preference", _safe_node_name(pref_dlg).lower())
                    self.assertGreater(count_interactive_controls(pref_dlg)["total"], 0)
                    _close_dialog_with_button(session, pref_dlg, "Cancel", before)
                    time.sleep(0.15)

                    # 2. Open Programmer's Calculator via Ctrl+Alt+C keyboard shortcut
                    _activate_main()
                    before = len(_showing_dialogs(session.app, session.frame))
                    subprocess.run(
                        ["xdotool", "key", "--window", wid, "ctrl+alt+c"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    calc_dlg = wait_for(
                        lambda: (
                            _showing_dialogs(session.app, session.frame)[-1]
                            if len(_showing_dialogs(session.app, session.frame)) > before
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Programmer's Calculator dialog via Ctrl+Alt+C shortcut",
                    )
                    self.assertIn("calculator", _safe_node_name(calc_dlg).lower())
                    self.assertGreater(count_interactive_controls(calc_dlg)["total"], 0)
                    dismiss = find_dismiss_button(calc_dlg)
                    self.assertIsNotNone(dismiss)
                    assert dismiss is not None
                    invoke_action(dismiss, "Press")
                    wait_for(
                        lambda: len(_showing_dialogs(session.app, session.frame)) <= before,
                        timeout=4.0,
                        interval=0.1,
                        description="Calculator closed after shortcut launch",
                    )
                    time.sleep(0.15)

                    # 3. Open Add Function Breakpoint dialog via Breakpoints dock right-click context menu
                    _activate_main()
                    tb_sc = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb_sc, "Main Toolbar not found")
                    dbg_toggle = find_first(tb_sc, role="check box", name="DEBUG", max_depth=3)
                    if dbg_toggle is not None and is_enabled(dbg_toggle) and not is_checked(dbg_toggle):
                        invoke_action(dbg_toggle, "Press")
                        time.sleep(0.25)
                    bp_tab = find_first(session.frame, role="page tab", name="Breakpoints", max_depth=5)
                    if bp_tab is not None and is_enabled(bp_tab):
                        invoke_action(bp_tab, "Press")
                        time.sleep(0.2)
                    bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                    self.assertIsNotNone(bp_panel, "Breakpoints dock panel not found")
                    bp_tree = find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
                    self.assertIsNotNone(bp_tree, "Breakpoints list tree not found")
                    ext = wait_for(
                        lambda: (
                            e
                            if (
                                (e := bp_tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)).width > 10
                                and e.height > 10
                            )
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="visible Breakpoints list tree extents",
                    )
                    frame_ext = session.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    rel_x = int((ext.x - frame_ext.x) + min(max(24, ext.width // 2), ext.width - 8))
                    rel_y = int((ext.y - frame_ext.y) + min(max(36, ext.height // 2), ext.height - 8))

                    before = len(_showing_dialogs(session.app, session.frame))
                    _activate_main()
                    subprocess.run(
                        ["xdotool", "mousemove", "--window", wid, str(max(8, rel_x)), str(max(8, rel_y))],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.08)
                    subprocess.run(
                        ["xdotool", "click", "3"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.25)
                    # Trigger first context menu item ("Add Function Breakpoint...") via keyboard
                    # so modal QInputDialog::getText opens cleanly without blocking AT-SPI2.
                    subprocess.run(
                        ["xdotool", "key", "Down"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.05)
                    subprocess.run(
                        ["xdotool", "key", "Return"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )

                    ctx_dlg = wait_for(
                        lambda: (
                            _showing_dialogs(session.app, session.frame)[-1]
                            if len(_showing_dialogs(session.app, session.frame)) > before
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Add Function Breakpoint dialog opened via Breakpoints context menu",
                    )
                    self.assertIn("breakpoint", _safe_node_name(ctx_dlg).lower())
                    self.assertGreater(len(find_all(ctx_dlg, role="text", max_depth=6)), 0)
                    _close_dialog_with_button(session, ctx_dlg, "Cancel", before)

                    # Main frame remains responsive with zero leftover dialogs
                    self.assertEqual(len(_showing_dialogs(session.app, session.frame)), 0)
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb)
                    self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa


if __name__ == "__main__":
    unittest.main()
