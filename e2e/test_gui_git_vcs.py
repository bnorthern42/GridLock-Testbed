"""Live pyatspi GUI tests for GridLock split Git dock tabs, VCS dialogs, refresh stability, and docked layout."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    audit_active_tab_layout,
    collect_showing_panel_controls,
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
from e2e.test_gui_resolutions_and_ocr import (  # noqa: E402
    _capture_window_screenshot,
    _find_x11_window_id,
    _resize_x11_window,
    detect_capture_and_ocr_tools,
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
    """Create a disposable Git repo on 'main' with 3+ commits, unstaged/staged/untracked files, and 1 stash."""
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

    # Seed 2 unstaged modifications ( M README.md,  M multi_hunk.c with 2 separated hunks)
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


def verify_git_status_label(status_bar: Any, expected_branch: str = "main") -> str:
    """Verify the status bar displays 'GIT: <expected_branch>' (allowing dirty marker '*')."""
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


def validate_git_split_tabs(tab_names: Sequence[str], *, allow_maintenance: bool = True) -> dict[str, Any]:
    """Validate that the Git dock exposes the focused split tabs and no legacy combined tabs."""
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
    """Assert Patches & Email... and Plumbing... are not pinned directly as showing buttons in the tab corner."""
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
    """Assert Bisect control bar is not showing inside Graph when bisect is inactive."""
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
    """Verify selected filePath and populated diff text survive Changes table refresh intact."""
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
    """Verify expected_token appears in the Git plumbing command output text or cells."""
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


def _trigger_vcs_menu_subprocess(target_pid: int, item_name: str) -> subprocess.Popen[str]:
    snippet = (
        "import sys, pyatspi; "
        "from e2e.pyatspi_smoke import _poll_gridlock_app; "
        "from e2e.pyatspi_harness import find_first, invoke_action; "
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


def _wait_dialog(app_node: Any, main_frame: Any, title_substring: str, timeout: float = 6.0) -> Any:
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


def _wait_dialog_gone(app_node: Any, main_frame: Any, title_substring: str, timeout: float = 4.0) -> None:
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
    """Select one of the split Git tabs and return its active showing page panel inside QTabWidget."""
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
            pass
        return "selected" in get_state_names(tab)

    wait_for(_activate_and_check, timeout=5.0, interval=0.15, description=f"Git tab {tab_name!r} selected")
    time.sleep(0.25)

    # QTabWidget exposes pages under a sibling 'layered pane' (QStackedWidget) where only the active page is showing.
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
            pass
    return dock_container


def _find_git_dock_container(tab_list: Any) -> Any:
    """Return the QTabWidget / GitDockWidget container enclosing the Git workflow tab list."""
    parent = getattr(tab_list, "parent", None)
    return parent if parent is not None else tab_list


def _get_selected_changes_filepath(table_node: Any) -> str:
    """Return the file path text of the currently selected row in 'Git changed files table'."""
    try:
        ti = table_node.queryTable()
        sel_rows = list(ti.getSelectedRows())
        if sel_rows:
            r = int(sel_rows[0])
            cell = ti.getAccessibleAt(r, 2)
            if cell is not None:
                return _safe_node_name(cell).strip() or _read_text_node(cell, max_chars=256).strip()
    except Exception:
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
    """Select and click the row for filename inside 'Git changed files table', returning row index."""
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


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiGitVcsLive(unittest.TestCase):
    """Live AT-SPI2 tests for GridLock split Git tabs, VCS dialogs, refresh selection, and docked layout."""

    _prev_qpa: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa

    def test_01_split_tabs_hygiene_and_core_controls(self) -> None:
        """Verify split Git tabs, corner-widget hygiene, More/VCS reachability, and every tab's controls."""
        with tempfile.TemporaryDirectory(prefix="gridlock-git-e2e-") as tmp:
            info = create_temp_git_repo(tmp)
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=info["repo_dir"],
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                assert session.pid is not None
                wid = _find_x11_window_id(session.pid)
                if wid:
                    _resize_x11_window(wid, 1920, 1080)
                    time.sleep(0.35)

                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(
                    lambda: verify_git_status_label(sb, "main"),
                    timeout=8.0,
                    interval=0.2,
                    description="status bar GIT: main label",
                )

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                vcs_menu = find_first(mb, role="menu item", name="VCS", max_depth=2)
                self.assertIsNotNone(vcs_menu)

                # Open Git Dock via VCS menu
                open_git_act = find_first(vcs_menu, role="menu item", name="Open Git Dock", max_depth=4)
                self.assertIsNotNone(open_git_act, "VCS menu missing 'Open Git Dock'")
                invoke_action(open_git_act)

                tab_list = _find_git_tab_list(session.frame)
                dock_container = _find_git_dock_container(tab_list)
                tab_names = [_safe_node_name(t).strip() for t in find_all(tab_list, role="page tab", max_depth=2)]
                tab_check = validate_git_split_tabs(tab_names)
                self.assertGreaterEqual(len(tab_check["tabs"]), 8)

                # Tab-bar corner hygiene: no wide Patches & Email / Plumbing buttons; More button present
                verify_no_corner_wide_buttons(dock_container)
                more_btn = find_first(dock_container, name="More Git tools menu", max_depth=5)
                self.assertIsNotNone(more_btn, "Git dock corner missing 'More Git tools menu' button")
                self.assertTrue(_is_showing(more_btn), "'More Git tools menu' button should be showing")

                # Verify Patches & Email... and Plumbing Inspector... open & dismiss cleanly via VCS menu
                for menu_label, dlg_title in (
                    ("Patches & Email Workflows...", "Patch"),
                    ("Plumbing Inspector / Run Git Command...", "Git Plumbing Inspector"),
                ):
                    act = find_first(vcs_menu, role="menu item", name=menu_label, max_depth=4)
                    self.assertIsNotNone(act, f"VCS menu missing '{menu_label}'")
                    h_dlg = _trigger_vcs_menu_subprocess(session.pid, menu_label)
                    try:
                        dlg = _wait_dialog(session.app, session.frame, dlg_title, timeout=6.0)
                        close_btn = (
                            find_first(dlg, role="button", name="Close", max_depth=8)
                            or find_first(dlg, role="button", name="Cancel", max_depth=8)
                        )
                        self.assertIsNotNone(close_btn, f"Dialog '{dlg_title}' missing Close/Cancel")
                        invoke_action(close_btn)
                        _wait_dialog_gone(session.app, session.frame, dlg_title, timeout=5.0)
                    finally:
                        _finish_helper(h_dlg)

                # 1. Changes tab controls + confirm Stashes table is NOT embedded here
                changes_tab = _select_git_tab(session.frame, "Changes")
                for req_name in (
                    "Git changed files table",
                    "Show unstaged working tree diff",
                    "Show staged index diff",
                    "Select diff hunk",
                    "Diff hunk preview",
                    "Git commit message",
                    "Create Git commit",
                ):
                    node = wait_for(
                        lambda n=req_name: (
                            el if (el := find_first(changes_tab, name=n, max_depth=14)) and _is_showing(el) else None
                        ),
                        timeout=5.0,
                        description=f"Changes control {req_name!r}",
                    )
                    self.assertIsNotNone(node)
                embedded_stash = find_first(changes_tab, name="Git stashes table", max_depth=14)
                self.assertTrue(
                    embedded_stash is None or not _is_showing(embedded_stash),
                    "Git stashes table must not be embedded inside Changes tab",
                )

                # 2. Stashes tab controls
                stashes_tab = _select_git_tab(session.frame, "Stashes")
                for req_name in (
                    "Stash message",
                    "Save current changes to a new Git stash",
                    "Apply selected Git stash",
                    "Apply and remove selected Git stash",
                    "Git stashes table",
                ):
                    node = wait_for(
                        lambda n=req_name: (
                            el if (el := find_first(stashes_tab, name=n, max_depth=14)) and _is_showing(el) else None
                        ),
                        timeout=5.0,
                        description=f"Stashes control {req_name!r}",
                    )
                    self.assertIsNotNone(node)

                # 3. Graph tab controls + no inactive Bisect bar + no nested sub-tabs
                graph_tab = _select_git_tab(session.frame, "Graph")
                for req_name in (
                    "Filter commit graph rows",
                    "Load next batch of commits into the graph",
                    "Refresh commit graph",
                    "Multi-lane Git commit graph table",
                    "Selected commit summary",
                    "Commit unified diff viewer",
                ):
                    node = wait_for(
                        lambda n=req_name: (
                            el if (el := find_first(graph_tab, name=n, max_depth=14)) and _is_showing(el) else None
                        ),
                        timeout=5.0,
                        description=f"Graph control {req_name!r}",
                    )
                    self.assertIsNotNone(node)
                verify_bisect_inactive_not_in_graph(graph_tab)
                nested_tabs = [
                    _safe_node_name(t).strip()
                    for t in find_all(graph_tab, role="page tab", max_depth=6)
                    if t != graph_tab
                ]
                self.assertEqual(
                    [t for t in nested_tabs if t in ("Commit Graph", "History & Reflog")],
                    [],
                    f"Nested legacy sub-tabs should be removed from Graph (seen: {nested_tabs})",
                )

                # 4. Reflog tab controls
                reflog_tab = _select_git_tab(session.frame, "Reflog")
                reflog_tbl = wait_for(
                    lambda: (
                        el
                        if (el := find_first(reflog_tab, name="Git reflog table", max_depth=14)) and _is_showing(el)
                        else None
                    ),
                    timeout=5.0,
                    description="Reflog table showing",
                )
                wait_for(
                    lambda: reflog_tbl.queryTable().nRows >= 1,
                    timeout=6.0,
                    description="Reflog table populated with >= 1 row",
                )

                # 5. Bisect tab controls
                bisect_tab = _select_git_tab(session.frame, "Bisect")
                for req_name in (
                    "Start git bisect session",
                    "Mark current commit good in bisect",
                    "Mark current commit bad in bisect",
                    "Skip current commit in bisect",
                    "Reset and end git bisect session",
                    "Refresh git bisect status and log",
                    "Git bisect log and output",
                ):
                    node = wait_for(
                        lambda n=req_name: (
                            el if (el := find_first(bisect_tab, name=n, max_depth=14)) and _is_showing(el) else None
                        ),
                        timeout=5.0,
                        description=f"Bisect control {req_name!r}",
                    )
                    self.assertIsNotNone(node)

                # 6. Branches tab controls + verify Branches tab header text is not clipped behind scroll arrows at 1920x1080
                branches_tab = _select_git_tab(session.frame, "Branches")
                br_hdr = find_first(tab_list, role="page tab", name="Branches", max_depth=2)
                self.assertIsNotNone(br_hdr)
                br_ext = br_hdr.queryComponent().getExtents(0)
                tl_ext = tab_list.queryComponent().getExtents(0)
                self.assertGreater(br_ext.width, 40, f"Branches tab width suspiciously narrow: {br_ext}")
                if tl_ext.width > 0:
                    self.assertLessEqual(
                        br_ext.x + br_ext.width,
                        tl_ext.x + tl_ext.width + 2,
                        f"Branches tab clipped past tab bar at 1920x1080: tab={br_ext}, bar={tl_ext}",
                    )
                wait_for(
                    lambda: (
                        el
                        if (el := find_first(branches_tab, name="Git branches table", max_depth=14))
                        and _is_showing(el)
                        else None
                    ),
                    timeout=5.0,
                    description="Git branches table showing",
                )

                # 7. Worktrees tab controls
                worktrees_tab = _select_git_tab(session.frame, "Worktrees")
                wait_for(
                    lambda: (
                        el
                        if (el := find_first(worktrees_tab, name="Git worktrees table", max_depth=14))
                        and _is_showing(el)
                        else None
                    ),
                    timeout=5.0,
                    description="Git worktrees table showing",
                )

                # 8. Notes tab controls
                notes_tab = _select_git_tab(session.frame, "Notes")
                wait_for(
                    lambda: (
                        el
                        if (el := find_first(notes_tab, name="Refresh Git notes", max_depth=14))
                        and _is_showing(el)
                        else None
                    ),
                    timeout=5.0,
                    description="Git notes Refresh button showing",
                )

                # Updated VCS menu navigation actions
                for item_name in (
                    "Open Git Dock",
                    "Open Changes & Hunks",
                    "Open Branches / Tags / Remotes",
                    "Open Graph / History",
                    "Open Notes",
                    "Open Worktrees & Maintenance",
                ):
                    act = find_first(vcs_menu, role="menu item", name=item_name, max_depth=4)
                    self.assertIsNotNone(act, f"VCS menu missing '{item_name}'")
                    invoke_action(act)
                    time.sleep(0.15)

                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

    def test_02_safe_vcs_dialogs_and_plumbing_runner(self) -> None:
        """Open and dismiss Config & Aliases, Clean Preview, GC/Fsck, Stash/Pop, Add Note, and Plumbing."""
        with tempfile.TemporaryDirectory(prefix="gridlock-git-vcs-") as tmp:
            info = create_temp_git_repo(tmp)
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=info["repo_dir"],
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                assert session.pid is not None
                sb = find_first(session.frame, role="status bar", max_depth=3)
                wait_for(
                    lambda: verify_git_status_label(sb, "main"),
                    timeout=8.0,
                    interval=0.2,
                    description="status bar GIT: main label",
                )

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                vcs_menu = find_first(mb, role="menu item", name="VCS", max_depth=2)
                self.assertIsNotNone(vcs_menu)

                # 1. Config & Aliases... (open, inspect, close)
                h_cfg = _trigger_vcs_menu_subprocess(session.pid, "Config & Aliases...")
                try:
                    cfg_dlg = _wait_dialog(session.app, session.frame, "Git")
                    close_btn = (
                        find_first(cfg_dlg, role="button", name="Close", max_depth=8)
                        or find_first(cfg_dlg, role="button", name="Cancel", max_depth=8)
                    )
                    self.assertIsNotNone(close_btn, "Config & Aliases dialog missing Close/Cancel")
                    invoke_action(close_btn)
                    _wait_dialog_gone(session.app, session.frame, _safe_node_name(cfg_dlg))
                finally:
                    _finish_helper(h_cfg)

                # 2. Clean Preview... (dry-run only, never deletes)
                clean_act = find_first(vcs_menu, role="menu item", name="Clean Preview...", max_depth=4)
                self.assertIsNotNone(clean_act)
                invoke_action(clean_act)
                time.sleep(0.3)

                # 3. Run Garbage Collection / Fsck (confirm dialog -> Yes)
                h_gc = _trigger_vcs_menu_subprocess(session.pid, "Run Garbage Collection / Fsck")
                try:
                    gc_dlg = _wait_dialog(session.app, session.frame, "Garbage Collection")
                    yes_btn = find_first(gc_dlg, role="button", name="Yes", max_depth=6)
                    self.assertIsNotNone(yes_btn, "GC/Fsck confirmation missing Yes button")
                    invoke_action(yes_btn)
                    _wait_dialog_gone(session.app, session.frame, "Garbage Collection")
                finally:
                    _finish_helper(h_gc)
                time.sleep(0.3)

                # 4. Stash Changes... -> OK, then Pop Stash
                h_stash = _trigger_vcs_menu_subprocess(session.pid, "Stash Changes...")
                try:
                    stash_dlg = _wait_dialog(session.app, session.frame, "Stash Changes")
                    msg_edit = find_first(stash_dlg, role="text", max_depth=6)
                    ok_btn = find_first(stash_dlg, role="button", name="OK", max_depth=6)
                    self.assertIsNotNone(msg_edit)
                    self.assertIsNotNone(ok_btn)
                    set_text(msg_edit, "e2e temp stash")
                    invoke_action(ok_btn)
                    _wait_dialog_gone(session.app, session.frame, "Stash Changes")
                finally:
                    _finish_helper(h_stash)
                time.sleep(0.4)

                pop_act = find_first(vcs_menu, role="menu item", name="Pop Stash", max_depth=4)
                self.assertIsNotNone(pop_act)
                invoke_action(pop_act)
                time.sleep(0.4)

                # 5. Add Note... (focuses Notes tab editor cleanly)
                note_act = find_first(vcs_menu, role="menu item", name="Add Note...", max_depth=4)
                self.assertIsNotNone(note_act)
                invoke_action(note_act)
                time.sleep(0.25)

                # 6. Plumbing Inspector / Run Git Command... (run rev-parse --short HEAD)
                plumb_act = find_first(
                    vcs_menu, role="menu item", name="Plumbing Inspector / Run Git Command...", max_depth=4
                )
                self.assertIsNotNone(plumb_act)
                invoke_action(plumb_act)
                plumb_dlg = _wait_dialog(session.app, session.frame, "Git Plumbing Inspector")
                cmd_edit = find_first(
                    plumb_dlg, role="text", name="Git command arguments (no shell)", max_depth=8
                )
                run_btn = find_first(
                    plumb_dlg,
                    role="button",
                    name="Run Git command directly via argument array",
                    max_depth=8,
                )
                self.assertIsNotNone(cmd_edit, "Plumbing dialog missing command input")
                self.assertIsNotNone(run_btn, "Plumbing dialog missing Run button")
                set_text(cmd_edit, "rev-parse --short HEAD")
                invoke_action(run_btn)
                wait_for(
                    lambda: verify_plumbing_output(plumb_dlg, info["head_short"]),
                    timeout=6.0,
                    interval=0.15,
                    description=f"Plumbing output containing HEAD {info['head_short']}",
                )
                close_plumb = find_first(plumb_dlg, role="button", name="Close", max_depth=6)
                self.assertIsNotNone(close_plumb)
                invoke_action(close_plumb)
                _wait_dialog_gone(session.app, session.frame, "Git Plumbing Inspector")

    def test_03_changes_refresh_preserves_selection_and_staged_diff(self) -> None:
        """Verify Prompt 619: Changes keeps non-zero filePath selection and diff preview across Refresh."""
        with tempfile.TemporaryDirectory(prefix="gridlock-git-refresh-") as tmp:
            info = create_temp_git_repo(tmp)
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=info["repo_dir"],
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                assert session.pid is not None
                wid = _find_x11_window_id(session.pid)
                if wid:
                    _resize_x11_window(wid, 1920, 1080)
                    time.sleep(0.3)

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                vcs_menu = find_first(mb, role="menu item", name="VCS", max_depth=2)
                open_changes = find_first(vcs_menu, role="menu item", name="Open Changes & Hunks", max_depth=4)
                self.assertIsNotNone(open_changes)
                invoke_action(open_changes)

                changes_tab = _select_git_tab(session.frame, "Changes")
                files_tbl = wait_for(
                    lambda: find_first(changes_tab, name="Git changed files table", max_depth=14),
                    timeout=6.0,
                    description="Git changed files table",
                )
                wait_for(
                    lambda: files_tbl.queryTable().nRows >= 3,
                    timeout=6.0,
                    description="Git changed files table populated with >= 3 rows",
                )

                refresh_btn = find_first(changes_tab, name="Refresh Git working tree status", max_depth=14)
                unstaged_btn = find_first(changes_tab, name="Show unstaged working tree diff", max_depth=14)
                staged_btn = find_first(changes_tab, name="Show staged index diff", max_depth=14)
                diff_preview = find_first(changes_tab, role="text", name="Diff hunk preview", max_depth=14)
                self.assertIsNotNone(refresh_btn)
                self.assertIsNotNone(unstaged_btn)
                self.assertIsNotNone(staged_btn)
                self.assertIsNotNone(diff_preview)

                # 1. Select non-zero modified row (multi_hunk.c) -> verify unstaged diff -> Refresh -> verify preserved
                row_idx = _click_changes_row(files_tbl, "multi_hunk.c")
                self.assertGreaterEqual(row_idx, 1, f"Expected non-zero row for multi_hunk.c, got row {row_idx}")
                invoke_action(unstaged_btn, "Press")
                wait_for(
                    lambda: "a + 101" in _read_text_node(diff_preview),
                    timeout=6.0,
                    description="Unstaged diff preview for multi_hunk.c",
                )
                before_path = _get_selected_changes_filepath(files_tbl)
                self.assertIn("multi_hunk.c", before_path)

                invoke_action(refresh_btn)
                time.sleep(0.7)
                after_path = _get_selected_changes_filepath(files_tbl)
                after_diff = wait_for(
                    lambda: txt if "a + 101" in (txt := _read_text_node(diff_preview)) else None,
                    timeout=6.0,
                    description="Unstaged diff preserved after Refresh",
                )
                verify_refresh_preserves_selection_and_diff(before_path, after_path, after_diff, "a + 101")

                # 2. Select staged_sample.c -> switch to Staged Diff -> Refresh -> verify selection + staged diff kept
                _click_changes_row(files_tbl, "staged_sample.c")
                invoke_action(staged_btn, "Press")
                wait_for(
                    lambda: "return 777;" in _read_text_node(diff_preview),
                    timeout=6.0,
                    description="Staged diff preview for staged_sample.c",
                )
                staged_before = _get_selected_changes_filepath(files_tbl)
                self.assertIn("staged_sample.c", staged_before)

                invoke_action(refresh_btn)
                time.sleep(0.7)
                staged_after = _get_selected_changes_filepath(files_tbl)
                staged_diff_after = wait_for(
                    lambda: txt if "return 777;" in (txt := _read_text_node(diff_preview)) else None,
                    timeout=6.0,
                    description="Staged diff preserved after Refresh",
                )
                verify_refresh_preserves_selection_and_diff(
                    staged_before, staged_after, staged_diff_after, "return 777;"
                )

    def test_04_docked_layout_overlap_and_clipping_matrix(self) -> None:
        """Audit docked Git split tabs at 1920x1080 and 1280x720 for overlap, clipping, and squished panes."""
        resolutions: tuple[tuple[int, int], ...] = ((1920, 1080), (1280, 720))
        artifacts_root = Path(
            os.environ.get("GRIDLOCK_ARTIFACTS_DIR", str(REPO_ROOT / "qa_results" / "artifacts"))
        )
        run_art_dir = artifacts_root / f"git_dock_layout_{int(time.time())}"
        run_art_dir.mkdir(parents=True, exist_ok=True)
        tools = detect_capture_and_ocr_tools()

        # Primary panes to check for multi-row usability when docked
        primary_pane_specs: dict[str, tuple[tuple[str, int], ...]] = {
            "Changes": (("Git changed files table", 48), ("Diff hunk preview", 48)),
            "Stashes": (("Git stashes table", 48),),
            "Graph": (("Multi-lane Git commit graph table", 60), ("Commit unified diff viewer", 48)),
            "Reflog": (("Git reflog table", 48),),
            "Bisect": (("Git bisect log and output", 48),),
            "Branches": (("Git branches table", 48),),
            "Worktrees": (("Git worktrees table", 48),),
            "Notes": (("Git note message editor", 48),),
        }

        with tempfile.TemporaryDirectory(prefix="gridlock-git-layout-") as tmp:
            info = create_temp_git_repo(tmp)
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=info["repo_dir"],
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=run_art_dir,
            ) as session:
                assert session.pid is not None
                wid = _find_x11_window_id(session.pid)
                init_ext = session.frame.queryComponent().getExtents(0)
                init_size = (int(init_ext.width), int(init_ext.height))

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                vcs_menu = find_first(mb, role="menu item", name="VCS", max_depth=2)
                invoke_action(find_first(vcs_menu, role="menu item", name="Open Git Dock", max_depth=4))
                tab_list = _find_git_tab_list(session.frame)
                tab_names = [_safe_node_name(t).strip() for t in find_all(tab_list, role="page tab", max_depth=2)]

                matrix_rows: list[dict[str, Any]] = []
                detailed_records: list[dict[str, Any]] = []
                failures: list[str] = []

                try:
                    for target_w, target_h in resolutions:
                        res_label = f"{target_w}x{target_h}"
                        if wid:
                            _resize_x11_window(wid, target_w, target_h)
                            time.sleep(0.45)

                        for tab_name in tab_names:
                            tab_panel = _select_git_tab(session.frame, tab_name)
                            panel_rect, controls = collect_showing_panel_controls(tab_panel, max_depth=16)

                            panes_data: list[dict[str, Any]] = []
                            for pane_name, min_h in primary_pane_specs.get(tab_name, ()):
                                node = find_first(tab_panel, name=pane_name, max_depth=16)
                                if node is None:
                                    panes_data.append(
                                        {
                                            "name": pane_name,
                                            "rect": (0, 0, 0, 0),
                                            "visible": False,
                                            "showing": False,
                                            "min_height": min_h,
                                        }
                                    )
                                else:
                                    st = get_state_names(node)
                                    ext = node.queryComponent().getExtents(0)
                                    panes_data.append(
                                        {
                                            "name": pane_name,
                                            "rect": (int(ext.x), int(ext.y), int(ext.width), int(ext.height)),
                                            "visible": "visible" in st,
                                            "showing": "showing" in st,
                                            "min_height": min_h,
                                        }
                                    )

                            audit = audit_active_tab_layout(
                                panel_rect,
                                controls,
                                primary_panes=panes_data,
                                overlap_tolerance_px=2,
                                min_width=12,
                                min_height=14,
                                clip_tolerance_px=2,
                            )

                            pane_summary = ", ".join(
                                f"{p['name']}={p['rect'][3]}px({p['status']})" for p in audit["primary_panes"]
                            ) or "-"
                            row = {
                                "resolution": res_label,
                                "tab": tab_name,
                                "overlaps": len(audit["overlaps"]),
                                "clipped": len(audit["clipped"]),
                                "primary_pane_heights": pane_summary,
                                "status": audit["status"],
                            }
                            matrix_rows.append(row)

                            screenshot_path = None
                            if audit["status"] != "OK":
                                slug = re.sub(r"[^a-z0-9]+", "_", f"{res_label}_{tab_name}".lower()).strip("_")
                                png = run_art_dir / f"fail_{slug}.png"
                                ok_cap, _ = _capture_window_screenshot(
                                    png,
                                    wid=wid,
                                    tools=tools,
                                )
                                if ok_cap:
                                    screenshot_path = str(png)
                                failures.append(
                                    f"[{res_label} | {tab_name}] status={audit['status']} "
                                    f"overlaps={audit['overlaps'][:3]} clipped={audit['clipped'][:3]} "
                                    f"panes={audit['primary_panes']} screenshot={screenshot_path}"
                                )

                            detailed_records.append(
                                {
                                    **row,
                                    "audit": audit,
                                    "screenshot": screenshot_path,
                                }
                            )
                finally:
                    if wid and init_size[0] > 0 and init_size[1] > 0:
                        _resize_x11_window(wid, init_size[0], init_size[1])

                matrix_path = run_art_dir / "git_dock_layout_matrix.json"
                matrix_path.write_text(
                    json.dumps(
                        {
                            "artifact_path": str(matrix_path),
                            "rows": matrix_rows,
                            "details": detailed_records,
                        },
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                print(f"\nGit Dock Layout Matrix ({matrix_path}):\n" + format_git_layout_matrix_table(matrix_rows))

                self.assertEqual(
                    failures,
                    [],
                    "Docked Git layout audit detected overlap/clipping/squished regressions:\n"
                    + "\n".join(failures),
                )


if __name__ == "__main__":
    unittest.main()
