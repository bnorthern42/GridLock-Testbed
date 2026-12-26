"""Helper utilities for e2e/vcs/test_gui_git_vcs.py."""

from __future__ import annotations

import os
import re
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
    invoke_action,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


DIALOG_ROLES: tuple[str, ...] = ("dialog", "alert", "frame", "window")

EXPECTED_GIT_TABS: tuple[str, ...] = (
    "Changes",
    "Stashes",
    "Graph",
    "Reflog",
    "Bisect",
    "Branches",
    "Worktrees",
    "Notes",
)

LEGACY_COMBINED_GIT_TABS: frozenset[str] = frozenset(
    {
        "staging & hunks",
        "history / reflog / bisect",
        "history & reflog",
        "commit graph",
        "worktrees & maintenance",
        "branches, tags & remotes",
    }
)

FORBIDDEN_CORNER_BUTTON_RE = re.compile(r"(patches\s*&\s*email|plumbing)", re.IGNORECASE)

BISECT_CONTROL_RE = re.compile(
    r"(start\s+git\s+bisect|start\s+bisect|mark\s+current\s+commit\s+(good|bad)\s+in\s+bisect"
    r"|skip\s+current\s+commit\s+in\s+bisect|reset\s+and\s+end\s+git\s+bisect|bisect\s+inactive)",
    re.IGNORECASE,
)

MULTI_HUNK_BASE_C = (
    "#include <stdio.h>\n"
    "\n"
    "int hunk_alpha(int a) {\n"
    "    return a + 1;\n"
    "}\n"
    "\n"
    "int filler_one(int v) { return v; }\n"
    "int filler_two(int v) { return v; }\n"
    "int filler_three(int v) { return v; }\n"
    "int filler_four(int v) { return v; }\n"
    "int filler_five(int v) { return v; }\n"
    "int filler_six(int v) { return v; }\n"
    "\n"
    "int hunk_beta(int b) {\n"
    "    return b * 2;\n"
    "}\n"
)


def _run_git(repo: Path, args: list[str]) -> str:
    env = {**os.environ, "GIT_PAGER": "cat", "CI": "true"}
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        shell=False,
        check=True,
    )
    return proc.stdout.strip()


def create_temp_git_repo(tmp_dir: str | Path) -> dict[str, Any]:
    """Create a disposable Git repo on 'main' with 3+ commits,
    unstaged/staged/untracked files, and 1 stash.
    """
    root = Path(tmp_dir).resolve()
    repo = root / "temp_repo"
    repo.mkdir(parents=True, exist_ok=True)

    _run_git(repo, ["init", "-b", "main"])
    _run_git(repo, ["config", "user.name", "GridLock E2E"])
    _run_git(repo, ["config", "user.email", "e2e@example.invalid"])

    # Commit 1: README.md
    readme = repo / "README.md"
    readme.write_text("# Temp Repo\n\nInitial line.\n", encoding="utf-8")
    _run_git(repo, ["add", "README.md"])
    _run_git(repo, ["commit", "-m", "Initial commit"])

    # Commit 2: multi_hunk.c
    multi_hunk = repo / "multi_hunk.c"
    multi_hunk.write_text(MULTI_HUNK_BASE_C, encoding="utf-8")
    _run_git(repo, ["add", "multi_hunk.c"])
    _run_git(repo, ["commit", "-m", "Add multi_hunk.c baseline"])

    # Commit 3: staged_sample.c
    staged_sample = repo / "staged_sample.c"
    staged_sample.write_text("int staged_val(void) { return 1; }\n", encoding="utf-8")
    _run_git(repo, ["add", "staged_sample.c"])
    _run_git(repo, ["commit", "-m", "Add staged_sample.c baseline"])
    head_short = _run_git(repo, ["rev-parse", "--short", "HEAD"])

    # Seed 1 stash entry so Stashes tab always has real rows
    readme.write_text("# Temp Repo\n\nInitial line.\nTemporary stashed note.\n", encoding="utf-8")
    _run_git(repo, ["stash", "push", "-m", "seeded e2e stash"])

    # Seed 1 staged modification (M  staged_sample.c)
    staged_sample.write_text("int staged_val(void) { return 777; }\n", encoding="utf-8")
    _run_git(repo, ["add", "staged_sample.c"])

    # Seed 2 unstaged modifications ( M README.md,  M multi_hunk.c with 2
    # separated hunks)
    readme.write_text("# Temp Repo\n\nInitial line.\nUnstaged change for E2E.\n", encoding="utf-8")
    multi_hunk.write_text(
        MULTI_HUNK_BASE_C.replace("return a + 1;", "return a + 101;").replace("return b * 2;", "return b * 202;"),
        encoding="utf-8",
    )

    # Seed 1 untracked file (?? untracked_note.txt)
    untracked = repo / "untracked_note.txt"
    untracked.write_text("untracked note for Changes view\n", encoding="utf-8")

    return {
        "root": root,
        "repo_dir": repo,
        "branch": "main",
        "head_short": head_short,
        "readme": readme,
        "multi_hunk": multi_hunk,
        "staged_sample": staged_sample,
        "untracked": untracked,
    }


def verify_git_status_label(
    status_bar: Any,
    expected_branch: str = "main",
) -> str:
    """Verify the status bar displays 'GIT: <expected_branch>' (allowing dirty
    marker '*').
    """
    if status_bar is None:
        raise AssertionError("Status bar node is None")
    pattern = re.compile(rf"^GIT:\s*{re.escape(expected_branch)}(\b|\*|$)")
    labels = [_safe_node_name(lbl).strip() for lbl in find_all(status_bar, role="label", max_depth=3)]
    for text in labels:
        if pattern.search(text):
            return text
    raise AssertionError(
        f"Status bar missing 'GIT: {expected_branch}' label (seen: {[t for t in labels if t]})"
    )


def validate_git_split_tabs(
    tab_names: Sequence[str],
    *,
    allow_maintenance: bool = True,
) -> dict[str, Any]:
    """Validate that the Git dock exposes the focused split tabs and no legacy
    combined tabs.
    """
    cleaned = [str(t or "").strip() for t in tab_names if str(t or "").strip()]
    lower_set = {t.lower() for t in cleaned}

    missing = [t for t in EXPECTED_GIT_TABS if t.lower() not in lower_set]
    if missing:
        raise AssertionError(f"Git dock missing expected split tabs {missing}; seen: {cleaned}")

    legacy_found = [t for t in cleaned if t.lower() in LEGACY_COMBINED_GIT_TABS]
    if legacy_found:
        raise AssertionError(f"Git dock still exposes legacy combined tab(s) {legacy_found}; seen: {cleaned}")

    has_maint = "maintenance" in lower_set
    if has_maint and not allow_maintenance:
        raise AssertionError("Unexpected separate Maintenance tab")

    return {
        "tabs": cleaned,
        "has_maintenance_tab": has_maint,
    }


def verify_no_corner_wide_buttons(tab_bar_region: Any) -> None:
    """Assert Patches & Email... and Plumbing... are not pinned directly as
    showing buttons in the tab corner.
    """
    if tab_bar_region is None:
        raise AssertionError("Tab bar region node is None")
    for node in find_all(tab_bar_region, max_depth=4):
        role = _safe_node_role(node).strip().lower()
        if role not in ("push button", "button", "toggle button", "push button menu"):
            continue
        states = get_state_names(node)
        if not ("visible" in states and "showing" in states):
            continue
        nm = _safe_node_name(node).strip()
        if FORBIDDEN_CORNER_BUTTON_RE.search(nm):
            raise AssertionError(
                f"Wide action button {nm!r} must not be pinned directly in the Git tab-bar corner"
            )


def verify_bisect_inactive_not_in_graph(graph_panel: Any) -> None:
    """Assert Bisect control bar is not showing inside Graph when bisect is
    inactive.
    """
    if graph_panel is None:
        raise AssertionError("Graph panel node is None")
    for node in find_all(graph_panel, max_depth=12):
        states = get_state_names(node)
        if not ("visible" in states and "showing" in states):
            continue
        role = _safe_node_role(node).strip().lower()
        if role not in ("push button", "button", "toggle button", "label"):
            continue
        nm = _safe_node_name(node).strip()
        if BISECT_CONTROL_RE.search(nm):
            raise AssertionError(
                f"Bisect control {nm!r} ({role}) must not be showing inside Graph when bisect is inactive"
            )


def verify_refresh_preserves_selection_and_diff(
    before_path: str,
    after_path: str,
    diff_text: str,
    expected_diff_token: str,
) -> None:
    """Verify selected filePath and populated diff text survive Changes table
    refresh intact.
    """
    before = str(before_path or "").strip()
    after = str(after_path or "").strip()
    if not before:
        raise AssertionError("Expected non-empty filePath selected before refresh")
    if after != before:
        raise AssertionError(
            f"Changes refresh wiped or changed selected filePath: before={before!r}, after={after!r}"
        )
    if not str(diff_text or "").strip():
        raise AssertionError(f"Diff preview became empty after refreshing selected file {before!r}")
    if expected_diff_token and expected_diff_token not in diff_text:
        raise AssertionError(
            f"Diff preview after refresh missing expected token {expected_diff_token!r} "
            f"(sample: {diff_text[:160]!r})"
        )


def format_git_layout_matrix_table(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact docked Git layout matrix table for test logs and reports."""
    cols = ("Resolution", "Tab", "Overlaps", "Clipped", "Primary Pane Heights", "Status")
    key_map = {
        "Resolution": "resolution",
        "Tab": "tab",
        "Overlaps": "overlaps",
        "Clipped": "clipped",
        "Primary Pane Heights": "primary_pane_heights",
        "Status": "status",
    }
    widths = {
        c: max(len(c), *(len(str(r.get(key_map[c], "-"))) for r in rows)) if rows else len(c)
        for c in cols
    }
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(key_map[c], '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _read_text_node(node: Any, max_chars: int = 8000) -> str:
    try:
        ti = node.queryText()
        count = int(getattr(ti, "characterCount", 0))
        if count <= 0:
            return ""
        return str(ti.getText(0, min(count, max_chars)) or "")
    except Exception:
        return ""


def verify_plumbing_output(container: Any, expected_token: str) -> str:
    """Verify expected_token appears in the Git plumbing command output text or
    cells.
    """
    if container is None:
        raise AssertionError("Plumbing container is None")

    seen: list[str] = []
    for n in find_all(container, role="text", max_depth=8):
        body = _read_text_node(n)
        if body:
            seen.append(body)
            if expected_token in body:
                return body
    for n in find_all(container, max_depth=8):
        nm = _safe_node_name(n)
        if nm and expected_token in nm:
            return nm

    raise AssertionError(
        f"Expected token '{expected_token}' not found in Git plumbing output (samples: {[s[:80] for s in seen[:3]]})"
    )


def _trigger_vcs_menu_subprocess(
    target_pid: int,
    item_name: str,
) -> subprocess.Popen[str]:
    snippet = (
        "import sys, pyatspi; "
        "from e2e.pyatspi_smoke import _poll_gridlock_app; "
        "from e2e.common.pyatspi_harness import find_first, invoke_action; "
        "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1])); "
        "mb = find_first(app[0], role='menu bar', max_depth=3); "
        "m = find_first(mb, role='menu item', name='VCS', max_depth=2); "
        "it = find_first(m, role='menu item', name=sys.argv[2], max_depth=4); "
        "invoke_action(it)"
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), item_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _wait_dialog(
    app_node: Any,
    main_frame: Any,
    title_substring: str,
    timeout: float = 6.0,
) -> Any:
    return wait_for(
        lambda: next(
            (
                w
                for w in _safe_children(app_node)
                if w != main_frame
                and _safe_node_role(w).lower() in DIALOG_ROLES
                and title_substring.lower() in _safe_node_name(w).lower()
            ),
            None,
        ),
        timeout=timeout,
        interval=0.1,
        description=f"dialog matching '{title_substring}'",
    )


def _wait_dialog_gone(
    app_node: Any,
    main_frame: Any,
    title_substring: str,
    timeout: float = 4.0,
) -> None:
    wait_for(
        lambda: all(
            title_substring.lower() not in _safe_node_name(w).lower()
            for w in _safe_children(app_node)
            if w != main_frame and _safe_node_role(w).lower() in DIALOG_ROLES
        ),
        timeout=timeout,
        interval=0.1,
        description=f"dialog '{title_substring}' closed",
    )


def _finish_helper(proc: subprocess.Popen[str]) -> None:
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2.0)


def _is_showing(node: Any) -> bool:
    states = get_state_names(node)
    return "visible" in states and "showing" in states


def _find_git_tab_list(frame: Any) -> Any:
    """Locate the QTabWidget/page tab list hosting the split Git workflow tabs."""
    def _probe() -> Any | None:
        tab_list = find_first(frame, role="page tab list", name="Git workflow tabs", max_depth=14)
        if tab_list is not None:
            return tab_list
        for tl in find_all(frame, role="page tab list", max_depth=14):
            names = {_safe_node_name(t).strip() for t in find_all(tl, role="page tab", max_depth=2)}
            if {"Changes", "Stashes", "Graph"}.issubset(names):
                return tl
        return None

    return wait_for(_probe, timeout=6.0, interval=0.15, description="Git workflow tabs page tab list")


def _select_git_tab(frame: Any, tab_name: str) -> Any:
    """Select one of the split Git tabs and return its active showing page panel
    inside QTabWidget.
    """
    tab_list = _find_git_tab_list(frame)
    tab = find_first(tab_list, role="page tab", name=tab_name, max_depth=2)
    if tab is None:
        raise AssertionError(f"Git workflow tab {tab_name!r} not found")

    def _activate_and_check() -> bool:
        try:
            invoke_action(tab, "Press")
        except Exception:
            try:
                invoke_action(tab)
            except Exception:
                # Best-effort AT-SPI2/UI probe; continue on transient error.
                pass
        states = get_state_names(tab)
        if "selected" in states:
            return True
        try:
            sel = tab_list.querySelection()
            idx = tab.getIndexInParent()
            if sel is not None and idx >= 0:
                sel.selectChild(idx)
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
        return "selected" in get_state_names(tab)

    wait_for(_activate_and_check, timeout=5.0, interval=0.15, description=f"Git tab {tab_name!r} selected")
    time.sleep(0.25)

    # QTabWidget exposes pages under a sibling 'layered pane' (QStackedWidget)
    # where only the active page is showing.
    dock_container = _find_git_dock_container(tab_list)
    layered = find_first(dock_container, role="layered pane", max_depth=2)
    if layered is not None:
        showing_pages = [ch for ch in _safe_children(layered) if _is_showing(ch)]
        if showing_pages:
            return showing_pages[0]
        try:
            idx = tab.getIndexInParent()
            pages = _safe_children(layered)
            if 0 <= idx < len(pages):
                return pages[idx]
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    return dock_container


def _find_git_dock_container(tab_list: Any) -> Any:
    """Return the QTabWidget / GitDockWidget container enclosing the Git workflow
    tab list.
    """
    parent = getattr(tab_list, "parent", None)
    return parent if parent is not None else tab_list


def _get_selected_changes_filepath(table_node: Any) -> str:
    """Return the file path text of the currently selected row in 'Git changed
    files table'.
    """
    try:
        ti = table_node.queryTable()
        sel_rows = list(ti.getSelectedRows())
        if sel_rows:
            r = int(sel_rows[0])
            cell = ti.getAccessibleAt(r, 2)
            if cell is not None:
                return _safe_node_name(cell).strip() or _read_text_node(cell, max_chars=256).strip()
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    # Fallback: check cell states for selected/focused
    cells = find_all(table_node, role="table cell", max_depth=3)
    for i, cell in enumerate(cells):
        if "selected" in get_state_names(cell):
            row_start = (i // 3) * 3
            if row_start + 2 < len(cells):
                return _safe_node_name(cells[row_start + 2]).strip()
    return ""


def _click_changes_row(table_node: Any, filename: str) -> int:
    """Select and click the row for filename inside 'Git changed files table',
    returning row index.
    """
    ti = table_node.queryTable()
    target_row = -1
    for r in range(int(ti.nRows)):
        cell = ti.getAccessibleAt(r, 2)
        if cell is not None and filename in (_safe_node_name(cell) or _read_text_node(cell, 256)):
            target_row = r
            break
    if target_row < 0:
        raise AssertionError(f"Row {filename!r} not found in Git changed files table (nRows={ti.nRows})")

    try:
        for sr in list(ti.getSelectedRows()):
            ti.removeRowSelection(sr)
        ti.addRowSelection(target_row)
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass

    xdotool = shutil.which("xdotool")
    if xdotool:
        tbl_ext = table_node.queryComponent().getExtents(0)
        row_cell = ti.getAccessibleAt(target_row, 0)
        cext = row_cell.queryComponent().getExtents(0)
        if tbl_ext.width > 0 and cext.height > 0:
            cx = int(tbl_ext.x + min(25, max(5, tbl_ext.width // 4)))
            cy = int(cext.y + cext.height // 2)
            subprocess.run([xdotool, "mousemove", str(cx), str(cy), "click", "1"], check=False, timeout=5)
    time.sleep(0.35)
    return target_row


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""
