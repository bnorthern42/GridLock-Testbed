"""Live pyatspi GUI tests for full GridLock LSP workflows (completion, hover, signature, rename, format-on-save, crash recovery)."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.test_gui_config_autoreload import atomic_write_text  # noqa: E402
from e2e.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.test_gui_search_and_palette import (  # noqa: E402
    _activate_search_everywhere_window,
)
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)

LSP_SERVER_BINARIES: tuple[str, ...] = ("clangd", "rust-analyzer", "zls", "ols")


def detect_lsp_servers(which_fn: Callable[[str], str | None] | None = None) -> dict[str, str | None]:
    """Detect installed LSP server binaries (clangd, rust-analyzer, zls, ols)."""
    resolver = which_fn if which_fn is not None else shutil.which
    return {name: resolver(name) for name in LSP_SERVER_BINARIES}


def verify_rename_applied(
    before_text: str,
    after_text: str,
    old_name: str,
    new_name: str,
) -> dict[str, Any]:
    """Verify every whole-word occurrence of old_name was renamed to new_name with zero stray matches."""
    old_pat = re.compile(rf"\b{re.escape(old_name)}\b")
    new_pat = re.compile(rf"\b{re.escape(new_name)}\b")
    before_count = len(old_pat.findall(before_text))
    old_remaining = len(old_pat.findall(after_text))
    new_count = len(new_pat.findall(after_text))
    ok = before_count > 0 and old_remaining == 0 and new_count >= before_count
    return {
        "ok": ok,
        "before_count": before_count,
        "old_remaining": old_remaining,
        "new_count": new_count,
    }


def write_lsp_config(
    path: str | Path,
    completion_preview_mode: str = "always",
    min_chars: int = 2,
    format_on_save: bool = False,
    lsp_bin_override: str | None = None,
) -> Path:
    """Atomically write an isolated config.toml configuring LSP completion, format_on_save, and clangd_path."""
    p = Path(path).resolve()
    target = p if p.suffix.lower() == ".toml" else (p / "config.toml")
    target.parent.mkdir(parents=True, exist_ok=True)

    mode = "hover_only" if str(completion_preview_mode).strip().lower() in ("hover_only", "hover") else "always"
    clamped_min = max(1, min(10, int(min_chars)))
    fmt_flag = "true" if bool(format_on_save) else "false"
    clangd_bin = str(lsp_bin_override).strip() if lsp_bin_override else "clangd"
    escaped_bin = clangd_bin.replace("\\", "\\\\").replace('"', '\\"')

    toml_text = (
        "schema_version = 1\n\n"
        "[editor]\n"
        f"format_on_save = {fmt_flag}\n\n"
        "[editor.completion]\n"
        f'preview_mode = "{mode}"\n'
        f"min_chars = {clamped_min}\n\n"
        "[lsp]\n"
        f'clangd_path = "{escaped_bin}"\n'
    )
    return atomic_write_text(target, toml_text)


def format_lsp_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for full LSP E2E verification."""
    cols = ("feature", "server", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _find_child_pids_by_name(parent_pid: int, name_substr: str) -> list[int]:
    """Scan /proc for direct/descendant child processes of parent_pid matching name_substr."""
    needle = name_substr.lower()
    children_map: dict[int, list[tuple[int, str]]] = {}
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            stat_text = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            lparen = stat_text.find("(")
            rparen = stat_text.rfind(")")
            if lparen < 0 or rparen < 0:
                continue
            comm = stat_text[lparen + 1 : rparen]
            rest = stat_text[rparen + 2 :].split()
            if len(rest) < 2:
                continue
            ppid = int(rest[1])
            children_map.setdefault(ppid, []).append((pid, comm))
        except OSError:
            continue

    matches: list[int] = []
    queue = [parent_pid]
    seen = {parent_pid}
    while queue:
        cur = queue.pop(0)
        for cpid, comm in children_map.get(cur, ()):
            if cpid in seen:
                continue
            seen.add(cpid)
            queue.append(cpid)
            if needle in comm.lower():
                matches.append(cpid)
    return sorted(matches)


def _write_compile_commands(ws_dir: Path, source_files: Sequence[Path]) -> Path:
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang") or "/usr/bin/cc"
    cxx = shutil.which("g++") or shutil.which("clang++") or shutil.which("c++") or "/usr/bin/c++"
    entries = []
    for src in source_files:
        if src.suffix.lower() in (".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx"):
            cmd = f"{cxx} -std=c++20 -Wall -Wextra -c {src.name}"
        else:
            cmd = f"{cc} -std=c17 -Wall -Wextra -c {src.name}"
        entries.append(
            {
                "directory": str(ws_dir),
                "command": cmd,
                "file": str(src),
            }
        )
    out = ws_dir / "compile_commands.json"
    out.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    return out


def _xdo(*args: str) -> None:
    xdo = shutil.which("xdotool")
    if not xdo:
        raise RuntimeError("xdotool is required")
    subprocess.run([xdo, *args], capture_output=True, text=True, shell=False, timeout=8, check=False)


def _invoke_menu(frame: Any, top_menu: str, item_name: str) -> None:
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    menu = find_first(mb, role="menu item", name=top_menu, max_depth=2)
    if menu is None:
        raise AssertionError(f"Top menu '{top_menu}' not found")
    act = find_first(menu, role="menu item", name=item_name, max_depth=5)
    if act is None:
        raise AssertionError(f"Menu item '{top_menu} -> {item_name}' not found")
    invoke_action(act)


def _find_editor_tab(frame: Any, filename: str) -> Any | None:
    needle = filename.lower()
    for tab in find_all(frame, role="page tab", max_depth=10):
        if needle in _safe_node_name(tab).lower():
            return tab
    return None


def _is_editor_tab_selected(frame: Any, filename: str) -> bool:
    tab = _find_editor_tab(frame, filename)
    return tab is not None and "selected" in get_state_names(tab)


def _navigate_to_line_dialog(session: GridLockSession, line_number: int) -> None:
    """Move editor cursor to 1-based line_number via Edit -> Go to Line... dialog."""
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Edit",
        "Go to Line...",
        title_contains="Go to Line",
        timeout=5.0,
        retries=2,
    )
    try:
        spin = find_first(dlg, role="spin button", max_depth=6)
        ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
        if spin is None or ok_btn is None:
            raise AssertionError("Go to Line dialog missing spin button or OK button")
        set_spin_value(spin, line_number)
        invoke_action(ok_btn, "Press")
        wait_for(
            lambda: all(
                _safe_node_name(w) != "Go to Line"
                for w in _find_visible_dialogs(session.app, session.frame)
            ),
            timeout=4.0,
            interval=0.08,
            description="Go to Line dialog closed",
        )
    finally:
        _finish_helper(helper)


def _read_cursor_line_dialog(session: GridLockSession) -> int:
    """Read current 1-based editor cursor line from Edit -> Go to Line... without altering position."""
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Edit",
        "Go to Line...",
        title_contains="Go to Line",
        timeout=5.0,
        retries=2,
    )
    try:
        spin = find_first(dlg, role="spin button", max_depth=6)
        cancel_btn = find_first(dlg, role="button", name="Cancel", max_depth=6)
        if spin is None or cancel_btn is None:
            raise AssertionError("Go to Line dialog missing spin button or Cancel button")
        cur_line = -1
        try:
            cur_line = int(round(float(spin.queryValue().currentValue)))
        except Exception:
            cur_line = int(spin.queryText().getText(0, -1).strip())
        invoke_action(cancel_btn, "Press")
        wait_for(
            lambda: all(
                _safe_node_name(w) != "Go to Line"
                for w in _find_visible_dialogs(session.app, session.frame)
            ),
            timeout=4.0,
            interval=0.08,
            description="Go to Line readback dialog cancelled",
        )
        return cur_line
    finally:
        _finish_helper(helper)


def _execute_palette_command(
    session: GridLockSession,
    wid: str,
    command_title: str,
    *,
    timeout: float = 5.0,
) -> None:
    """Open Command Palette, filter for command_title, select it, and execute via Return."""
    _ = wid
    _dlg, fedit, plist, esc_btn = _open_command_palette(session)
    try:
        set_text(fedit, f">{command_title}")
        needle = command_title.strip().lower()
        match_idx = wait_for(
            lambda: next(
                (
                    i
                    for i, it in enumerate(find_all(plist, role="list item", max_depth=2))
                    if needle in _safe_node_name(it).strip().lower()
                ),
                None,
            ),
            timeout=timeout,
            interval=0.08,
            description=f"Command Palette entry '{command_title}'",
        )
        plist.querySelection().selectChild(match_idx)
        assert session.pid is not None
        _activate_search_everywhere_window(session.pid, fedit)
        time.sleep(0.08)
        _xdo("key", "Return")
        wait_for(
            lambda: all(
                _safe_node_name(w) != "Search Everywhere"
                for w in _safe_children(session.app)
                if _safe_node_role(w).lower() == "dialog"
            ),
            timeout=4.0,
            interval=0.08,
            description=f"Command Palette closed after '{command_title}'",
        )
    except Exception:
        _close_command_palette(session, esc_btn)
        raise


def _open_file_in_editor(session: GridLockSession, file_path: Path, *, timeout: float = 8.0) -> None:
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "File",
        "Open Source File...",
        title_contains="Open",
        timeout=timeout,
        retries=2,
    )
    try:
        def _pick_active_open_dialog() -> tuple[Any, Any] | None:
            dialogs = [
                d
                for d in _find_visible_dialogs(session.app, session.frame)
                if "open" in _safe_node_name(d).lower()
            ]
            if not dialogs:
                dialogs = [dlg]
            # Prefer the real native file dialog (exposes combo box 'Name:' -> text) over the Qt wrapper dialog.
            for d in dialogs:
                name_combo = find_first(d, role="combo box", name_regex=r"(?i)^(?:file\s*)?name:?$", max_depth=8)
                if name_combo is not None:
                    inner = find_first(name_combo, role="text", max_depth=4)
                    if inner is not None:
                        return d, inner
            if len(dialogs) == 1:
                d = dialogs[0]
                named = find_first(d, role="text", name_regex=r"(?i)(?:file\s*)?name", max_depth=8)
                if named is not None:
                    return d, named
                edits = find_all(d, role="text", max_depth=8)
                if edits:
                    return d, next((e for e in edits if "focused" in get_state_names(e)), edits[0])
            return None

        active_dlg, fedit = wait_for(
            _pick_active_open_dialog,
            timeout=4.0,
            interval=0.05,
            description="Open Source File dialog filename input",
        )
        set_text(fedit, str(file_path))
        open_btn = wait_for(
            lambda: (
                b
                if (b := find_first(active_dlg, role="button", name="Open", max_depth=8)) is not None
                and is_enabled(b)
                else None
            ),
            timeout=4.0,
            interval=0.05,
            description="Open button enabled",
        )
        invoke_action(open_btn, "Press")
        wait_for(
            lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
            timeout=timeout,
            interval=0.1,
            description="Open Source File dialog closed",
        )
    finally:
        _finish_helper(helper)
    wait_for(
        lambda: _find_editor_tab(session.frame, file_path.name) is not None,
        timeout=timeout,
        interval=0.1,
        description=f"editor tab '{file_path.name}' opened",
    )


def _focus_editor_for_tab(session: GridLockSession, wid: str, filename: str) -> None:
    _xdo("windowactivate", wid)
    time.sleep(0.1)
    tab = _find_editor_tab(session.frame, filename)
    fext = session.frame.queryComponent().getExtents(0)
    if tab is not None:
        try:
            ext = tab.queryComponent().getExtents(0)
            rx = max(1, int(ext.x) + 120 - int(fext.x))
            ry = max(1, int(ext.y) + int(ext.height) + 80 - int(fext.y))
            _xdo("mousemove", "--window", wid, str(rx), str(ry), "click", "1")
            time.sleep(0.2)
            return
        except Exception:
            pass
    _xdo("mousemove", "--window", wid, "640", "260", "click", "1")
    time.sleep(0.2)


def _open_command_palette(session: GridLockSession) -> tuple[Any, Any, Any, Any]:
    _invoke_menu(session.frame, "View", "Command Palette...")
    dlg = wait_for(
        lambda: next(
            (
                w
                for w in _safe_children(session.app)
                if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Search Everywhere"
            ),
            None,
        ),
        timeout=5.0,
        interval=0.08,
        description="Command Palette dialog",
    )
    filter_edit = next(
        (t for t in find_all(dlg, role="text", max_depth=6) if len(_safe_children(t)) <= 1),
        None,
    )
    plist = find_first(dlg, role="list", max_depth=6)
    esc_btn = find_first(dlg, role="button", name="ESC", max_depth=6)
    if filter_edit is None or plist is None or esc_btn is None:
        raise AssertionError("Command Palette missing controls")
    return dlg, filter_edit, plist, esc_btn


def _close_command_palette(session: GridLockSession, esc_btn: Any) -> None:
    try:
        if any(
            _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Search Everywhere"
            for w in _safe_children(session.app)
        ):
            invoke_action(esc_btn)
    except Exception:
        pass
    wait_for(
        lambda: all(
            _safe_node_name(w) != "Search Everywhere"
            for w in _safe_children(session.app)
            if _safe_node_role(w).lower() == "dialog"
        ),
        timeout=4.0,
        interval=0.08,
        description="Command Palette closed",
    )


def _visible_app_popups(app: Any, main_frame: Any) -> list[Any]:
    out: list[Any] = []
    for c in _safe_children(app):
        if c == main_frame:
            continue
        if "showing" in get_state_names(c):
            out.append(c)
    return out


def _find_completion_popup(app: Any, main_frame: Any) -> Any | None:
    """Locate the visible LspCompletionPopup top-level widget via its AT-SPI2 structure."""
    for w in _visible_app_popups(app, main_frame):
        if find_first(w, role="button", name="Toggle Completion Preview Drawer", max_depth=8) is not None:
            return w
    for w in _visible_app_popups(app, main_frame):
        if _safe_node_role(w).lower() in ("tree", "tree table", "table"):
            return w
        if find_first(w, role="tree", max_depth=4) is not None and _safe_node_name(w) != "Search Everywhere":
            return w
    return None


def _read_completion_popup_items(popup: Any) -> list[str]:
    """Read visible item label strings from LspCompletionPopup."""
    items: list[str] = []
    for node in find_all(popup, max_depth=8):
        role = _safe_node_role(node).lower()
        if role in ("table cell", "tree item", "list item"):
            nm = _safe_node_name(node).strip()
            if nm:
                items.append(nm)
    return items


def _find_preview_drawer(app: Any, main_frame: Any, completion_popup: Any | None) -> Any | None:
    """Locate the visible LspCompletionPreviewDrawer sidecar popup distinct from LspCompletionPopup."""
    for w in _visible_app_popups(app, main_frame):
        if completion_popup is not None and w == completion_popup:
            continue
        if _safe_node_name(w) == "Search Everywhere":
            continue
        if find_first(w, role="button", name="Toggle Completion Preview Drawer", max_depth=6) is not None:
            continue
        has_body = find_first(w, role="text", max_depth=6) is not None
        has_label = find_first(w, role="label", max_depth=6) is not None
        if has_body or has_label:
            return w
    return None


def _collect_node_texts(root: Any, *, max_depth: int = 8) -> list[str]:
    """Collect visible non-empty text strings from labels, text areas, cells, and list items under root."""
    out: list[str] = []
    seen: set[str] = set()
    for node in [root, *find_all(root, max_depth=max_depth)]:
        role = _safe_node_role(node).lower()
        if role not in ("label", "text", "tool tip", "table cell", "tree item", "list item", "static"):
            continue
        nm = _safe_node_name(node).strip()
        if nm and nm not in seen:
            seen.add(nm)
            out.append(nm)
        try:
            txt = node.queryText().getText(0, -1).strip()
            if txt and txt not in seen:
                seen.add(txt)
                out.append(txt)
        except Exception:
            pass
    return out


def _find_signature_popup(app: Any, main_frame: Any) -> tuple[Any, list[str]] | None:
    """Locate the visible LspSignaturePopup and return (popup, label_texts)."""
    for w in _visible_app_popups(app, main_frame):
        if _safe_node_name(w) == "Search Everywhere":
            continue
        if find_first(w, role="button", name="Toggle Completion Preview Drawer", max_depth=6) is not None:
            continue
        if find_first(w, role="list", max_depth=4) is not None:
            continue
        has_overload_nav = (
            find_first(w, role="button", name="Previous Overload", max_depth=6) is not None
            or find_first(w, role="button", name="Next Overload", max_depth=6) is not None
        )
        texts = _collect_node_texts(w, max_depth=6)
        if has_overload_nav or any("(" in t and ")" in t for t in texts):
            return w, texts
    return None


def _find_code_action_popup(app: Any, main_frame: Any) -> tuple[Any, list[str]] | None:
    """Locate the visible LspCodeActionPopup and return (popup, action_item_names)."""
    for w in _visible_app_popups(app, main_frame):
        if _safe_node_name(w) == "Search Everywhere":
            continue
        if find_first(w, role="button", name="Toggle Completion Preview Drawer", max_depth=6) is not None:
            continue
        lst = find_first(w, role="list", max_depth=6)
        if lst is None:
            continue
        items = [
            _safe_node_name(it).strip()
            for it in find_all(lst, role="list item", max_depth=3)
            if _safe_node_name(it).strip()
        ]
        has_filter = find_first(w, role="button", name="Quick Fix", max_depth=6) is not None
        if items or has_filter:
            return w, items
    return None


def _find_hover_tooltip_popup(app: Any, main_frame: Any) -> tuple[Any, list[str]] | None:
    """Locate a visible non-dialog hover tooltip/card popup and return (popup, texts)."""
    for w in _visible_app_popups(app, main_frame):
        nm = _safe_node_name(w).strip()
        if nm == "Search Everywhere":
            continue
        if find_first(w, role="button", name="Toggle Completion Preview Drawer", max_depth=6) is not None:
            continue
        if find_first(w, role="list", max_depth=4) is not None:
            continue
        if find_first(w, role="button", name="Previous Overload", max_depth=6) is not None:
            continue
        texts = _collect_node_texts(w, max_depth=6)
        if texts:
            return w, texts
    return None


def _find_hierarchy_explorer(frame: Any) -> tuple[Any, list[str], list[str]] | None:
    """Locate visible HierarchyExplorerWidget and return (container, tree_cells, status_labels)."""
    def _has_toggle(parent: Any, name: str) -> bool:
        return any(
            find_first(parent, role=r, name=name, max_depth=4) is not None
            for r in ("check box", "toggle button", "button")
        )

    for node in find_all(frame, role="panel", max_depth=8):
        if "showing" not in get_state_names(node):
            continue
        if not (_has_toggle(node, "Callers") and _has_toggle(node, "Supertypes")):
            continue
        tree = None
        for ch in find_all(node, max_depth=4):
            if _safe_node_role(ch).lower() in ("tree table", "tree", "table"):
                tree = ch
                break
        search_root = tree if tree is not None else node
        cells = [
            _safe_node_name(c).strip()
            for c in find_all(search_root, role="table cell", max_depth=5)
            if _safe_node_name(c).strip()
        ]
        if not cells:
            cells = [
                _safe_node_name(c).strip()
                for c in find_all(search_root, role="tree item", max_depth=5)
                if _safe_node_name(c).strip()
            ]
        labels = [
            _safe_node_name(lb).strip()
            for lb in find_all(node, role="label", max_depth=4)
            if _safe_node_name(lb).strip()
        ]
        return node, cells, labels
    return None


_DIAG_LOC_RE = re.compile(r":\d+:\d+$")
_DIAG_SEVERITIES = frozenset({"error", "warning", "info", "hint"})


def _select_code_diagnostics_panel(frame: Any) -> Any:
    """Ensure the bottom Code Diagnostics tab is selected and return its tree widget."""
    def _find_tab() -> Any | None:
        for tab in find_all(frame, role="page tab", max_depth=10):
            if re.match(r"^Code Diagnostics\b", _safe_node_name(tab).strip(), re.IGNORECASE):
                if "showing" in get_state_names(tab):
                    return tab
        return None

    diag_tab = _find_tab()
    if diag_tab is None:
        for role in ("push button", "button", "toggle button"):
            btn = find_first(frame, role=role, name="Build", max_depth=8)
            if btn is not None:
                invoke_action(btn)
                time.sleep(0.2)
                break
        diag_tab = _find_tab()
    if diag_tab is None:
        for tab in find_all(frame, role="page tab", max_depth=10):
            if re.match(r"^Code Diagnostics\b", _safe_node_name(tab).strip(), re.IGNORECASE):
                diag_tab = tab
                break
    if diag_tab is None:
        raise AssertionError("Code Diagnostics bottom tab not found")
    invoke_action(diag_tab, "Press")
    time.sleep(0.15)

    for node in find_all(frame, max_depth=12):
        role = _safe_node_role(node).lower()
        if role not in ("tree table", "tree", "table"):
            continue
        if "showing" not in get_state_names(node):
            continue
        headers = {
            _safe_node_name(h).strip().lower()
            for h in find_all(node, max_depth=3)
            if _safe_node_role(h).lower() in ("table column header", "column header")
        }
        if "severity" in headers and "message" in headers:
            return node
    raise AssertionError("Code Diagnostics tree table not found after selecting Code Diagnostics tab")


def _read_code_diagnostics_rows(tree: Any) -> tuple[int, list[str]]:
    cells = [
        _safe_node_name(c).strip()
        for c in find_all(tree, role="table cell", max_depth=6)
        if _safe_node_name(c).strip()
    ]
    row_count = max(
        sum(1 for c in cells if c.lower() in _DIAG_SEVERITIES),
        sum(1 for c in cells if _DIAG_LOC_RE.search(c)),
    )
    return row_count, cells


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    if not os.environ.get("DISPLAY") or not shutil.which("xdotool"):
        return False, "DISPLAY and xdotool are required for interactive LSP editor verification"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiLspFullLive(unittest.TestCase):
    """Live AT-SPI2 tests for full clangd LSP workflows, format_on_save, optional LSPs, and crash recovery."""

    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(f"\n[lsp_full] Coverage Summary:\n{format_lsp_report(cls._rows)}\n", flush=True)

    def test_01_completion_signature_definition_header_switch_code_actions_and_hierarchy(self) -> None:
        """Verify clangd symbols, Switch Header/Source, F12 Go to Definition, Call/Type Hierarchy, Autocomplete, Signature Help, and Quick Fix Code Action."""
        servers = detect_lsp_servers()
        if not servers["clangd"]:
            self.skipTest("clangd binary not installed on host")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-core-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_lsp_config(cfg_dir, completion_preview_mode="always", min_chars=5, format_on_save=False)

            hdr = ws_dir / "lsp_probe.hpp"
            hdr.write_text(
                "#pragma once\n\n"
                "class BaseFlux {\n"
                "public:\n"
                "    virtual ~BaseFlux() = default;\n"
                "    virtual double step(double x) const = 0;\n"
                "};\n\n"
                "class DerivedFlux : public BaseFlux {\n"
                "public:\n"
                "    double step(double x) const override;\n"
                "};\n\n"
                "/** Adds two integers with scaling. */\n"
                "int compute_lsp_sum(int lhs, int rhs);\n",
                encoding="utf-8",
            )
            src = ws_dir / "lsp_probe.cpp"
            src.write_text(
                '#include "lsp_probe.hpp"\n\n'
                "double DerivedFlux::step(double x) const {\n"
                "    return x * 2.0;\n"
                "}\n\n"
                "/** Adds two integers with scaling. */\n"
                "int compute_lsp_sum(int lhs, int rhs) {\n"
                "    return (lhs + rhs) * 2;\n"
                "}\n\n"
                "/** Unique helper scaling and incrementing input v. */\n"
                "int helper_lsp_unique_token(int v) {\n"
                "    return compute_lsp_sum(v, 1);\n"
                "}\n\n"
                "int main() {\n"
                "    DerivedFlux solver;\n"
                "    int x = compute_lsp_sum(3, 4);\n"
                "    return x + static_cast<int>(solver.step(1.0));\n"
                "}\n",
                encoding="utf-8",
            )
            qf_src = ws_dir / "quickfix_probe.cpp"
            qf_src.write_text(
                "int main() {\n"
                "    std::vector<int> items = {1, 2, 3};\n"
                "    return static_cast<int>(items.size());\n"
                "}\n",
                encoding="utf-8",
            )
            _write_compile_commands(ws_dir, [src, qf_src])

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, src)
                clangd_pids = wait_for(
                    lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                    timeout=8.0,
                    interval=0.2,
                    description="child clangd process spawned",
                )
                self.assertGreater(len(clangd_pids), 0)
                time.sleep(1.2)  # Allow clangd initial parse and background index

                # 1. Document / Workspace symbols via Command Palette '@'
                _dlg, fedit, plist, esc_btn = _open_command_palette(sess)
                try:
                    set_text(fedit, "@compute_lsp_sum")
                    def _read_sym_hits() -> list[str] | None:
                        names = [_safe_node_name(i) for i in find_all(plist, role="list item", max_depth=2)]
                        return names if any("compute_lsp_sum" in n for n in names) else None

                    sym_hits = wait_for(
                        _read_sym_hits,
                        timeout=4.0,
                        interval=0.1,
                        description="Document/Workspace symbol 'compute_lsp_sum'",
                    )
                    self.assertTrue(any("compute_lsp_sum" in s for s in sym_hits))
                finally:
                    _close_command_palette(sess, esc_btn)

                # 2. File -> Switch Header / Source (.cpp <-> .hpp tab switch)
                self.assertTrue(_is_editor_tab_selected(sess.frame, src.name))
                _invoke_menu(sess.frame, "File", "Switch Header / Source")
                wait_for(
                    lambda: _is_editor_tab_selected(sess.frame, hdr.name),
                    timeout=5.0,
                    interval=0.1,
                    description="Switch Header / Source activated lsp_probe.hpp",
                )
                self.assertTrue(_is_editor_tab_selected(sess.frame, hdr.name))
                _invoke_menu(sess.frame, "File", "Switch Header / Source")
                wait_for(
                    lambda: _is_editor_tab_selected(sess.frame, src.name),
                    timeout=5.0,
                    interval=0.1,
                    description="Switch Header / Source returned to lsp_probe.cpp",
                )
                self.assertTrue(_is_editor_tab_selected(sess.frame, src.name))
                self._rows.append(
                    {
                        "feature": "Switch Header/Source",
                        "server": "clangd",
                        "details": "lsp_probe.cpp <-> lsp_probe.hpp tab roundtrip verified",
                        "status": "PASS",
                    }
                )

                # 3. Go to Definition (F12 action) from call site line 19 -> definition line 8
                # Invoke via Edit -> Go to Definition (the F12 QAction) rather than raw XTest F12
                # to avoid colliding with KDE Plasma's Show Desktop (Ctrl+F12) global shortcut.
                _navigate_to_line_dialog(sess, 19)
                self.assertEqual(_read_cursor_line_dialog(sess), 19)
                # Re-confirm line 19 with OK so MainWindow calls srcView->setFocus() with caret at col 0.
                _navigate_to_line_dialog(sess, 19)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                for _ in range(16):  # Col 16: inside 'compute_lsp_sum' on '    int x = compute_lsp_sum(3, 4);'
                    _xdo("key", "Right")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "Edit", "Go to Definition")
                def_line = wait_for(
                    lambda: (ln if (ln := _read_cursor_line_dialog(sess)) == 8 else None),
                    timeout=6.0,
                    interval=0.25,
                    description="Go to Definition (F12) jumped to line 8 (compute_lsp_sum)",
                )
                self.assertEqual(def_line, 8)
                self._rows.append(
                    {
                        "feature": "F12 Go to Definition",
                        "server": "clangd",
                        "details": "call site line 19 -> definition line 8 verified",
                        "status": "PASS",
                    }
                )

                # 4. Navigate: Show Call Hierarchy (HierarchyExplorerWidget)
                _navigate_to_line_dialog(sess, 8)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                for _ in range(8):  # Col 8: inside 'compute_lsp_sum' on line 8
                    _xdo("key", "Right")
                time.sleep(0.15)
                _execute_palette_command(sess, wid, "Navigate: Show Call Hierarchy")
                _h_node, call_cells, call_labels = wait_for(
                    lambda: (
                        res
                        if (res := _find_hierarchy_explorer(sess.frame)) is not None
                        and any("compute_lsp_sum" in c for c in res[1])
                        and any(("helper_lsp_unique_token" in c or "main" in c) for c in res[1])
                        else None
                    ),
                    timeout=8.0,
                    interval=0.2,
                    description="HierarchyExplorerWidget populated Call Hierarchy for compute_lsp_sum",
                )
                self.assertTrue(
                    any("compute_lsp_sum" in c for c in call_cells),
                    f"Call Hierarchy missing root compute_lsp_sum: cells={call_cells!r} labels={call_labels!r}",
                )
                self.assertTrue(
                    any(("helper_lsp_unique_token" in c or "main" in c) for c in call_cells),
                    f"Call Hierarchy missing callers: cells={call_cells!r} labels={call_labels!r}",
                )

                # 5. Navigate: Show Type Hierarchy (HierarchyExplorerWidget)
                _navigate_to_line_dialog(sess, 18)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                for _ in range(8):  # Col 8: inside 'DerivedFlux' on line 18
                    _xdo("key", "Right")
                time.sleep(0.15)
                _execute_palette_command(sess, wid, "Navigate: Show Type Hierarchy")
                _th_node, type_cells, type_labels = wait_for(
                    lambda: (
                        res
                        if (res := _find_hierarchy_explorer(sess.frame)) is not None
                        and any("DerivedFlux" in c for c in res[1])
                        and any("BaseFlux" in c for c in res[1])
                        else None
                    ),
                    timeout=8.0,
                    interval=0.2,
                    description="HierarchyExplorerWidget populated Type Hierarchy (DerivedFlux -> BaseFlux)",
                )
                self.assertTrue(any("DerivedFlux" in c for c in type_cells), f"Type Hierarchy cells={type_cells!r}")
                self.assertTrue(any("BaseFlux" in c for c in type_cells), f"Type Hierarchy cells={type_cells!r}")
                self._rows.append(
                    {
                        "feature": "Call & Type Hierarchy",
                        "server": "clangd",
                        "details": f"Callers={len(call_cells)} cells, Types={len(type_cells)} cells populated",
                        "status": "PASS",
                    }
                )

                # 6. Autocomplete: verify min_chars=5 gating, preview_mode="always" drawer, and strict acceptance
                _focus_editor_for_tab(sess, wid, src.name)
                _xdo("mousemove", "--window", wid, "500", "40")
                _xdo("key", "ctrl+End")
                _xdo("key", "Up")
                _xdo("key", "Home")
                _xdo("key", "Return")
                _xdo("key", "Up")
                # 6a. Below min_chars=5 ('hel' = 3 chars): popup must NOT auto-open
                _xdo("type", "--delay", "20", "    int y = hel")
                time.sleep(0.6)
                early_popup = _find_completion_popup(sess.app, sess.frame)
                self.assertIsNone(
                    early_popup,
                    "LSP completion popup auto-opened after 3 chars ('hel') despite [editor.completion] min_chars=5",
                )
                # 6b. Cross min_chars=5 ('helper_' = 7 chars): popup MUST auto-open with helper_lsp_unique_token
                _xdo("type", "--delay", "20", "per_")
                comp_popup = wait_for(
                    lambda: (
                        p
                        if (p := _find_completion_popup(sess.app, sess.frame)) is not None
                        and any("helper_lsp_unique_token" in item for item in _read_completion_popup_items(p))
                        else None
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="LSP completion popup containing 'helper_lsp_unique_token' (min_chars=5)",
                )
                comp_items = _read_completion_popup_items(comp_popup)
                self.assertTrue(
                    any("helper_lsp_unique_token" in item for item in comp_items),
                    f"Completion popup missing 'helper_lsp_unique_token': {comp_items}",
                )
                # 6c. preview_mode="always" MUST show LspCompletionPreviewDrawer without hovering
                drawer_always = wait_for(
                    lambda: _find_preview_drawer(sess.app, sess.frame, comp_popup),
                    timeout=3.0,
                    interval=0.1,
                    description="LspCompletionPreviewDrawer visible under preview_mode='always'",
                )
                self.assertIsNotNone(drawer_always)

                _xdo("key", "Return")
                time.sleep(0.2)
                _xdo("type", "--delay", "15", "(1);")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "File", "Save Source File")
                wait_for(
                    lambda: "helper_lsp_unique_token(1);" in src.read_text(encoding="utf-8"),
                    timeout=4.0,
                    interval=0.1,
                    description="accepted completion 'helper_lsp_unique_token(1);' saved to disk",
                )
                self._rows.append(
                    {
                        "feature": "Autocomplete",
                        "server": "clangd",
                        "details": "min_chars=5 gated, preview_mode=always drawer shown, token accepted on disk",
                        "status": "PASS",
                    }
                )

                # 7. Signature Help: open '(' on multi-arg compute_lsp_sum( and assert parameter labels render
                _focus_editor_for_tab(sess, wid, src.name)
                _xdo("key", "End")
                _xdo("key", "Return")
                _xdo("type", "--delay", "18", "    int z = compute_lsp_sum(")
                _sig_popup, sig_texts = wait_for(
                    lambda: (
                        res
                        if (res := _find_signature_popup(sess.app, sess.frame)) is not None
                        and any(("lhs" in t and "rhs" in t) for t in res[1])
                        else None
                    ),
                    timeout=6.0,
                    interval=0.1,
                    description="LspSignaturePopup showing 'lhs' and 'rhs' parameter labels after '('",
                )
                joined_sig = " | ".join(sig_texts)
                self.assertIn("lhs", joined_sig, f"Signature Help missing 'lhs' parameter: {sig_texts!r}")
                self.assertIn("rhs", joined_sig, f"Signature Help missing 'rhs' parameter: {sig_texts!r}")
                _xdo("type", "--delay", "15", "1, ")
                time.sleep(0.25)
                sig_after_comma = _find_signature_popup(sess.app, sess.frame)
                self.assertIsNotNone(sig_after_comma, "Signature Help popup disappeared after typing comma")
                _xdo("key", "Escape")
                wait_for(
                    lambda: _find_signature_popup(sess.app, sess.frame) is None,
                    timeout=3.0,
                    interval=0.08,
                    description="LspSignaturePopup dismissed on Escape",
                )
                self._rows.append(
                    {
                        "feature": "Signature Help",
                        "server": "clangd",
                        "details": f"popup rendered parameter labels ({joined_sig[:70]})",
                        "status": "PASS",
                    }
                )

                # 8. LSP Code Action Quick Fix: verify Code Diagnostics table rows > 0 and apply quick fix to disk
                _open_file_in_editor(sess, qf_src)
                diag_tree = _select_code_diagnostics_panel(sess.frame)
                qf_diag_rows, qf_diag_cells = wait_for(
                    lambda: (
                        res
                        if (res := _read_code_diagnostics_rows(diag_tree))[0] > 0
                        and any(qf_src.name in c for c in res[1])
                        else None
                    ),
                    timeout=10.0,
                    interval=0.2,
                    description="Code Diagnostics table rows > 0 for quickfix_probe.cpp",
                )
                self.assertGreater(qf_diag_rows, 0, f"Expected diagnostics rows > 0, got {qf_diag_cells!r}")

                _navigate_to_line_dialog(sess, 2)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                for _ in range(11):  # Col 11: inside 'vector' on '    std::vector<int> items = {1, 2, 3};'
                    _xdo("key", "Right")
                time.sleep(0.2)
                _xdo("key", "alt+Return")
                _ca_popup, ca_items = wait_for(
                    lambda: (
                        res
                        if (res := _find_code_action_popup(sess.app, sess.frame)) is not None
                        and any("vector" in it.lower() or "include" in it.lower() for it in res[1])
                        else None
                    ),
                    timeout=6.0,
                    interval=0.1,
                    description="LspCodeActionPopup showing Quick Fix for missing <vector>",
                )
                self.assertTrue(
                    any("vector" in it.lower() or "include" in it.lower() for it in ca_items),
                    f"Code Action popup missing <vector> quick fix: {ca_items!r}",
                )
                _xdo("key", "Return")
                wait_for(
                    lambda: _find_code_action_popup(sess.app, sess.frame) is None,
                    timeout=4.0,
                    interval=0.1,
                    description="LspCodeActionPopup closed after Return",
                )
                time.sleep(0.25)
                _invoke_menu(sess.frame, "File", "Save Source File")
                wait_for(
                    lambda: "#include <vector>" in qf_src.read_text(encoding="utf-8"),
                    timeout=5.0,
                    interval=0.15,
                    description="Quick Fix '#include <vector>' persisted to quickfix_probe.cpp on disk",
                )
                self.assertIn("#include <vector>", qf_src.read_text(encoding="utf-8"))
                self._rows.append(
                    {
                        "feature": "LSP Code Action Quick Fix",
                        "server": "clangd",
                        "details": f"diag_rows={qf_diag_rows}, applied {ca_items[0]!r} to disk",
                        "status": "PASS",
                    }
                )

    def test_02_lsp_rename_symbol_and_format_on_save(self) -> None:
        """Verify LSP Rename Symbol updates all occurrences and format_on_save formats unformatted C on disk."""
        servers = detect_lsp_servers()
        if not servers["clangd"]:
            self.skipTest("clangd binary not installed on host")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-rename-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_lsp_config(cfg_dir, completion_preview_mode="hover_only", min_chars=2, format_on_save=True)

            before_src = (
                "/** Sample target function for LSP rename and hover_only preview verification. */\n"
                "int old_target_fn(int x) {\n"
                "    return x + 1;\n"
                "}\n\n"
                "int main(void) {\n"
                "    return old_target_fn(41);\n"
                "}\n"
            )
            rename_file = ws_dir / "rename_sample.c"
            rename_file.write_text(before_src, encoding="utf-8")

            unformatted_src = "int   messy_sum( int   a,int   b ){return a+b;}\nint main(void){return messy_sum(1,2);}\n"
            fmt_file = ws_dir / "messy_format.c"
            fmt_file.write_text(unformatted_src, encoding="utf-8")
            _write_compile_commands(ws_dir, [rename_file, fmt_file])

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, rename_file)
                wait_for(
                    lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                    timeout=8.0,
                    interval=0.2,
                    description="clangd active for rename",
                )
                time.sleep(1.0)

                # Position cursor on 'old_target_fn' (line 2, col 6)
                _focus_editor_for_tab(sess, wid, rename_file.name)
                _xdo("key", "ctrl+Home")
                _xdo("key", "Down")
                for _ in range(6):
                    _xdo("key", "Right")
                time.sleep(0.15)

                # Open Refactor -> [LSP] Rename Symbol... via non-blocking modal dialog helper
                rename_dlg, helper = _open_menu_dialog(
                    sess.app,
                    sess.frame,
                    sess.pid,
                    "Refactor",
                    "[LSP] Rename Symbol...",
                    title_contains="Rename",
                    timeout=6.0,
                    retries=2,
                )
                try:
                    edit = find_first(rename_dlg, role="text", max_depth=6)
                    self.assertIsNotNone(edit)
                    set_text(edit, "renamed_target_fn")
                    ok_btn = find_first(rename_dlg, role="button", name="OK", max_depth=6)
                    self.assertIsNotNone(ok_btn)
                    invoke_action(ok_btn, "Press")

                    # Accept Refactor Preview dialog if shown
                    try:
                        preview_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(sess.app, sess.frame)
                                    if d != rename_dlg
                                ),
                                None,
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="Rename Symbol preview dialog",
                        )
                        apply_btn = None
                        for lbl in ("Apply", "Apply Changes", "OK", "Yes"):
                            cand = find_first(preview_dlg, role="button", name=lbl, max_depth=8)
                            if cand is not None and is_enabled(cand):
                                apply_btn = cand
                                break
                        if apply_btn is None:
                            apply_btn = find_first(preview_dlg, role="button", name_regex=r"(?i)apply|ok", max_depth=8)
                        self.assertIsNotNone(apply_btn, "Rename preview dialog missing Apply/OK button")
                        invoke_action(apply_btn, "Press")
                        wait_for(
                            lambda: len(_find_visible_dialogs(sess.app, sess.frame)) == 0,
                            timeout=4.0,
                            interval=0.1,
                            description="Rename preview dialog closed",
                        )
                    except TimeoutError:
                        pass
                finally:
                    _finish_helper(helper)

                time.sleep(0.25)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.35)
                after_rename = rename_file.read_text(encoding="utf-8")
                rn_res = verify_rename_applied(before_src, after_rename, "old_target_fn", "renamed_target_fn")
                self.assertTrue(rn_res["ok"], f"Expected full LSP rename on disk, got {rn_res}: {after_rename!r}")
                self._rows.append(
                    {
                        "feature": "LSP Rename Symbol",
                        "server": "clangd",
                        "details": f"renamed {rn_res['new_count']} occurrences (0 strays)",
                        "status": "PASS",
                    }
                )

                # 2. Verify min_chars=2 auto-triggers at 3 chars AND preview_mode="hover_only" keeps drawer hidden
                _focus_editor_for_tab(sess, wid, rename_file.name)
                _xdo("mousemove", "--window", wid, "500", "40")
                _xdo("key", "ctrl+End")
                _xdo("key", "Up")
                _xdo("key", "Home")
                _xdo("key", "Return")
                _xdo("key", "Up")
                _xdo("type", "--delay", "20", "    int k = ren")
                hover_popup = wait_for(
                    lambda: (
                        p
                        if (p := _find_completion_popup(sess.app, sess.frame)) is not None
                        and any("renamed_target_fn" in item for item in _read_completion_popup_items(p))
                        else None
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="LSP completion popup auto-triggered at 3 chars under min_chars=2",
                )
                time.sleep(0.5)
                drawer_hover_only = _find_preview_drawer(sess.app, sess.frame, hover_popup)
                self.assertIsNone(
                    drawer_hover_only,
                    "LspCompletionPreviewDrawer unexpectedly visible without hover under [editor.completion] preview_mode='hover_only'",
                )
                _xdo("key", "Escape")
                wait_for(
                    lambda: _find_completion_popup(sess.app, sess.frame) is None,
                    timeout=3.0,
                    interval=0.08,
                    description="hover_only completion popup dismissed",
                )
                time.sleep(0.15)
                self._rows.append(
                    {
                        "feature": "Completion Config Modes",
                        "server": "clangd",
                        "details": "min_chars=2 triggered at 3 chars; preview_mode=hover_only suppressed drawer",
                        "status": "PASS",
                    }
                )

                # 3. format_on_save=true strictly on Ctrl+S alone (no Edit -> Format Document fallback)
                _open_file_in_editor(sess, fmt_file)
                time.sleep(0.4)
                _focus_editor_for_tab(sess, wid, fmt_file.name)
                _xdo("key", "ctrl+End")
                _xdo("key", "Return")
                time.sleep(0.15)
                _xdo("key", "ctrl+s")
                wait_for(
                    lambda: "int   messy_sum( int   a,int   b )" not in fmt_file.read_text(encoding="utf-8"),
                    timeout=5.0,
                    interval=0.15,
                    description="format_on_save normalizing messy_format.c on Ctrl+S",
                )
                after_fmt = fmt_file.read_text(encoding="utf-8")
                self.assertNotIn(
                    "int   messy_sum( int   a,int   b )",
                    after_fmt,
                    f"Expected format_on_save on Ctrl+S alone to normalize spacing, got {after_fmt!r}",
                )
                self._rows.append(
                    {
                        "feature": "format_on_save",
                        "server": "clang-format",
                        "details": "unformatted C normalized on disk via Ctrl+S alone",
                        "status": "PASS",
                    }
                )

    def test_03_optional_non_clangd_lsp_servers(self) -> None:
        """Verify clangd emits zero bogus C++ errors on .rs/.zig/.odin files and smoke-check optional LSP servers."""
        servers = detect_lsp_servers()
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        sample_specs = (
            ("rust-analyzer", "sample.rs", "fn main() {\n    let x: i32 = 1;\n    let _ = x;\n}\n"),
            ("zls", "sample.zig", "pub fn main() void {\n    const x: i32 = 1;\n    _ = x;\n}\n"),
            ("ols", "sample.odin", "package main\nmain :: proc() {\n    x := 1\n    _ = x\n}\n"),
        )

        # 1. Mixed-workspace clangd isolation: even with clangd running for a C file,
        # opening .rs, .zig, and .odin must produce zero clangd / C++ diagnostics on them.
        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-noncpp-iso-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_lsp_config(cfg_dir, completion_preview_mode="always", min_chars=2, format_on_save=False)

            c_anchor = ws_dir / "c_anchor.c"
            c_anchor.write_text("int c_anchor_fn(int v) { return v + 1; }\nint main(void) { return c_anchor_fn(0); }\n", encoding="utf-8")
            _write_compile_commands(ws_dir, [c_anchor])

            non_cpp_files: list[tuple[str, Path]] = []
            for srv_name, fname, content in sample_specs:
                fpath = ws_dir / fname
                fpath.write_text(content, encoding="utf-8")
                non_cpp_files.append((srv_name, fpath))

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                if servers["clangd"]:
                    _open_file_in_editor(sess, c_anchor)
                    wait_for(
                        lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                        timeout=8.0,
                        interval=0.2,
                        description="clangd active on c_anchor.c before non-C++ isolation check",
                    )
                    time.sleep(0.5)

                for _srv_name, fpath in non_cpp_files:
                    _open_file_in_editor(sess, fpath)
                    time.sleep(0.6)

                diag_tree = _select_code_diagnostics_panel(sess.frame)
                _row_count, diag_cells = _read_code_diagnostics_rows(diag_tree)
                bogus_hits = [
                    cell
                    for cell in diag_cells
                    if any(fname in cell for _srv, fname, _src in sample_specs)
                    or "unknown type name 'fn'" in cell.lower()
                    or "unknown type name 'pub'" in cell.lower()
                    or "unknown type name 'package'" in cell.lower()
                ]
                self.assertEqual(
                    bogus_hits,
                    [],
                    f"clangd emitted bogus C++ diagnostics on non-C/C++ files: cells={diag_cells!r}",
                )
                _assert_frame_responsive(sess.frame)
            self._rows.append(
                {
                    "feature": "Non-C++ clangd Isolation",
                    "server": "clangd",
                    "details": "0 bogus C++ diagnostics across sample.rs, sample.zig, sample.odin",
                    "status": "PASS",
                }
            )

        # 2. Standalone per-language isolation + optional LSP server smoke check
        for srv_name, fname, content in sample_specs:
            bin_path = servers.get(srv_name)
            with tempfile.TemporaryDirectory(prefix=f"gridlock-lsp-{srv_name}-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                ws_dir.mkdir(parents=True, exist_ok=True)
                fpath = ws_dir / fname
                fpath.write_text(content, encoding="utf-8")
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _open_file_in_editor(sess, fpath)
                    time.sleep(0.7)
                    diag_tree = _select_code_diagnostics_panel(sess.frame)
                    row_count, diag_cells = _read_code_diagnostics_rows(diag_tree)
                    self.assertEqual(
                        row_count,
                        0,
                        f"Expected 0 bogus clangd/C++ diagnostics on valid {fname}, found rows={row_count} cells={diag_cells!r}",
                    )
                    _assert_frame_responsive(sess.frame)
            if not bin_path:
                self._rows.append(
                    {
                        "feature": "Optional LSP",
                        "server": srv_name,
                        "details": f"SKIP: binary '{srv_name}' not installed (clangd isolated on {fname})",
                        "status": "SKIP",
                    }
                )
            else:
                self._rows.append(
                    {
                        "feature": "Optional LSP",
                        "server": srv_name,
                        "details": f"opened {fname} cleanly, 0 clangd errors ({bin_path})",
                        "status": "PASS",
                    }
                )

    def test_04_clangd_crash_restart_and_missing_binary_fallback(self) -> None:
        """Kill child clangd mid-session to verify crash recovery, and launch with nonexistent clangd_path."""
        servers = detect_lsp_servers()
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-crash-") as tmp:
            tmp_path = Path(tmp)
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            src = ws_dir / "crash_probe.c"
            src.write_text("int probe_fn(int x) { return x + 2; }\nint main(void) { return probe_fn(1); }\n", encoding="utf-8")
            _write_compile_commands(ws_dir, [src])

            # 1. Mid-session SIGKILL of child clangd -> verify GridLock stays responsive & restarts clangd
            if servers["clangd"]:
                cfg_ok = tmp_path / "cfg_ok"
                write_lsp_config(cfg_ok, completion_preview_mode="always", min_chars=2, format_on_save=False)
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_ok)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _open_file_in_editor(sess, src)
                    before_pids = wait_for(
                        lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                        timeout=8.0,
                        interval=0.2,
                        description="initial clangd PID before SIGKILL",
                    )
                    killed_pid = before_pids[0]
                    os.kill(killed_pid, signal.SIGKILL)
                    wait_for(
                        lambda: killed_pid not in _find_child_pids_by_name(sess.pid, "clangd"),
                        timeout=4.0,
                        interval=0.1,
                        description="killed clangd PID exited",
                    )
                    restarted_pids = wait_for(
                        lambda: (
                            pids
                            if (pids := [p for p in _find_child_pids_by_name(sess.pid, "clangd") if p != killed_pid])
                            else None
                        ),
                        timeout=10.0,
                        interval=0.2,
                        description="restarted child clangd PID after crash",
                    )
                    self.assertNotIn(killed_pid, restarted_pids)
                    _assert_frame_responsive(sess.frame)
                    self._rows.append(
                        {
                            "feature": "Crash/Restart",
                            "server": "clangd",
                            "details": f"SIGKILL PID {killed_pid} -> restarted PID {restarted_pids[0]}",
                            "status": "PASS",
                        }
                    )

            # 2. Nonexistent clangd binary path -> graceful fallback without crash
            cfg_missing = tmp_path / "cfg_missing"
            write_lsp_config(
                cfg_missing,
                completion_preview_mode="always",
                min_chars=2,
                format_on_save=False,
                lsp_bin_override="/nonexistent/gridlock_missing_clangd_999",
            )
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_missing)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _open_file_in_editor(sess, src)
                time.sleep(0.5)
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "feature": "Missing Binary Fallback",
                        "server": "/nonexistent/...",
                        "details": "opened C source cleanly without crash or modal hang",
                        "status": "PASS",
                    }
                )

    def test_05_lsp_symbol_hover_tooltip(self) -> None:
        """Verify hovering a documented C++ symbol renders an LSP hover tooltip with type/doc text."""
        servers = detect_lsp_servers()
        if not servers["clangd"]:
            self.skipTest("clangd binary not installed on host")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-hover-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_lsp_config(cfg_dir, completion_preview_mode="always", min_chars=2, format_on_save=False)

            src = ws_dir / "hover_probe.cpp"
            src.write_text(
                "/** Computes scaled sum of lhs and rhs. */\n"
                "int compute_hover_sum(int lhs, int rhs) {\n"
                "    return (lhs + rhs) * 2;\n"
                "}\n"
                "int main() {\n"
                "    int unused_diag_probe = 0;\n"
                "    return compute_hover_sum(3, 4);\n"
                "}\n",
                encoding="utf-8",
            )
            _write_compile_commands(ws_dir, [src])

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, src)
                wait_for(
                    lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                    timeout=8.0,
                    interval=0.2,
                    description="clangd active for hover",
                )
                # Wait until clangd finishes parsing (diagnostic on line 6 published)
                diag_tree = _select_code_diagnostics_panel(sess.frame)
                wait_for(
                    lambda: _read_code_diagnostics_rows(diag_tree)[0] > 0,
                    timeout=8.0,
                    interval=0.2,
                    description="clangd parsed hover_probe.cpp",
                )

                _focus_editor_for_tab(sess, wid, src.name)
                _xdo("key", "ctrl+Home")
                time.sleep(0.15)

                tab = _find_editor_tab(sess.frame, src.name)
                self.assertIsNotNone(tab)
                assert tab is not None
                fext = sess.frame.queryComponent().getExtents(0)
                text_ext = tab.queryComponent().getExtents(0)
                base_rx = max(1, int(text_ext.x) - int(fext.x))
                # Editor viewport starts below tab bar + breadcrumb bar (~30px).
                # Line 7 ('    return compute_hover_sum(3, 4);') is ~6 line heights below line 1.
                base_ry = max(1, int(text_ext.y) + int(text_ext.height) - int(fext.y))

                # 1. Calibrate mouse hover on diagnostic line 6 ('unused_diag_probe') so we know coordinates hit text
                diag_hover_y: int | None = None
                for dy in range(115, 195, 10):
                    _xdo("mousemove", "--window", wid, str(base_rx + 150), str(base_ry + dy))
                    time.sleep(0.55)
                    hov = _find_hover_tooltip_popup(sess.app, sess.frame)
                    if hov is not None and any("unused" in t.lower() for t in hov[1]):
                        diag_hover_y = dy
                        break
                self.assertIsNotNone(
                    diag_hover_y,
                    "Failed to calibrate mouse hover on diagnostic line 6 (LspDiagnosticHoverCard did not appear)",
                )
                assert diag_hover_y is not None

                # Dismiss diagnostic card before hovering clean symbol on line 7
                _xdo("mousemove", "--window", wid, "500", "40")
                time.sleep(0.35)

                # 2. Hover clean documented symbol 'compute_hover_sum' on line 7 (1 line below line 6)
                symbol_hover_texts: list[str] = []
                for dy in (diag_hover_y + 16, diag_hover_y + 20, diag_hover_y + 24):
                    for dx in (165, 200, 235):
                        _xdo("mousemove", "--window", wid, str(base_rx + dx), str(base_ry + dy))
                        time.sleep(0.65)
                        hov = _find_hover_tooltip_popup(sess.app, sess.frame)
                        if hov is not None:
                            joined = " ".join(hov[1]).lower()
                            if any(tok in joined for tok in ("compute_hover_sum", "int lhs", "scaled sum")):
                                symbol_hover_texts = hov[1]
                                break
                    if symbol_hover_texts:
                        break

                self.assertTrue(
                    bool(symbol_hover_texts),
                    "LSP symbol hover tooltip did not render type/doc text for 'compute_hover_sum' on line 7 "
                    "(diagnostic hover calibrated cleanly on line 6; SourceCodeView::handleHoverTimeout does not "
                    "currently dispatch ClangdLspClient::requestHoverAsync outside GDB sessions)",
                )
                compact_hover = " ".join(" ".join(symbol_hover_texts).split())
                self._rows.append(
                    {
                        "feature": "LSP Symbol Hover",
                        "server": "clangd",
                        "details": f"tooltip rendered: {compact_hover[:72]}",
                        "status": "PASS",
                    }
                )

    def test_06_lsp_find_references_ui(self) -> None:
        """Verify GridLock exposes and executes an LSP Find References UI action backed by textDocument/references."""
        servers = detect_lsp_servers()
        if not servers["clangd"]:
            self.skipTest("clangd binary not installed on host")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-refs-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_lsp_config(cfg_dir, completion_preview_mode="always", min_chars=2, format_on_save=False)

            src = ws_dir / "refs_probe.cpp"
            src.write_text(
                "int ref_target_fn(int a) {\n"
                "    return a + 1;\n"
                "}\n"
                "int caller_a(int v) { return ref_target_fn(v); }\n"
                "int main() { return ref_target_fn(1) + caller_a(2); }\n",
                encoding="utf-8",
            )
            _write_compile_commands(ws_dir, [src])

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, src)
                wait_for(
                    lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                    timeout=8.0,
                    interval=0.2,
                    description="clangd active for references check",
                )
                time.sleep(0.8)

                _navigate_to_line_dialog(sess, 1)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                _xdo("key", "Home")
                for _ in range(6):
                    _xdo("key", "Right")
                time.sleep(0.15)

                # Probe Command Palette for a real LSP Find References command (distinct from text grep '/symbol')
                _dlg, fedit, plist, esc_btn = _open_command_palette(sess)
                try:
                    set_text(fedit, ">References")
                    time.sleep(0.35)
                    palette_names = [
                        _safe_node_name(it).strip()
                        for it in find_all(plist, role="list item", max_depth=2)
                        if _safe_node_name(it).strip()
                    ]
                finally:
                    _close_command_palette(sess, esc_btn)

                # Probe Edit / Refactor / View top-level menus for any Find References item
                mb = find_first(sess.frame, role="menu bar", max_depth=3)
                ref_word_re = re.compile(r"\breferences?\b", re.IGNORECASE)
                menu_ref_hits: list[str] = []
                if mb is not None:
                    for top_name in ("Edit", "Refactor", "View"):
                        m = find_first(mb, role="menu item", name=top_name, max_depth=2)
                        if m is None:
                            continue
                        for item in find_all(m, role="menu item", max_depth=4):
                            nm = _safe_node_name(item).strip()
                            if ref_word_re.search(nm) and "manual" not in nm.lower():
                                menu_ref_hits.append(f"{top_name} -> {nm}")

                lsp_palette_hits = [
                    n for n in palette_names
                    if ref_word_re.search(n) and "manual" not in n.lower() and "git" not in n.lower()
                ]
                self.assertTrue(
                    bool(lsp_palette_hits or menu_ref_hits),
                    "No LSP Find References UI action found in Command Palette or Edit/Refactor/View menus "
                    f"(palette_hits={palette_names!r}, menu_hits={menu_ref_hits!r}; "
                    "ClangdLspClient::findReferences is not yet wired to a UI action/panel)",
                )

                # Actually invoke Edit -> Find References on 'ref_target_fn' and assert
                # ReferencesResultsWidget ("References Results" tree) populates all 3 occurrences.
                _navigate_to_line_dialog(sess, 1)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                for _ in range(6):  # Col 6: inside 'ref_target_fn'
                    _xdo("key", "Right")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "Edit", "Find References")

                def _read_references_results() -> list[str] | None:
                    ref_tree = find_first(sess.frame, role="tree table", name="References Results", max_depth=12)
                    if ref_tree is None:
                        ref_tree = find_first(sess.frame, role="tree", name="References Results", max_depth=12)
                    if ref_tree is None or "showing" not in get_state_names(ref_tree):
                        return None
                    cells = [
                        _safe_node_name(c).strip()
                        for c in find_all(ref_tree, role="table cell", max_depth=5)
                        if _safe_node_name(c).strip()
                    ]
                    if not cells:
                        cells = [
                            _safe_node_name(c).strip()
                            for c in find_all(ref_tree, role="tree item", max_depth=5)
                            if _safe_node_name(c).strip()
                        ]
                    line_hits = [c for c in cells if "refs_probe.cpp:" in c and "ref_target_fn" in c]
                    return line_hits if len(line_hits) >= 3 else None

                ref_rows = wait_for(
                    _read_references_results,
                    timeout=8.0,
                    interval=0.2,
                    description="ReferencesResultsWidget populated >= 3 references for ref_target_fn",
                )
                joined_refs = "\n".join(ref_rows)
                self.assertIn("refs_probe.cpp:1:", joined_refs, f"Missing declaration ref: {ref_rows!r}")
                self.assertIn("refs_probe.cpp:4:", joined_refs, f"Missing caller_a ref: {ref_rows!r}")
                self.assertIn("refs_probe.cpp:5:", joined_refs, f"Missing main ref: {ref_rows!r}")
                self._rows.append(
                    {
                        "feature": "LSP Find References",
                        "server": "clangd",
                        "details": f"{len(ref_rows)} populated rows (lines 1, 4, 5) via Edit -> Find References",
                        "status": "PASS",
                    }
                )


if __name__ == "__main__":
    unittest.main()
