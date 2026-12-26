"""Helper utilities for e2e/debugger/test_gui_threading_and_locks.py."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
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
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.debugger.test_gui_mpi_diagnostics import (  # noqa: E402
    _invoke_menu_item,
)
from e2e.editor.test_gui_search_and_palette import (  # noqa: E402
    _activate_search_everywhere_window,
    _find_showing_secondary_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


ORPHAN_THREAD_COMMS: frozenset[str] = frozenset(
    {
        "mpirun",
        "mpiexec",
        "orterun",
        "prterun",
        "prted",
        "prte",
        "hydra_pmi_proxy",
        "gdb",
        "hpc_c_omp_paral",
        "hpc_c_hybrid_st",
        "pthread_abba_pr",
    }
)


OMP_DATA_OPAQUE_RE = re.compile(r"(?:^|\b)(?:\.|__)omp_data_[iso](?:[._]\d+)?\b", re.IGNORECASE)


OMP_CPU_AFFINITY_RE = re.compile(
    r"\b(?:CPU\s+\d+|NUMA\s+\d+|PU\s+\d+|Node\s+\d+)\b",
    re.IGNORECASE,
)


def write_pthread_abba_fixture(ws_dir: Path) -> Path:
    """Generate a disposable C pthread fixture that exercises real mutex contention and
    deterministic AB-BA lock-order inversion without deadlocking indefinitely."""
    ws = Path(ws_dir)
    ws.mkdir(parents=True, exist_ok=True)
    src = (
        "#define _GNU_SOURCE\n"
        "#include <pthread.h>\n"
        "#include <stdio.h>\n"
        "#include <time.h>\n"
        "#include <unistd.h>\n\n"
        "static pthread_mutex_t g_mtx_a = PTHREAD_MUTEX_INITIALIZER;\n"
        "static pthread_mutex_t g_mtx_b = PTHREAD_MUTEX_INITIALIZER;\n"
        "static pthread_mutex_t g_sync_mtx = PTHREAD_MUTEX_INITIALIZER;\n"
        "static pthread_cond_t g_sync_cv = PTHREAD_COND_INITIALIZER;\n"
        "static int g_a_held = 0;\n"
        "static int g_phase1_done = 0;\n"
        "static volatile int g_sink = 0;\n\n"
        "static void sleep_ms(int ms) {\n"
        "    struct timespec ts;\n"
        "    ts.tv_sec = ms / 1000;\n"
        "    ts.tv_nsec = (long)(ms % 1000) * 1000000L;\n"
        "    nanosleep(&ts, NULL);\n"
        "}\n\n"
        "static void *worker_ab(void *arg) {\n"
        "    (void)arg;\n"
        "    pthread_setname_np(pthread_self(), \"worker_ab\");\n"
        "    pthread_mutex_lock(&g_mtx_a);\n"
        "    pthread_mutex_lock(&g_sync_mtx);\n"
        "    g_a_held = 1;\n"
        "    pthread_cond_broadcast(&g_sync_cv);\n"
        "    pthread_mutex_unlock(&g_sync_mtx);\n\n"
        "    /* Hold g_mtx_a briefly so worker_contend observes real lock contention. */\n"
        "    sleep_ms(35);\n"
        "    pthread_mutex_lock(&g_mtx_b);\n"
        "    g_sink += 1;\n"
        "    sleep_ms(5);\n"
        "    pthread_mutex_unlock(&g_mtx_b);\n"
        "    pthread_mutex_unlock(&g_mtx_a);\n\n"
        "    pthread_mutex_lock(&g_sync_mtx);\n"
        "    g_phase1_done = 1;\n"
        "    pthread_cond_broadcast(&g_sync_cv);\n"
        "    pthread_mutex_unlock(&g_sync_mtx);\n"
        "    return NULL;\n"
        "}\n\n"
        "static void *worker_contend(void *arg) {\n"
        "    (void)arg;\n"
        "    pthread_setname_np(pthread_self(), \"worker_contend\");\n"
        "    pthread_mutex_lock(&g_sync_mtx);\n"
        "    while (!g_a_held) {\n"
        "        pthread_cond_wait(&g_sync_cv, &g_sync_mtx);\n"
        "    }\n"
        "    pthread_mutex_unlock(&g_sync_mtx);\n\n"
        "    pthread_mutex_lock(&g_mtx_a);\n"
        "    g_sink += 2;\n"
        "    pthread_mutex_unlock(&g_mtx_a);\n"
        "    return NULL;\n"
        "}\n\n"
        "static void *worker_ba(void *arg) {\n"
        "    (void)arg;\n"
        "    pthread_setname_np(pthread_self(), \"worker_ba\");\n"
        "    pthread_mutex_lock(&g_sync_mtx);\n"
        "    while (!g_phase1_done) {\n"
        "        pthread_cond_wait(&g_sync_cv, &g_sync_mtx);\n"
        "    }\n"
        "    pthread_mutex_unlock(&g_sync_mtx);\n\n"
        "    /* Deterministic B -> A lock acquisition triggers AB-BA inversion without permanent deadlock. */\n"
        "    pthread_mutex_lock(&g_mtx_b);\n"
        "    sleep_ms(5);\n"
        "    pthread_mutex_lock(&g_mtx_a);\n"
        "    g_sink += 4;\n"
        "    pthread_mutex_unlock(&g_mtx_a);\n"
        "    pthread_mutex_unlock(&g_mtx_b);\n"
        "    return NULL;\n"
        "}\n\n"
        "__attribute__((noinline)) static void pthread_abba_checkpoint(int total) {\n"
        "    g_sink += total;\n"
        "}\n\n"
        "int main(void) {\n"
        "    pthread_t t_ab, t_ct, t_ba;\n"
        "    pthread_create(&t_ab, NULL, worker_ab, NULL);\n"
        "    pthread_create(&t_ct, NULL, worker_contend, NULL);\n"
        "    pthread_create(&t_ba, NULL, worker_ba, NULL);\n"
        "    pthread_join(t_ab, NULL);\n"
        "    pthread_join(t_ct, NULL);\n"
        "    pthread_join(t_ba, NULL);\n"
        "    pthread_abba_checkpoint(g_sink);\n"
        "    printf(\"pthread_abba_probe: ok sink=%d\\n\", g_sink);\n"
        "    return (g_sink == 14) ? 0 : 1;\n"
        "}\n"
    )
    return atomic_write_text(ws / "pthread_abba_probe.c", src)


def parse_openmp_inspector_state(
    tree_texts: Sequence[str],
    affinity_texts: Sequence[str],
) -> dict[str, Any]:
    """Evaluate OpenMP Inspector region, worker thread, and CPU/NUMA affinity
    texts.
    """
    cleaned_tree = [str(t).strip() for t in tree_texts if str(t).strip()]
    cleaned_aff = [str(t).strip() for t in affinity_texts if str(t).strip()]

    has_active_region = any(
        re.search(r"(?:Parallel\s+Region|Team\s+#\d+|\._omp_fn\.\d+)", txt, re.IGNORECASE)
        for txt in cleaned_tree
    )
    thread_indices: set[int] = set()
    for txt in cleaned_tree:
        m = re.search(r"\bOMP\s+Thread\s+#(\d+)\b", txt, re.IGNORECASE)
        if m:
            thread_indices.add(int(m.group(1)))
            continue
        m2 = re.search(r"\bOMP\s+(\d+)\s*/\s*TID\s+\d+", txt, re.IGNORECASE)
        if m2:
            thread_indices.add(int(m2.group(1)))

    aff_hits = [
        txt
        for txt in (*cleaned_aff, *cleaned_tree)
        if OMP_CPU_AFFINITY_RE.search(txt) and "no single-host" not in txt.lower()
    ]
    return {
        "has_active_region": has_active_region,
        "worker_thread_count": len(thread_indices),
        "thread_indices": sorted(thread_indices),
        "has_affinity_cpu_info": bool(aff_hits),
        "affinity_samples": aff_hits[:6],
    }


def parse_unpacked_omp_variables(
    var_texts: Sequence[str],
    expected_names: Sequence[str],
) -> dict[str, Any]:
    """Verify expected shared/private OpenMP variables appear unpacked in Variables dock
    (rather than hidden solely inside an unexpanded .omp_data_i/.omp_data_s wrapper)."""
    cleaned = [str(t).strip() for t in var_texts if str(t).strip()]
    found: list[str] = []
    missing: list[str] = []
    for name in expected_names:
        pat = re.compile(rf"(?:^|\b){re.escape(name)}(?:\b|\s*\[)")
        if any(pat.search(cell) for cell in cleaned):
            found.append(name)
        else:
            missing.append(name)
    has_opaque = any(OMP_DATA_OPAQUE_RE.search(cell) for cell in cleaned)
    return {
        "found": found,
        "missing": missing,
        "all_expected_found": len(missing) == 0,
        "has_opaque_omp_data": has_opaque,
        "only_opaque_omp_data": has_opaque and len(found) == 0,
    }


def parse_os_threads_lock_warning(
    summary_text: str,
    banner_texts: Sequence[str],
    thread_cells: Sequence[str],
    lock_cells: Sequence[str],
) -> dict[str, Any]:
    """Parse OsThreadsView summary, alert banner, threads table, and locks table."""
    summary = str(summary_text or "").strip()
    m_sum = re.search(
        r"(\d+)\s+threads?\s*\|\s*(\d+)\s+locks?(?:\s*\|\s*(\d+)\s+alert\(s\))?",
        summary,
        re.IGNORECASE,
    )
    thread_count = int(m_sum.group(1)) if m_sum else 0
    lock_count = int(m_sum.group(2)) if m_sum else 0
    alert_count = int(m_sum.group(3)) if (m_sum and m_sum.group(3)) else 0

    cleaned_threads = [str(t).strip() for t in thread_cells if str(t).strip()]
    cleaned_locks = [str(t).strip() for t in lock_cells if str(t).strip()]
    cleaned_banners = [str(t).strip() for t in banner_texts if str(t).strip()]

    has_threads = thread_count >= 1 or any(re.fullmatch(r"\d{2,}", c) for c in cleaned_threads)
    mutex_rows = sum(1 for c in cleaned_locks if c.lower() == "mutex")
    has_mutex_rows = mutex_rows >= 1 or (lock_count >= 1 and any(c.startswith("0x") for c in cleaned_locks))
    has_abba_warning = any(
        ("ab-ba" in b.lower())
        or ("lock-order inversion" in b.lower())
        or ("deadlock detected" in b.lower())
        for b in cleaned_banners
    )
    return {
        "thread_count": thread_count,
        "lock_count": lock_count,
        "alert_count": alert_count,
        "mutex_row_count": mutex_rows,
        "has_threads": has_threads,
        "has_mutex_rows": has_mutex_rows,
        "has_abba_warning": has_abba_warning,
        "banner_samples": cleaned_banners[:4],
    }


def _find_gcc() -> str | None:
    for cand in (shutil.which("gcc"), shutil.which("cc"), "/usr/bin/gcc"):
        if cand and Path(cand).is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def _compile_pthread_fixture(src_path: Path) -> Path:
    gcc = _find_gcc()
    if not gcc:
        raise RuntimeError("gcc not available on PATH")
    bin_path = src_path.with_suffix("")
    res = subprocess.run(
        [gcc, "-g", "-O0", "-pthread", str(src_path), "-o", str(bin_path)],
        cwd=str(src_path.parent),
        capture_output=True,
        text=True,
        shell=False,
        check=False,
        timeout=20.0,
    )
    if res.returncode != 0 or not bin_path.is_file():
        raise RuntimeError(f"gcc -pthread failed: {res.stderr}")
    return bin_path


def _assert_zero_thread_orphans(
    before_pids: dict[int, str],
    label: str,
) -> None:
    def _remaining() -> list[tuple[int, str]]:
        return [
            (pid, comm)
            for pid, comm in detect_child_orphans(before_pids, _snapshot_child_pids())
            if comm in ORPHAN_THREAD_COMMS
        ]

    deadline = time.monotonic() + 5.0
    orphans = _remaining()
    while orphans and time.monotonic() < deadline:
        time.sleep(0.25)
        orphans = _remaining()
    if orphans:
        raise AssertionError(f"Leaked orphan debugger/target PIDs after {label}: {orphans}")


def _collect_showing_texts(root: Any, *, max_depth: int = 16) -> list[str]:
    out: list[str] = []
    for node in find_all(root, max_depth=max_depth):
        role = _safe_node_role(node).lower()
        if role not in (
            "label",
            "table cell",
            "list item",
            "tree item",
            "text",
            "button",
            "push button",
            "toggle button",
            "page tab",
        ):
            continue
        if "showing" not in get_state_names(node):
            continue
        name = _safe_node_name(node).strip()
        if name:
            out.append(name)
        elif role == "text":
            try:
                txt = node.queryText().getText(0, -1).strip()
            except Exception:
                txt = ""
            if txt:
                out.append(txt)
    return out


def _find_openmp_inspector_root(frame: Any) -> Any:
    """Locate the OpenMpInspectorWidget container via its unique 'Jump to
    Straggler Thread' button.
    """
    btn = wait_for(
        lambda: next(
            (
                b
                for b in find_all(frame, max_depth=14)
                if _safe_node_role(b).lower() in ("button", "push button")
                and _safe_node_name(b).strip() in ("Jump to Straggler Thread", "Sync Team", "Focus Thread")
            ),
            None,
        ),
        timeout=8.0,
        interval=0.15,
        description="OpenMP Inspector header action button",
    )
    hdr = getattr(btn, "parent", None)
    root = getattr(hdr, "parent", None) if hdr is not None else None
    if root is None:
        raise AssertionError("Unable to resolve OpenMpInspectorWidget container from header bar")
    return root


def _find_os_threads_root(frame: Any) -> Any:
    """Locate the OsThreadsView container via its unique 'Toggle pthread
    contention tracing' button.
    """
    btn = wait_for(
        lambda: next(
            (
                b
                for b in find_all(frame, max_depth=14)
                if _safe_node_role(b).lower() in ("button", "push button", "toggle button", "check box")
                and "showing" in get_state_names(b)
                and any(
                    tok in _safe_node_name(b).lower()
                    for tok in ("toggle pthread contention tracing", "trace pthreads")
                )
            ),
            None,
        ),
        timeout=8.0,
        interval=0.15,
        description="OsThreadsView 'Trace Pthreads (LD_PRELOAD)' toggle button",
    )
    root = getattr(btn, "parent", None)
    if root is None:
        raise AssertionError("Unable to resolve OsThreadsView container from Trace Pthreads button")
    return root


def _select_inner_tab(container: Any, pattern: str, *, description: str) -> Any:
    rx = re.compile(pattern, re.IGNORECASE)
    tab = wait_for(
        lambda: next(
            (
                t
                for t in find_all(container, role="page tab", max_depth=8)
                if "showing" in get_state_names(t) and rx.search(_safe_node_name(t).strip())
            ),
            None,
        ),
        timeout=6.0,
        interval=0.15,
        description=description,
    )
    if "selected" not in get_state_names(tab):
        invoke_action(tab)
        wait_for(
            lambda: "selected" in get_state_names(tab),
            timeout=4.0,
            interval=0.1,
            description=f"{description} selected",
        )
    return tab


def _execute_palette_command(
    app: Any,
    frame: Any,
    pid: int,
    command_name: str,
) -> None:
    """Open View -> Command Palette..., filter for exact command_name, and execute
    via Return.
    """
    xdotool = shutil.which("xdotool")
    if not xdotool:
        raise RuntimeError("xdotool is required to execute Command Palette action via Return")

    _invoke_menu_item(frame, "View", "Command Palette...")
    pdlg = wait_for(
        lambda: _find_showing_secondary_dialog(app, frame, "Search Everywhere"),
        timeout=6.0,
        interval=0.1,
        description=f"Command Palette dialog opened for '{command_name}'",
    )
    fedit = find_first(pdlg, role="text", max_depth=6)
    plist = find_first(pdlg, role="list", max_depth=6)
    if fedit is None or plist is None:
        raise AssertionError(f"Command Palette input/list missing for '{command_name}'")
    set_text(fedit, command_name)
    match_idx = wait_for(
        lambda: next(
            (
                i
                for i, it in enumerate(find_all(plist, role="list item", max_depth=2))
                if _safe_node_name(it).strip().lower() == command_name.strip().lower()
            ),
            None,
        ),
        timeout=6.0,
        interval=0.1,
        description=f"Command Palette exact match for '{command_name}'",
    )
    plist.querySelection().selectChild(match_idx)
    _activate_search_everywhere_window(pid, fedit)
    subprocess.run([xdotool, "key", "Return"], capture_output=True, text=True, shell=False, timeout=5.0, check=False)
    wait_for(
        lambda: _find_showing_secondary_dialog(app, frame, "Search Everywhere") is None,
        timeout=5.0,
        interval=0.1,
        description=f"Command Palette dismissed after Return on '{command_name}'",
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
