"""Helper utilities for e2e/debugger/test_gui_backend_and_matrix.py."""

from __future__ import annotations

import os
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
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.debugger.backend_matrix_core import (  # noqa: E402, F401
    _is_executable_file,
    _is_mpi_matrix_target,
    _safe_role_name,
    ALL_DEBUGGER_COMMS,
    assert_expected_debugger_backend,
    assert_pc_changed,
    build_parity_targets,
    count_live_threads_from_labels,
    detect_lldb_dap,
    discover_matrix_targets,
    EXPECTED_BACKEND_COMMS,
    EXPECTED_MATRIX_PROFILES,
    extract_pc_from_register_cells,
    find_descendant_process_comms,
    format_matrix_parity_table,
    HEX_ADDR_RE,
    NON_EXECUTABLE_SUFFIXES,
    ORPHAN_COMM_NAMES,
    PC_REGISTER_NAMES,
    resolve_required_lldb_dap,
    should_require_lldb_dap,
    THREAD_ID_RE,
    verify_cpp23_stl_inspection,
    write_backend_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


def _snapshot_debugger_pids() -> dict[int, str]:
    """Read /proc to find live debugger/MPI daemon PIDs without spawning shell
    tools.
    """
    found: dict[int, str] = {}
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return found

    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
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
        state = rest[0] if rest else ""
        if state == "Z":
            continue
        if comm in ORPHAN_COMM_NAMES:
            found[pid] = comm
    return found


def _count_new_orphans(
    before_pids: dict[int, str],
    grace_timeout: float = 3.0,
) -> list[tuple[int, str]]:
    """Wait briefly for teardown and return any newly spawned debugger/MPI daemons
    still alive.
    """
    deadline = time.monotonic() + grace_timeout
    leftover: list[tuple[int, str]] = []
    while True:
        current = _snapshot_debugger_pids()
        leftover = [(pid, comm) for pid, comm in current.items() if pid not in before_pids]
        if not leftover or time.monotonic() >= deadline:
            return leftover
        time.sleep(0.15)


def _find_disasm_hex(frame: Any) -> str | None:
    for lbl in find_all(frame, role="label", max_depth=8):
        text = _safe_node_name(lbl)
        if text and ("@" in text or ".text" in text or "PC/SEEK:" in text):
            m = HEX_ADDR_RE.search(text)
            if m:
                return m.group(0)
    return None


def _read_register_cells(frame: Any) -> list[str]:
    reg_panel = find_first(frame, role="panel", name="Registers", max_depth=3)
    if reg_panel is None:
        return []
    return [_safe_node_name(c) for c in find_all(reg_panel, role="table cell", max_depth=6)]


def _count_register_hex_cells(frame: Any) -> int:
    cells = _read_register_cells(frame)
    return sum(1 for c in cells if HEX_ADDR_RE.search(c))


def _read_current_pc(frame: Any) -> str | None:
    pc = extract_pc_from_register_cells(_read_register_cells(frame))
    if pc:
        return pc
    return _find_disasm_hex(frame)


def _read_call_stack_thread_labels(frame: Any) -> list[str]:
    cs_panel = find_first(frame, role="panel", name="Call Stack", max_depth=3)
    if cs_panel is None:
        return []
    for combo in find_all(cs_panel, role="combo box", max_depth=6):
        cname = _safe_node_name(combo).strip()
        items = [
            _safe_node_name(it).strip()
            for it in find_all(combo, role="list item", max_depth=4)
            if _safe_node_name(it).strip()
        ]
        if cname.lower().startswith("thread") or any("thread" in it.lower() for it in items):
            return items
    return []


def _read_variable_cells(frame: Any) -> list[str]:
    var_panel = find_first(frame, role="panel", name="Variables", max_depth=3)
    if var_panel is None:
        return []
    return [_safe_node_name(c) for c in find_all(var_panel, role="table cell", max_depth=6)]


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
            for wid in wids:
                wn = subprocess.run(
                    [xdo, "getwindowname", wid],
                    capture_output=True,
                    text=True,
                    shell=False,
                    timeout=3.0,
                    check=False,
                )
                if "preferences" in (wn.stdout or "").lower():
                    pref_wid = wid
                    break
            if pref_wid is None and len(wids) >= 2:
                pref_wid = wids[-1]
        if pref_wid:
            rx = max(8, int(abs_x - dext.x))
            ry = max(8, int(abs_y - dext.y))
            subprocess.run(
                [xdo, "windowactivate", "--sync", pref_wid],
                capture_output=True,
                timeout=4.0,
                shell=False,
                check=False,
            )
            time.sleep(0.06)
            subprocess.run(
                [xdo, "mousemove", "--window", pref_wid, str(rx), str(ry)],
                capture_output=True,
                timeout=4.0,
                shell=False,
                check=False,
            )
            time.sleep(0.05)
            subprocess.run([xdo, "click", "1"], capture_output=True, timeout=4.0, shell=False, check=False)
        else:
            subprocess.run(
                [xdo, "mousemove", str(abs_x), str(abs_y)],
                capture_output=True,
                timeout=4.0,
                shell=False,
                check=False,
            )
            time.sleep(0.05)
            subprocess.run([xdo, "click", "1"], capture_output=True, timeout=4.0, shell=False, check=False)
        time.sleep(0.25)
        return

    try:
        cat_tree.querySelection().selectChild(target_idx)
    except Exception:
        invoke_action(target_cell)
    time.sleep(0.25)


def _find_debugger_engine_combo(pref_dlg: Any) -> tuple[Any | None, list[str]]:
    for combo in find_all(pref_dlg, role="combo box", max_depth=14):
        cname = _safe_node_name(combo).strip()
        items = [
            _safe_node_name(it).strip()
            for it in find_all(combo, role="list item", max_depth=4)
            if _safe_node_name(it).strip()
        ]
        if not items:
            items = [
                _safe_node_name(it).strip()
                for it in find_all(combo, role="menu item", max_depth=4)
                if _safe_node_name(it).strip()
            ]
        joined = " ".join([cname, *items]).lower()
        if "lldb-dap" in joined or ("gnu gdb" in joined and "cuda-gdb" in joined):
            return combo, items
    return None, []


def _call_stack_non_empty(frame: Any) -> bool:
    cs_panel = find_first(frame, role="panel", name="Call Stack", max_depth=3)
    if cs_panel is None:
        return False
    cs_table = find_first(cs_panel, role="table", name="Call stack frames", max_depth=6)
    if cs_table is None:
        return False
    cells = [_safe_node_name(c).strip() for c in find_all(cs_table, role="table cell", max_depth=4)]
    return any(bool(c) for c in cells)


def _stop_if_active(frame: Any) -> None:
    tb = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if tb is None:
        return
    stop_btn = find_first(tb, role="button", name="Stop Session", max_depth=2)
    if stop_btn is not None and is_enabled(stop_btn):
        try:
            invoke_action(stop_btn)
            wait_for(lambda: not is_enabled(stop_btn), timeout=8.0, interval=0.1, description="Stop Session")
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass


def _trigger_menu_subprocess(
    target_pid: int,
    menu_name: str,
    item_name: str,
) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.common.pyatspi_harness import find_first, invoke_action",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "mb = find_first(app[0], role='menu bar', max_depth=3)",
            "m = find_first(mb, role='menu item', name=sys.argv[2], max_depth=2)",
            "it = find_first(m, role='menu item', name=sys.argv[3], max_depth=5)",
            "if it is None:",
            "    sys.exit(3)",
            "invoke_action(it)",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), menu_name, item_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _finish_helper(proc: subprocess.Popen[str]) -> None:
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2.0)


def _find_app_dialogs(app: Any) -> list[Any]:
    dialogs: list[Any] = []
    try:
        count = app.childCount
    except Exception:
        return dialogs
    for idx in range(count):
        try:
            child = app.getChildAtIndex(idx)
        except Exception:
            continue
        if child is not None and _safe_role_name(child) in ("dialog", "alert"):
            dialogs.append(child)
    return dialogs


def _dismiss_dialog(app: Any, dlg: Any) -> None:
    for btn_name in ("Cancel", "Close", "OK"):
        btn = find_first(dlg, role="button", name=btn_name, max_depth=6)
        if btn is not None and is_enabled(btn):
            invoke_action(btn, "Press")
            break
    wait_for(
        lambda: len(_find_app_dialogs(app)) == 0,
        timeout=5.0,
        interval=0.1,
        description="Preferences dialog dismissed",
    )


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    return True, ""
