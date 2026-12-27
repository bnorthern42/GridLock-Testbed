"""Helper utilities and disposable Git repository fixtures for
``e2e/vcs/test_gui_git_advanced.py``.
"""

from __future__ import annotations

import os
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
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _find_visible_dialogs,
    _finish_helper,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
)
from e2e.vcs.git_workflows_helpers import _run_git  # noqa: E402


MULTI_HUNK_GUTTER_C: str = """#include <stdio.h>

static int alpha_scale(int x) {
    int base = x + 1;
    return base * 2;
}

static int filler_one(int v) { return v + 10; }
static int filler_two(int v) { return v + 20; }
static int filler_three(int v) { return v + 30; }
static int filler_four(int v) { return v + 40; }
static int filler_five(int v) { return v + 50; }
static int filler_six(int v) { return v + 60; }
static int filler_seven(int v) { return v + 70; }
static int filler_eight(int v) { return v + 80; }
static int filler_nine(int v) { return v + 90; }
static int filler_ten(int v) { return v + 100; }

static int beta_offset(int y) {
    int delta = y + 3;
    return delta - 1;
}

int main(void) {
    printf("GRIDLOCK_GREP_TOKEN_121 %d\\n", alpha_scale(2) + beta_offset(3));
    return 0;
}
"""


def create_git_repo_with_bare_remote(base_dir: str | Path) -> dict[str, Any]:
    """Create a disposable 4-commit Git repo paired with a local bare remote.

    Args:
        base_dir: Temporary parent directory where ``origin.git`` and ``repo``
            will be created.

    Returns:
        Dictionary containing ``repo_dir``, ``bare_remote``, ``app_file``,
        ``notes_file``, and commit SHAs ``c1``..``c4``.
    """
    root = Path(base_dir).resolve()
    bare = root / "origin.git"
    repo = root / "repo"
    bare.mkdir(parents=True, exist_ok=True)
    repo.mkdir(parents=True, exist_ok=True)

    _run_git(bare, ["init", "--bare", "-b", "main"])
    _run_git(repo, ["init", "-b", "main"])
    _run_git(repo, ["config", "user.name", "GridLock QA"])
    _run_git(repo, ["config", "user.email", "qa@gridlock.local"])
    _run_git(repo, ["config", "commit.gpgsign", "false"])

    app_file = repo / "app.c"
    notes_file = repo / "README.txt"

    app_file.write_text(MULTI_HUNK_GUTTER_C, encoding="utf-8")
    _run_git(repo, ["add", "app.c"])
    _run_git(repo, ["commit", "-m", "init: good baseline alpha"])
    c1 = _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()

    notes_file.write_text("step2 good\n", encoding="utf-8")
    _run_git(repo, ["add", "README.txt"])
    _run_git(repo, ["commit", "-m", "feat: good helper step two"])
    c2 = _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()

    notes_file.write_text("step2 good\nstep3 regression BAD_TOKEN_121\n", encoding="utf-8")
    _run_git(repo, ["add", "README.txt"])
    _run_git(repo, ["commit", "-m", "fix: bisect target regression step three"])
    c3 = _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()

    notes_file.write_text(
        "step2 good\nstep3 regression BAD_TOKEN_121\nstep4 docs UNIQUE_GRAPH_SEARCH_121\n",
        encoding="utf-8",
    )
    _run_git(repo, ["add", "README.txt"])
    _run_git(repo, ["commit", "-m", "docs: UNIQUE_GRAPH_SEARCH_121 summary"])
    c4 = _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()

    _run_git(repo, ["remote", "add", "origin", str(bare)])
    _run_git(repo, ["push", "-u", "origin", "main"])

    return {
        "repo_dir": repo,
        "bare_remote": bare,
        "app_file": app_file,
        "notes_file": notes_file,
        "c1": c1,
        "c2": c2,
        "c3": c3,
        "c4": c4,
    }


def verify_signoff_trailer(commit_body: str, author_name: str = "GridLock QA") -> bool:
    """Return True when ``commit_body`` contains a valid Signed-off-by trailer.

    Args:
        commit_body: Full commit message body (e.g., from ``git log -1 --pretty=%B``).
        author_name: Expected author display name inside the trailer.

    Returns:
        True if a ``Signed-off-by: <author_name>`` line is present.
    """
    needle = f"signed-off-by: {author_name}".lower()
    return any(line.strip().lower().startswith(needle) for line in str(commit_body or "").splitlines())


def verify_notes_list_contains(notes_list_stdout: str, commit_sha: str) -> bool:
    """Return True if ``git notes list`` output references ``commit_sha``.

    Args:
        notes_list_stdout: Raw stdout of ``git notes list``.
        commit_sha: Full or prefix commit hash expected as the annotated object.

    Returns:
        True if any ``<note_blob> <target_sha>`` line targets ``commit_sha``.
    """
    target = str(commit_sha or "").strip().lower()
    if not target:
        return False
    for line in str(notes_list_stdout or "").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1].lower().startswith(target):
            return True
    return False


def verify_patch_files_generated(patch_dir: str | Path) -> list[Path]:
    """Return sorted ``*.patch`` files created by ``git format-patch`` in ``patch_dir``.

    Args:
        patch_dir: Output directory passed to ``git format-patch``.

    Returns:
        Sorted list of non-empty ``.patch`` paths.

    Raises:
        AssertionError: If no non-empty ``.patch`` files exist in ``patch_dir``.
    """
    root = Path(patch_dir)
    patches = sorted(p for p in root.glob("*.patch") if p.is_file() and p.stat().st_size > 0)
    if not patches:
        raise AssertionError(f"Expected >= 1 non-empty .patch file in {root}")
    return patches


def parse_git_grep_output(output_text: str, token: str) -> list[str]:
    """Extract lines from Git inspection output matching ``token``.

    Args:
        output_text: Text from ``Git workflow inspection output``.
        token: Substring token expected in grep match lines.

    Returns:
        Matching non-empty stripped lines.
    """
    needle = str(token or "")
    if not needle:
        return []
    return [ln.strip() for ln in str(output_text or "").splitlines() if needle in ln]


def format_git_advanced_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Format an aligned summary table of advanced Git/VCS workflow checks."""
    cols = ("workflow", "details", "status")
    widths = {
        c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c)
        for c in cols
    }
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    body = [" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols) for r in rows]
    return "\n".join([header, sep, *body])


def _trigger_menu_btn_action(
    parent_node: Any,
    btn_name: str,
    down_steps: int,
    *,
    target_pid: int,
) -> None:
    """Open a QPushButton menu control via xdotool and choose its N-th item.

    Qt6 exposes ``QPushButton::setMenu`` as ``push button menu`` without AT-SPI2
    child menu items, so clicking the button and sending Down x ``down_steps`` +
    Return reliably activates both modal and non-modal actions without blocking
    AT-SPI2 D-Bus calls.
    """
    btn = find_first(parent_node, name=btn_name, max_depth=18)
    if btn is None:
        raise AssertionError(f"Menu button {btn_name!r} not found")
    ext = btn.queryComponent().getExtents(0)
    cx = int(ext.x) + max(4, int(ext.width) // 2)
    cy = int(ext.y) + max(4, int(ext.height) // 2)
    base_wids = set(_x11_visible_wids(target_pid))
    subprocess.run(
        ["xdotool", "mousemove", str(cx), str(cy), "click", "1"],
        shell=False,
        check=False,
    )
    wait_for(
        lambda: any(w not in base_wids for w in _x11_visible_wids(target_pid)),
        timeout=3.0,
        interval=0.05,
        description=f"QPushButton menu popup for {btn_name!r}",
    )
    time.sleep(0.1)
    for _ in range(down_steps):
        subprocess.run(["xdotool", "key", "Down"], shell=False, check=False)
        time.sleep(0.06)
    subprocess.run(["xdotool", "key", "Return"], shell=False, check=False)
    time.sleep(0.15)


def _complete_qt_dir_or_save_dialog(
    session: GridLockSession,
    target_path: Path,
    dlg: Any,
    *,
    button_names: Sequence[str] = ("Save", "Choose", "Open"),
) -> None:
    """Fill ``target_path`` into a Qt QFileDialog (Save or ExistingDirectory) and accept."""
    edits = [e for e in find_all(dlg, role="text", max_depth=8) if is_enabled(e)]
    if not edits:
        raise AssertionError("QFileDialog missing enabled path text input")
    fname_edit = next((e for e in edits if "focused" in get_state_names(e)), edits[0])
    set_text(fname_edit, str(target_path))

    def _find_accept() -> Any | None:
        for nm in button_names:
            btn = find_first(dlg, role="button", name=nm, max_depth=8)
            if btn is not None and is_enabled(btn):
                return btn
        return None

    accept_btn = wait_for(
        _find_accept,
        timeout=4.0,
        interval=0.05,
        description=f"enabled accept button {button_names!r} in QFileDialog",
    )
    dlg_title = _safe_node_name(dlg)
    invoke_action(accept_btn, "Press")
    wait_for(
        lambda: all(
            _safe_node_name(d) != dlg_title for d in _find_visible_dialogs(session.app, session.frame)
        ),
        timeout=6.0,
        interval=0.1,
        description=f"QFileDialog '{dlg_title}' closed",
    )


def _x11_visible_wids(pid: int) -> list[str]:
    proc = subprocess.run(
        ["xdotool", "search", "--onlyvisible", "--pid", str(pid)],
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )
    return [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip().isdigit()]


def _right_click_node_and_choose_menu_item(
    pid: int,
    node: Any,
    *,
    down_steps: int,
    submenu_right_down: int | None = None,
) -> None:
    """Right-click ``node`` via xdotool and activate a popup menu entry by arrows."""
    ext = node.queryComponent().getExtents(0)
    cx = int(ext.x) + max(8, min(60, int(ext.width) // 3))
    cy = int(ext.y) + max(4, int(ext.height) // 2)
    base_wids = set(_x11_visible_wids(pid))
    subprocess.run(
        ["xdotool", "mousemove", str(cx), str(cy), "click", "3"],
        shell=False,
        check=False,
    )
    wait_for(
        lambda: any(w not in base_wids for w in _x11_visible_wids(pid)),
        timeout=3.0,
        interval=0.05,
        description="context menu X11 popup opened",
    )
    time.sleep(0.1)
    for _ in range(down_steps):
        subprocess.run(["xdotool", "key", "Down"], shell=False, check=False)
        time.sleep(0.06)
    if submenu_right_down is not None:
        subprocess.run(["xdotool", "key", "Right"], shell=False, check=False)
        time.sleep(0.15)
        for _ in range(submenu_right_down):
            subprocess.run(["xdotool", "key", "Down"], shell=False, check=False)
            time.sleep(0.06)
    subprocess.run(["xdotool", "key", "Return"], shell=False, check=False)
    time.sleep(0.2)


def _close_dialog_cleanly(
    session: GridLockSession,
    dlg: Any,
    helper: subprocess.Popen[str] | None = None,
) -> None:
    """Dismiss ``dlg`` via Close/Cancel and reap optional trigger subprocess."""
    title = _safe_node_name(dlg)
    btn = find_first(dlg, role="button", name="Close", max_depth=8) or find_first(
        dlg, role="button", name="Cancel", max_depth=8
    )
    if btn is not None:
        invoke_action(btn, "Press")
    wait_for(
        lambda: all(
            _safe_node_name(d) != title for d in _find_visible_dialogs(session.app, session.frame)
        ),
        timeout=5.0,
        interval=0.1,
        description=f"dialog '{title}' closed",
    )
    if helper is not None:
        _finish_helper(helper)
