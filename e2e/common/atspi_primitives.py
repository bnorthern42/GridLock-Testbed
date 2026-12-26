"""Core AT-SPI2 node lookup, wait, action, text, and state primitives."""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from typing import Any, Callable, TypeVar

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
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
