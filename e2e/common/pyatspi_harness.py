"""Reusable native pyatspi GUI driver harness for GridLock.

Builds on ``e2e/pyatspi_smoke.py`` (PID-matched AT-SPI2 discovery, window
verification, and tree dumping) to provide a ``GridLockSession`` context
manager, widget lookup/wait helpers, and safe AT-SPI2 interaction/state
primitives for comprehensive GUI E2E tests.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, TypeVar

from e2e.pyatspi_smoke import (
    _poll_gridlock_app,
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    _terminate_process,
    dump_tree,
    resolve_gridlock_bin,
    resolve_workspace_root,
    verify_main_window,
)


T = TypeVar("T")


def _matches_node(
    node: Any,
    role: str | None = None,
    name: str | None = None,
    compiled_regex: re.Pattern[str] | None = None,
) -> bool:
    if role is not None and _safe_node_role(node).lower() != role.lower():
        return False
    node_name = _safe_node_name(node)
    if name is not None and node_name != name:
        return False
    if compiled_regex is not None and compiled_regex.search(node_name) is None:
        return False
    return True


def find_all(
    root: Any,
    *,
    role: str | None = None,
    name: str | None = None,
    name_regex: str | None = None,
    max_depth: int = 8,
) -> list[Any]:
    """Return all descendant nodes matching the given filters.

    Args:
        root: Root AT-SPI2 accessible node to traverse.
        role: Optional case-insensitive accessible role name filter.
        name: Optional exact accessible node name filter.
        name_regex: Optional regular expression matched against node names.
        max_depth: Maximum traversal depth below ``root``.

    Returns:
        List of matching accessible nodes in pre-order traversal order.
    """
    if root is None:
        return []
    compiled = re.compile(name_regex) if name_regex is not None else None
    results: list[Any] = []

    def _walk(curr: Any, depth: int) -> None:
        if _matches_node(curr, role=role, name=name, compiled_regex=compiled):
            results.append(curr)
        if depth < max_depth:
            for child in _safe_children(curr):
                _walk(child, depth + 1)

    _walk(root, 0)
    return results


def find_first(
    root: Any,
    *,
    role: str | None = None,
    name: str | None = None,
    name_regex: str | None = None,
    max_depth: int = 8,
) -> Any | None:
    """Return the first descendant node matching the given filters.

    Args:
        root: Root AT-SPI2 accessible node to traverse.
        role: Optional case-insensitive accessible role name filter.
        name: Optional exact accessible node name filter.
        name_regex: Optional regular expression matched against node names.
        max_depth: Maximum traversal depth below ``root``.

    Returns:
        First matching accessible node, or ``None`` if no node matches.
    """
    if root is None:
        return None
    compiled = re.compile(name_regex) if name_regex is not None else None

    def _walk(curr: Any, depth: int) -> Any | None:
        if _matches_node(curr, role=role, name=name, compiled_regex=compiled):
            return curr
        if depth < max_depth:
            for child in _safe_children(curr):
                hit = _walk(child, depth + 1)
                if hit is not None:
                    return hit
        return None

    return _walk(root, 0)


def wait_for(
    predicate: Callable[[], T | None],
    *,
    timeout: float = 10.0,
    interval: float = 0.1,
    description: str = "condition",
) -> T:
    """Poll ``predicate`` until it returns a truthy value.

    Args:
        predicate: Zero-argument callable polled until it returns a value
            other than ``None`` or ``False``.
        timeout: Maximum wait duration in seconds.
        interval: Sleep interval between polls in seconds.
        description: Human-readable condition label for timeout errors.

    Returns:
        First truthy value returned by ``predicate``.

    Raises:
        TimeoutError: If ``timeout`` elapses before ``predicate`` succeeds.
    """
    deadline = time.monotonic() + timeout
    last_exc: Exception | None = None
    while True:
        try:
            result = predicate()
            if result is not None and result is not False:
                return result
        except Exception as exc:
            last_exc = exc
        if time.monotonic() >= deadline:
            detail = (
                f" (last error: {last_exc})" if last_exc is not None else ""
            )
            raise TimeoutError(
                f"Timed out after {timeout}s waiting for {description}{detail}"
            )
        time.sleep(interval)


def invoke_action(node: Any, action_name: str | None = None) -> None:
    """Invoke an AT-SPI2 Action on ``node``.

    Args:
        node: Target AT-SPI2 accessible node supporting the Action interface.
        action_name: Optional case-insensitive action name. Uses action
            index ``0`` when ``None``.

    Raises:
        RuntimeError: If the node exposes no Action interface, zero actions,
            or ``doAction`` returns ``False``.
        LookupError: If ``action_name`` is not among the node's actions.
    """
    try:
        action_iface = node.queryAction()
    except Exception as exc:
        raise RuntimeError(
            f"Node '{_safe_node_name(node)}' ({_safe_node_role(node)}) "
            "does not support AT-SPI2 Action"
        ) from exc

    count = int(getattr(action_iface, "nActions", 0))
    if count <= 0:
        raise RuntimeError(
            f"Node '{_safe_node_name(node)}' ({_safe_node_role(node)}) "
            "exposes zero actions"
        )

    target_idx = 0
    if action_name is not None:
        available: list[str] = []
        matched = -1
        for idx in range(count):
            name = str(action_iface.getName(idx) or "")
            available.append(name)
            if name.lower() == action_name.lower():
                matched = idx
                break
        if matched < 0:
            raise LookupError(
                f"Action '{action_name}' not found on "
                f"'{_safe_node_name(node)}'; available: {available}"
            )
        target_idx = matched

    ok = action_iface.doAction(target_idx)
    if ok is False:
        raise RuntimeError(
            f"doAction({target_idx}) returned False on '{_safe_node_name(node)}'"
        )


def set_text(node: Any, value: str) -> None:
    """Replace the text of an AT-SPI2 EditableText node safely.

    Args:
        node: Target AT-SPI2 accessible node supporting EditableText.
        value: Replacement text string to insert.

    Raises:
        RuntimeError: If EditableText is unavailable or text mutation fails.
    """
    try:
        editable = node.queryEditableText()
    except Exception as exc:
        raise RuntimeError(
            f"Node '{_safe_node_name(node)}' ({_safe_node_role(node)}) "
            "does not support AT-SPI2 EditableText"
        ) from exc

    char_count = 0
    try:
        text_iface = node.queryText()
        char_count = int(getattr(text_iface, "characterCount", 0))
    except Exception:
        char_count = int(getattr(editable, "characterCount", 0))

    if char_count > 0:
        deleted = editable.deleteText(0, char_count)
        if deleted is False:
            raise RuntimeError(
                f"deleteText(0, {char_count}) failed on "
                f"'{_safe_node_name(node)}'"
            )

    if value:
        inserted = editable.insertText(0, value, len(value))
        if inserted is False:
            raise RuntimeError(
                f"insertText failed on '{_safe_node_name(node)}'"
            )


def set_spin_value(node: Any, value: float | int) -> float:
    """Set the numeric value of an AT-SPI2 Value/spin-button node.

    Args:
        node: Target AT-SPI2 accessible node supporting the Value interface.
        value: Numeric value to assign to ``currentValue``.

    Returns:
        Resulting floating-point ``currentValue`` reported by the node.

    Raises:
        RuntimeError: If the node does not support the AT-SPI2 Value interface.
    """
    try:
        val_iface = node.queryValue()
    except Exception as exc:
        raise RuntimeError(
            f"Node '{_safe_node_name(node)}' ({_safe_node_role(node)}) "
            "does not support AT-SPI2 Value"
        ) from exc

    val_iface.currentValue = float(value)
    return float(val_iface.currentValue)


def get_state_names(node: Any) -> set[str]:
    """Return normalized lowercase AT-SPI2 state names for ``node``.

    Args:
        node: Target AT-SPI2 accessible node.

    Returns:
        Set of normalized lowercase hyphenated state names (for example,
        ``"enabled"`` or ``"checked"``).
    """
    names: set[str] = set()
    try:
        state_set = node.getState()
        raw_states = state_set.getStates()
    except Exception:
        return names

    for st in raw_states:
        nick = getattr(st, "value_nick", None)
        vname = getattr(st, "value_name", None)
        if nick:
            text = str(nick).strip().lower()
        elif vname:
            text = str(vname).strip().lower()
        else:
            text = str(st).strip().lower()
        for prefix in ("atspi_state_", "state_"):
            if text.startswith(prefix):
                text = text[len(prefix) :]
        text = text.replace("_", "-")
        if text:
            names.add(text)
    return names


def is_enabled(node: Any) -> bool:
    """Return whether ``node`` exposes the AT-SPI2 ``enabled`` state.

    Args:
        node: Target AT-SPI2 accessible node.

    Returns:
        ``True`` if the node is enabled, otherwise ``False``.
    """
    return "enabled" in get_state_names(node)


def is_checked(node: Any) -> bool:
    """Return whether ``node`` exposes the AT-SPI2 ``checked`` state.

    Args:
        node: Target AT-SPI2 accessible node.

    Returns:
        ``True`` if the node is checked, otherwise ``False``.
    """
    return "checked" in get_state_names(node)


def _find_main_frame(app_node: Any) -> Any | None:
    for child in _safe_children(app_node):
        if _safe_node_role(child).lower() in ("frame", "window") and _safe_children(child):
            return child
    return None


class GridLockSession:
    """Context manager launching GridLock with AT-SPI2 enabled and guaranteed
    process cleanup.
    """

    def __init__(
        self,
        *,
        gridlock_bin: str | None = None,
        workspace: str | Path | None = None,
        target: str | Path | None = None,
        timeout: float = 15.0,
        max_depth: int = 6,
        artifacts_dir: str | Path | None = None,
        pyatspi_mod: Any | None = None,
        extra_args: list[str] | None = None,
    ) -> None:
        self.workspace = Path(workspace).resolve() if workspace else resolve_workspace_root()
        self.target = str(target) if target is not None else None
        self.gridlock_bin = resolve_gridlock_bin(gridlock_bin, workspace_root=self.workspace)
        self.timeout = timeout
        self.max_depth = max_depth
        self.artifacts_dir = Path(artifacts_dir).resolve() if artifacts_dir else None
        self._pyatspi_mod = pyatspi_mod
        self._extra_args = list(extra_args or [])

        self.proc: subprocess.Popen[str] | None = None
        self.pid: int | None = None
        self.app: Any | None = None
        self.frame: Any | None = None
        self.stdout: str = ""
        self.stderr: str = ""

    def __enter__(self) -> GridLockSession:
        if self._pyatspi_mod is None:
            import pyatspi  # type: ignore[import-not-found]

            self._pyatspi_mod = pyatspi

        if (
            not self.gridlock_bin
            or not Path(self.gridlock_bin).is_file()
            or not os.access(self.gridlock_bin, os.X_OK)
        ):
            raise FileNotFoundError(
                "GridLock binary missing or not executable: "
                f"{self.gridlock_bin or '(unset)'}"
            )

        launch_env = {
            **os.environ,
            "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1",
        }
        primary_arg = self.target if self.target is not None else str(self.workspace)
        cmd = [self.gridlock_bin, primary_arg, *self._extra_args]
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(self.workspace),
            env=launch_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=False,
        )
        self.pid = self.proc.pid

        try:
            self.app = _poll_gridlock_app(
                self._pyatspi_mod, self.timeout, target_pid=self.pid
            )
            if self.app is None:
                raise TimeoutError(
                    f"Timed out after {self.timeout}s waiting for "
                    f"GridLock (pid={self.pid}) in AT-SPI2"
                )
            ok_win, win_msg = verify_main_window(self.app)
            if not ok_win:
                raise RuntimeError(win_msg)
            self.frame = _find_main_frame(self.app)
            if self.frame is None:
                raise RuntimeError(
                    "GridLock main frame disappeared after AT-SPI2 discovery"
                )
        except Exception:
            self._cleanup_and_capture(
                capture_failure=True, error_msg="Session startup failed"
            )
            raise

        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        self._cleanup_and_capture(
            capture_failure=(exc_type is not None),
            error_msg=f"{exc_type.__name__}: {exc_val}" if exc_type is not None else "",
        )
        return False

    def _cleanup_and_capture(
        self,
        *,
        capture_failure: bool,
        error_msg: str,
    ) -> None:
        tree_dict: dict[str, Any] | None = None
        stats: dict[str, int] | None = None
        app_name = "(none)"

        if capture_failure and self.app is not None:
            try:
                app_name = _safe_node_name(self.app)
                tree_dict, stats = dump_tree(self.app, max_depth=max(1, self.max_depth))
            except Exception:
                tree_dict = None

        _terminate_process(self.proc)
        if self.proc is not None:
            try:
                out_tail, err_tail = self.proc.communicate(timeout=1.0)
                self.stdout = out_tail or ""
                self.stderr = err_tail or ""
            except (OSError, subprocess.SubprocessError):
                # Best-effort tail drain after process termination.
                pass

        if capture_failure and self.artifacts_dir is not None:
            out_dir = self.artifacts_dir / f"failure_{self.pid or 'unknown'}"
            out_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "app_name": app_name,
                "pid": self.pid,
                "error": error_msg,
                "stats": stats or {"total_nodes": 0, "unnamed_nodes": 0},
                "tree": tree_dict,
                "stdout": self.stdout,
                "stderr": self.stderr,
            }
            (out_dir / "pyatspi_tree.json").write_text(
                json.dumps(payload, indent=2) + "\n",
                encoding="utf-8",
            )


LEAF_LAYOUT_AUDIT_ROLES: frozenset[str] = frozenset(
    {
        "push button",
        "button",
        "toggle button",
        "combo box",
        "text",
        "spin button",
        "check box",
        "radio button",
        "label",
    }
)

INTERACTIVE_SLIVER_ROLES: frozenset[str] = frozenset(
    {
        "push button",
        "button",
        "toggle button",
        "combo box",
        "text",
        "spin button",
        "check box",
        "radio button",
    }
)

SCROLL_VIEWPORT_ROLES: frozenset[str] = frozenset(
    {
        "scroll pane",
        "table",
        "tree",
        "tree table",
        "list",
    }
)

SKIP_SUBTREE_ROLES: frozenset[str] = frozenset(
    {
        "menu",
        "menu item",
        "popup menu",
        "scroll bar",
        "table cell",
        "table column header",
        "table row header",
        "column header",
        "row header",
    }
)


def collect_showing_panel_controls(
    panel_node: Any,
    *,
    max_depth: int = 16,
) -> tuple[tuple[int, int, int, int], list[dict[str, Any]]]:
    """Collect showing leaf controls and standalone labels inside a panel.

    Args:
        panel_node: Root AT-SPI2 panel or tab container node to inspect.
        max_depth: Maximum traversal depth below ``panel_node``.

    Returns:
        Tuple ``(panel_rect, controls)`` where ``panel_rect`` is
        ``(x, y, width, height)`` and ``controls`` is a list of leaf control
        dictionaries containing role, name, rect, and scroll-viewport flags.
    """
    panel_rect = (0, 0, 0, 0)
    try:
        pext = panel_node.queryComponent().getExtents(0)
        panel_rect = (
            int(pext.x),
            int(pext.y),
            int(pext.width),
            int(pext.height),
        )
    except Exception:
        # AT-SPI2 Component interface may be absent on headless/mock panels.
        pass

    controls: list[dict[str, Any]] = []

    def _walk(
        node: Any,
        path_id: str,
        ancestors: list[str],
        in_scroll: bool,
        inside_leaf_parent: bool,
        depth: int,
    ) -> None:
        if depth > max_depth:
            return
        states = get_state_names(node)
        is_vis = "visible" in states
        is_show = "showing" in states
        if depth > 0 and (not is_vis or not is_show):
            return

        role = _safe_node_role(node).strip().lower()
        if role in SKIP_SUBTREE_ROLES:
            return

        name = _safe_node_name(node).strip()
        rect = (0, 0, 0, 0)
        try:
            ext = node.queryComponent().getExtents(0)
            rect = (int(ext.x), int(ext.y), int(ext.width), int(ext.height))
        except Exception:
            # Best-effort bounds read; fall back to zero rect if unavailable.
            pass

        is_leaf_control = role in LEAF_LAYOUT_AUDIT_ROLES
        if depth > 0 and is_leaf_control and not (role == "label" and inside_leaf_parent):
            controls.append(
                {
                    "id": path_id,
                    "ancestor_ids": list(ancestors),
                    "role": role,
                    "name": name,
                    "rect": rect,
                    "visible": is_vis,
                    "showing": is_show,
                    "in_scroll_viewport": in_scroll,
                }
            )

        next_anc = [*ancestors, path_id]
        next_scroll = in_scroll or (role in SCROLL_VIEWPORT_ROLES)
        next_leaf_parent = inside_leaf_parent or (role in INTERACTIVE_SLIVER_ROLES)
        for idx, child in enumerate(_safe_children(node)):
            _walk(child, f"{path_id}.{idx}", next_anc, next_scroll, next_leaf_parent, depth + 1)

    _walk(panel_node, "0", [], False, False, 0)
    return panel_rect, controls


def audit_active_tab_layout(
    panel_rect: tuple[int, int, int, int] | list[int],
    controls: list[dict[str, Any]],
    *,
    primary_panes: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    overlap_tolerance_px: int = 2,
    min_width: int = 12,
    min_height: int = 14,
    min_primary_height: int = 48,
    clip_tolerance_px: int = 2,
) -> dict[str, Any]:
    """Audit showing controls in an active tab for overlaps and clipping.

    Args:
        panel_rect: Container bounding box ``(x, y, width, height)``.
        controls: Control dictionaries collected from the active panel.
        primary_panes: Optional primary pane descriptors with minimum heights.
        overlap_tolerance_px: Allowed overlap margin in pixels.
        min_width: Minimum non-sliver width for interactive controls.
        min_height: Minimum non-sliver height for interactive controls.
        min_primary_height: Default minimum height for primary panes.
        clip_tolerance_px: Allowed container overflow margin in pixels.

    Returns:
        Audit summary dictionary with ``overlaps``, ``clipped``,
        ``primary_panes``, and overall ``status``.
    """
    px, py, pw, ph = (int(panel_rect[0]), int(panel_rect[1]), int(panel_rect[2]), int(panel_rect[3]))

    active: list[dict[str, Any]] = []
    for idx, c in enumerate(controls):
        if not (c.get("visible", False) and c.get("showing", False)):
            continue
        role = str(c.get("role", "")).strip().lower()
        if role not in LEAF_LAYOUT_AUDIT_ROLES:
            continue
        rect = c.get("rect", (0, 0, 0, 0))
        x, y, w, h = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
        active.append(
            {
                "id": str(c.get("id", f"ctrl_{idx}")),
                "ancestor_ids": {str(a) for a in c.get("ancestor_ids", ())},
                "role": role,
                "name": str(c.get("name", "")).strip(),
                "rect": [x, y, w, h],
                "in_scroll_viewport": bool(c.get("in_scroll_viewport", False)),
            }
        )

    overlaps: list[dict[str, Any]] = []
    for i in range(len(active)):
        a = active[i]
        ax, ay, aw, ah = a["rect"]
        if aw <= 0 or ah <= 0:
            continue
        for j in range(i + 1, len(active)):
            b = active[j]
            if a["id"] == b["id"] or a["id"] in b["ancestor_ids"] or b["id"] in a["ancestor_ids"]:
                continue
            bx, by, bw, bh = b["rect"]
            if bw <= 0 or bh <= 0:
                continue
            ox = min(ax + aw, bx + bw) - max(ax, bx)
            oy = min(ay + ah, by + bh) - max(ay, by)
            if ox > overlap_tolerance_px and oy > overlap_tolerance_px:
                overlaps.append(
                    {
                        "a": {"role": a["role"], "name": a["name"], "rect": a["rect"]},
                        "b": {"role": b["role"], "name": b["name"], "rect": b["rect"]},
                        "overlap_w": int(ox),
                        "overlap_h": int(oy),
                    }
                )

    clipped: list[dict[str, Any]] = []
    for c in active:
        x, y, w, h = c["rect"]
        reasons: list[str] = []
        if c["role"] in INTERACTIVE_SLIVER_ROLES and (w < min_width or h < min_height):
            reasons.append(f"sliver({w}x{h} < {min_width}x{min_height})")
        if pw > 0 and ph > 0 and not c["in_scroll_viewport"]:
            if x + w > px + pw + clip_tolerance_px:
                reasons.append(f"right_overflow({x + w} > {px + pw})")
            if y + h > py + ph + clip_tolerance_px:
                reasons.append(f"bottom_overflow({y + h} > {py + ph})")
            if x < px - clip_tolerance_px:
                reasons.append(f"left_overflow({x} < {px})")
            if y < py - clip_tolerance_px:
                reasons.append(f"top_overflow({y} < {py})")
        if reasons:
            clipped.append(
                {
                    "role": c["role"],
                    "name": c["name"],
                    "rect": c["rect"],
                    "reasons": reasons,
                }
            )

    pane_results: list[dict[str, Any]] = []
    any_squooshed = False
    any_hidden = False
    for pane in primary_panes:
        pname = str(pane.get("name", "")).strip()
        pvis = bool(pane.get("visible", False))
        pshow = bool(pane.get("showing", False))
        prect = pane.get("rect", (0, 0, 0, 0))
        rx, ry, rw, rh = int(prect[0]), int(prect[1]), int(prect[2]), int(prect[3])
        req_h = int(pane.get("min_height", min_primary_height))
        if not (pvis and pshow) or rw <= 0 or rh <= 0:
            pstatus = "HIDDEN"
            any_hidden = True
        elif rh < req_h:
            pstatus = "SQUOOSHED"
            any_squooshed = True
        else:
            pstatus = "OK"
        pane_results.append(
            {
                "name": pname,
                "rect": [rx, ry, rw, rh],
                "min_height": req_h,
                "status": pstatus,
            }
        )

    if overlaps:
        status = "OVERLAP"
    elif clipped:
        status = "CLIPPED"
    elif any_squooshed:
        status = "SQUOOSHED"
    elif any_hidden:
        status = "HIDDEN"
    else:
        status = "OK"

    return {
        "panel_rect": [px, py, pw, ph],
        "active_control_count": len(active),
        "overlaps": overlaps,
        "clipped": clipped,
        "primary_panes": pane_results,
        "status": status,
    }
