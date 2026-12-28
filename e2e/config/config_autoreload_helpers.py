"""Helper utilities for e2e/config/test_gui_config_autoreload.py."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_themes import find_compiled_qss_path  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


def atomic_write_text(path: str | Path, content: str) -> Path:
    """Write content atomically via a sibling temp file + os.replace to simulate
    real editor saves.
    """
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
        return target
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                # Best-effort filesystem cleanup; ignore missing/closed handle.
                pass


def find_config_actions(action_names: Sequence[str]) -> dict[str, list[str]]:
    """Match global and workspace config open actions across File menu, Command
    Palette, and Preferences.
    """
    global_hits: list[str] = []
    workspace_hits: list[str] = []
    all_hits: list[str] = []

    for raw in action_names:
        name = str(raw or "").strip()
        if not name:
            continue
        low = name.lower()
        is_global = (
            "open global config" in low
            or "open config file" in low
            or ("config.toml" in low and "open" in low)
        )
        is_workspace = (
            "open workspace config" in low
            or ("workspace.toml" in low and "open" in low)
        )
        if is_global:
            global_hits.append(name)
            all_hits.append(name)
        elif is_workspace:
            workspace_hits.append(name)
            all_hits.append(name)

    return {"global": global_hits, "workspace": workspace_hits, "all": all_hits}


def verify_config_file_seeded(path: str | Path) -> bool:
    """Return True iff path exists as a regular file with non-empty TOML template
    content.
    """
    p = Path(path)
    if not p.is_file():
        return False
    text = p.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return False
    return any(tok in text for tok in ("=", "[", "#"))


def build_extended_config_toml(
    workspace_path: str | Path,
    *,
    gdb_path: str = "gdb",
    clangd_path: str = "clangd",
    disabled_ids: Sequence[str] = (),
    default_ranks: int = 4,
    show_hidden_files: bool = True,
    inlay_enabled: bool = False,
    inlay_hide_in_zen: bool = False,
    show_edge_column: bool = False,
) -> str:
    """Build a canonical schema_version = 1 config.toml covering all 14
    extended sections tested by T-049.

    Args:
        workspace_path: Canonical temp workspace path for ``[plugins.workspaces]``.
        gdb_path: ``[debugger] gdb_path`` value (``restartRequired`` key).
        clangd_path: ``[lsp] clangd_path`` value (``restartRequired`` key).
        disabled_ids: ``[plugins] disabled_ids`` list (``restartRequired`` key).
        default_ranks: ``[debugger] default_ranks`` integer.
        show_hidden_files: ``[workspace] show_hidden_files`` boolean.
        inlay_enabled: ``[editor.inlay_hints] enabled`` boolean.
        inlay_hide_in_zen: ``[editor.inlay_hints] hide_in_zen_mode`` boolean.
        show_edge_column: ``[editor.guides] show_edge_column`` boolean.

    Returns:
        Valid TOML string containing all 14 extended configuration tables.
    """
    ws_escaped = str(Path(workspace_path).resolve()).replace("\\", "\\\\").replace('"', '\\"')
    dis_toml = ", ".join(f'"{str(item)}"' for item in disabled_ids)
    return (
        "schema_version = 1\n\n"
        "[appearance]\n"
        'theme = "gridlock_slate"\n'
        'memory_map_color_scheme = "Warm"\n\n'
        "[toolbar]\n"
        "show_execution_button_labels = true\n"
        'execution_button_size = "large"\n\n'
        "[theme.source]\n"
        'background = "#181a1f"\n'
        'text = "#e6e6e6"\n'
        'active_line = "#2c313c"\n\n'
        "[theme.assembly]\n"
        'opcode = "#66d9ef"\n'
        'register = "#fd971f"\n'
        'address = "#75715e"\n\n'
        "[debugger]\n"
        f"default_ranks = {int(default_ranks)}\n"
        f'gdb_path = "{gdb_path}"\n'
        'mpi_launch_args = "--oversubscribe"\n\n'
        "[lsp]\n"
        f'clangd_path = "{clangd_path}"\n\n'
        "[ui]\n"
        'preferred_monitor = ""\n'
        "open_unfocused = false\n"
        "show_menubar_window_controls = true\n\n"
        "[terminal]\n"
        'shell_path = "/bin/sh"\n'
        'font_family = "Monospace"\n'
        "font_size = 12\n"
        'color_scheme = "DarkPastels"\n\n'
        "[workspace]\n"
        f"show_hidden_files = {'true' if show_hidden_files else 'false'}\n\n"
        "[logging]\n"
        'terminal_log_level = "info"\n\n'
        "[editor.highlighting]\n"
        "inline_variable_values = false\n"
        "semantic = false\n\n"
        "[editor.inlay_hints]\n"
        f"enabled = {'true' if inlay_enabled else 'false'}\n"
        f"hide_in_zen_mode = {'true' if inlay_hide_in_zen else 'false'}\n"
        "block_end = true\n"
        "default_arguments = true\n"
        "type_name_limit = 32\n\n"
        "[editor.gutter]\n"
        "show_git_blame = true\n"
        "min_width_px = 40\n"
        "max_width_px = 360\n\n"
        "[editor.guides]\n"
        f"show_edge_column = {'true' if show_edge_column else 'false'}\n"
        'edge_column_shadow_color = "#443322"\n\n'
        "[caliper]\n"
        'preset = "runtime-report"\n'
        'custom_config = "event-trace"\n'
        'output_path = "/tmp/e2e_caliper_cfg.cali"\n'
        'preload_lib_path = ""\n\n'
        "[plugins]\n"
        f"disabled_ids = [{dis_toml}]\n\n"
        f'[plugins.workspaces."{ws_escaped}"]\n'
        'workspace_disabled_ids = ["org.example.ws_disabled_probe"]\n'
    )


def parse_restart_required_status(status_texts: Sequence[str]) -> list[str]:
    """Extract restart-required key labels from GridLock status bar messages.

    Matches ``Reloaded config.toml (restart required for: key1, key2)``.

    Args:
        status_texts: Label strings read from the main window status bar.

    Returns:
        List of reported restart-required key names (empty if none shown).
    """
    marker = "restart required for:"
    for raw in status_texts:
        low = str(raw or "").lower()
        idx = low.find(marker)
        if idx >= 0:
            tail = str(raw)[idx + len(marker) :]
            end = tail.find(")")
            if end >= 0:
                tail = tail[:end]
            return [tok.strip() for tok in tail.split(",") if tok.strip()]
    return []


def build_hot_reload_test_toml(
    *,
    theme: str,
    reduced_motion: bool,
    relative_line_numbers: bool,
    edge_column: int,
    toolbar_layout: Sequence[str],
    treesitter_enabled: bool,
    treesitter_highlight: bool,
    treesitter_max_kb: int,
) -> str:
    """Build a valid config.toml exercising all six hot-reloadable UI
    configuration areas.
    """
    b = lambda v: "true" if bool(v) else "false"
    layout_items = ", ".join(f'"{tok}"' for tok in toolbar_layout)
    return "\n".join(
        [
            "schema_version = 1",
            "",
            "[appearance]",
            f'theme = "{theme}"',
            f"reduced_motion = {b(reduced_motion)}",
            "",
            "[editor.gutter]",
            f"relative_line_numbers = {b(relative_line_numbers)}",
            "",
            "[editor.guides]",
            "show_edge_column = true",
            f"edge_column = {int(edge_column)}",
            "",
            "[toolbar]",
            f"layout = [{layout_items}]",
            "",
            "[treesitter]",
            f"enabled = {b(treesitter_enabled)}",
            f"highlight = {b(treesitter_highlight)}",
            f"max_file_size_kb = {int(treesitter_max_kb)}",
            "",
        ]
    )


def verify_hot_reload_ui_state(
    observed: dict[str, Any],
    expected: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Compare observed live UI state against expected hot-reloaded settings."""
    mismatches: list[str] = []
    for key, exp_val in expected.items():
        obs_val = observed.get(key)
        if obs_val != exp_val:
            mismatches.append(f"{key}: expected {exp_val!r}, observed {obs_val!r}")
    return len(mismatches) == 0, mismatches


def _select_preferences_category(
    pref_dlg: Any,
    category_name: str,
    *,
    pid: int | None = None,
) -> None:
    cat_tree = find_first(pref_dlg, role="tree", name="Preferences categories", max_depth=6)
    if cat_tree is None:
        raise AssertionError("Preferences categories tree not found")
    cells = find_all(cat_tree, role="table cell", max_depth=4)
    target = category_name.strip().lower()
    target_idx = -1
    target_cell: Any | None = None
    for idx, cell in enumerate(cells):
        if _safe_node_name(cell).strip().lower() == target:
            target_idx = idx
            target_cell = cell
            break
    if target_cell is None:
        available = [_safe_node_name(c).strip() for c in cells]
        raise AssertionError(f"Preferences category '{category_name}' not found (available: {available})")

    # Qt6 QTreeWidget requires a real click (or Enter) to fire
    # currentItemChanged and switch QStackedWidget page.
    xdo = shutil.which("xdotool")
    if xdo:
        import pyatspi  # type: ignore[import-not-found]

        dext = pref_dlg.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        cbb = target_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        tbb = cat_tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        abs_x = int(cbb.x + min(40, max(10, cbb.width // 2)))
        abs_y = int(max(tbb.y + 8, cbb.y + cbb.height // 2))
        pref_wid: str | None = None
        if pid:
            wproc = subprocess.run(
                [xdo, "search", "--onlyvisible", "--pid", str(pid)],
                capture_output=True,
                text=True,
                shell=False,
                timeout=4.0,
                check=False,
            )
            wids = [w.strip() for w in (wproc.stdout or "").splitlines() if w.strip().isdigit()]
            if len(wids) >= 2:
                pref_wid = wids[-1]
        if pref_wid:
            rx = max(8, int(abs_x - dext.x))
            ry = max(8, int(abs_y - dext.y))
            subprocess.run([xdo, "windowactivate", "--sync", pref_wid], capture_output=True, timeout=4.0, shell=False, check=False)
            time.sleep(0.06)
            subprocess.run([xdo, "mousemove", "--window", pref_wid, str(rx), str(ry)], capture_output=True, timeout=4.0, shell=False, check=False)
            time.sleep(0.05)
            subprocess.run([xdo, "click", "1"], capture_output=True, timeout=4.0, shell=False, check=False)
        else:
            subprocess.run([xdo, "mousemove", str(abs_x), str(abs_y)], capture_output=True, timeout=4.0, shell=False, check=False)
            time.sleep(0.05)
            subprocess.run([xdo, "click", "1"], capture_output=True, timeout=4.0, shell=False, check=False)
        time.sleep(0.2)
        return

    sel = cat_tree.querySelection()
    sel.selectChild(target_idx)
    time.sleep(0.15)


def _read_spin_int(node: Any) -> int:
    val = node.queryValue().currentValue
    return int(round(float(val)))


def _inspect_live_hot_reload_ui(
    session: GridLockSession,
    cfg_dir: Path,
    expected_theme: str,
) -> dict[str, Any]:
    """Read live Main Toolbar, compiled theme QSS, and Preferences UI state
    without restarting.
    """
    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if tb is None:
        raise AssertionError("Main Toolbar missing during hot-reload UI inspection")
    rank_spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=4)
    rank_spin_showing = bool(rank_spin is not None and "showing" in get_state_names(rank_spin))
    theme_qss_applied = find_compiled_qss_path(cfg_dir, expected_theme) is not None

    pref_dlg, pref_helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Edit",
        "Preferences...",
        title_contains="Preferences",
        timeout=6.0,
        retries=2,
    )
    try:
        # Appearance page (default page 0)
        rm_chk = wait_for(
            lambda: find_first(pref_dlg, role="check box", name_regex=r"Reduce motion", max_depth=8),
            timeout=4.0,
            interval=0.1,
            description="Reduce motion checkbox in Preferences",
        )
        reduced_motion_checked = is_checked(rm_chk)

        # Switch to Editing page for relative_line_numbers, edge_column, and
        # [treesitter]
        _select_preferences_category(pref_dlg, "Editing", pid=session.pid)
        rel_chk = wait_for(
            lambda: find_first(pref_dlg, role="check box", name="Relative line numbers", max_depth=12)
            or find_first(pref_dlg, role="check box", name_regex=r"[Rr]elative line numbers", max_depth=12),
            timeout=4.0,
            interval=0.1,
            description="Relative line numbers checkbox in Preferences -> Editing",
        )
        edge_spin = wait_for(
            lambda: find_first(pref_dlg, role="spin button", name_regex=r"Edge Column", max_depth=12),
            timeout=4.0,
            interval=0.1,
            description="Edge Column spin button in Preferences -> Editing",
        )
        ts_enabled_chk = wait_for(
            lambda: find_first(
                pref_dlg, role="check box", name="Enable Tree-sitter syntax engine", max_depth=12
            ),
            timeout=4.0,
            interval=0.1,
            description="Tree-sitter enabled checkbox in Preferences -> Editing",
        )
        ts_hl_chk = wait_for(
            lambda: find_first(
                pref_dlg, role="check box", name="Enable Tree-sitter syntax highlighting", max_depth=12
            ),
            timeout=4.0,
            interval=0.1,
            description="Tree-sitter highlighting checkbox in Preferences -> Editing",
        )
        ts_max_spin = wait_for(
            lambda: find_first(
                pref_dlg,
                role="spin button",
                name="Tree-sitter maximum file size in kilobytes",
                max_depth=12,
            ),
            timeout=4.0,
            interval=0.1,
            description="Tree-sitter max file size spin button in Preferences -> Editing",
        )

        observed = {
            "rank_spin_showing": rank_spin_showing,
            "theme_qss_applied": theme_qss_applied,
            "reduced_motion_checked": reduced_motion_checked,
            "relative_line_numbers_checked": is_checked(rel_chk),
            "edge_column_value": _read_spin_int(edge_spin),
            "treesitter_enabled_checked": is_checked(ts_enabled_chk),
            "treesitter_highlight_checked": is_checked(ts_hl_chk),
            "treesitter_max_kb_value": _read_spin_int(ts_max_spin),
        }

        cancel_btn = find_first(pref_dlg, role="button", name="Cancel", max_depth=8)
        if cancel_btn is not None and is_enabled(cancel_btn):
            invoke_action(cancel_btn, "Press")
        else:
            _dismiss_dialogs(session.app, session.frame)
        wait_for(
            lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
            timeout=4.0,
            interval=0.1,
            description="Preferences closed after hot-reload inspection",
        )
        return observed
    finally:
        _finish_helper(pref_helper)


def _read_status_bar_texts(frame: Any) -> list[str]:
    sb = find_first(frame, role="status bar", max_depth=3)
    if sb is None:
        return []
    return [_safe_node_name(n).strip() for n in find_all(sb, max_depth=3) if _safe_node_name(n).strip()]


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""
