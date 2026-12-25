"""Live pyatspi GUI tests for build/matrix/ runtime binaries and GDB/MI vs LLDB-DAP parity."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Callable, Mapping

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    invoke_action,
    is_checked,
    is_enabled,
    set_spin_value,
    set_text,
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


def detect_lldb_dap(which_fn: Callable[[str], str | None] | None = None) -> str | None:
    """Detect lldb-dap or lldb-vscode on PATH without spawning subprocesses."""
    resolver = which_fn or shutil.which
    for candidate in ("lldb-dap", "lldb-vscode"):
        found = resolver(candidate)
        if found:
            return str(found)
    return None


def should_require_lldb_dap(env: Mapping[str, str] | None = None) -> bool:
    """Return True when GRIDLOCK_REQUIRE_LLDB_DAP enforces failing instead of skipping if lldb-dap is absent."""
    source = os.environ if env is None else env
    raw = str(source.get("GRIDLOCK_REQUIRE_LLDB_DAP", "")).strip().lower()
    return raw in ("1", "true", "yes", "on")


def build_parity_targets(repo_root: str | Path) -> list[dict[str, Any]]:
    """Return ordered list of available parity targets covering C, C++23 STL/templates, and multi-threading."""
    root = Path(repo_root).resolve()
    candidates = [
        {
            "name": "c17_demo",
            "path": root / "build" / "bin" / "c17_demo",
            "breakpoint": "main",
            "extra_args": [],
            "check_threads": False,
        },
        {
            "name": "cpp23_demo",
            "path": root / "build" / "bin" / "cpp23_demo",
            "breakpoint": "main",
            "extra_args": [],
            "check_threads": False,
        },
        {
            "name": "hpc_c_omp_parallel",
            "path": root / "build" / "bin" / "hpc_c_omp_parallel",
            "breakpoint": "main",
            "extra_args": [],
            "check_threads": True,
        },
    ]
    return [c for c in candidates if _is_executable_file(c["path"])]


def format_matrix_parity_table(rows: list[dict[str, Any]]) -> str:
    """Render a concise pipe-delimited summary table for matrix and backend parity checks."""
    header = (
        f"{'kind':<6} | {'name':<30} | {'backend':<8} | {'stopped':<7} | "
        f"{'disasm':<12} | {'registers':>9} | {'orphans':>7} | {'status':<18}"
    )
    sep = (
        f"{'-' * 6}-+-{'-' * 30}-+-{'-' * 8}-+-{'-' * 7}-+-"
        f"{'-' * 12}-+-{'-' * 9}-+-{'-' * 7}-+-{'-' * 18}"
    )
    lines = [header, sep]
    for r in rows:
        lines.append(
            f"{str(r.get('kind', '')):<6} | "
            f"{str(r.get('name', '')):<30} | "
            f"{str(r.get('backend', '-')):<8} | "
            f"{('YES' if r.get('stopped') else 'NO'):<7} | "
            f"{str(r.get('disasm', '-')):<12} | "
            f"{int(r.get('registers', 0)):>9} | "
            f"{int(r.get('orphans', 0)):>7} | "
            f"{str(r.get('status', 'FAIL')):<18}"
        )
    return "\n".join(lines)


def _snapshot_debugger_pids() -> dict[int, str]:
    """Read /proc to find live debugger/MPI daemon PIDs without spawning shell tools."""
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


def _count_new_orphans(before_pids: dict[int, str], grace_timeout: float = 3.0) -> list[tuple[int, str]]:
    """Wait briefly for teardown and return any newly spawned debugger/MPI daemons still alive."""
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


def _count_register_hex_cells(frame: Any) -> int:
    reg_panel = find_first(frame, role="panel", name="Registers", max_depth=3)
    if reg_panel is None:
        return 0
    cells = [_safe_node_name(c) for c in find_all(reg_panel, role="table cell", max_depth=6)]
    return sum(1 for c in cells if HEX_ADDR_RE.search(c))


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
            pass


def _trigger_menu_subprocess(target_pid: int, menu_name: str, item_name: str) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.pyatspi_harness import find_first, invoke_action",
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


def _write_backend_init_lua(cfg_dir: Path, engine: str, dap_adapter_path: str | None = None) -> None:
    cfg_dir.mkdir(parents=True, exist_ok=True)
    lines = [f'gridlock.set("debugger.engine", "{engine}")']
    if dap_adapter_path:
        escaped = dap_adapter_path.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'gridlock.set("debugger.dap_adapter_path", "{escaped}")')
    (cfg_dir / "init.lua").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiBackendAndMatrixLive(unittest.TestCase):
    """Live AT-SPI2 tests for build/matrix/ runtime profiles and GDB/MI vs LLDB-DAP parity."""

    def _run_debug_smoke_pass(
        self,
        *,
        gridlock_bin: str,
        workspace: Path,
        target: str | Path,
        cfg_dir: Path,
        extra_args: list[str],
        breakpoint_symbol: str,
        set_single_rank: bool,
        do_step_over: bool,
        kind: str,
        label: str,
        backend: str,
    ) -> dict[str, Any]:
        row: dict[str, Any] = {
            "kind": kind,
            "name": label,
            "backend": backend,
            "stopped": False,
            "disasm": "-",
            "registers": 0,
            "orphans": 0,
            "status": "FAIL",
        }
        before_pids = _snapshot_debugger_pids()
        launch_args = [*extra_args, "--config-dir", str(cfg_dir)]

        with GridLockSession(
            gridlock_bin=gridlock_bin,
            workspace=workspace,
            target=target,
            extra_args=launch_args,
            timeout=18.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        ) as session:
            try:
                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, f"Main Toolbar not found for {label}")

                if set_single_rank:
                    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                    if spin is not None:
                        set_spin_value(spin, 1)

                bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                self.assertIsNotNone(bp_edit)
                self.assertIsNotNone(bp_add)
                set_text(bp_edit, breakpoint_symbol)
                invoke_action(bp_add, "Press")

                run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                self.assertIsNotNone(run_btn)
                self.assertIsNotNone(step_over)
                invoke_action(run_btn)

                wait_for(
                    lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                    timeout=18.0,
                    interval=0.2,
                    description=f"{label} ({backend}) stopped with call stack",
                )
                row["stopped"] = True

                dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2)
                self.assertIsNotNone(dbg_btn)
                invoke_action(dbg_btn, "Press")
                wait_for(lambda: is_checked(dbg_btn), timeout=3.0, interval=0.05, description="DEBUG active")

                disasm_addr = wait_for(
                    lambda: _find_disasm_hex(session.frame),
                    timeout=6.0,
                    interval=0.15,
                    description=f"DISASM hex address for {label} ({backend})",
                )
                row["disasm"] = disasm_addr

                reg_hex_count = wait_for(
                    lambda: (c if (c := _count_register_hex_cells(session.frame)) > 0 else None),
                    timeout=8.0,
                    interval=0.2,
                    description=f"Registers hex values for {label} ({backend})",
                )
                row["registers"] = reg_hex_count

                if do_step_over:
                    invoke_action(step_over)
                    time.sleep(0.3)
                    wait_for(
                        lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                        timeout=10.0,
                        interval=0.15,
                        description=f"{label} ({backend}) Step Over completed",
                    )

                _stop_if_active(session.frame)
                row["status"] = "PASS"
            finally:
                _stop_if_active(session.frame)

        leftover = _count_new_orphans(before_pids, grace_timeout=3.0)
        row["orphans"] = len(leftover)
        if leftover:
            row["status"] = f"FAIL (orphans:{len(leftover)})"
        return row

    def test_runtime_matrix_binaries(self) -> None:
        discovered = discover_matrix_targets(REPO_ROOT)
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        rows: list[dict[str, Any]] = []
        built_profiles = {item["profile"] for item in discovered}

        with tempfile.TemporaryDirectory(prefix="gridlock-matrix-e2e-") as tmp:
            for idx, spec in enumerate(discovered):
                cfg_dir = Path(tmp) / f"cfg_{idx}"
                _write_backend_init_lua(cfg_dir, "gdb")
                ws_dir = Path(tmp) / f"ws_{idx}"
                ws_dir.mkdir(parents=True, exist_ok=True)
                abs_target = REPO_ROOT / spec["target"]
                row = self._run_debug_smoke_pass(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=abs_target,
                    cfg_dir=cfg_dir,
                    extra_args=list(spec["extra_args"]),
                    breakpoint_symbol=spec["breakpoint"],
                    set_single_rank=not spec["is_mpi"],
                    do_step_over=False,
                    kind="matrix",
                    label=f"{spec['profile']}/{spec['binary_name']}",
                    backend="gdb",
                )
                rows.append(row)

        for expected in EXPECTED_MATRIX_PROFILES:
            if expected not in built_profiles:
                rows.append(
                    {
                        "kind": "matrix",
                        "name": expected,
                        "backend": "-",
                        "stopped": False,
                        "disasm": "-",
                        "registers": 0,
                        "orphans": 0,
                        "status": "SKIP (not built)",
                    }
                )

        print(f"\n{format_matrix_parity_table(rows)}\n", flush=True)
        if not discovered:
            self.skipTest("No compiled binaries under build/matrix/ on this host")

        for r in rows:
            if not str(r["status"]).startswith("SKIP"):
                self.assertEqual(r["status"], "PASS", f"Matrix run failed: {r}")
                self.assertEqual(r["orphans"], 0, f"Orphan processes detected: {r}")

    def test_backend_parity_gdb_vs_lldb_dap(self) -> None:
        parity_targets = build_parity_targets(REPO_ROOT)
        if not parity_targets:
            self.skipTest("No parity binaries (c17_demo, cpp23_demo, hpc_c_omp_parallel) built on this host")

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        lldb_dap_bin = detect_lldb_dap()
        if lldb_dap_bin is None and should_require_lldb_dap():
            self.fail(
                "GRIDLOCK_REQUIRE_LLDB_DAP=1 is set, but neither 'lldb-dap' nor 'lldb-vscode' was found on PATH"
            )

        rows: list[dict[str, Any]] = []
        primary_bin = parity_targets[0]["path"]

        with tempfile.TemporaryDirectory(prefix="gridlock-parity-e2e-") as tmp:
            # 1. Inspect Edit -> Preferences... backend selector inside isolated config-dir
            pref_cfg = Path(tmp) / "cfg_prefs"
            pref_ws = Path(tmp) / "ws_prefs"
            pref_cfg.mkdir(parents=True, exist_ok=True)
            pref_ws.mkdir(parents=True, exist_ok=True)
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=pref_ws,
                target=primary_bin,
                extra_args=["--config-dir", str(pref_cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                helper = _trigger_menu_subprocess(session.pid, "Edit", "Preferences...")
                try:
                    dlg = wait_for(
                        lambda: (ds[0] if (ds := _find_app_dialogs(session.app)) else None),
                        timeout=6.0,
                        interval=0.1,
                        description="Preferences dialog opened",
                    )
                    combos = find_all(dlg, role="combo box", max_depth=8)
                    self.assertGreater(len(combos), 0, "Expected combo boxes in Preferences dialog")
                    _dismiss_dialog(session.app, dlg)
                finally:
                    _finish_helper(helper)

            # 2. Run GDB/MI vs LLDB-DAP parity across c17_demo, cpp23_demo (STL/templates), and multi-threaded OpenMP
            for idx, spec in enumerate(parity_targets):
                target_bin = spec["path"]
                target_label = f"build/bin/{spec['name']}"

                # GDB/MI pass (breakpoint + Step Over + registers + call stack + zero orphans)
                cfg_gdb = Path(tmp) / f"cfg_gdb_{idx}"
                ws_gdb = Path(tmp) / f"ws_gdb_{idx}"
                ws_gdb.mkdir(parents=True, exist_ok=True)
                _write_backend_init_lua(cfg_gdb, "gdb")
                gdb_row = self._run_debug_smoke_pass(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_gdb,
                    target=target_bin,
                    cfg_dir=cfg_gdb,
                    extra_args=list(spec["extra_args"]),
                    breakpoint_symbol=spec["breakpoint"],
                    set_single_rank=True,
                    do_step_over=True,
                    kind="parity",
                    label=target_label,
                    backend="gdb",
                )
                rows.append(gdb_row)

                # LLDB-DAP pass if lldb-dap / lldb-vscode is installed
                if lldb_dap_bin:
                    cfg_dap = Path(tmp) / f"cfg_dap_{idx}"
                    ws_dap = Path(tmp) / f"ws_dap_{idx}"
                    ws_dap.mkdir(parents=True, exist_ok=True)
                    _write_backend_init_lua(cfg_dap, "lldb-dap", dap_adapter_path=lldb_dap_bin)
                    dap_row = self._run_debug_smoke_pass(
                        gridlock_bin=gridlock_bin,
                        workspace=ws_dap,
                        target=target_bin,
                        cfg_dir=cfg_dap,
                        extra_args=list(spec["extra_args"]),
                        breakpoint_symbol=spec["breakpoint"],
                        set_single_rank=True,
                        do_step_over=True,
                        kind="parity",
                        label=target_label,
                        backend="lldb-dap",
                    )
                    rows.append(dap_row)
                else:
                    rows.append(
                        {
                            "kind": "parity",
                            "name": target_label,
                            "backend": "lldb-dap",
                            "stopped": False,
                            "disasm": "-",
                            "registers": 0,
                            "orphans": 0,
                            "status": "SKIP (lldb-dap missing)",
                        }
                    )

        print(f"\n{format_matrix_parity_table(rows)}\n", flush=True)
        for r in rows:
            if not str(r["status"]).startswith("SKIP"):
                self.assertEqual(r["status"], "PASS", f"Backend parity failed: {r}")
                self.assertEqual(r["orphans"], 0, f"Orphan processes detected: {r}")


if __name__ == "__main__":
    unittest.main()
