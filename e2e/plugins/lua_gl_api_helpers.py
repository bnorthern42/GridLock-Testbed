"""Helper utilities for e2e/plugins/test_gui_lua_gl_api.py."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
)
from e2e.editor.test_gui_search_everywhere import (  # noqa: E402
    _open_toolbar_search_everywhere,
)
from e2e.plugins.lua_gl_probe_script import (  # noqa: E402, F401
    _lua_escape,
    generate_gl_probe_script,
    LUA_GL_NAMESPACES,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


def find_mpi_workflow_example(
    gridlock_root: str | Path | None = None,
) -> Path | None:
    """Locate plugins/examples/mpi_workflow_lua/init.lua under sibling Gridlock."""
    candidates: list[Path] = []
    if gridlock_root is not None:
        candidates.append(Path(gridlock_root).resolve() / "plugins" / "examples" / "mpi_workflow_lua" / "init.lua")
    else:
        candidates.append((REPO_ROOT.parent / "Gridlock").resolve() / "plugins" / "examples" / "mpi_workflow_lua" / "init.lua")
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def parse_gl_probe_report(path_or_text: str | Path) -> dict[str, Any]:
    """Parse JSON report produced by the 14-namespace Lua probe script."""
    if isinstance(path_or_text, Path) or (
        isinstance(path_or_text, str) and not path_or_text.lstrip().startswith("{")
    ):
        raw = Path(path_or_text).read_text(encoding="utf-8")
    else:
        raw = str(path_or_text)
    data = json.loads(raw)
    ns_map = data.get("namespaces", {})
    aliases_raw = data.get("aliases", {})
    aliases = {
        "core": bool(aliases_raw.get("core")),
        "mpi": bool(aliases_raw.get("mpi")),
        "ui_panes": bool(aliases_raw.get("ui_panes")),
    }

    namespaces: dict[str, dict[str, Any]] = {}
    passing: list[str] = []
    failing: list[str] = []
    missing_ns: list[str] = []
    missing_apis: list[str] = []

    for ns in LUA_GL_NAMESPACES:
        if ns not in ns_map:
            missing_ns.append(ns)
            namespaces[ns] = {
                "ok": False,
                "present": 0,
                "expected": len(LUA_GL_NAMESPACES[ns]),
                "missing": list(LUA_GL_NAMESPACES[ns]),
                "call_ok": False,
                "error": "namespace missing from report",
            }
            missing_apis.extend(f"gl.{ns}.{a}" for a in LUA_GL_NAMESPACES[ns])
            continue
        entry = ns_map[ns]
        miss = list(entry.get("missing") or [])
        call_ok = bool(entry.get("call_ok"))
        err = str(entry.get("error") or "")
        ok = (len(miss) == 0) and call_ok
        namespaces[ns] = {
            "ok": ok,
            "present": int(entry.get("present", 0)),
            "expected": int(entry.get("expected", len(LUA_GL_NAMESPACES[ns]))),
            "missing": miss,
            "call_ok": call_ok,
            "error": err,
        }
        if ok:
            passing.append(ns)
        else:
            failing.append(ns)
        missing_apis.extend(f"gl.{ns}.{a}" for a in miss)

    all_passed = (
        not missing_ns
        and not failing
        and not missing_apis
        and all(aliases.values())
    )
    return {
        "abi_version": data.get("abi_version", 0),
        "aliases": aliases,
        "namespaces": namespaces,
        "passing_namespaces": passing,
        "failing_namespaces": failing,
        "missing_namespaces": missing_ns,
        "missing_apis": missing_apis,
        "all_passed": all_passed,
    }


def format_lua_gl_report(parsed: Mapping[str, Any]) -> str:
    """Format a compact per-namespace summary table for the 14 gl.* namespaces."""
    ns_map = parsed.get("namespaces", {})
    missing_set = set(parsed.get("missing_namespaces", []))
    rows: list[tuple[str, str, str, str]] = []
    for ns in LUA_GL_NAMESPACES:
        info = ns_map.get(ns, {})
        coverage = f"{info.get('present', 0)}/{info.get('expected', len(LUA_GL_NAMESPACES[ns]))}"
        if ns in missing_set:
            status = "MISSING"
            detail = "not in report"
        elif info.get("ok"):
            status = "PASS"
            detail = "all APIs bound & callable"
        else:
            status = "FAIL"
            miss = info.get("missing") or []
            err = info.get("error") or ""
            detail = f"missing={miss} err={err}".strip()
        rows.append((f"gl.{ns}", coverage, status, detail))

    headers = ("namespace", "apis", "status", "details")
    widths = [max(len(headers[i]), *(len(r[i]) for r in rows)) for i in range(4)]
    lines = [
        " | ".join(f"{headers[i]:<{widths[i]}}" for i in range(4)),
        "-+-".join("-" * widths[i] for i in range(4)),
    ]
    for r in rows:
        lines.append(" | ".join(f"{r[i]:<{widths[i]}}" for i in range(4)))
    return "\n".join(lines)


def _count_menu_items_matching(frame: Any, exact_name: str) -> int:
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        return 0
    return sum(
        1
        for node in find_all(mb, role="menu item", max_depth=7)
        if _safe_node_name(node).strip() == exact_name
    )


def _invoke_reload_lua_configuration(sess: GridLockSession) -> str:
    """Invoke lua.reload_init ('Reload Lua Configuration') via Tools -> Plugins or
    Search Everywhere.
    """
    mb = find_first(sess.frame, role="menu bar", max_depth=3)
    if mb is not None:
        reload_item = find_first(mb, role="menu item", name="Reload Lua Configuration", max_depth=6)
        if reload_item is not None and is_enabled(reload_item):
            invoke_action(reload_item)
            return "menu"

    wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
    dlg, search_edit, _plist, _esc = _open_toolbar_search_everywhere(sess, wid)
    search_edit.queryEditableText().setTextContents(">Reload Lua Configuration")
    time.sleep(0.35)
    xdotool = shutil.which("xdotool")
    if xdotool:
        subprocess.run([xdotool, "key", "Return"], shell=False, check=False, timeout=4.0)
    else:
        item = find_first(dlg, role="list item", name_regex=r"Reload Lua Configuration", max_depth=8)
        if item is None:
            raise AssertionError("Search Everywhere did not expose 'Reload Lua Configuration'")
        invoke_action(item)
    return "search_everywhere"


def _count_search_everywhere_command_hits(
    sess: GridLockSession,
    query: str,
    needle: str,
) -> int:
    """Open Search Everywhere, query a command, count matching rows, and dismiss
    via Escape.
    """
    wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
    dlg, search_edit, _plist, esc_btn = _open_toolbar_search_everywhere(sess, wid)
    try:
        search_edit.queryEditableText().setTextContents(query)
        time.sleep(0.35)
        items = find_all(dlg, role="list item", max_depth=8)
        return sum(1 for it in items if needle in _safe_node_name(it))
    finally:
        xdotool = shutil.which("xdotool")
        if xdotool:
            subprocess.run([xdotool, "key", "Escape"], shell=False, check=False, timeout=4.0)
        elif esc_btn is not None:
            invoke_action(esc_btn)
        time.sleep(0.2)


def _live_prereqs() -> tuple[bool, str]:
    if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
        return False, "Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1"
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError as exc:
        return False, f"python3-pyatspi unavailable: {exc}"
    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""
