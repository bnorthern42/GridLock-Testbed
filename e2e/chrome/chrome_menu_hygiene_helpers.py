"""Pure-Python menu hygiene and dynamic popup-cap helpers.

Separated from ``e2e/chrome/chrome_menu_hygiene_cases.py`` so every module
under ``e2e/`` stays well below the 700-line headroom target.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import find_first  # noqa: E402
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
)


MENU_ITEM_ROLES: frozenset[str] = frozenset(
    {
        "menu item",
        "check menu item",
        "radio menu item",
    }
)
MENU_CONTAINER_ROLES: frozenset[str] = frozenset({"menu", "popup menu"})

EXPECTED_WINDOW_PANEL_SUBMENUS: tuple[str, ...] = (
    "Sidebar Docks",
    "Debug & HPC Panels",
    "Workspace & Tool Panels",
)

REMOVED_DUPLICATE_MENU_ACTIONS: tuple[tuple[str, str], ...] = (
    ("File", "Init Git Repository..."),
    ("File", "Clone Git Repository..."),
    ("View", "Redock All Floating Panels"),
    ("View", "Reset Default Window Layout"),
)


def _direct_menu_items(menu_node: Any) -> list[Any]:
    """Return direct clickable menu items owned by a top-level or submenu node."""
    containers = [
        ch
        for ch in _safe_children(menu_node)
        if _safe_node_role(ch).lower() in MENU_CONTAINER_ROLES
    ]
    if not containers and _safe_node_role(menu_node).lower() in MENU_CONTAINER_ROLES:
        containers = [menu_node]
    items: list[Any] = []
    for container in containers:
        for child in _safe_children(container):
            role = _safe_node_role(child).lower()
            if role in MENU_ITEM_ROLES:
                items.append(child)
    return items


def _submenu_nesting_depth(menu_node: Any, depth: int = 0) -> int:
    """Compute maximum submenu nesting depth below ``menu_node``."""
    deepest = depth
    for item in _direct_menu_items(menu_node):
        sub_containers = [
            ch
            for ch in _safe_children(item)
            if _safe_node_role(ch).lower() in MENU_CONTAINER_ROLES
        ]
        if sub_containers:
            deepest = max(deepest, _submenu_nesting_depth(item, depth + 1))
    return deepest


def audit_menu_bar_hygiene(
    menu_bar: Any,
    *,
    expected_menus: Sequence[str],
    max_direct_items: int = 12,
    max_submenu_depth: int = 1,
) -> dict[str, dict[str, Any]]:
    """Audit direct item counts and submenu nesting depth across top-level menus.

    Args:
        menu_bar: AT-SPI2 ``menu bar`` node.
        expected_menus: Top-level menu titles that must exist on ``menu_bar``.
        max_direct_items: Maximum allowed direct clickable items per menu.
        max_submenu_depth: Maximum allowed submenu nesting depth.

    Returns:
        Mapping of menu title to ``{"direct_count", "max_depth", "items",
        "submenus"}``.

    Raises:
        AssertionError: If any expected menu is missing, exceeds
            ``max_direct_items``, or exceeds ``max_submenu_depth``.
    """
    if menu_bar is None:
        raise AssertionError("Menu bar node is None")

    report: dict[str, dict[str, Any]] = {}
    violations: list[str] = []

    for title in expected_menus:
        top_item = find_first(menu_bar, role="menu item", name=title, max_depth=2)
        if top_item is None:
            violations.append(f"missing top-level menu '{title}'")
            continue

        direct_nodes = _direct_menu_items(top_item)
        direct_names = [_safe_node_name(it) for it in direct_nodes]
        submenu_names = [
            _safe_node_name(it)
            for it in direct_nodes
            if any(
                _safe_node_role(c).lower() in MENU_CONTAINER_ROLES
                for c in _safe_children(it)
            )
        ]
        depth = _submenu_nesting_depth(top_item, 0)
        report[title] = {
            "direct_count": len(direct_nodes),
            "max_depth": depth,
            "items": direct_names,
            "submenus": submenu_names,
        }
        if len(direct_nodes) > max_direct_items:
            violations.append(
                f"menu '{title}' has {len(direct_nodes)} direct items "
                f"(limit <= {max_direct_items}): {direct_names}"
            )
        if depth > max_submenu_depth:
            violations.append(
                f"menu '{title}' has submenu depth {depth} "
                f"(limit <= {max_submenu_depth})"
            )

    if violations:
        raise AssertionError("Menu bar hygiene violations: " + "; ".join(violations))
    return report


def seed_session_snapshot_fixtures(
    workspace_dir: Path,
    *,
    count: int = 15,
) -> list[Path]:
    """Create ``count`` named session snapshot TOML files with ordered mtimes.

    Args:
        workspace_dir: Isolated workspace directory where
            ``.gridlock/sessions/*.toml`` files will be written.
        count: Number of snapshots to seed (``snap_01`` oldest through
            ``snap_<count>`` newest).

    Returns:
        List of created snapshot file paths in creation order.
    """
    snaps_dir = workspace_dir / ".gridlock" / "sessions"
    snaps_dir.mkdir(parents=True, exist_ok=True)
    base_ts = time.time() - max(3600, count * 120)
    created: list[Path] = []
    for idx in range(1, count + 1):
        snap_path = snaps_dir / f"snap_{idx:02d}.toml"
        snap_path.write_text(
            f'working_directory = "{workspace_dir}"\n',
            encoding="utf-8",
        )
        ts = base_ts + idx * 60
        os.utime(snap_path, (ts, ts))
        created.append(snap_path)
    return created


def validate_session_snapshots_menu_items(
    item_names: Sequence[str],
    *,
    total_seeded: int = 15,
    max_visible: int = 10,
) -> dict[str, Any]:
    """Verify ``File -> Session Snapshots`` caps displayed snapshots and exposes overflow.

    Args:
        item_names: Direct clickable item labels from ``File -> Session Snapshots``.
        total_seeded: Total snapshots seeded on disk (``snap_01``..``snap_N``).
        max_visible: Maximum number of direct snapshot rows allowed in the menu.

    Returns:
        Dictionary summarizing ``visible_snapshots``, ``has_save_action``, and
        ``has_overflow_action``.

    Raises:
        AssertionError: If the snapshot count, ordering, total item cap, or
            overflow action violates GridLock's bounded menu contract.
    """
    names = [str(n).strip() for n in item_names if str(n).strip()]
    has_save = any("save named snapshot" in n.lower() for n in names)
    if not has_save:
        raise AssertionError(
            f"Session Snapshots menu missing 'Save Named Snapshot...': {names!r}"
        )

    snap_entries = [n for n in names if n.startswith("snap_")]
    expected_shown = min(total_seeded, max_visible)
    if len(snap_entries) != expected_shown:
        raise AssertionError(
            f"Expected exactly {expected_shown} snapshot entries in menu, "
            f"got {len(snap_entries)}: {snap_entries!r}"
        )

    expected_newest = f"snap_{total_seeded:02d}"
    expected_oldest_shown = f"snap_{total_seeded - expected_shown + 1:02d}"
    if snap_entries[0] != expected_newest or snap_entries[-1] != expected_oldest_shown:
        raise AssertionError(
            f"Expected newest-first snapshots {expected_newest}..{expected_oldest_shown}, "
            f"got {snap_entries!r}"
        )

    has_overflow = any("manage / load snapshot" in n.lower() for n in names)
    if total_seeded > max_visible:
        if not has_overflow:
            raise AssertionError(
                f"Expected 'Manage / Load Snapshot...' overflow action for "
                f"{total_seeded} snapshots, got {names!r}"
            )
        if "snap_01" in snap_entries:
            raise AssertionError("Oldest snapshot 'snap_01' should not appear when capped")

    if len(names) > max_visible + 2:
        raise AssertionError(
            f"Session Snapshots menu exceeded <= {max_visible + 2} direct items: "
            f"{len(names)} ({names!r})"
        )

    return {
        "visible_snapshots": snap_entries,
        "has_save_action": has_save,
        "has_overflow_action": has_overflow,
    }


def seed_breadcrumb_overflow_workspace(
    workspace_dir: Path,
    *,
    file_count: int = 25,
    symbol_count: int = 25,
    large_dir_file_count: int = 50,
) -> dict[str, Path]:
    """Create disposable folders with > 20 sibling files and > 20 C++ functions.

    Args:
        workspace_dir: Root temp workspace directory.
        file_count: Number of sibling ``.cpp`` files in ``dir_medium``.
        symbol_count: Number of C++ functions generated inside ``mod_01.cpp``.
        large_dir_file_count: Number of sibling ``.cpp`` files in ``dir_large``.

    Returns:
        Dictionary mapping ``medium_dir``, ``large_dir``, ``primary_file``,
        and ``large_file`` to their ``Path`` objects.
    """
    medium_dir = workspace_dir / "dir_medium"
    large_dir = workspace_dir / "dir_large"
    medium_dir.mkdir(parents=True, exist_ok=True)
    large_dir.mkdir(parents=True, exist_ok=True)

    funcs_src = "\n".join(
        f"int fn_{i:02d}(int v) {{\n  return v + {i};\n}}\n"
        for i in range(1, symbol_count + 1)
    )
    for i in range(1, file_count + 1):
        fpath = medium_dir / f"mod_{i:02d}.cpp"
        fpath.write_text(funcs_src if i == 1 else f"int m_{i} = {i};\n", encoding="utf-8")

    for i in range(1, large_dir_file_count + 1):
        fpath = large_dir / f"big_{i:02d}.cpp"
        fpath.write_text(f"int b_{i} = {i};\n", encoding="utf-8")

    return {
        "medium_dir": medium_dir,
        "large_dir": large_dir,
        "primary_file": medium_dir / "mod_01.cpp",
        "large_file": large_dir / "big_01.cpp",
    }
