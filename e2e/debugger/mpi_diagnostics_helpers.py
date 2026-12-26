"""Helper utilities for e2e/debugger/test_gui_mpi_diagnostics.py."""

from __future__ import annotations

import os
import re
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

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _collect_container_item_texts,
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _stop_session_if_active,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


MPI_DIAGNOSTICS_SUBVIEWS: tuple[str, ...] = (
    "Deadlock",
    "Network Log",
    "Collectives",
    "Message Queues",
    "RMA & Requests",
    "Deterministic Replay",
)

FP_NAN_INF_RE = re.compile(
    r"(?:(?:^|[\s=,(+\[])-?(?:nan|inf|infinity)(?:\(0x[0-9a-fA-F]+\))?(?:$|[\s,)\]]))|FP\s+Diagnostic",
    re.IGNORECASE,
)

ORPHAN_MPI_COMMS: frozenset[str] = frozenset(
    {
        "gridlock",
        "gdb",
        "mpirun",
        "orterun",
        "prterun",
        "prted",
        "prte",
        "hpc_c_mpi_halo",
        "pmpi_full_probe",
    }
)


def discover_pmpi_library(
    gridlock_root: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path | None:
    """Locate built libgridlock_pmpi.so via GRIDLOCK_PMPI_SO or sibling Gridlock
    build trees.
    """
    lookup_env = os.environ if env is None else env
    env_override = str(lookup_env.get("GRIDLOCK_PMPI_SO", "") or "").strip()
    if env_override:
        p = Path(env_override)
        if p.is_file():
            return p.resolve()

    root = Path(gridlock_root) if gridlock_root is not None else (REPO_ROOT.parent / "Gridlock")
    candidates = [
        root / "bazel-bin" / "libgridlock_pmpi.so",
        root / "bazel-bin" / "src" / "core" / "hpc" / "pmpi" / "libgridlock_pmpi.so",
        root / "build-meson" / "libgridlock_pmpi.so",
        root / "build-cmake" / "libgridlock_pmpi.so",
        root / "build" / "Desktop_Debug" / "libgridlock_pmpi.so",
        root / "builddir" / "libgridlock_pmpi.so",
        root / "build" / "libgridlock_pmpi.so",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def detect_fp_nan_inf_marker(text: str) -> bool:
    """Return True when text contains a standalone NaN/Inf numeric value or FP
    Diagnostic badge.
    """
    body = str(text or "").strip()
    if not body or body == "-":
        return False
    return bool(FP_NAN_INF_RE.search(body))


def format_mpi_subview_checklist(
    results: Mapping[str, Mapping[str, Any]],
) -> str:
    """Format a 6-row summary checklist covering all MpiDiagnosticsWidget
    subviews.
    """
    rows: list[dict[str, str]] = []
    for name in MPI_DIAGNOSTICS_SUBVIEWS:
        rec = results.get(name, {})
        rows.append(
            {
                "subview": name,
                "populated": "YES" if rec.get("populated") else "NO",
                "details": str(rec.get("details", "-")),
                "status": str(rec.get("status", "PENDING")),
            }
        )
    cols = ("subview", "populated", "details", "status")
    widths = {c: max(len(c), *(len(r[c]) for r in rows)) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{r[c]:<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def write_pmpi_rich_mpi_fixture(tmp_dir: str | Path) -> Path:
    """Write a disposable 4-rank MPI C probe exercising Cart topology, RMA,
    Persistent reqs, Queues, Replay, and NaN/Inf.
    """
    ws = Path(tmp_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    src = (
        "#include <math.h>\n"
        "#include <mpi.h>\n"
        "#include <stdio.h>\n"
        "#include <stdlib.h>\n\n"
        "static volatile double g_sink = 0.0;\n\n"
        "__attribute__((noinline)) static void pmpi_checkpoint_active(int rank, int rank_tag, double fp_probe) {\n"
        "    g_sink = (double)rank + (double)rank_tag + (isnan(fp_probe) ? 0.0 : (isinf(fp_probe) ? 1.0 : fp_probe));\n"
        "}\n\n"
        "int main(int argc, char **argv) {\n"
        "    MPI_Init(&argc, &argv);\n"
        "    int rank = 0, size = 1;\n"
        "    MPI_Comm_rank(MPI_COMM_WORLD, &rank);\n"
        "    MPI_Comm_size(MPI_COMM_WORLD, &size);\n\n"
        "    MPI_Barrier(MPI_COMM_WORLD);\n\n"
        "    /* 1. 2x2 Cartesian topology communicator for MpiCartesianGridWidget */\n"
        "    MPI_Comm cart_comm = MPI_COMM_NULL;\n"
        "    if (size == 4) {\n"
        "        int dims[2] = {2, 2};\n"
        "        int periods[2] = {1, 1};\n"
        "        MPI_Cart_create(MPI_COMM_WORLD, 2, dims, periods, 0, &cart_comm);\n"
        "    }\n\n"
        "    /* 2. Active RMA window + epoch + MPI_Put */\n"
        "    int win_buf[4] = {0, 0, 0, 0};\n"
        "    MPI_Win win = MPI_WIN_NULL;\n"
        "    MPI_Win_create(win_buf, (MPI_Aint)sizeof(win_buf), (int)sizeof(int),\n"
        "                   MPI_INFO_NULL, MPI_COMM_WORLD, &win);\n"
        "    MPI_Win_fence(0, win);\n"
        "    int put_val = 100 + rank;\n"
        "    MPI_Put(&put_val, 1, MPI_INT, (rank + 1) % size, 0, 1, MPI_INT, win);\n\n"
        "    /* 3. Persistent request (MPI_Send_init / MPI_Recv_init) */\n"
        "    MPI_Request pers_req = MPI_REQUEST_NULL;\n"
        "    int pers_buf = rank + 1;\n"
        "    if (size >= 2) {\n"
        "        if (rank == 0) {\n"
        "            MPI_Send_init(&pers_buf, 1, MPI_INT, 1, 55, MPI_COMM_WORLD, &pers_req);\n"
        "        } else if (rank == 1) {\n"
        "            MPI_Recv_init(&pers_buf, 1, MPI_INT, 0, 55, MPI_COMM_WORLD, &pers_req);\n"
        "        }\n"
        "    }\n\n"
        "    /* 4. Live non-blocking queue + wildcard receive for Message Queues & Deterministic Replay */\n"
        "    int nb_send = 200 + rank;\n"
        "    int nb_recv = -1;\n"
        "    MPI_Request nb_reqs[2] = {MPI_REQUEST_NULL, MPI_REQUEST_NULL};\n"
        "    MPI_Irecv(&nb_recv, 1, MPI_INT, MPI_ANY_SOURCE, MPI_ANY_TAG, MPI_COMM_WORLD, &nb_reqs[0]);\n"
        "    MPI_Isend(&nb_send, 1, MPI_INT, (rank + 1) % size, 42, MPI_COMM_WORLD, &nb_reqs[1]);\n\n"
        "    int rank_tag = (rank == 1) ? 999 : 10;\n"
        "    double fp_probe = (rank == 1) ? NAN : ((rank == 2) ? INFINITY : 3.5);\n\n"
        "    pmpi_checkpoint_active(rank, rank_tag, fp_probe);\n\n"
        "    MPI_Waitall(2, nb_reqs, MPI_STATUSES_IGNORE);\n"
        "    /* 5. Wildcard blocking MPI_Recv so Deterministic Replay records non-empty events */\n"
        "    int wc_send = 300 + rank;\n"
        "    int wc_recv = -1;\n"
        "    if (size >= 2) {\n"
        "        if ((rank % 2) == 0) {\n"
        "            MPI_Send(&wc_send, 1, MPI_INT, (rank + 1) % size, 77, MPI_COMM_WORLD);\n"
        "            MPI_Recv(&wc_recv, 1, MPI_INT, MPI_ANY_SOURCE, MPI_ANY_TAG, MPI_COMM_WORLD, MPI_STATUS_IGNORE);\n"
        "        } else {\n"
        "            MPI_Recv(&wc_recv, 1, MPI_INT, MPI_ANY_SOURCE, MPI_ANY_TAG, MPI_COMM_WORLD, MPI_STATUS_IGNORE);\n"
        "            MPI_Send(&wc_send, 1, MPI_INT, (rank + 1) % size, 77, MPI_COMM_WORLD);\n"
        "        }\n"
        "    }\n"
        "    MPI_Win_fence(0, win);\n"
        "    MPI_Win_free(&win);\n"
        "    if (pers_req != MPI_REQUEST_NULL) MPI_Request_free(&pers_req);\n"
        "    if (cart_comm != MPI_COMM_NULL) MPI_Comm_free(&cart_comm);\n"
        "    int total = 0;\n"
        "    MPI_Allreduce(&nb_recv, &total, 1, MPI_INT, MPI_SUM, MPI_COMM_WORLD);\n"
        "    MPI_Barrier(MPI_COMM_WORLD);\n"
        "    if (rank == 0) printf(\"pmpi_full_probe: size=%d total=%d\\n\", size, total);\n"
        "    MPI_Finalize();\n"
        "    return 0;\n"
        "}\n"
    )
    return atomic_write_text(ws / "pmpi_full_probe.c", src)


def _find_mpicc() -> str | None:
    for cand in (
        shutil.which("mpicc"),
        "/usr/lib64/openmpi/bin/mpicc",
        "/usr/lib/openmpi/bin/mpicc",
    ):
        if cand and Path(cand).is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def _compile_mpi_fixture(src_path: Path) -> Path:
    mpicc = _find_mpicc()
    if not mpicc:
        raise RuntimeError("mpicc not found on host")
    bin_path = src_path.with_suffix("")
    res = subprocess.run(
        [mpicc, "-g", "-O0", str(src_path), "-o", str(bin_path), "-lm"],
        cwd=str(src_path.parent),
        capture_output=True,
        text=True,
        shell=False,
        check=False,
        timeout=30.0,
    )
    if res.returncode != 0 or not bin_path.is_file():
        raise RuntimeError(f"mpicc compilation failed: {res.stderr}")
    return bin_path


def _invoke_menu_item(frame: Any, menu_name: str, item_name: str) -> None:
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Main menu bar not found")
    top = find_first(mb, role="menu item", name=menu_name, max_depth=2)
    if top is None:
        raise AssertionError(f"Top-level menu '{menu_name}' not found")
    item = find_first(top, role="menu item", name=item_name, max_depth=5)
    if item is None:
        raise AssertionError(f"Menu item '{menu_name} -> {item_name}' not found")
    invoke_action(item)


def _add_breakpoint_via_dock(frame: Any, symbol_or_loc: str) -> None:
    bp_panel = find_first(frame, role="panel", name="Breakpoints", max_depth=4)
    if bp_panel is None:
        raise AssertionError("Breakpoints dock panel not found")
    bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
    bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
    if bp_edit is None or bp_add is None:
        raise AssertionError("Breakpoints dock input or + Add button not found")
    set_text(bp_edit, symbol_or_loc)
    invoke_action(bp_add)
    bp_tree = find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
    if bp_tree is not None:
        wait_for(
            lambda: any(symbol_or_loc in t for t in _collect_container_item_texts(bp_tree)),
            timeout=5.0,
            interval=0.1,
            description=f"breakpoint '{symbol_or_loc}' committed in Breakpoints list",
        )


def _wait_paused(frame: Any, timeout: float = 25.0) -> None:
    tb = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if tb is None:
        raise AssertionError("Main Toolbar not found")
    wait_for(
        lambda: (
            (cont := find_first(tb, role="button", name="Continue", max_depth=3)) is not None
            and is_enabled(cont)
        ),
        timeout=timeout,
        interval=0.2,
        description="MPI debug session paused (Continue enabled)",
    )


def _select_combo_by_text(combo: Any, target_text: str) -> None:
    if _safe_node_name(combo).strip() == target_text:
        return
    items = find_all(combo, role="list item", max_depth=4)
    idx = next((i for i, it in enumerate(items) if target_text in _safe_node_name(it).strip()), -1)
    if idx < 0:
        seen = [_safe_node_name(it).strip() for it in items]
        raise AssertionError(f"Combo item matching '{target_text}' not found (seen: {seen})")
    xdotool = shutil.which("xdotool")
    if not xdotool:
        raise AssertionError("xdotool required to switch Qt6 QComboBox cleanly")
    invoke_action(combo)
    time.sleep(0.18)
    keys = ["Home"] + (["Down"] * idx) + ["Return"]
    subprocess.run([xdotool, "key", "--delay", "45", *keys], shell=False, check=False, timeout=5.0)
    wait_for(
        lambda: target_text in _safe_node_name(combo).strip(),
        timeout=5.0,
        interval=0.1,
        description=f"combo box switched to '{target_text}'",
    )


def _collect_showing_texts(root: Any, *, max_depth: int = 12) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for node in find_all(root, max_depth=max_depth):
        role = _safe_node_role(node).lower()
        if role not in ("table cell", "tree item", "list item", "label", "text", "table column header"):
            continue
        if "showing" not in get_state_names(node):
            continue
        nm = _safe_node_name(node).strip()
        if nm and nm not in seen:
            seen.add(nm)
            out.append(nm)
        try:
            qt = node.queryText()
            if qt.characterCount > 0:
                body = qt.getText(0, min(qt.characterCount, 8192)).strip()
                if body and body not in seen:
                    seen.add(body)
                    out.append(body)
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    return out


def _find_mpi_diagnostics_root(frame: Any) -> tuple[Any, Any]:
    """Locate MpiDiagnosticsWidget root and its mode button row (avoiding Server
    Rack's 'Deadlock' filter).
    """
    nl_btn = wait_for(
        lambda: next(
            (
                b
                for b in find_all(frame, name="Network Log", max_depth=14)
                if _safe_node_role(b).lower() in ("push button", "button", "toggle button", "check box")
                and "showing" in get_state_names(b)
            ),
            None,
        ),
        timeout=6.0,
        interval=0.1,
        description="MpiDiagnosticsWidget 'Network Log' mode button",
    )
    mode_row = nl_btn.parent
    mpi_root = mode_row.parent.parent
    return mpi_root, mode_row


def _select_mpi_subview_btn(mode_row: Any, name_regex: str) -> Any:
    pat = re.compile(name_regex, re.IGNORECASE)
    btn = wait_for(
        lambda: next(
            (
                b
                for b in _safe_children(mode_row)
                if _safe_node_role(b).lower() in ("push button", "button", "toggle button", "check box")
                and pat.search(_safe_node_name(b).strip()) is not None
            ),
            None,
        ),
        timeout=6.0,
        interval=0.1,
        description=f"MPI Diagnostics subview button matching /{name_regex}/",
    )
    act_names: list[str] = []
    try:
        act = btn.queryAction()
        act_names = [act.getName(i) for i in range(act.nActions)]
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    invoke_action(btn, "Press" if "Press" in act_names else None)
    time.sleep(0.3)
    return btn


def _clean_exit_session(session: GridLockSession) -> None:
    try:
        _stop_session_if_active(session.frame)
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    try:
        _invoke_menu_item(session.frame, "File", "Exit")
        if session.proc is not None:
            session.proc.wait(timeout=6.0)
    except (OSError, subprocess.SubprocessError):
        # Best-effort process cleanup; ignore exit/timeout race.
        pass


def _assert_zero_mpi_orphans(before_pids: dict[int, str], context: str) -> None:
    deadline = time.monotonic() + 5.0
    orphans: list[tuple[int, str]] = []
    while time.monotonic() < deadline:
        orphans = [
            (pid, comm)
            for pid, comm in detect_child_orphans(before_pids, _snapshot_child_pids())
            if comm in ORPHAN_MPI_COMMS
        ]
        if not orphans:
            return
        time.sleep(0.15)
    if orphans:
        raise AssertionError(f"Orphan MPI/GDB child PIDs leaked after {context}: {orphans}")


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
