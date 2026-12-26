"""Helper utilities for e2e/debugger/test_gui_backend_and_matrix.py."""

from __future__ import annotations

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
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


def _safe_role_name(node: Any) -> str:
    try:
        return str(node.getRoleName() or "").strip().lower()
    except Exception:
        return ""


HEX_ADDR_RE = re.compile(r"0x[0-9a-fA-F]+")

EXPECTED_MATRIX_PROFILES: tuple[str, ...] = (
    "ompi5-pmix",
    "ompi-ofi-local",
    "ompi-ucx-local",
    "omp-libgomp",
    "omp-libomp",
    "mpich-hydra",
    "intel-mpi",
    "omp-libiomp",
)

ORPHAN_COMM_NAMES: frozenset[str] = frozenset(
    {"mpirun", "orted", "prted", "gdb", "lldb-dap", "lldb-vscode"}
)

EXPECTED_BACKEND_COMMS: dict[str, frozenset[str]] = {
    "gdb": frozenset({"gdb"}),
    "lldb-dap": frozenset({"lldb-dap", "lldb-vscode"}),
}

ALL_DEBUGGER_COMMS: frozenset[str] = frozenset({"gdb", "lldb-dap", "lldb-vscode"})

PC_REGISTER_NAMES: frozenset[str] = frozenset({"rip", "pc", "eip", "$rip", "$pc"})

THREAD_ID_RE = re.compile(r"\bthread\s*#\s*(\d+)\b", re.IGNORECASE)

NON_EXECUTABLE_SUFFIXES: frozenset[str] = frozenset(
    {".log", ".txt", ".o", ".a", ".so", ".d", ".json", ".toml", ".lua"}
)


def _is_executable_file(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _is_mpi_matrix_target(profile: str, binary_name: str) -> bool:
    low_prof = profile.lower()
    low_bin = binary_name.lower()
    return (
        "mpi" in low_bin
        or "hybrid" in low_bin
        or low_prof.startswith("ompi")
        or low_prof.startswith("mpich")
        or low_prof.startswith("intel-mpi")
    )


def discover_matrix_targets(repo_root: str | Path) -> list[dict[str, Any]]:
    """Auto-discover compiled executable binaries under build/matrix/<profile>/."""
    root = Path(repo_root).resolve()
    matrix_root = root / "build" / "matrix"
    if not matrix_root.is_dir():
        return []

    discovered: list[dict[str, Any]] = []
    for prof_dir in sorted(matrix_root.iterdir()):
        if not prof_dir.is_dir():
            continue
        profile = prof_dir.name
        for entry in sorted(prof_dir.iterdir()):
            if not _is_executable_file(entry):
                continue
            if entry.suffix.lower() in NON_EXECUTABLE_SUFFIXES:
                continue
            is_mpi = _is_mpi_matrix_target(profile, entry.name)
            discovered.append(
                {
                    "profile": profile,
                    "binary_name": entry.name,
                    "target": entry.relative_to(root).as_posix(),
                    "is_mpi": is_mpi,
                    "extra_args": ["--ranks", "2"] if is_mpi else [],
                    "breakpoint": "main",
                }
            )
    return discovered


def detect_lldb_dap(
    which_fn: Callable[[str], str | None] | None = None,
) -> str | None:
    """Detect lldb-dap or lldb-vscode on PATH without spawning subprocesses."""
    resolver = which_fn or shutil.which
    for candidate in ("lldb-dap", "lldb-vscode"):
        found = resolver(candidate)
        if found:
            return str(found)
    return None


def should_require_lldb_dap(env: Mapping[str, str] | None = None) -> bool:
    """Return True when GRIDLOCK_REQUIRE_LLDB_DAP enforces failing instead of
    skipping if lldb-dap is absent.
    """
    source = os.environ if env is None else env
    raw = str(source.get("GRIDLOCK_REQUIRE_LLDB_DAP", "")).strip().lower()
    return raw in ("1", "true", "yes", "on")


def resolve_required_lldb_dap(
    which_fn: Callable[[str], str | None] | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[str | None, str | None]:
    """Resolve lldb-dap/lldb-vscode and return (path, failure_reason_or_none)."""
    found = detect_lldb_dap(which_fn=which_fn)
    if found:
        return found, None
    if should_require_lldb_dap(env=env):
        return (
            None,
            "GRIDLOCK_REQUIRE_LLDB_DAP=1 is set, but neither 'lldb-dap' nor 'lldb-vscode' was found on PATH",
        )
    return None, None


def build_parity_targets(repo_root: str | Path) -> list[dict[str, Any]]:
    """Return ordered list of available parity targets covering C, C++23
    STL/templates, and multi-threading.
    """
    root = Path(repo_root).resolve()
    candidates = [
        {
            "name": "c17_demo",
            "path": root / "build" / "bin" / "c17_demo",
            "breakpoint": "main",
            "extra_args": [],
            "check_threads": False,
            "check_stl_vars": False,
        },
        {
            "name": "cpp23_demo",
            "path": root / "build" / "bin" / "cpp23_demo",
            "breakpoint": "GridField<double>::sum",
            "extra_args": [],
            "check_threads": False,
            "check_stl_vars": True,
        },
        {
            "name": "hpc_c_omp_parallel",
            "path": root / "build" / "bin" / "hpc_c_omp_parallel",
            "breakpoint": "main._omp_fn.0",
            "extra_args": [],
            "check_threads": True,
            "check_stl_vars": False,
        },
    ]
    return [c for c in candidates if _is_executable_file(c["path"])]


def write_backend_config(
    cfg_dir: Path | str,
    engine: str,
    dap_adapter_path: str | None = None,
    *,
    default_ranks: int = 1,
    workspace_dir: Path | str | None = None,
) -> dict[str, Path]:
    """Write canonical schema_version = 1 config.toml, debugger.conf, and optional
    workspace.toml.
    """
    cfg_path = Path(cfg_dir)
    cfg_path.mkdir(parents=True, exist_ok=True)
    clean_engine = engine.strip().lower() or "gdb"
    clean_dap = (dap_adapter_path or "lldb-dap").strip() or "lldb-dap"
    esc_engine = clean_engine.replace("\\", "\\\\").replace('"', '\\"')
    esc_dap = clean_dap.replace("\\", "\\\\").replace('"', '\\"')
    ranks = max(1, int(default_ranks))

    config_toml = cfg_path / "config.toml"
    config_toml.write_text(
        "\n".join(
            [
                "schema_version = 1",
                "",
                "[debugger]",
                f'engine = "{esc_engine}"',
                f'dap_adapter_path = "{esc_dap}"',
                f"default_ranks = {ranks}",
                'gdb_path = "gdb"',
                'mpi_launch_args = "--oversubscribe"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    debugger_conf = cfg_path / "debugger.conf"
    debugger_conf.write_text(
        "\n".join(
            [
                "[debugger]",
                f"engine={clean_engine}",
                f"default_ranks={ranks}",
                "",
            ]
        ),
        encoding="utf-8",
    )

    written: dict[str, Path] = {
        "config_toml": config_toml,
        "debugger_conf": debugger_conf,
    }

    if workspace_dir is not None:
        ws_gridlock = Path(workspace_dir) / ".gridlock"
        ws_gridlock.mkdir(parents=True, exist_ok=True)
        ws_toml = ws_gridlock / "workspace.toml"
        ws_toml.write_text(
            "\n".join(
                [
                    "[debugger]",
                    f'engine = "{esc_engine}"',
                    "",
                ]
            ),
            encoding="utf-8",
        )
        written["workspace_toml"] = ws_toml

    return written


def find_descendant_process_comms(
    root_pid: int,
    proc_root: Path | str = Path("/proc"),
) -> list[tuple[int, str]]:
    """Walk /proc/<pid>/stat and return all live (pid, comm) descendants of
    root_pid.
    """
    root = Path(proc_root)
    if root_pid <= 0 or not root.is_dir():
        return []

    children_by_ppid: dict[int, list[int]] = {}
    comms_by_pid: dict[int, str] = {}
    for entry in root.iterdir():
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
        if len(rest) < 2:
            continue
        state = rest[0]
        if state == "Z":
            continue
        try:
            ppid = int(rest[1])
        except ValueError:
            continue
        comms_by_pid[pid] = comm
        children_by_ppid.setdefault(ppid, []).append(pid)

    descendants: list[tuple[int, str]] = []
    seen: set[int] = {root_pid}
    stack = list(children_by_ppid.get(root_pid, []))
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        descendants.append((cur, comms_by_pid.get(cur, "")))
        stack.extend(children_by_ppid.get(cur, []))

    descendants.sort(key=lambda item: item[0])
    return descendants


def assert_expected_debugger_backend(
    descendant_comms: Sequence[tuple[int, str]],
    expected_backend: str,
) -> list[tuple[int, str]]:
    """Strictly verify /proc descendants contain only the expected debugger binary
    (preventing silent fallback).
    """
    key = expected_backend.strip().lower()
    allowed = EXPECTED_BACKEND_COMMS.get(key)
    if allowed is None:
        raise AssertionError(f"Unsupported expected backend: {expected_backend!r}")

    dbg_procs = [(pid, comm) for pid, comm in descendant_comms if comm.strip().lower() in ALL_DEBUGGER_COMMS]
    unexpected = [(pid, comm) for pid, comm in dbg_procs if comm.strip().lower() not in allowed]
    if unexpected:
        raise AssertionError(
            f"Silent backend mismatch for '{key}': expected {sorted(allowed)}, "
            f"but found unexpected debugger process(es) {unexpected} in descendants {list(descendant_comms)}"
        )
    matched = [(pid, comm) for pid, comm in dbg_procs if comm.strip().lower() in allowed]
    if not matched:
        raise AssertionError(
            f"No expected debugger process ({sorted(allowed)}) found under session PID; "
            f"descendants observed: {list(descendant_comms)}"
        )
    return matched


def extract_pc_from_register_cells(cells: Sequence[str]) -> str | None:
    """Extract normalized 0x... program counter hex string from RegisterView table
    cells.
    """
    for idx in range(len(cells) - 1):
        reg_name = str(cells[idx]).strip().lower()
        if reg_name in PC_REGISTER_NAMES:
            m = HEX_ADDR_RE.search(str(cells[idx + 1]))
            if m:
                return m.group(0)
    return None


def assert_pc_changed(
    before_pc: str | None,
    after_pc: str | None,
    context: str = "",
) -> tuple[int, int]:
    """Assert before_pc and after_pc are valid non-zero hex addresses and strictly
    different.
    """
    tag = f" ({context})" if context else ""
    if not before_pc:
        raise AssertionError(f"Missing $pc before Step Over{tag}")
    if not after_pc:
        raise AssertionError(f"Missing $pc after Step Over{tag}")
    mb = HEX_ADDR_RE.search(before_pc)
    ma = HEX_ADDR_RE.search(after_pc)
    if not mb or not ma:
        raise AssertionError(f"Non-hex $pc values before={before_pc!r} after={after_pc!r}{tag}")
    b_val = int(mb.group(0), 16)
    a_val = int(ma.group(0), 16)
    if b_val == 0 or a_val == 0:
        raise AssertionError(f"Zero $pc address observed before={before_pc!r} after={after_pc!r}{tag}")
    if b_val == a_val:
        raise AssertionError(f"$pc did not change on Step Over: stayed at {before_pc}{tag}")
    return b_val, a_val


def count_live_threads_from_labels(labels: Sequence[str]) -> int:
    """Count distinct active (non-idle) debugger threads from Call Stack thread
    combo labels.
    """
    tids: set[int] = set()
    non_idle: set[str] = set()
    for raw in labels:
        text = str(raw).strip()
        if not text or "[idle]" in text.lower():
            continue
        m = THREAD_ID_RE.search(text)
        if m:
            tids.add(int(m.group(1)))
        else:
            non_idle.add(text)
    return len(tids) if tids else len(non_idle)


def verify_cpp23_stl_inspection(
    var_cells: Sequence[str],
    watch_cells: Sequence[str],
) -> tuple[bool, str]:
    """Verify C++23 template/STL variable types and evaluated container size
    values.
    """
    joined_vars = " | ".join(str(c) for c in var_cells if str(c).strip())
    has_stl_or_template = any(
        tok in joined_vars
        for tok in ("GridField<double>", "std::vector", "std::map", "std::expected", "std::deque")
    )
    if not has_stl_or_template:
        return False, f"Expected C++23 template/STL type in Variables, saw: {list(var_cells)[:18]}"

    cleaned_watch = [str(c).strip() for c in watch_cells if str(c).strip() and str(c).strip() != "-"]
    has_expected_size = any(val in ("16", "2", "42") for val in cleaned_watch)
    if not has_expected_size:
        return False, f"Expected evaluated STL size value (16/2/42) in Watch, saw: {cleaned_watch[:12]}"

    return True, f"vars matched template/STL and watch values={cleaned_watch[:4]}"


def format_matrix_parity_table(rows: list[dict[str, Any]]) -> str:
    """Render a concise pipe-delimited summary table for matrix and backend parity
    checks.
    """
    header = (
        f"{'kind':<6} | {'name':<30} | {'backend':<8} | {'proc':<10} | {'stopped':<7} | "
        f"{'disasm':<12} | {'registers':>9} | {'orphans':>7} | {'status':<24}"
    )
    sep = (
        f"{'-' * 6}-+-{'-' * 30}-+-{'-' * 8}-+-{'-' * 10}-+-{'-' * 7}-+-"
        f"{'-' * 12}-+-{'-' * 9}-+-{'-' * 7}-+-{'-' * 24}"
    )
    lines = [header, sep]
    for r in rows:
        lines.append(
            f"{str(r.get('kind', '')):<6} | "
            f"{str(r.get('name', '')):<30} | "
            f"{str(r.get('backend', '-')):<8} | "
            f"{str(r.get('proc', '-')):<10} | "
            f"{('YES' if r.get('stopped') else 'NO'):<7} | "
            f"{str(r.get('disasm', '-')):<12} | "
            f"{int(r.get('registers', 0)):>9} | "
            f"{int(r.get('orphans', 0)):>7} | "
            f"{str(r.get('status', 'FAIL')):<24}"
        )
    return "\n".join(lines)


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
