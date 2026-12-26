"""Helper utilities for e2e/vcs/test_gui_git_workflows.py."""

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
)
from e2e.vcs.test_gui_git_vcs import (  # noqa: E402
    _read_text_node,
    _wait_dialog,
    _wait_dialog_gone,
)


DIALOG_ROLES: tuple[str, ...] = ("dialog", "alert", "frame", "window")

INITIAL_APP_C = (
    "#include <stdio.h>\n"
    "\n"
    "int alpha_compute(int x) {\n"
    "    return x + 1;\n"
    "}\n"
    "\n"
    "int beta_compute(int y) {\n"
    "    return y * 2;\n"
    "}\n"
    "\n"
    "int main(void) {\n"
    "    printf(\"%d\\n\", alpha_compute(2) + beta_compute(3));\n"
    "    return 0;\n"
    "}\n"
)


def _run_git(
    repo: Path,
    args: Sequence[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "GIT_PAGER": "cat", "CI": "true"}
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        shell=False,
        check=check,
    )


def create_disposable_git_repo(tmp_dir: str | Path) -> dict[str, Any]:
    """Initialize a clean disposable Git repo on branch 'main' with
    user.name/email and initial commit.
    """
    root = Path(tmp_dir).resolve()
    repo = root / "disposable_repo"
    repo.mkdir(parents=True, exist_ok=True)

    _run_git(repo, ["init", "-b", "main"])
    _run_git(repo, ["config", "user.name", "GridLock E2E"])
    _run_git(repo, ["config", "user.email", "e2e@example.invalid"])

    tracked = repo / "app.c"
    tracked.write_text(INITIAL_APP_C, encoding="utf-8")
    _run_git(repo, ["add", "app.c"])
    _run_git(repo, ["commit", "-m", "Initial commit"])
    head_short = _run_git(repo, ["rev-parse", "--short", "HEAD"]).stdout.strip()

    return {
        "root": root,
        "repo_dir": repo,
        "branch": "main",
        "tracked_file": tracked,
        "head_short": head_short,
    }


def create_merge_conflict_repo(tmp_dir: str | Path) -> dict[str, Any]:
    """Seed a deterministic 2-branch Git merge conflict inside a disposable temp
    repository.
    """
    info = create_disposable_git_repo(tmp_dir)
    repo = Path(info["repo_dir"])
    conflict_file = repo / "conflict.c"
    conflict_file.write_text("int mode(void) { return 0; }\n", encoding="utf-8")
    _run_git(repo, ["add", "conflict.c"])
    _run_git(repo, ["commit", "-m", "Add base conflict.c"])

    # Create diverging branch
    _run_git(repo, ["checkout", "-b", "feature-conflict"])
    conflict_file.write_text("int mode(void) { return 200; }\n", encoding="utf-8")
    _run_git(repo, ["add", "conflict.c"])
    _run_git(repo, ["commit", "-m", "Feature mode 200"])

    # Diverging commit on main
    _run_git(repo, ["checkout", "main"])
    conflict_file.write_text("int mode(void) { return 100; }\n", encoding="utf-8")
    _run_git(repo, ["add", "conflict.c"])
    _run_git(repo, ["commit", "-m", "Main mode 100"])

    # Trigger merge conflict (expected non-zero exit code 1)
    merge_res = _run_git(repo, ["merge", "feature-conflict"], check=False)
    if merge_res.returncode == 0:
        raise RuntimeError("Expected deterministic merge conflict, but git merge succeeded cleanly")

    info["conflict_file"] = conflict_file
    info["incoming_branch"] = "feature-conflict"
    return info


def create_corrupt_git_dir(tmp_dir: str | Path) -> Path:
    """Create a disposable directory with an invalid/corrupted .git/HEAD file."""
    root = Path(tmp_dir).resolve()
    corrupt = root / "corrupt_git_repo"
    git_dir = corrupt / ".git"
    git_dir.mkdir(parents=True, exist_ok=True)
    (git_dir / "HEAD").write_text("CORRUPT_NOT_A_VALID_REF_!!!\n", encoding="utf-8")
    (corrupt / "notes.txt").write_text("plain file in corrupt repo\n", encoding="utf-8")
    return corrupt


def format_git_workflow_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for Git/VCS workflow checks."""
    cols = ("workflow", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _trigger_vcs_nonmodal(frame: Any, item_name: str) -> None:
    mb = find_first(frame, role="menu bar", max_depth=3)
    vcs = find_first(mb, role="menu item", name="VCS", max_depth=2) if mb else None
    item = find_first(vcs, role="menu item", name=item_name, max_depth=4) if vcs else None
    if item is None:
        raise AssertionError(f"VCS menu item {item_name!r} not found")
    invoke_action(item)


def _trigger_button_subprocess(
    target_pid: int,
    button_name: str,
) -> subprocess.Popen[str]:
    """Invoke a modal-launching push button across GridLock windows (main +
    floated docks) from a helper subprocess.
    """
    snippet = (
        "import sys, pyatspi; "
        "from e2e.pyatspi_smoke import _poll_gridlock_app; "
        "from e2e.common.pyatspi_harness import find_first, invoke_action; "
        "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1])); "
        "btn = find_first(app, role='button', name=sys.argv[2], max_depth=18); "
        "assert btn is not None, f'button not found: {sys.argv[2]}'; "
        "invoke_action(btn)"
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), button_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
    )


def _activate_floating_pane_window(pid: int, pane_title: str) -> None:
    """Best-effort X11 window raise for a popped-out Git pane window."""
    xdotool = shutil.which("xdotool")
    if not xdotool:
        return
    try:
        res = subprocess.run(
            [xdotool, "search", "--pid", str(pid), "--name", pane_title],
            capture_output=True,
            text=True,
            shell=False,
            check=False,
            timeout=5,
        )
        wids = [w.strip() for w in res.stdout.splitlines() if w.strip()]
        if wids:
            subprocess.run(
                [xdotool, "windowactivate", "--sync", wids[-1]],
                capture_output=True,
                shell=False,
                check=False,
                timeout=5,
            )
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass


def _pop_out_git_dock(
    session: GridLockSession,
    pane_title: str = "Git Changes",
) -> Any:
    """Pop out the active split Git pane into a full-height window so tables are
    not clipped.
    """
    expected_name = f"Pop Out {pane_title}"
    pop_btn = wait_for(
        lambda: (
            find_first(session.frame, role="button", name=expected_name, max_depth=16)
            or find_first(
                session.frame,
                role="button",
                name_regex=r"^Pop Out (?:Git |Commit )",
                max_depth=16,
            )
        ),
        timeout=4.0,
        interval=0.1,
        description=f"'{expected_name}' button",
    )
    if pop_btn is not None and is_enabled(pop_btn):
        try:
            invoke_action(pop_btn, "Press")
        except LookupError:
            invoke_action(pop_btn)
        # Qt6 DetachablePaneHost floating QWidget windows expose AT-SPI2 role
        # 'filler' or 'window'/'frame'.
        floating = wait_for(
            lambda: next(
                (
                    w
                    for w in _safe_children(session.app)
                    if w != session.frame and pane_title.lower() in _safe_node_name(w).lower()
                ),
                None,
            ),
            timeout=4.0,
            interval=0.1,
            description=f"floating Git pane window '{pane_title}'",
        )
        if session.pid is not None:
            _activate_floating_pane_window(session.pid, pane_title)
        return floating
    return session.app


def _find_table_by_header(
    container: Any,
    header_name: str,
    *,
    max_depth: int = 20,
) -> Any | None:
    """Locate a QTableWidget/table node by accessible name or table column header
    text.
    """
    for tbl in find_all(container, role="table", max_depth=max_depth):
        if _safe_node_name(tbl).strip() == header_name:
            return tbl
        for role_name in ("table column header", "column header"):
            if find_first(tbl, role=role_name, name=header_name, max_depth=3) is not None:
                return tbl
    return None


def _select_table_row_containing(
    container: Any,
    token: str,
    *,
    table_header: str | None = None,
    exact: bool = False,
    max_depth: int = 20,
) -> Any:
    """Select the first table row containing token inside the targeted table."""
    def _find_target_and_row() -> tuple[Any, Any, int] | None:
        scope = _find_table_by_header(container, table_header, max_depth=max_depth) if table_header else container
        if scope is None:
            return None
        # Prefer AT-SPI2 Table interface so we know exact (row, col)
        # coordinates.
        try:
            ti = scope.queryTable()
            n_rows = int(ti.nRows)
            n_cols = int(ti.nColumns)
            for r in range(n_rows):
                for c in range(n_cols):
                    cell = ti.getAccessibleAt(r, c)
                    if cell is None:
                        continue
                    nm = _safe_node_name(cell).strip()
                    txt = _read_text_node(cell, max_chars=256).strip()
                    matched = (
                        (nm == token or txt == token)
                        if exact
                        else (token in nm or token in txt)
                    )
                    if matched:
                        return scope, cell, r
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
        for cell in find_all(scope, role="table cell", max_depth=max_depth):
            nm = _safe_node_name(cell).strip()
            txt = _read_text_node(cell, max_chars=256).strip()
            matched = (nm == token or txt == token) if exact else (token in nm or token in txt)
            if matched:
                return scope, cell, -1
        return None

    scope, cell, row_idx = wait_for(
        _find_target_and_row,
        timeout=6.0,
        interval=0.15,
        description=f"table row matching {token!r} (table={table_header or 'any'})",
    )

    if row_idx >= 0:
        try:
            ti = scope.queryTable()
            for sel_r in list(ti.getSelectedRows()):
                ti.removeRowSelection(sel_r)
            ti.addRowSelection(row_idx)
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    try:
        tbl = cell.parent
        sel = tbl.querySelection() if tbl is not None else None
        idx = cell.getIndexInParent()
        if sel is not None and idx >= 0:
            sel.selectChild(idx)
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass

    # Click column 0 of the matched row, clamped inside the table's visible
    # bounds, so Qt emits cellClicked & currentRow.
    xdotool = shutil.which("xdotool")
    if xdotool:
        try:
            tbl_ext = scope.queryComponent().getExtents(0)
            row_cell = scope.queryTable().getAccessibleAt(row_idx, 0) if row_idx >= 0 else cell
            cext = (row_cell or cell).queryComponent().getExtents(0)
            if tbl_ext.width > 0 and cext.height > 0:
                cx = int(tbl_ext.x + min(25, max(5, tbl_ext.width // 4)))
                cy = int(cext.y + cext.height // 2)
                subprocess.run([xdotool, "mousemove", str(cx), str(cy), "click", "1"], check=False, timeout=5)
        except (OSError, subprocess.SubprocessError):
            # Best-effort process cleanup; ignore exit/timeout race.
            pass
    time.sleep(0.25)
    return cell


def _find_visible_dialog(
    app: Any,
    main_frame: Any,
    title_regex: str,
) -> Any | None:
    pat = re.compile(title_regex, re.IGNORECASE)
    for w in _safe_children(app):
        if w == main_frame:
            continue
        if _safe_node_role(w).lower() in DIALOG_ROLES and pat.search(_safe_node_name(w)):
            return w
    return None


def _run_plumbing_command(session: GridLockSession, git_args: str) -> str:
    """Execute a Git command through GridLock's VCS -> Plumbing Inspector dialog
    and return output.
    """
    _trigger_vcs_nonmodal(session.frame, "Plumbing Inspector / Run Git Command...")
    dlg = _wait_dialog(session.app, session.frame, "Git Plumbing Inspector", timeout=6.0)
    try:
        cmd_edit = find_first(dlg, role="text", name="Git command arguments (no shell)", max_depth=8)
        run_btn = find_first(
            dlg, role="button", name="Run Git command directly via argument array", max_depth=8
        )
        assert cmd_edit is not None and run_btn is not None
        set_text(cmd_edit, git_args)
        invoke_action(run_btn)
        time.sleep(0.5)
        outputs = [_read_text_node(t) for t in find_all(dlg, role="text", max_depth=8)]
        return "\n".join(o for o in outputs if o)
    finally:
        close_btn = find_first(dlg, role="button", name="Close", max_depth=6)
        if close_btn is not None:
            invoke_action(close_btn)
            _wait_dialog_gone(session.app, session.frame, "Git Plumbing Inspector", timeout=5.0)
