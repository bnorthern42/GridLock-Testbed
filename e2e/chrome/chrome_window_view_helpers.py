"""Helpers for Window menu, View Mode, Toolbar reset, and sourceless checks.

Provides pure validation helpers (tested offline) and bounded AT-SPI2 menu
discovery helpers used by ``e2e/chrome/chrome_window_view_cases.py`` (T-046).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.chrome_menu_hygiene_helpers import _direct_menu_items  # noqa: E402
from e2e.common.atspi_primitives import (  # noqa: E402
    _safe_node_name,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    invoke_action,
    is_checked,
    is_enabled,
)


EXPECTED_WINDOW_SUBMENUS: tuple[str, ...] = (
    "Move Current Pane To",
    "Workspace Perspective",
    "Sidebar Docks",
    "Debug & HPC Panels",
    "Workspace & Tool Panels",
)

EXPECTED_WINDOW_TOP_ACTIONS: tuple[str, ...] = (
    "Pop Out / Float Current Pane",
    "Redock Current Pane",
    "Redock All Floating Panes",
    "Zen Mode",
    "Reset Layout",
    "Configure Docks & Panels...",
)

EXPECTED_VIEW_MODE_LABELS: tuple[str, ...] = (
    "View Mode: Source Only",
    "View Mode: Split Source + Assembly",
    "View Mode: Assembly / CFG Only",
    "View Mode: Decompiler Only",
    "View Mode: Binary (CFG + Decompiler)",
)


def audit_window_menu_inventory(
    direct_actions: Sequence[str],
    submenu_actions: Mapping[str, Sequence[str]],
    *,
    min_total_actions: int = 30,
) -> tuple[bool, list[str], int]:
    """Validate Window menu direct actions, depth-1 submenus, and action count.

    Args:
        direct_actions: Top-level leaf action labels in the ``Window`` menu.
        submenu_actions: Mapping of depth-1 submenu title to leaf action labels.
        min_total_actions: Minimum total leaf actions expected across ``Window``.

    Returns:
        Tuple ``(ok, errors, total_actions)``.
    """
    errors: list[str] = []
    direct_set = set(direct_actions)
    for req in EXPECTED_WINDOW_TOP_ACTIONS:
        if req not in direct_set:
            errors.append(f"Window menu missing top-level action {req!r}")

    for sub in EXPECTED_WINDOW_SUBMENUS:
        if sub not in submenu_actions:
            errors.append(f"Window menu missing submenu {sub!r}")
        elif len(submenu_actions[sub]) == 0:
            errors.append(f"Window submenu {sub!r} has 0 actions")

    move_items = set(submenu_actions.get("Move Current Pane To", ()))
    for area in ("Bottom", "Left", "Right"):
        if area not in move_items:
            errors.append(f"Move Current Pane To missing {area!r}")

    total_actions = len(direct_actions) + sum(
        len(v) for v in submenu_actions.values()
    )
    if total_actions < min_total_actions:
        errors.append(
            f"Window menu total leaf actions {total_actions} < {min_total_actions}"
        )
    return (len(errors) == 0, errors, total_actions)


def validate_exclusive_view_mode_radio(
    checked_map: Mapping[str, bool],
    expected_active: str,
) -> tuple[bool, list[str]]:
    """Verify the 5 ``View Mode:`` radio actions form a clean exclusive group.

    Args:
        checked_map: Mapping of View Mode menu item label to checked boolean.
        expected_active: The single View Mode label expected to be checked.

    Returns:
        Tuple ``(ok, errors)``.
    """
    errors: list[str] = []
    for label in EXPECTED_VIEW_MODE_LABELS:
        if label not in checked_map:
            errors.append(f"Missing View Mode action {label!r}")
    if expected_active not in checked_map:
        errors.append(f"Expected active mode {expected_active!r} not in map")
    else:
        if not checked_map[expected_active]:
            errors.append(f"Expected {expected_active!r} to be checked")
        extra_checked = [
            k for k, v in checked_map.items() if v and k != expected_active
        ]
        if extra_checked:
            errors.append(
                f"Multiple View Mode radio items checked alongside "
                f"{expected_active!r}: {extra_checked!r}"
            )
    return (len(errors) == 0, errors)


def compile_stripped_sourceless_binary(directory: Path) -> Path | None:
    """Compile a minimal stripped ELF binary (no DWARF line info) for auto-ASM.

    Args:
        directory: Temporary workspace directory for the source and binary.

    Returns:
        Path to the stripped ELF executable, or ``None`` if no C compiler exists.
    """
    cc = shutil.which("gcc") or shutil.which("clang") or shutil.which("cc")
    if not cc:
        return None
    directory.mkdir(parents=True, exist_ok=True)
    src = directory / "sourceless_probe_src.c"
    out_bin = directory / "sourceless_probe_bin"
    src.write_text(
        "volatile int g_probe = 0;\n"
        "__attribute__((noinline)) int sourceless_helper(int v) {\n"
        "    g_probe = v + 1;\n"
        "    return g_probe;\n"
        "}\n"
        "int main(void) {\n"
        "    g_probe = 41;\n"
        "    return sourceless_helper(g_probe) - 42;\n"
        "}\n",
        encoding="utf-8",
    )
    # Compile without -g (no DWARF line info) while keeping .symtab so GDB
    # can break on 'main' and 'sourceless_helper' as sourceless frames.
    proc = subprocess.run(
        [cc, "-O0", "-o", str(out_bin), str(src)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    # Remove source file so GDB cannot accidentally resolve a local C file.
    src.unlink(missing_ok=True)
    if proc.returncode != 0 or not out_bin.is_file():
        return None
    return out_bin.resolve()


def collect_window_menu_structure(
    frame: Any,
) -> tuple[list[str], dict[str, list[str]]]:
    """Open ``Window`` to trigger ``aboutToShow`` and collect its action tree."""
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Main window menu bar not found")
    win_menu = find_first(mb, role="menu item", name="Window", max_depth=2)
    if win_menu is None:
        raise AssertionError("Window menu not found")
    invoke_action(win_menu)
    time.sleep(0.2)

    direct_actions: list[str] = []
    submenu_actions: dict[str, list[str]] = {}
    for item in _direct_menu_items(win_menu):
        name = _safe_node_name(item).strip()
        if not name:
            continue
        sub_items = [
            _safe_node_name(sub_it).strip()
            for sub_it in _direct_menu_items(item)
            if _safe_node_name(sub_it).strip()
        ]
        if sub_items:
            submenu_actions[name] = sub_items
        else:
            direct_actions.append(name)

    # Close the open Window popup cleanly before returning.
    invoke_action(win_menu)
    time.sleep(0.1)
    return direct_actions, submenu_actions


def trigger_window_action(
    frame: Any, *path: str, require_enabled: bool = True
) -> Any:
    """Open ``Window`` (rebuilding dynamic items) and invoke a nested action."""
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Main window menu bar not found")
    win_menu = find_first(mb, role="menu item", name="Window", max_depth=2)
    if win_menu is None:
        raise AssertionError("Window menu not found")
    invoke_action(win_menu)
    time.sleep(0.15)
    cur = win_menu
    for step in path:
        nxt = find_first(cur, role="menu item", name=step, max_depth=4)
        if nxt is None:
            invoke_action(win_menu)
            raise AssertionError(
                f"Window menu path {' -> '.join(path)!r} missing step {step!r}"
            )
        cur = nxt
    if require_enabled and not is_enabled(cur):
        invoke_action(win_menu)
        raise AssertionError(
            f"Window menu action {' -> '.join(path)!r} is disabled"
        )
    invoke_action(cur)
    time.sleep(0.2)
    return cur


def read_view_mode_radio_states(frame: Any) -> dict[str, bool]:
    """Read checked states for all 5 ``View -> View Mode`` radio items."""
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Main window menu bar not found")
    view_menu = find_first(mb, role="menu item", name="View", max_depth=2)
    if view_menu is None:
        raise AssertionError("View menu not found")
    vm_menu = find_first(view_menu, role="menu item", name="View Mode", max_depth=4)
    if vm_menu is None:
        raise AssertionError("View -> View Mode submenu not found")
    states: dict[str, bool] = {}
    for label in EXPECTED_VIEW_MODE_LABELS:
        item = find_first(vm_menu, role="menu item", name=label, max_depth=4)
        if item is not None:
            states[label] = is_checked(item)
    return states
