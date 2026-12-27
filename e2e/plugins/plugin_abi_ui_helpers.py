"""Additional helper utilities for
e2e/plugins/test_gui_plugin_abi_and_lockfile.py.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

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
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _open_menu_dialog,
)
from e2e.pyatspi_smoke import _safe_node_name, _safe_node_role  # noqa: E402


def _select_preferences_plugins_page(
    session: GridLockSession,
) -> tuple[Any, subprocess.Popen[str]]:
    """Open Tools -> Plugins -> Manage / Install Plugins... directly to the
    Preferences Plugins page.
    """
    dialog, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Tools",
        "Plugins",
        "Manage / Install Plugins...",
        timeout=6.0,
    )
    wait_for(
        lambda: find_first(dialog, role="button", name_regex=r"Reload\s*/\s*Recompile", max_depth=14) is not None,
        timeout=5.0,
        description="Plugins settings page 'Reload / Recompile' button",
    )
    return dialog, helper


def _collect_plugins_table_texts(dialog: Any) -> list[str]:
    """Collect visible cell and label text from the Preferences Plugins Installed
    tab.
    """
    texts: list[str] = []
    for node in find_all(dialog, max_depth=14):
        role = _safe_node_role(node).lower()
        if role in ("table cell", "label", "check box", "button", "push button"):
            nm = _safe_node_name(node).strip()
            if nm:
                texts.append(nm)
            if role in ("table cell", "label"):
                try:
                    t = node.queryText()
                    raw = t.getText(0, t.characterCount).strip()
                    if raw and raw != nm:
                        texts.append(raw)
                except Exception:
                    # Best-effort AT-SPI2/UI probe; continue on transient error.
                    pass
    return texts


def _find_plugin_checkboxes(dialog: Any) -> list[Any]:
    """Find interactive plugin enablement check boxes inside the Plugins settings
    page.
    """
    # Scope to the Installed tab / page tab list so we do not touch unrelated
    # Preferences checkboxes.
    scope = find_first(dialog, role="page tab", name="Installed", max_depth=14) or dialog
    boxes: list[Any] = []
    for node in find_all(scope, role="check box", max_depth=14):
        states = get_state_names(node)
        if ("showing" in states or "visible" in states) and is_enabled(node):
            boxes.append(node)
    return boxes


def _toggle_plugin_global_checkbox_via_ui(
    dialog: Any,
    *,
    pid: int | None = None,
) -> bool:
    """Toggle the Global checkbox on the first Loaded plugin row via AT-SPI2 or
    cell-center click.
    """
    # First try direct AT-SPI2 check box inside the Plugins table (if exposed
    # by Qt style/version).
    for cb in _find_plugin_checkboxes(dialog):
        if is_checked(cb):
            invoke_action(cb)
            return True

    # Fallback for Qt QTableWidget::setCellWidget() checkboxes hidden from
    # QAccessibleTable:
    # intersect the 'Global' column header X-center with the 'Loaded' cell
    # Y-center.
    xdotool = shutil.which("xdotool")
    if not xdotool:
        return False

    global_hdr = find_first(dialog, role="table column header", name="Global", max_depth=16) or find_first(
        dialog, role="column header", name="Global", max_depth=16
    )
    loaded_cell = find_first(dialog, role="table cell", name="Loaded", max_depth=16)
    if global_hdr is None or loaded_cell is None:
        return False
    try:
        hdr_ext = global_hdr.queryComponent().getExtents(0)
        row_ext = loaded_cell.queryComponent().getExtents(0)
        dlg_ext = dialog.queryComponent().getExtents(0)
    except Exception:
        return False
    if hdr_ext.width <= 0 or row_ext.height <= 0:
        return False

    cx = int(hdr_ext.x + hdr_ext.width // 2)
    cy = int(row_ext.y + row_ext.height // 2)

    pref_wid: str | None = None
    if pid:
        wproc = subprocess.run(
            [xdotool, "search", "--onlyvisible", "--pid", str(pid)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=4.0,
            check=False,
        )
        wids = [w.strip() for w in (wproc.stdout or "").splitlines() if w.strip().isdigit()]
        for wid in wids:
            wn = subprocess.run(
                [xdotool, "getwindowname", wid],
                capture_output=True,
                text=True,
                shell=False,
                timeout=3.0,
                check=False,
            )
            if "preferences" in (wn.stdout or "").lower():
                pref_wid = wid
                break
        if pref_wid is None and wids:
            pref_wid = wids[-1]

    if pref_wid and dlg_ext.width > 0 and dlg_ext.height > 0:
        rx = max(4, cx - int(dlg_ext.x))
        ry = max(4, cy - int(dlg_ext.y))
        subprocess.run(
            [xdotool, "windowactivate", "--sync", pref_wid],
            capture_output=True,
            shell=False,
            timeout=4.0,
            check=False,
        )
        subprocess.run(
            [xdotool, "mousemove", "--window", pref_wid, str(rx), str(ry), "click", "1"],
            capture_output=True,
            shell=False,
            timeout=5.0,
            check=False,
        )
    else:
        subprocess.run([xdotool, "mousemove", str(cx), str(cy), "click", "1"], shell=False, check=False, timeout=5)
    return True


def _click_dialog_button(dialog: Any, name_regex: str) -> bool:
    btn = find_first(dialog, role="button", name_regex=name_regex, max_depth=12)
    if btn is None or not is_enabled(btn):
        return False
    invoke_action(btn, "Press")
    return True


def _read_package_manager_console_text(frame: Any) -> str:
    """Collect text from HpcConsoleWidget's output QPlainTextEdit (including
    stacked Raw Log view).
    """
    chunks: list[str] = []
    for node in find_all(frame, role="text", max_depth=16):
        try:
            qt = node.queryText()
            txt = qt.getText(0, qt.characterCount)
        except Exception:
            continue
        if txt and ("GL_SANDBOX_PROBE" in txt or "[PluginLog:" in txt or "[HPC]" in txt):
            chunks.append(txt)
    return "\n".join(chunks)


def _has_any_package_manager_text(frame: Any) -> bool:
    """Return True once HpcConsoleWidget's initial background package fetch has
    populated m_outputArea.
    """
    for node in find_all(frame, role="text", max_depth=16):
        try:
            qt = node.queryText()
            if qt.characterCount > 0:
                txt = qt.getText(0, min(qt.characterCount, 256))
                if "rpm" in txt or "spack" in txt.lower() or "installed" in txt.lower() or "[HPC]" in txt:
                    return True
        except Exception:
            continue
    return False


def _install_from_git_tab_via_ui(
    dialog: Any,
    repo_url: str,
    *,
    git_ref: str = "",
) -> None:
    """Switch to Preferences -> Plugins -> Install from Git, fill repo/ref fields,
    and click Install.
    """
    install_tab = find_first(dialog, role="page tab", name="Install from Git", max_depth=14)
    if install_tab is None:
        raise AssertionError("Missing 'Install from Git' tab in Preferences -> Plugins")
    invoke_action(install_tab)
    wait_for(
        lambda: (
            (b := find_first(dialog, role="button", name="Install", max_depth=14)) is not None
            and "showing" in get_state_names(b)
            and is_enabled(b)
        ),
        timeout=10.0,
        interval=0.15,
        description="'Install' button ready on Install from Git tab",
    )

    showing_edits = [
        e
        for e in find_all(dialog, role="text", max_depth=14)
        if "showing" in get_state_names(e)
        and "editable" in get_state_names(e)
        and "read-only" not in get_state_names(e)
        and "multi-line" not in get_state_names(e)
    ]
    if len(showing_edits) < 2:
        raise AssertionError(
            f"Expected >= 2 editable single-line inputs (repo URL, ref) on Install from Git tab, got {len(showing_edits)}"
        )
    set_text(showing_edits[0], repo_url)
    set_text(showing_edits[1], git_ref)
    time.sleep(0.15)
    if not _click_dialog_button(dialog, r"^Install$"):
        raise AssertionError("Missing or disabled 'Install' button on Install from Git tab")
