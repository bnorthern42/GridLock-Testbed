"""Reusable native pyatspi GUI driver harness for GridLock (e2e/pyatspi_harness.py).

Builds on e2e/pyatspi_smoke.py (PID-matched AT-SPI2 discovery, window verification,
and tree dumping) to provide a GridLockSession context manager, widget lookup/wait
helpers, and safe AT-SPI2 interaction/state primitives for comprehensive GUI E2E tests.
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
    """Return all descendant nodes (including root) matching the given filters up to max_depth."""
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
    """Return the first node matching the given filters up to max_depth, or None."""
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
    """Poll predicate() until it returns a truthy value or raise TimeoutError."""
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
            detail = f" (last error: {last_exc})" if last_exc is not None else ""
            raise TimeoutError(f"Timed out after {timeout}s waiting for {description}{detail}")
        time.sleep(interval)


def invoke_action(node: Any, action_name: str | None = None) -> None:
    """Invoke an AT-SPI2 Action on node (defaults to index 0 when action_name is None)."""
    try:
        action_iface = node.queryAction()
    except Exception as exc:
        raise RuntimeError(
            f"Node '{_safe_node_name(node)}' ({_safe_node_role(node)}) does not support AT-SPI2 Action"
        ) from exc

    count = int(getattr(action_iface, "nActions", 0))
    if count <= 0:
        raise RuntimeError(
            f"Node '{_safe_node_name(node)}' ({_safe_node_role(node)}) exposes zero actions"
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
                f"Action '{action_name}' not found on '{_safe_node_name(node)}'; available: {available}"
            )
        target_idx = matched

    ok = action_iface.doAction(target_idx)
    if ok is False:
        raise RuntimeError(
            f"doAction({target_idx}) returned False on '{_safe_node_name(node)}'"
        )


def set_text(node: Any, value: str) -> None:
    """Replace the text of an AT-SPI2 EditableText node safely."""
    try:
        editable = node.queryEditableText()
    except Exception as exc:
        raise RuntimeError(
            f"Node '{_safe_node_name(node)}' ({_safe_node_role(node)}) does not support AT-SPI2 EditableText"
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
            raise RuntimeError(f"deleteText(0, {char_count}) failed on '{_safe_node_name(node)}'")

    if value:
        inserted = editable.insertText(0, value, len(value))
        if inserted is False:
            raise RuntimeError(f"insertText failed on '{_safe_node_name(node)}'")


def set_spin_value(node: Any, value: float | int) -> float:
    """Set the numeric value of an AT-SPI2 Value/spin-button node and return the resulting value."""
    try:
        val_iface = node.queryValue()
    except Exception as exc:
        raise RuntimeError(
            f"Node '{_safe_node_name(node)}' ({_safe_node_role(node)}) does not support AT-SPI2 Value"
        ) from exc

    val_iface.currentValue = float(value)
    return float(val_iface.currentValue)


def get_state_names(node: Any) -> set[str]:
    """Return normalized lowercase AT-SPI2 state names for node (e.g. 'enabled', 'checked')."""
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
    """Return True if node exposes the AT-SPI2 enabled state."""
    return "enabled" in get_state_names(node)


def is_checked(node: Any) -> bool:
    """Return True if node exposes the AT-SPI2 checked state."""
    return "checked" in get_state_names(node)


def _find_main_frame(app_node: Any) -> Any | None:
    for child in _safe_children(app_node):
        if _safe_node_role(child).lower() in ("frame", "window") and _safe_children(child):
            return child
    return None


class GridLockSession:
    """Context manager launching GridLock with AT-SPI2 enabled and guaranteed process cleanup."""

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

        if not self.gridlock_bin or not Path(self.gridlock_bin).is_file() or not os.access(self.gridlock_bin, os.X_OK):
            raise FileNotFoundError(
                f"GridLock binary missing or not executable: {self.gridlock_bin or '(unset)'}"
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
            self.app = _poll_gridlock_app(self._pyatspi_mod, self.timeout, target_pid=self.pid)
            if self.app is None:
                raise TimeoutError(
                    f"Timed out after {self.timeout}s waiting for GridLock (pid={self.pid}) in AT-SPI2"
                )
            ok_win, win_msg = verify_main_window(self.app)
            if not ok_win:
                raise RuntimeError(win_msg)
            self.frame = _find_main_frame(self.app)
            if self.frame is None:
                raise RuntimeError("GridLock main frame disappeared after AT-SPI2 discovery")
        except Exception:
            self._cleanup_and_capture(capture_failure=True, error_msg="Session startup failed")
            raise

        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        self._cleanup_and_capture(
            capture_failure=(exc_type is not None),
            error_msg=f"{exc_type.__name__}: {exc_val}" if exc_type is not None else "",
        )
        return False

    def _cleanup_and_capture(self, *, capture_failure: bool, error_msg: str) -> None:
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
            except Exception:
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
