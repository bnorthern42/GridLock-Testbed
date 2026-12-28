"""Helper utilities for e2e/config/test_gui_sessions_and_resilience.py."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


CHILD_ORPHAN_COMMS: frozenset[str] = frozenset(
    {"mpirun", "orted", "prted", "gdb", "lldb-dap", "lldb-vscode"}
)


def _safe_role_name(node: Any) -> str:
    try:
        return str(node.getRoleName() or "").strip().lower()
    except Exception:
        return ""


def prepare_corrupt_workspace_settings_dir(tmp_dir: str | Path) -> Path:
    """Create a disposable workspace containing a syntactically malformed
    .gridlock/settings.toml.
    """
    ws_dir = Path(tmp_dir).resolve()
    gl_dir = ws_dir / ".gridlock"
    gl_dir.mkdir(parents=True, exist_ok=True)
    (gl_dir / "settings.toml").write_text("[broken = {{{\nnot valid toml = = =\n", encoding="utf-8")
    return ws_dir


def prepare_corrupt_config_toml_dir(tmp_dir: str | Path) -> Path:
    """Create an isolated config directory containing a syntactically malformed
    config.toml.
    """
    cfg_dir = Path(tmp_dir).resolve()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.toml").write_text(
        "[appearance\nbroken_key = {{{ not valid toml\n",
        encoding="utf-8",
    )
    return cfg_dir


def prepare_corrupt_state_toml_dir(tmp_dir: str | Path) -> Path:
    """Create an isolated config directory containing a syntactically malformed
    state/state.toml.
    """
    cfg_dir = Path(tmp_dir).resolve()
    state_dir = cfg_dir / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "state.toml").write_text(
        "[window\ncorrupt_state = [[[ invalid toml\n",
        encoding="utf-8",
    )
    return cfg_dir


def verify_restored_session_docks(
    bp_texts: Sequence[str],
    watch_texts: Sequence[str],
    *,
    expected_bp: str = "main",
    expected_watch: str = "argc",
) -> tuple[bool, str]:
    """Verify that expected_bp appears in Breakpoints dock items and
    expected_watch in Watch dock items.
    """
    bp_clean = [str(t or "").strip() for t in bp_texts if str(t or "").strip()]
    watch_clean = [str(t or "").strip() for t in watch_texts if str(t or "").strip()]
    bp_ok = any(expected_bp in t for t in bp_clean)
    watch_ok = any(expected_watch in t for t in watch_clean)
    missing: list[str] = []
    if not bp_ok:
        missing.append(f"breakpoint '{expected_bp}' missing from Breakpoints dock (got {bp_clean!r})")
    if not watch_ok:
        missing.append(f"watch '{expected_watch}' missing from Watch dock (got {watch_clean!r})")
    if missing:
        return False, "; ".join(missing)
    return True, ""


def _safe_query_text(node: Any) -> str:
    try:
        txt = node.queryText()
        if txt is not None:
            return str(txt.getText(0, -1) or "")
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    return ""


def _collect_container_item_texts(
    container: Any,
    *,
    max_depth: int = 6,
) -> list[str]:
    """Collect visible/accessible item strings from table cells, tree items, and
    column headers.
    """
    if container is None:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for node in find_all(container, max_depth=max_depth):
        role = _safe_role_name(node)
        if role not in ("table cell", "tree item", "table column header", "list item", "label"):
            continue
        for candidate in (_safe_node_name(node).strip(), _safe_query_text(node).strip()):
            if candidate and candidate not in seen:
                seen.add(candidate)
                out.append(candidate)
    return out


def verify_session_file_created(path: str | Path) -> bool:
    """Return True iff path exists as a regular file with non-zero byte size."""
    p = Path(path)
    return p.is_file() and p.stat().st_size > 0


def detect_child_orphans(
    before_pids: dict[int, str],
    after_pids: dict[int, str],
) -> list[tuple[int, str]]:
    """Return sorted list of (pid, comm) entries present in after_pids but absent
    from before_pids.
    """
    return sorted((pid, comm) for pid, comm in after_pids.items() if pid not in before_pids)


def _snapshot_child_pids() -> dict[int, str]:
    found: dict[int, str] = {}
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return found
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat_text = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lparen = stat_text.find("(")
        rparen = stat_text.rfind(")")
        if lparen < 0 or rparen <= lparen:
            continue
        comm = stat_text[lparen + 1 : rparen]
        rest = stat_text[rparen + 2 :].split()
        if rest and rest[0] == "Z":
            continue
        if comm in CHILD_ORPHAN_COMMS:
            found[int(entry.name)] = comm
    return found


def _is_showing(node: Any) -> bool:
    states = get_state_names(node)
    return "showing" in states or "visible" in states


def _find_visible_dialogs(app: Any, main_frame: Any) -> list[Any]:
    dialogs: list[Any] = []
    main_name = _safe_node_name(main_frame)
    try:
        count = app.childCount
    except Exception:
        return dialogs
    for idx in range(count):
        try:
            child = app.getChildAtIndex(idx)
        except Exception:
            continue
        if child is None:
            continue
        role = _safe_role_name(child)
        if role in ("dialog", "alert", "file chooser") and _is_showing(child):
            dialogs.append(child)
        elif role in ("frame", "window") and _safe_node_name(child) != main_name and _is_showing(child):
            dialogs.append(child)
    return dialogs


def find_visible_dialog(
    app: Any,
    main_frame: Any,
    *,
    title_contains: str | None = None,
) -> Any | None:
    """Return the first visible dialog (optionally matching case-insensitive
    title_contains).
    """
    needle = title_contains.strip().lower() if title_contains else None
    for dlg in _find_visible_dialogs(app, main_frame):
        if needle is None or needle in _safe_node_name(dlg).lower():
            return dlg
    return None


def walk_and_trigger_menu(
    menu_bar: Any,
    menu_path: Sequence[str],
    *,
    step_timeout: float = 3.0,
    interval: float = 0.05,
) -> Any:
    """Walk a Qt6 menu/submenu path waiting for lazy QMenu::aboutToShow
    population, then invoke leaf.
    """
    if menu_bar is None:
        raise AssertionError("Menu bar node is None")
    path = [str(label) for label in menu_path if str(label)]
    if not path:
        raise ValueError("menu_path must not be empty")

    cur = menu_bar
    for idx, label in enumerate(path):
        depth = 2 if idx == 0 else 5

        def _find_child(
            parent_node: Any = cur,
            lbl: str = label,
            d: int = depth,
        ) -> Any | None:
            found = find_first(parent_node, role="menu item", name=lbl, max_depth=d)
            if found is None:
                found = find_first(parent_node, role="menu", name=lbl, max_depth=d)
            return found

        nxt = wait_for(
            _find_child,
            timeout=step_timeout,
            interval=interval,
            description=f"menu entry '{label}' under '{' -> '.join(path[:idx]) or 'menu bar'}'",
        )
        cur = nxt
        if idx < len(path) - 1:
            try:
                invoke_action(cur)
            except Exception:
                # Best-effort AT-SPI2/UI probe; continue on transient error.
                pass

    invoke_action(cur)
    return cur


def _trigger_menu_subprocess(
    target_pid: int,
    *menu_path: str,
) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.common.pyatspi_harness import find_first, wait_for",
            "from e2e.config.test_gui_sessions_and_resilience import walk_and_trigger_menu",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "mb = wait_for(lambda: find_first(app[0], role='menu bar', max_depth=3), timeout=3.0, interval=0.05, description='menu bar')",
            "walk_and_trigger_menu(mb, sys.argv[2:], step_timeout=3.0, interval=0.05)",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), *menu_path],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
    )


def _finish_helper(proc: subprocess.Popen[str]) -> tuple[int | None, str]:
    stderr_out = ""
    try:
        _, stderr_out = proc.communicate(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        _, stderr_out = proc.communicate(timeout=2.0)
    return proc.returncode, (stderr_out or "").strip()


def _open_menu_dialog(
    app: Any,
    main_frame: Any,
    target_pid: int,
    *menu_path: str,
    title_contains: str | None = None,
    timeout: float = 6.0,
    retries: int = 2,
) -> tuple[Any, subprocess.Popen[str]]:
    """Invoke a modal menu action in a helper subprocess and wait for its visible
    dialog.
    """
    last_err = ""
    attempts = max(1, int(retries))
    for attempt in range(1, attempts + 1):
        if _find_visible_dialogs(app, main_frame):
            _dismiss_dialogs(app, main_frame)
            time.sleep(0.15)
        helper = _trigger_menu_subprocess(target_pid, *menu_path)
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            dlg = find_visible_dialog(app, main_frame, title_contains=title_contains)
            if dlg is not None:
                return dlg, helper
            rc = helper.poll()
            if rc is not None:
                _, err_txt = _finish_helper(helper)
                # Re-check once in case dialog appeared right as helper exited
                dlg = find_visible_dialog(app, main_frame, title_contains=title_contains)
                if dlg is not None:
                    return dlg, helper
                last_err = f"attempt {attempt}/{attempts} helper rc={rc} stderr={err_txt!r}"
                break
            time.sleep(0.1)
        else:
            rc, err_txt = _finish_helper(helper)
            last_err = f"attempt {attempt}/{attempts} timed out after {timeout:.1f}s (helper rc={rc} stderr={err_txt!r})"

    label = title_contains or " -> ".join(menu_path)
    raise TimeoutError(f"Timed out waiting for {label} dialog ({last_err})")


def _dismiss_dialogs(app: Any, main_frame: Any) -> int:
    dismissed = 0
    for dlg in _find_visible_dialogs(app, main_frame):
        for btn_name in ("Cancel", "Close", "OK", "No"):
            btn = find_first(dlg, role="button", name=btn_name, max_depth=8)
            if btn is not None and is_enabled(btn):
                try:
                    invoke_action(btn, "Press")
                except Exception:
                    # Best-effort AT-SPI2/UI probe; continue on transient error.
                    pass
                dismissed += 1
                break
    return dismissed


def _assert_frame_responsive(frame: Any) -> None:
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Main frame lost its menu bar")
    file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
    if file_menu is None or not is_enabled(file_menu):
        raise AssertionError("File menu is missing or disabled")


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    return True, ""


def validate_state_toml(
    state_path: str | Path,
    *,
    expected_active_profile: str,
    expected_session_substr: str,
    expected_profile_state_id: str | None = None,
    min_gutter_width_px: int = 60,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Validate persisted runtime fields in ``<state_dir>/state.toml``.

    Args:
        state_path: Path to ``state.toml`` inside isolated ``--config-dir``.
        expected_active_profile: Expected ``active_layout_profile`` ID string.
        expected_session_substr: Substring expected in ``recent_sessions``.
        expected_profile_state_id: Profile ID expected under
            ``[layout_profile_states]`` with a non-empty base64 payload.
        min_gutter_width_px: Minimum expected ``user_gutter_width_px`` integer.

    Returns:
        Tuple ``(ok, errors, parsed_toml_dict)``.
    """
    path = Path(state_path)
    errors: list[str] = []
    if not path.is_file():
        return False, [f"state.toml not found at {path}"], {}
    try:
        parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, [f"state.toml parse error: {exc}"], {}

    recent = parsed.get("recent_sessions")
    if not isinstance(recent, list) or not any(
        expected_session_substr in str(entry) for entry in recent
    ):
        errors.append(
            f"recent_sessions missing {expected_session_substr!r} "
            f"(got {recent!r})"
        )

    active = parsed.get("active_layout_profile")
    if active != expected_active_profile:
        errors.append(
            f"active_layout_profile expected {expected_active_profile!r}, "
            f"got {active!r}"
        )

    profile_states = parsed.get("layout_profile_states")
    state_key = expected_profile_state_id or expected_active_profile
    if (
        not isinstance(profile_states, dict)
        or not isinstance(profile_states.get(state_key), str)
        or not str(profile_states.get(state_key)).strip()
    ):
        errors.append(
            f"layout_profile_states.{state_key} missing or empty in state.toml "
            f"(got layout_profile_states={profile_states!r})"
        )

    gutter = parsed.get("user_gutter_width_px")
    if (
        not isinstance(gutter, int)
        or isinstance(gutter, bool)
        or gutter < min_gutter_width_px
    ):
        errors.append(
            f"user_gutter_width_px expected int >= {min_gutter_width_px}, "
            f"got {gutter!r}"
        )

    return (len(errors) == 0, errors, parsed)
