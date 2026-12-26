"""AT-SPI2 popup, hover, signature, hierarchy, and diagnostics helpers for LSP."""

from __future__ import annotations

import os
import re
import shutil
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
    invoke_action,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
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
