"""Helpers for advanced Vim/Emacs editing, Keybindings, and KeyChordTrie E2E.

Provides offline-testable validation helpers and bounded AT-SPI2 / X11 UI
helpers used by ``e2e/editor/modal_advanced_cases.py`` (T-047).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.all_dialogs_helpers import _is_showing  # noqa: E402
from e2e.common.atspi_primitives import _safe_node_name  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)


DEFAULT_SEVEN_WIRED_CHORDS: tuple[tuple[str, str], ...] = (
    ("<leader> d r", "debug.run_restart"),
    ("<leader> m r", "mpi.rank_selector"),
    ("<leader> m q", "mpi.collective_queue"),
    ("<leader> m t", "mpi.topology_view"),
    ("<leader> m s", "mpi.openmp_stragglers"),
    ("Ctrl+K Ctrl+C", "code.comment_selection"),
    ("<leader> c d", "code.goto_definition"),
)


def validate_keybindings_config(
    config_toml_path: str | Path,
    *,
    expected_shortcut: str,
    expected_action_substr: str = "",
) -> tuple[bool, list[str], dict[str, str]]:
    """Validate ``[keybindings]`` entries persisted in isolated ``config.toml``.

    Args:
        config_toml_path: Path to ``<config_dir>/config.toml``.
        expected_shortcut: Expected shortcut string (case-insensitive match,
            e.g. ``"Ctrl+Alt+Shift+K"``).
        expected_action_substr: Optional substring that must appear in the
            matched action ID key.

    Returns:
        Tuple ``(ok, errors, keybindings_dict)``.
    """
    path = Path(config_toml_path)
    if not path.is_file():
        return False, [f"config.toml not found at {path}"], {}
    try:
        parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, [f"config.toml parse error: {exc}"], {}

    kb = parsed.get("keybindings")
    if not isinstance(kb, dict) or not kb:
        return False, [f"[keybindings] table missing or empty in {path}"], {}

    str_kb = {str(k): str(v) for k, v in kb.items()}
    want_seq = expected_shortcut.strip().lower()
    want_act = expected_action_substr.strip().lower()
    matched = [
        (k, v)
        for k, v in str_kb.items()
        if v.strip().lower() == want_seq
        and (not want_act or want_act in k.lower())
    ]
    if not matched:
        return (
            False,
            [
                f"No [keybindings] entry matching action~={expected_action_substr!r} "
                f"shortcut={expected_shortcut!r} in {str_kb!r}"
            ],
            str_kb,
        )
    return True, [], str_kb


def verify_vim_advanced_disk_state(
    *,
    after_block: Sequence[str],
    after_register_put: Sequence[str],
    after_macro: Sequence[str],
    after_substitute: str,
    after_dif: str,
    after_daf: str,
) -> tuple[bool, list[str]]:
    """Verify observable disk mutations from advanced Vim operations.

    Args:
        after_block: Lines after ``Ctrl+V`` VisualBlock prefix insertion.
        after_register_put: Lines after named register ``"ayy`` + ``"ap``.
        after_macro: Lines after ``qa ... q`` + ``@a`` playback.
        after_substitute: Content after Ex ``:%s/foo/BAR/g``.
        after_dif: C source content after ``dif`` inside ``alpha_fn``.
        after_daf: C source content after ``daf`` inside ``beta_fn``.

    Returns:
        Tuple ``(ok, errors)``.
    """
    errors: list[str] = []
    if sum(1 for ln in after_block if ln.startswith("BLK_")) < 3:
        errors.append(
            f"VisualBlock did not prefix >= 3 lines with 'BLK_': {after_block!r}"
        )
    if len(after_register_put) <= len(after_block):
        errors.append(
            f"Named register put did not append line: before={len(after_block)} "
            f"after={len(after_register_put)}"
        )
    if sum(1 for ln in after_macro if ln.endswith("_MAC")) < 2:
        errors.append(
            f"Macro qa/@a did not append '_MAC' to >= 2 lines: {after_macro!r}"
        )
    if "BAR" not in after_substitute or "foo" in after_substitute:
        errors.append(
            f"Ex :%s/foo/BAR/g failed: {after_substitute!r}"
        )
    if "int x = 1;" in after_dif or "alpha_fn" not in after_dif:
        errors.append(
            f"AST text object 'dif' did not clear alpha_fn body cleanly: {after_dif!r}"
        )
    if "int y = 2;" in after_daf:
        errors.append(
            f"AST text object 'daf' did not remove beta_fn body: {after_daf!r}"
        )
    return (len(errors) == 0, errors)


def verify_emacs_advanced_disk_state(
    after_cx_cs: str,
    after_cx_h_replace: str,
) -> tuple[bool, list[str]]:
    """Verify disk mutations from Emacs M-f/M-b, M-y, C-x C-s, and C-x h.

    Args:
        after_cx_cs: File text saved directly via ``C-x C-s``.
        after_cx_h_replace: File text after ``C-x h``, typing replacement, and
            ``C-x C-s``.

    Returns:
        Tuple ``(ok, errors)``.
    """
    errors: list[str] = []
    if "B_alpha_F" not in after_cx_cs:
        errors.append(
            f"M-f/M-b motion marker 'B_alpha_F' missing in {after_cx_cs!r}"
        )
    if "FIRST_KILL" not in after_cx_cs or "SECOND_KILL" in after_cx_cs:
        errors.append(
            f"Kill-ring M-y did not cycle SECOND_KILL -> FIRST_KILL: {after_cx_cs!r}"
        )
    if after_cx_h_replace.strip() != "ALL_REPLACED":
        errors.append(
            f"C-x h mark-whole-buffer replacement failed: {after_cx_h_replace!r}"
        )
    return (len(errors) == 0, errors)


def xdo_cmd(*args: str) -> None:
    """Invoke ``xdotool`` cleanly without shell interpolation."""
    xdo = shutil.which("xdotool")
    if not xdo:
        raise RuntimeError("xdotool is not installed")
    subprocess.run(
        [xdo, *args],
        capture_output=True,
        text=True,
        shell=False,
        timeout=8.0,
        check=False,
    )


def send_vim_ex_command(command: str) -> None:
    """Open Vim Ex command bar with ``:``, type ``command``, and press Return."""
    xdo_cmd("key", "Escape")
    time.sleep(0.08)
    xdo_cmd("key", "colon")
    time.sleep(0.15)
    xdo_cmd("type", "--delay", "18", command)
    time.sleep(0.1)
    xdo_cmd("key", "Return")
    time.sleep(0.25)


def count_showing_editors(frame: Any, filename: str = "") -> int:
    """Count showing multi-line editor viewports (or tabs matching ``filename``)."""
    count = 0
    for node in find_all(frame, role="text", max_depth=16):
        states = get_state_names(node)
        if "showing" not in states or "editable" not in states:
            continue
        try:
            ext = node.queryComponent().getExtents(0)
        except Exception:
            continue
        if ext.width >= 160 and ext.height >= 100:
            count += 1
    if filename:
        tab_count = sum(
            1
            for t in find_all(frame, role="page tab", max_depth=14)
            if _is_showing(t) and filename.lower() in _safe_node_name(t).lower()
        )
        return max(count, tab_count)
    return count


def select_preferences_tree_category(dlg: Any, label: str) -> None:
    """Click a category cell in ``Preferences categories`` tree."""
    import pyatspi  # type: ignore[import-not-found]

    cat_tree = find_first(
        dlg, role="tree", name="Preferences categories", max_depth=6
    )
    if cat_tree is None:
        raise AssertionError("Preferences categories tree not found")
    cell = next(
        (
            c
            for c in find_all(cat_tree, role="table cell", max_depth=4)
            if label in _safe_node_name(c)
        ),
        None,
    )
    if cell is None:
        raise AssertionError(f"Preferences category {label!r} not found")
    cbb = cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    tbb = cat_tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    cx = max(24, int(cbb.x + min(48, max(12, cbb.width // 2))))
    cy = max(24, int(max(tbb.y + 8, cbb.y + cbb.height // 2)))
    xdo_cmd("mousemove", str(cx), str(cy), "click", "1")
    time.sleep(0.2)


def find_dialog_button(dlg: Any, name: str, max_depth: int = 12) -> Any | None:
    """Locate a button in a dialog across Qt6 AT-SPI push/button roles."""
    return find_first(dlg, role="push button", name=name, max_depth=max_depth) or find_first(
        dlg, role="button", name=name, max_depth=max_depth
    )


def click_shortcut_cell_for_action(dlg: Any, action_label: str) -> None:
    """Filter Keybindings table to ``action_label`` and click its Shortcut cell."""
    import pyatspi  # type: ignore[import-not-found]

    filt = wait_for(
        lambda: next(
            (
                e
                for e in find_all(dlg, role="text", max_depth=12)
                if _is_showing(e) and is_enabled(e)
            ),
            None,
        ),
        timeout=5.0,
        interval=0.1,
        description="Keybindings filter input",
    )
    set_text(filt, action_label)
    time.sleep(0.2)

    table = wait_for(
        lambda: next(
            (
                t
                for t in find_all(dlg, role="table", max_depth=12)
                if _is_showing(t)
            ),
            None,
        ),
        timeout=5.0,
        interval=0.1,
        description="Keybindings table",
    )
    cells = [
        c
        for c in find_all(table, role="table cell", max_depth=4)
        if _is_showing(c)
    ]
    act_idx = next(
        (
            i
            for i, c in enumerate(cells)
            if action_label.lower() in _safe_node_name(c).lower()
        ),
        -1,
    )
    if act_idx < 0 or act_idx + 1 >= len(cells):
        seen = [_safe_node_name(c) for c in cells[:18]]
        raise AssertionError(
            f"Action row {action_label!r} not visible in Keybindings table (seen: {seen})"
        )
    seq_cell = cells[act_idx + 1]
    bb = seq_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    cx = max(24, int(bb.x + bb.width // 2))
    cy = max(24, int(bb.y + bb.height // 2))
    xdo_cmd("mousemove", str(cx), str(cy), "click", "1")
    time.sleep(0.2)
