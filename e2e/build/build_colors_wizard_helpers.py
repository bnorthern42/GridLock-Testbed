"""Shared AT-SPI2 interaction helpers for Build/GDB color Preferences (Prompt 721)
and redesigned 3-step New Project wizard navigation (Prompt 722).
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from e2e.chrome.test_gui_all_dialogs import (
    _finish_helper,
    _trigger_menu_subprocess,
)
from e2e.common.pyatspi_harness import (
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.debugger.hpc_tools_helpers import (
    _find_visible_dialogs,
    _is_showing,
)
from e2e.profiler.docs_reference_helpers import activate_combo_exact_item
from e2e.pyatspi_smoke import (
    _safe_children,
    _safe_node_name,
    _safe_node_role,
)


def click_prefs_category(dlg: Any, label: str) -> None:
    """Click a Preferences sidebar category cell by exact case-insensitive label.

    Args:
        dlg: AT-SPI2 Preferences dialog accessible node.
        label: Category label (e.g. `"Appearance"`, `"Debugger"`).
    """
    import pyatspi  # type: ignore[import-not-found]

    tree = wait_for(
        lambda: find_first(dlg, role="tree", name="Preferences categories", max_depth=6),
        timeout=5.0,
        interval=0.1,
        description="Preferences categories tree",
    )
    cell = wait_for(
        lambda: next(
            (
                c
                for c in find_all(tree, role="table cell", max_depth=5)
                if _safe_node_name(c).strip().lower() == label.lower()
            ),
            None,
        ),
        timeout=5.0,
        interval=0.1,
        description=f"Preferences category {label!r}",
    )
    cbb = cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    tbb = tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    cx = max(24, int(cbb.x + min(48, max(12, cbb.width // 2))))
    cy = max(24, int(max(tbb.y + 8, cbb.y + cbb.height // 2)))
    if shutil.which("xdotool"):
        subprocess.run(
            ["xdotool", "mousemove", str(cx), str(cy), "click", "1"],
            capture_output=True,
            shell=False,
            timeout=4.0,
            check=False,
        )
    else:
        invoke_action(cell)
    time.sleep(0.25)


def _set_checkbox(chk: Any, want: bool, desc: str) -> None:
    """Ensure an AT-SPI2 checkbox matches `want`."""
    if is_checked(chk) != want:
        invoke_action(chk)
        wait_for(
            lambda: is_checked(chk) == want,
            timeout=3.0,
            interval=0.1,
            description=desc,
        )


def configure_color_prefs(
    session: GridLockSession,
    *,
    build_raw: bool | None = None,
    build_table: bool | None = None,
    gdb_output: bool | None = None,
    theme_label: str | None = None,
) -> None:
    """Open `Edit -> Preferences...`, set 721 color toggles and/or theme, click OK.

    Args:
        session: Active `GridLockSession`.
        build_raw: Desired state of `Colorize Build Raw Log`, or `None`.
        build_table: Desired state of `Colorize Build Diagnostics Table`, or `None`.
        gdb_output: Desired state of `Colorize GDB Console Output`, or `None`.
        theme_label: Optional theme combo label (e.g. `"GridLock Slate"`).
    """
    assert session.pid is not None
    before_dlgs = {id(d) for d in _find_visible_dialogs(session.app, session.frame)}
    helper = _trigger_menu_subprocess(session.pid, "Edit", "Preferences...")
    try:
        prefs = wait_for(
            lambda: next(
                (
                    d
                    for d in _find_visible_dialogs(session.app, session.frame)
                    if id(d) not in before_dlgs
                    and "preferences" in _safe_node_name(d).lower()
                ),
                None,
            ),
            timeout=8.0,
            interval=0.1,
            description="Preferences dialog opened",
        )
        if build_raw is not None or build_table is not None or theme_label is not None:
            click_prefs_category(prefs, "Appearance")
            if theme_label is not None:
                theme_combo = wait_for(
                    lambda: next(
                        (
                            c
                            for c in find_all(prefs, role="combo box", max_depth=16)
                            if any(
                                k in _safe_node_name(c).lower()
                                for k in ("slate", "daylight", "solarized", "nord", "dracula", "monokai")
                            )
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="Appearance theme combo box",
                )
                activate_combo_exact_item(theme_combo, theme_label, pid=session.pid)
            if build_raw is not None:
                raw_chk = wait_for(
                    lambda: find_first(
                        prefs, role="check box", name="Colorize Build Raw Log", max_depth=16
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="Colorize Build Raw Log checkbox",
                )
                _set_checkbox(raw_chk, build_raw, f"Colorize Build Raw Log={build_raw}")
            if build_table is not None:
                tbl_chk = wait_for(
                    lambda: find_first(
                        prefs,
                        role="check box",
                        name="Colorize Build Diagnostics Table",
                        max_depth=16,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="Colorize Build Diagnostics Table checkbox",
                )
                _set_checkbox(
                    tbl_chk, build_table, f"Colorize Build Diagnostics Table={build_table}"
                )

        if gdb_output is not None:
            click_prefs_category(prefs, "Debugger")
            gdb_chk = wait_for(
                lambda: find_first(
                    prefs, role="check box", name="Colorize GDB Console Output", max_depth=16
                ),
                timeout=5.0,
                interval=0.1,
                description="Colorize GDB Console Output checkbox",
            )
            _set_checkbox(gdb_chk, gdb_output, f"Colorize GDB Console Output={gdb_output}")

        ok_btn = find_first(prefs, role="button", name="OK", max_depth=10)
        if ok_btn is None:
            raise AssertionError("Preferences OK button not found")
        invoke_action(ok_btn, "Press")
        wait_for(
            lambda: not any(
                "preferences" in _safe_node_name(d).lower()
                for d in _find_visible_dialogs(session.app, session.frame)
            ),
            timeout=8.0,
            interval=0.1,
            description="Preferences dialog closed",
        )
    finally:
        _finish_helper(helper)


def read_build_diagnostics_table_cells(frame: Any) -> list[str]:
    """Return non-empty cell strings from the Build Diagnostics table.

    Args:
        frame: GridLock main window accessible node.

    Returns:
        List of non-empty cell strings when matching `bad.c` diagnostic rows appear.
    """
    for tbl in find_all(frame, role="table", max_depth=14):
        cells = [_safe_node_name(c).strip() for c in find_all(tbl, role="table cell", max_depth=4)]
        joined = " ".join(cells).lower()
        if "bad.c" in joined or "missing_ansi_symbol" in joined:
            return [c for c in cells if c]
    return []


def select_wizard_project_type(wiz: Any, title: str) -> None:
    """Click a Project Type entry in `Project templates list` on Step 0.

    Args:
        wiz: AT-SPI2 New Project wizard dialog node.
        title: Exact project type label (e.g. `"C / C++ Application"`).
    """
    import pyatspi  # type: ignore[import-not-found]

    tmpl_list = wait_for(
        lambda: find_first(wiz, role="list", name="Project templates list", max_depth=14),
        timeout=4.0,
        interval=0.1,
        description="Project templates list",
    )
    items = find_all(tmpl_list, role="list item", max_depth=4)
    target = next((it for it in items if _safe_node_name(it).strip() == title), None)
    if target is None:
        raise AssertionError(f"Project type {title!r} not found in wizard list")
    xdo = shutil.which("xdotool")
    if xdo:
        ibb = target.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        lbb = tmpl_list.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        if ibb.y < lbb.y or (ibb.y + ibb.height) > (lbb.y + lbb.height):
            try:
                target.queryComponent().scrollTo(pyatspi.SCROLL_ANYWHERE)
                time.sleep(0.05)
                ibb = target.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
            except Exception:
                # Best-effort scroll; proceed with clamped list viewport coordinates.
                pass
        ax = int(ibb.x + min(40, max(10, ibb.width // 2)))
        ay = int(max(lbb.y + 8, min(lbb.y + lbb.height - 8, ibb.y + ibb.height // 2)))
        subprocess.run(
            [xdo, "mousemove", str(ax), str(ay), "click", "1"],
            capture_output=True,
            shell=False,
            timeout=4.0,
            check=False,
        )
    else:
        invoke_action(target)
    wait_for(
        lambda: any(
            title in _safe_node_name(lbl)
            for lbl in find_all(wiz, role="label", max_depth=14)
        ),
        timeout=3.0,
        interval=0.1,
        description=f"Wizard selected {title!r}",
    )


def click_wizard_button(wiz: Any, name: str) -> None:
    """Click a named push button inside the New Project wizard."""
    btn = wait_for(
        lambda: find_first(wiz, role="button", name=name, max_depth=12),
        timeout=4.0,
        interval=0.1,
        description=f"Wizard button {name!r}",
    )
    invoke_action(btn)
    time.sleep(0.15)


def open_new_project_wizard(session: GridLockSession) -> tuple[Any, Any]:
    """Open `File -> New Project...` and return `(wiz_dialog, menu_helper)`."""
    assert session.pid is not None
    helper = _trigger_menu_subprocess(session.pid, "File", "New Project...")
    wiz = wait_for(
        lambda: next(
            (
                w
                for w in _safe_children(session.app)
                if _safe_node_role(w).lower() == "dialog"
                and _safe_node_name(w) == "New Project"
            ),
            None,
        ),
        timeout=8.0,
        interval=0.1,
        description="New Project wizard dialog opened",
    )
    return wiz, helper


def find_advanced_options_toggle(wiz: Any) -> Any:
    """Locate the checkable `Toggle Advanced Options` disclosure control."""
    for role in ("check box", "toggle button", "push button", "button"):
        for btn in find_all(wiz, role=role, max_depth=18):
            if "advanced options" in _safe_node_name(btn).lower():
                return btn
    return None


def accept_open_project_in_this_window_if_prompted(app: Any, timeout: float = 2.0) -> bool:
    """If `OpenProjectWindowDialog` prompts This Window / New Window, choose This Window.

    Args:
        app: AT-SPI2 GridLock application node.
        timeout: Seconds to wait briefly for the modal prompt.

    Returns:
        True if the dialog was found and accepted, False otherwise.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for w in _safe_children(app):
            if _safe_node_role(w).lower() != "dialog":
                continue
            btn = find_first(w, role="button", name="Open project in this window", max_depth=10)
            if btn is not None and _is_showing(btn):
                invoke_action(btn)
                time.sleep(0.25)
                return True
        time.sleep(0.1)
    return False


def scaffold_via_wizard(
    session: GridLockSession,
    *,
    project_type: str,
    proj_name: str,
    base_dir: Path,
    parallel_model: str | None = None,
) -> Path:
    """Open New Project wizard, configure type/parallel model, and scaffold to disk.

    Args:
        session: Active `GridLockSession`.
        project_type: Step 0 project type title.
        proj_name: Target project directory name.
        base_dir: Parent directory for the new project.
        parallel_model: Optional Step 1 Parallel Model combo label.

    Returns:
        Resolved path to the scaffolded project directory.
    """
    wiz, helper = open_new_project_wizard(session)
    try:
        select_wizard_project_type(wiz, project_type)
        click_wizard_button(wiz, "Next wizard step")
        if parallel_model is not None:
            pm_combo = wait_for(
                lambda: next(
                    (
                        c
                        for c in find_all(wiz, role="combo box", max_depth=16)
                        if _is_showing(c)
                        and any(
                            k in _safe_node_name(c).lower()
                            for k in ("mpi", "openmp", "pthreads", "serial", "hybrid")
                        )
                    ),
                    None,
                ),
                timeout=4.0,
                interval=0.1,
                description="Parallel Model combo box on Step 1",
            )
            activate_combo_exact_item(pm_combo, parallel_model, pid=session.pid)
        click_wizard_button(wiz, "Next wizard step")

        name_edit = wait_for(
            lambda: find_first(wiz, role="text", name="Project Name", max_depth=14),
            timeout=4.0,
            interval=0.1,
            description="Project Name on Step 2",
        )
        base_edit = wait_for(
            lambda: find_first(wiz, role="text", name="Project Location", max_depth=14),
            timeout=4.0,
            interval=0.1,
            description="Project Location on Step 2",
        )
        set_text(name_edit, proj_name)
        set_text(base_edit, str(base_dir))
        wait_for(
            lambda: any(
                proj_name in _safe_node_name(lbl)
                for lbl in find_all(wiz, role="label", max_depth=14)
            ),
            timeout=4.0,
            interval=0.1,
            description=f"Resolved path contains {proj_name!r}",
        )
        create_btn = find_first(wiz, role="button", name="Create Project", max_depth=12)
        if create_btn is None or not is_enabled(create_btn):
            raise AssertionError(f"Create Project disabled for {proj_name!r}")
        invoke_action(create_btn)
        wait_for(
            lambda: all(
                _safe_node_name(w) != "New Project"
                for w in _safe_children(session.app)
                if _safe_node_role(w).lower() == "dialog"
            ),
            timeout=10.0,
            interval=0.1,
            description=f"Wizard closed after scaffolding {proj_name!r}",
        )
    finally:
        _finish_helper(helper)
    accept_open_project_in_this_window_if_prompted(session.app, timeout=2.0)
    return (base_dir / proj_name).resolve()
