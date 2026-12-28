"""Helper utilities for e2e/editor/test_gui_search_and_palette.py."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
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


DESTRUCTIVE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("exit", "exits application"),
    ("restart", "restarts application"),
    ("hot-reload", "reloads runtime"),
    ("clean", "destructive clean operation"),
    ("rebuild", "long/destructive rebuild operation"),
    ("reconfigure", "mutates build directory"),
    ("revert all", "destructive revert operation"),
    ("push", "remote git push"),
    ("pull", "remote git pull"),
    ("fetch", "network git fetch"),
    ("delete", "destructive delete operation"),
    ("remove", "destructive remove operation"),
    ("clear recent", "clears recent sessions"),
    ("stash", "mutates git working tree"),
    ("garbage collection", "mutates git objects"),
    ("init git", "mutates git repository"),
    ("init repository", "mutates git repository"),
    ("clone ", "network/filesystem clone"),
    ("save", "writes files to disk"),
    ("format", "mutates source files"),
    ("cut", "mutates editor buffer"),
    ("paste", "mutates editor buffer"),
    ("undo", "mutates editor buffer"),
    ("redo", "mutates editor buffer"),
    ("toggle comment", "mutates editor buffer"),
    ("reset", "resets layout/toolbars"),
    ("documentation (", "opens external web browser"),
    ("enable localhost mcp", "starts network server"),
    ("recent sessions:", "switches workspace"),
    ("open workspace", "opens native portal file dialog"),
    ("open source file", "opens native portal file dialog"),
    ("load session", "opens native portal file dialog"),
    ("open caliper", "opens native portal file dialog"),
    ("export sanitized", "opens native portal file dialog"),
    ("refactor:", "mutates source files"),
    ("generate:", "mutates source files"),
    ("replace in files", "mutates workspace files"),
    ("run target", "launches debug session"),
    ("run without debugger", "launches target process"),
    ("run tests", "launches test process"),
    ("build target", "launches build process"),
    ("bisect", "mutates git state"),
)

# Visible non-modal menu actions; note Tools -> UI Control Showcase is hidden
# in MainWindow
# (setVisible(false)) and is verified via Command Palette Return execution
# below.
SAFE_NONMODAL_MENU_PATHS: tuple[tuple[str, str, str, str], ...] = (
    ("View", "Command Palette...", "dialog", "Search Everywhere"),
    ("View", "Git Panel", "bottom_tab", "Git"),
    ("Tools", "Programmer's Calculator...", "dialog", "Programmer's Calculator"),
    ("Tools", "Struct Layout & Cache-Line Inspector...", "dialog", "Struct & Cache-Line Layout Inspector"),
)

# Curated safe palette commands executed via Return with concrete, observable
# UI side effects.
CURATED_PALETTE_EXECUTIONS: tuple[tuple[str, str, str], ...] = (
    ("View: Git Panel", "bottom_tab", "Git"),
    ("View: Memory View", "bottom_tab", "Memory View"),
    ("View: Breakpoints", "dock_toggle", "Breakpoints"),
    ("View: Switch to Binary Perspective", "perspective", "BINARY"),
    ("View: Switch to Source Perspective", "perspective", "SOURCE"),
    ("View: Switch to Debug Perspective", "perspective", "DEBUG"),
    ("Tools: Programmer's Calculator...", "dialog", "Programmer's Calculator"),
    ("Tools: UI Control Showcase", "dialog", "UI Control Showcase"),
)

TMP_SAFE_PALETTE_PREFIXES: tuple[str, ...] = (
    "edit: replace in files",
    "file: save",
    "view: reset default layout",
    "window: reset layout",
    "edit: toggle comment",
)


def classify_tmp_safe_palette_command(name: str) -> bool:
    """Return True for destructive-in-real-repo commands that are safe inside an
    isolated /tmp workspace.
    """
    low = str(name or "").strip().lower()
    if not low:
        return False
    for forbidden in ("exit", "restart", "hot-reload", "push", "pull", "fetch", "clone ", "delete"):
        if forbidden in low:
            return False
    return any(low.startswith(pref) for pref in TMP_SAFE_PALETTE_PREFIXES)


def parse_cursor_line_from_status(status_texts: Sequence[str]) -> int | None:
    """Extract the 1-based cursor line number from GridLock status bar labels.

    Args:
        status_texts: Label strings read from the main window status bar.

    Returns:
        1-based integer line number when a ``Ln <N>`` token is present, else
        ``None``.
    """
    pat = re.compile(r"\bLn\s+(\d+)\b", re.IGNORECASE)
    for txt in status_texts:
        m = pat.search(str(txt or ""))
        if m:
            return int(m.group(1))
    return None


def is_focused_rank_hit(item_text: str, rank_id: int) -> bool:
    """Return True if a Search Everywhere ``#`` rank hit shows ``rank_id`` focused.

    Args:
        item_text: Accessible text of a Search Everywhere list item.
        rank_id: Expected 0-based MPI rank index.

    Returns:
        ``True`` iff ``Rank <rank_id>`` and ``[FOCUSED]`` both appear.
    """
    low = str(item_text or "").lower()
    return f"rank {rank_id}" in low and "[focused]" in low


def write_lua_palette_probe_init(
    config_dir: Path,
    *,
    command_id: str = "e2e.palette.lua_probe",
    command_title: str = "E2E Palette Lua Probe",
    status_token: str = "LUA_PALETTE_OK",
) -> Path:
    """Write ``<config_dir>/init.lua`` registering a Command Palette Lua command.

    Args:
        config_dir: Isolated temporary ``--config-dir``.
        command_id: Unique Lua command identifier.
        command_title: Human-readable title exposed in Command Palette.
        status_token: Status-bar segment text emitted when command runs.

    Returns:
        Path to the created ``init.lua`` script.
    """
    config_dir.mkdir(parents=True, exist_ok=True)
    init_lua = config_dir / "init.lua"
    init_lua.write_text(
        f'gl.keymap.register_command("{command_id}", "{command_title}", function()\n'
        f'  gl.ui.set_status_segment("e2e_lua_palette", "{status_token}")\n'
        f'end, "E2E Command Palette Lua probe")\n',
        encoding="utf-8",
    )
    return init_lua


def verify_workspace_replacement(
    files: Sequence[str | Path],
    old_token: str,
    new_token: str,
) -> None:
    """Assert every file contains new_token and zero occurrences of old_token
    after Replace in Files.
    """
    for f in files:
        p = Path(f)
        content = p.read_text(encoding="utf-8", errors="replace")
        if old_token in content:
            raise AssertionError(f"Expected '{old_token}' replaced in {p.name}, still present")
        if new_token not in content:
            raise AssertionError(f"Expected '{new_token}' written into {p.name}, not found")


def classify_palette_command(name: str) -> tuple[bool, str]:
    """Return (is_safe, skip_reason) for a Command Palette entry."""
    lowered = name.strip().lower()
    if not lowered:
        return False, "empty command name"
    for needle, reason in DESTRUCTIVE_PATTERNS:
        if needle in lowered:
            return False, reason
    return True, ""


def verify_search_results(
    container: Any,
    *,
    expect_matches: bool = True,
) -> list[str]:
    """Verify a Find in Files results tree/list has matches (or is empty when
    expect_matches=False).
    """
    if container is None:
        raise AssertionError("Search results container is None")
    nodes = find_all(container, role="table cell", max_depth=4)
    if not nodes:
        nodes = find_all(container, role="list item", max_depth=4)
    hits = [_safe_node_name(n).strip() for n in nodes if _safe_node_name(n).strip()]

    if expect_matches and not hits:
        raise AssertionError("Expected non-zero search results, but results container is empty")
    if not expect_matches and hits:
        raise AssertionError(f"Expected zero search results, but found {len(hits)} entries (sample: {hits[:5]})")
    return hits


def filter_palette_items(items: list[str], query: str) -> list[str]:
    """Case-insensitive substring filter over Command Palette command labels."""
    q = query.strip().lower()
    if not q:
        return list(items)
    return [item for item in items if q in item.lower()]


def read_node_text(node: Any) -> str:
    """Read current text contents of an AT-SPI2 text node via queryText()."""
    if node is None:
        return ""
    try:
        ti = node.queryText()
        count = int(ti.characterCount)
        if count <= 0:
            return ""
        return str(ti.getText(0, count) or "")
    except Exception:
        return ""


def submit_find_in_files_query(
    query_edit: Any,
    find_btn: Any,
    query: str,
    *,
    timeout: float = 3.0,
    interval: float = 0.05,
) -> str:
    """Commit query into Find in Files input, confirm via queryText(), then press
    Find.
    """
    wait_for(
        lambda: "showing" in get_state_names(query_edit)
        and "showing" in get_state_names(find_btn)
        and is_enabled(find_btn),
        timeout=timeout,
        interval=interval,
        description="Find in Files input and Find button showing and enabled",
    )

    def _commit_text() -> bool:
        if read_node_text(query_edit) == query:
            return True
        set_text(query_edit, query)
        return read_node_text(query_edit) == query

    wait_for(
        _commit_text,
        timeout=timeout,
        interval=interval,
        description=f"Find in Files query committed ({query!r})",
    )
    committed = read_node_text(query_edit)
    invoke_action(find_btn, "Press")
    return committed


def _find_in_files_container(frame: Any) -> dict[str, Any]:
    # Ensure Find in Files tab is genuinely selected (retries across Qt6
    # QTabBar category/scroll switches)
    select_bottom_tab(frame, "Find in Files", timeout=5.0, interval=0.05, press_interval=0.25)

    def _locate_showing_controls() -> dict[str, Any] | None:
        find_btn = find_first(frame, role="button", name="Find", max_depth=8)
        if find_btn is None or "showing" not in get_state_names(find_btn):
            return None
        root = getattr(find_btn, "parent", None)
        while root is not None and find_first(root, role="tree", max_depth=4) is None:
            root = getattr(root, "parent", None)
        if root is None:
            return None
        texts = find_all(root, role="text", max_depth=4)
        tree = find_first(root, role="tree", max_depth=4)
        if not texts or tree is None:
            return None
        query_edit = texts[0]
        if "showing" not in get_state_names(query_edit) or "showing" not in get_state_names(tree):
            return None
        return {
            "root": root,
            "query_edit": query_edit,
            "find_btn": find_btn,
            "match_case": find_first(root, role="check box", name="Match Case", max_depth=4),
            "whole_word": find_first(root, role="check box", name="Match Whole Word", max_depth=4),
            "regex": find_first(root, role="check box", name="Use Regular Expression", max_depth=4),
            "tree": tree,
        }

    return wait_for(
        _locate_showing_controls,
        timeout=5.0,
        interval=0.1,
        description="Find in Files visible controls (query_edit, Find button, results tree)",
    )


DIALOG_ROLES: tuple[str, ...] = ("dialog", "alert", "frame", "window")


def _dismiss_extra_dialogs(app_node: Any, main_frame: Any) -> int:
    """Close any open secondary dialogs cleanly using Close/Cancel/OK/ESC buttons."""
    closed = 0
    for child in list(_safe_children(app_node)):
        if child == main_frame:
            continue
        role = _safe_node_role(child).lower()
        name = _safe_node_name(child)
        if role not in DIALOG_ROLES or not name:
            continue
        dismissed = False
        for btn_name in ("Cancel", "Close", "ESC", "OK"):
            btn = find_first(child, role="button", name=btn_name, max_depth=8)
            if btn is not None and is_enabled(btn):
                try:
                    invoke_action(btn)
                    dismissed = True
                    closed += 1
                    break
                except Exception:
                    # Best-effort AT-SPI2/UI probe; continue on transient error.
                    pass
        if not dismissed:
            close_btn = find_first(child, role="button", name_regex=r"^(Close|Cancel|OK|ESC)$", max_depth=8)
            if close_btn is not None and is_enabled(close_btn):
                try:
                    invoke_action(close_btn)
                    closed += 1
                except Exception:
                    # Best-effort AT-SPI2/UI probe; continue on transient error.
                    pass
    return closed


def _find_showing_secondary_dialog(
    app_node: Any,
    main_frame: Any,
    title_substr: str,
) -> Any | None:
    """Find a visible secondary window/dialog whose accessible title contains
    title_substr.
    """
    needle = title_substr.strip().lower()
    for child in list(_safe_children(app_node)):
        if child == main_frame:
            continue
        role = _safe_node_role(child).lower()
        name = _safe_node_name(child).strip()
        if role not in DIALOG_ROLES or not name:
            continue
        if needle in name.lower() and "showing" in get_state_names(child):
            return child
    return None


def _is_bottom_tab_selected(frame: Any, tab_name: str) -> bool:
    """Return True when the bottom tab matching tab_name is selected."""
    target = " ".join(tab_name.split()).lower()
    tab_lists = [
        tl
        for tl in find_all(frame, role="page tab list", max_depth=6)
        if find_all(tl, role="page tab", max_depth=2)
    ]
    if not tab_lists:
        return False
    tab_lists.sort(key=lambda tl: len(find_all(tl, role="page tab", max_depth=2)), reverse=True)
    tl = tab_lists[0]
    if " ".join(_safe_node_name(tl).split()).lower() == target:
        return True
    for tab in find_all(tl, role="page tab", max_depth=2):
        if " ".join(_safe_node_name(tab).split()).lower() == target:
            if "selected" in get_state_names(tab):
                return True
    return False


def _dismiss_dialog_node(
    app_node: Any,
    main_frame: Any,
    dlg: Any,
    title_substr: str,
    *,
    timeout: float = 5.0,
) -> None:
    """Close a specific secondary dialog cleanly and assert it disappears."""
    clicked = False
    for btn_name in ("Cancel", "Close", "ESC", "OK"):
        btn = find_first(dlg, role="button", name=btn_name, max_depth=8)
        if btn is not None and is_enabled(btn):
            invoke_action(btn)
            clicked = True
            break
    if not clicked:
        close_btn = find_first(dlg, role="button", name_regex=r"^(Close|Cancel|OK|ESC)$", max_depth=8)
        if close_btn is not None and is_enabled(close_btn):
            invoke_action(close_btn)
            clicked = True
    if not clicked and os.environ.get("DISPLAY") and shutil.which("xdotool"):
        xdo = shutil.which("xdotool")
        assert xdo is not None
        subprocess.run([xdo, "key", "Escape"], capture_output=True, text=True, shell=False, timeout=5, check=False)
    wait_for(
        lambda: _find_showing_secondary_dialog(app_node, main_frame, title_substr) is None,
        timeout=timeout,
        interval=0.08,
        description=f"dialog '{title_substr}' dismissed",
    )


def _activate_search_everywhere_window(
    pid: int | None,
    filter_edit: Any,
) -> None:
    """Focus Search Everywhere dialog and its input box so Return/Escape keys
    route reliably.
    """
    xdo = shutil.which("xdotool")
    if xdo and os.environ.get("DISPLAY") and pid:
        wproc = subprocess.run(
            [xdo, "search", "--onlyvisible", "--pid", str(pid)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=4.0,
            check=False,
        )
        wids = [w.strip() for w in (wproc.stdout or "").splitlines() if w.strip().isdigit()]
        target_wid: str | None = None
        for wid in wids:
            wn = subprocess.run(
                [xdo, "getwindowname", wid],
                capture_output=True,
                text=True,
                shell=False,
                timeout=3.0,
                check=False,
            )
            if "search everywhere" in (wn.stdout or "").lower():
                target_wid = wid
                break
        if target_wid is None and wids:
            target_wid = wids[-1]
        if target_wid:
            subprocess.run(
                [xdo, "windowactivate", "--sync", target_wid],
                capture_output=True,
                text=True,
                shell=False,
                timeout=4.0,
                check=False,
            )
            time.sleep(0.06)
    try:
        filter_edit.queryComponent().grabFocus()
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    time.sleep(0.06)


def _trigger_and_dismiss_menu_action(
    app_node: Any,
    main_frame: Any,
    action_item: Any,
    *,
    expect_kind: str,
    expect_target: str,
    timeout: float = 5.0,
) -> bool:
    """Invoke a menu action, strictly assert the expected window/panel opened, and
    dismiss dialogs.
    """
    if action_item is None:
        raise AssertionError(f"Menu action item for {expect_kind}='{expect_target}' is missing (None)")

    if expect_kind == "bottom_tab" and _is_bottom_tab_selected(main_frame, expect_target):
        # Switch away first so the menu action must genuinely activate
        # expect_target.
        fallback_tab = "Build" if expect_target.strip().lower() != "build" else "Find in Files"
        select_bottom_tab(main_frame, fallback_tab, timeout=4.0, interval=0.05, press_interval=0.2)

    invoke_action(action_item)

    if expect_kind == "dialog":
        dlg = wait_for(
            lambda: _find_showing_secondary_dialog(app_node, main_frame, expect_target),
            timeout=timeout,
            interval=0.08,
            description=f"dialog '{expect_target}' opened by menu action",
        )
        _dismiss_dialog_node(app_node, main_frame, dlg, expect_target, timeout=timeout)
        return True

    if expect_kind == "bottom_tab":
        wait_for(
            lambda: _is_bottom_tab_selected(main_frame, expect_target),
            timeout=timeout,
            interval=0.08,
            description=f"bottom tab '{expect_target}' opened by menu action",
        )
        return True

    if expect_kind == "dock":
        wait_for(
            lambda: (
                (p := find_first(main_frame, role="panel", name=expect_target, max_depth=4)) is not None
                and "showing" in get_state_names(p)
            ),
            timeout=timeout,
            interval=0.08,
            description=f"dock '{expect_target}' showing after menu action",
        )
        return True

    raise AssertionError(f"Unsupported expect_kind: {expect_kind!r}")


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""
