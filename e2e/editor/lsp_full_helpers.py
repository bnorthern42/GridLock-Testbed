"""Helper utilities for e2e/editor/test_gui_lsp_full.py."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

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
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.editor.test_gui_search_and_palette import (  # noqa: E402
    _activate_search_everywhere_window,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


LSP_SERVER_BINARIES: tuple[str, ...] = ("clangd", "rust-analyzer", "zls", "ols")


def detect_lsp_servers(
    which_fn: Callable[[str], str | None] | None = None,
) -> dict[str, str | None]:
    """Detect installed LSP server binaries (clangd, rust-analyzer, zls, ols)."""
    resolver = which_fn if which_fn is not None else shutil.which
    return {name: resolver(name) for name in LSP_SERVER_BINARIES}


def verify_rename_applied(
    before_text: str,
    after_text: str,
    old_name: str,
    new_name: str,
) -> dict[str, Any]:
    """Verify every whole-word occurrence of old_name was renamed to new_name with
    zero stray matches.
    """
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
    """Atomically write an isolated config.toml configuring LSP completion,
    format_on_save, and clangd_path.
    """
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
    """Scan /proc for direct/descendant child processes of parent_pid matching
    name_substr.
    """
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


def _navigate_to_line_dialog(
    session: GridLockSession,
    line_number: int,
) -> None:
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
    """Read current 1-based editor cursor line from Edit -> Go to Line... without
    altering position.
    """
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
    """Open Command Palette, filter for command_title, select it, and execute via
    Return.
    """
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


def _open_file_in_editor(
    session: GridLockSession,
    file_path: Path,
    *,
    timeout: float = 8.0,
) -> None:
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
            # Prefer the real native file dialog (exposes combo box 'Name:' ->
            # text) over the Qt wrapper dialog.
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


def _focus_editor_for_tab(
    session: GridLockSession,
    wid: str,
    filename: str,
) -> None:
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
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    _xdo("mousemove", "--window", wid, "640", "260", "click", "1")
    time.sleep(0.2)


def _open_command_palette(
    session: GridLockSession,
) -> tuple[Any, Any, Any, Any]:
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
        # Best-effort AT-SPI2/UI probe; continue on transient error.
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
    """Locate the visible LspCompletionPopup top-level widget via its AT-SPI2
    structure.
    """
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


def _find_preview_drawer(
    app: Any,
    main_frame: Any,
    completion_popup: Any | None,
) -> Any | None:
    """Locate the visible LspCompletionPreviewDrawer sidecar popup distinct from
    LspCompletionPopup.
    """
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
    """Collect visible non-empty text strings from labels, text areas, cells, and
    list items under root.
    """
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
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    return out


def _find_signature_popup(
    app: Any,
    main_frame: Any,
) -> tuple[Any, list[str]] | None:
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


def _find_code_action_popup(
    app: Any,
    main_frame: Any,
) -> tuple[Any, list[str]] | None:
    """Locate the visible LspCodeActionPopup and return (popup,
    action_item_names).
    """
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


def _find_hover_tooltip_popup(
    app: Any,
    main_frame: Any,
) -> tuple[Any, list[str]] | None:
    """Locate a visible non-dialog hover tooltip/card popup and return (popup,
    texts).
    """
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


def _find_hierarchy_explorer(
    frame: Any,
) -> tuple[Any, list[str], list[str]] | None:
    """Locate visible HierarchyExplorerWidget and return (container, tree_cells,
    status_labels).
    """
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
    """Ensure the bottom Code Diagnostics tab is selected and return its tree
    widget.
    """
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
