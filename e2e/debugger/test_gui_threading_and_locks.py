#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for GridLock OpenMP Inspector (.omp_data_* unpacking,
active parallel regions, worker threads, CPU/NUMA affinity) and libgridlock_pthread.so
OS Threads & Locks contention + AB-BA lock-order inversion detection."""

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
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _collect_container_item_texts,
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.debugger.test_gui_mpi_diagnostics import (  # noqa: E402
    _add_breakpoint_via_dock,
    _clean_exit_session,
    _invoke_menu_item,
    _wait_paused,
)
from e2e.editor.test_gui_search_and_palette import (  # noqa: E402
    _activate_search_everywhere_window,
    _find_showing_secondary_dialog,
)
from e2e.plugins.test_gui_workspace_trust import (  # noqa: E402
    write_trust_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


STANDARD_PTHREAD_SYSTEM_PATHS: tuple[str, ...] = (
    "/usr/local/lib/gridlock/libgridlock_pthread.so",
    "/usr/lib/gridlock/libgridlock_pthread.so",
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


def discover_pthread_library(
    env: Mapping[str, str] | None = None,
    gridlock_root: Path | None = None,
) -> Path | None:
    """Locate a built libgridlock_pthread.so via GRIDLOCK_PTHREAD_SO or sibling
    GridLock build dirs.
    """
    active_env = os.environ if env is None else env
    env_so = str(active_env.get("GRIDLOCK_PTHREAD_SO", "")).strip()
    if env_so:
        p = Path(env_so).expanduser()
        if p.is_file():
            return p.resolve()

    gl_root = (REPO_ROOT.parent / "Gridlock") if gridlock_root is None else Path(gridlock_root)
    candidates: list[Path] = [
        gl_root / "bazel-bin" / "libgridlock_pthread.so",
        gl_root / "build-cmake" / "libgridlock_pthread.so",
        gl_root / "build-meson" / "libgridlock_pthread.so",
        gl_root / "build" / "Desktop_Debug" / "libgridlock_pthread.so",
        *(Path(s) for s in STANDARD_PTHREAD_SYSTEM_PATHS),
    ]
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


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


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiThreadingAndLocksLive(unittest.TestCase):
    """Live AT-SPI2 E2E tests for OpenMP Inspector (.omp_data_* unpacking & CPU/NUMA affinity)
    and libgridlock_pthread.so OS Threads & Locks AB-BA lock-order inversion detection."""

    gridlock_bin: str
    _prev_qpa: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls.gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa

    def _verify_openmp_session(
        self,
        *,
        fixture_bin: Path,
        breakpoint_loc: str,
        ranks: int,
        omp_threads: int,
        expected_vars: Sequence[str],
        label: str,
    ) -> None:
        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix=f"gl_{label}_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                bin_copy = ws_dir / fixture_bin.name
                shutil.copy2(fixture_bin, bin_copy)
                write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])
                atomic_write_text(
                    ws_dir / ".gridlock" / "settings.toml",
                    f"[project]\nmpiRanks = {ranks}\nenvironmentVariables = \"OMP_NUM_THREADS={omp_threads}\"\n",
                )

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    target=bin_copy,
                    extra_args=["--config-dir", str(cfg_dir), "--ranks", str(ranks)],
                    timeout=20.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        _assert_frame_responsive(session.frame)
                        _add_breakpoint_via_dock(session.frame, breakpoint_loc)
                        _invoke_menu_item(session.frame, "Debug", "Run Target")
                        _wait_paused(session.frame, timeout=28.0)

                        # 1. Inspect OpenMP Inspector: Teams & Barriers (region
                        # + worker threads)
                        select_bottom_tab(session.frame, "OpenMP Inspector", timeout=6.0)
                        omp_root = _find_openmp_inspector_root(session.frame)
                        _select_inner_tab(omp_root, r"Teams.*Barriers", description="OpenMP Teams & Barriers tab")

                        def _omp_tree_ready() -> tuple[list[str], dict[str, Any]] | None:
                            txts = _collect_showing_texts(omp_root, max_depth=16)
                            parsed = parse_openmp_inspector_state(txts, ())
                            if parsed["has_active_region"] and parsed["worker_thread_count"] >= 2:
                                return txts, parsed
                            return None

                        tree_txts, tree_parsed = wait_for(
                            _omp_tree_ready,
                            timeout=14.0,
                            interval=0.25,
                            description=f"OpenMP Inspector populated active region + >=2 threads for {label}",
                        )

                        # 2. Inspect Variables dock and verify unpacked OpenMP
                        # region variables
                        vars_tab = find_first(session.frame, role="page tab", name="Variables", max_depth=6)
                        if vars_tab is not None and "selected" not in get_state_names(vars_tab):
                            invoke_action(vars_tab)
                            time.sleep(0.2)
                        vars_panel = wait_for(
                            lambda: find_first(session.frame, role="panel", name="Variables", max_depth=4),
                            timeout=6.0,
                            interval=0.1,
                            description="Variables dock panel visible",
                        )

                        def _vars_unpacked() -> dict[str, Any] | None:
                            cells = _collect_container_item_texts(vars_panel)
                            res = parse_unpacked_omp_variables(cells, expected_vars)
                            if res["all_expected_found"]:
                                return res
                            return None

                        var_parsed = wait_for(
                            _vars_unpacked,
                            timeout=12.0,
                            interval=0.25,
                            description=f"Variables dock unpacked OpenMP variables {list(expected_vars)} for {label}",
                        )
                        self.assertTrue(var_parsed["all_expected_found"])
                        self.assertFalse(var_parsed["only_opaque_omp_data"])

                        # 3. Switch to CPU & NUMA tab and assert live /proc
                        # affinity & CPU info
                        select_bottom_tab(session.frame, "OpenMP Inspector", timeout=6.0)
                        omp_root = _find_openmp_inspector_root(session.frame)
                        _select_inner_tab(omp_root, r"CPU.*NUMA", description="OpenMP CPU & NUMA tab")

                        def _affinity_ready() -> dict[str, Any] | None:
                            aff_txts = _collect_showing_texts(omp_root, max_depth=16)
                            parsed = parse_openmp_inspector_state(tree_txts, aff_txts)
                            if parsed["has_affinity_cpu_info"]:
                                return parsed
                            return None

                        try:
                            aff_parsed = wait_for(
                                _affinity_ready,
                                timeout=8.0,
                                interval=0.25,
                                description=f"OpenMP Inspector CPU & NUMA affinity info populated for {label}",
                            )
                        except TimeoutError as exc:
                            sample = _collect_showing_texts(omp_root, max_depth=16)
                            raise AssertionError(
                                f"{exc}; OpenMP region+threads+Variables PASSED (vars={var_parsed['found']}), "
                                f"but CPU & NUMA affinity remained unavailable (sample={sample[-18:]!r}; "
                                f"check GdbRankInspection.cpp target-id LWP extraction into ThreadEntry/extractOsTid)"
                            ) from exc
                        self.assertTrue(aff_parsed["has_active_region"])
                        self.assertGreaterEqual(aff_parsed["worker_thread_count"], 2)
                        self.assertTrue(aff_parsed["has_affinity_cpu_info"])
                        print(
                            f"\n[openmp:{label}] region=OK threads={aff_parsed['worker_thread_count']} "
                            f"affinity={aff_parsed['affinity_samples'][:2]} vars={var_parsed['found']}",
                            flush=True,
                        )
                        _assert_frame_responsive(session.frame)
                    finally:
                        _clean_exit_session(session)
        finally:
            _assert_zero_thread_orphans(before_pids, label)

    def test_01_openmp_inspector_unpack_and_affinity_omp_parallel(self) -> None:
        """Pause hpc_c_omp_parallel inside #pragma omp parallel; verify OpenMP
        Inspector, affinity, and unpacked vars.
        """
        omp_bin = REPO_ROOT / "build" / "bin" / "hpc_c_omp_parallel"
        if not omp_bin.is_file():
            self.skipTest(f"OpenMP fixture binary missing: {omp_bin}")
        self._verify_openmp_session(
            fixture_bin=omp_bin,
            breakpoint_loc="omp_parallel.c:35",
            ranks=1,
            omp_threads=4,
            expected_vars=("reduction_sum", "task_total", "n", "tid"),
            label="omp_parallel",
        )

    def test_02_openmp_inspector_hybrid_mpi_stencil(self) -> None:
        """Pause hpc_c_hybrid_stencil (2 MPI ranks x 4 OMP threads) inside #pragma
        omp parallel for.
        """
        hybrid_bin = REPO_ROOT / "build" / "bin" / "hpc_c_hybrid_stencil"
        if not hybrid_bin.is_file():
            self.skipTest(f"Hybrid MPI+OpenMP fixture binary missing: {hybrid_bin}")
        self._verify_openmp_session(
            fixture_bin=hybrid_bin,
            breakpoint_loc="hybrid_stencil.c:48",
            ranks=2,
            omp_threads=4,
            expected_vars=("n_local", "curr", "next", "i"),
            label="hybrid_stencil",
        )

    def test_03_pthread_ld_preload_abba_lock_order_inversion(self) -> None:
        """Enable Tools: Toggle Pthread Contention Tracing (LD_PRELOAD), run AB-BA pthread probe,
        and verify OS Threads & Locks shows live threads, mutex rows, and the AB-BA warning."""
        pthread_so = discover_pthread_library()
        if pthread_so is None:
            self.skipTest(
                f"libgridlock_pthread.so not built under {REPO_ROOT.parent / 'Gridlock'} "
                "(set GRIDLOCK_PTHREAD_SO or build libgridlock_pthread.so)"
            )
        if _find_gcc() is None:
            self.skipTest("gcc not available on PATH to compile disposable AB-BA pthread fixture")
        if not shutil.which("xdotool"):
            self.skipTest("xdotool required to execute Command Palette action via Return")

        before_pids = _snapshot_child_pids()
        prev_pthread_env = os.environ.get("GRIDLOCK_PTHREAD_SO")
        os.environ["GRIDLOCK_PTHREAD_SO"] = str(pthread_so)
        try:
            with tempfile.TemporaryDirectory(prefix="gl_pthread_abba_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws_abba"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                src_path = write_pthread_abba_fixture(ws_dir)
                bin_path = _compile_pthread_fixture(src_path)
                write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])
                atomic_write_text(
                    ws_dir / ".gridlock" / "settings.toml",
                    "[project]\nenablePthreadTracing = false\nmpiRanks = 1\n",
                )

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    target=bin_path,
                    extra_args=["--config-dir", str(cfg_dir), "--ranks", "1"],
                    timeout=20.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        _assert_frame_responsive(session.frame)

                        # 1. Enable pthread LD_PRELOAD tracing via Command
                        # Palette action
                        _execute_palette_command(
                            session.app,
                            session.frame,
                            session.pid,
                            "Tools: Toggle Pthread Contention Tracing (LD_PRELOAD)",
                        )
                        settings_path = ws_dir / ".gridlock" / "settings.toml"
                        wait_for(
                            lambda: "enablePthreadTracing = true"
                            in settings_path.read_text(encoding="utf-8", errors="replace"),
                            timeout=5.0,
                            interval=0.1,
                            description="settings.toml updated with enablePthreadTracing = true",
                        )

                        # Verify OS Threads & Locks toggle button reflects
                        # enabled state (Qt strips '&' -> 'OS Threads Locks')
                        select_bottom_tab(session.frame, "OS Threads Locks", timeout=6.0)
                        os_root = _find_os_threads_root(session.frame)
                        toggle_btn = wait_for(
                            lambda: next(
                                (
                                    b
                                    for b in find_all(os_root, max_depth=6)
                                    if _safe_node_role(b).lower() in ("button", "push button", "toggle button", "check box")
                                    and "showing" in get_state_names(b)
                                    and any(
                                        tok in _safe_node_name(b).lower()
                                        for tok in ("toggle pthread contention tracing", "trace pthreads")
                                    )
                                ),
                                None,
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="Trace Pthreads (LD_PRELOAD) toggle button",
                        )
                        self.assertTrue(
                            is_checked(toggle_btn) or "checked" in get_state_names(toggle_btn),
                            f"Expected Trace Pthreads button checked after palette toggle, states={get_state_names(toggle_btn)}",
                        )

                        # 2. Break at pthread_abba_checkpoint after AB,
                        # contend, and BA workers complete
                        _add_breakpoint_via_dock(session.frame, "pthread_abba_checkpoint")
                        _invoke_menu_item(session.frame, "Debug", "Run Target")
                        _wait_paused(session.frame, timeout=24.0)

                        # 3. Inspect OS Threads & Locks: live/traced threads,
                        # mutex rows, and AB-BA warning
                        select_bottom_tab(session.frame, "OS Threads Locks", timeout=6.0)
                        os_root = _find_os_threads_root(session.frame)
                        refresh_btn = next(
                            (
                                b
                                for b in find_all(os_root, max_depth=6)
                                if _safe_node_role(b).lower() in ("button", "push button")
                                and "showing" in get_state_names(b)
                                and "refresh" in _safe_node_name(b).lower()
                            ),
                            None,
                        )
                        if refresh_btn is not None and is_enabled(refresh_btn):
                            invoke_action(refresh_btn)

                        def _summary_and_banner_ready() -> tuple[str, list[str], list[str]] | None:
                            if refresh_btn is not None and is_enabled(refresh_btn):
                                try:
                                    invoke_action(refresh_btn)
                                except Exception:
                                    # Best-effort AT-SPI2/UI probe; continue on
                                    # transient error.
                                    pass
                            lbls = [
                                _safe_node_name(n).strip()
                                for n in find_all(os_root, role="label", max_depth=10)
                                if "showing" in get_state_names(n) and _safe_node_name(n).strip()
                            ]
                            summary = next((s for s in lbls if "threads" in s.lower() and "locks" in s.lower()), "")
                            banners = [
                                s
                                for s in lbls
                                if any(
                                    tok in s.lower()
                                    for tok in ("lock-order inversion", "ab-ba", "deadlock detected")
                                )
                            ]
                            thread_cells = [
                                _safe_node_name(c).strip()
                                for c in find_all(os_root, role="table cell", max_depth=12)
                                if "showing" in get_state_names(c) and _safe_node_name(c).strip()
                            ]
                            parsed = parse_os_threads_lock_warning(summary, banners, thread_cells, ())
                            if parsed["has_threads"] and parsed["has_abba_warning"] and parsed["lock_count"] >= 2:
                                return summary, banners, thread_cells
                            return None

                        summary_txt, banner_txts, thread_cells = wait_for(
                            _summary_and_banner_ready,
                            timeout=14.0,
                            interval=0.35,
                            description="OS Threads & Locks populated threads, locks, and AB-BA warning banner",
                        )

                        # Switch to Mutexes & Condvars inner tab and assert
                        # Mutex rows populate
                        _select_inner_tab(os_root, r"Mutexes.*Condvars", description="OS Threads Mutexes & Condvars tab")

                        def _locks_table_ready() -> list[str] | None:
                            locks_tbl = next(
                                (
                                    t
                                    for t in find_all(os_root, role="table", max_depth=10)
                                    if "showing" in get_state_names(t)
                                ),
                                None,
                            )
                            if locks_tbl is None:
                                return None
                            cells = [
                                _safe_node_name(c).strip()
                                for c in find_all(locks_tbl, role="table cell", max_depth=4)
                                if _safe_node_name(c).strip()
                            ]
                            parsed = parse_os_threads_lock_warning(summary_txt, banner_txts, thread_cells, cells)
                            if parsed["has_mutex_rows"] and parsed["mutex_row_count"] >= 2:
                                return cells
                            return None

                        lock_cells = wait_for(
                            _locks_table_ready,
                            timeout=10.0,
                            interval=0.25,
                            description="Mutexes & Condvars table populated with >= 2 Mutex rows",
                        )
                        final_parsed = parse_os_threads_lock_warning(summary_txt, banner_txts, thread_cells, lock_cells)
                        self.assertTrue(final_parsed["has_threads"])
                        self.assertTrue(final_parsed["has_mutex_rows"])
                        self.assertGreaterEqual(final_parsed["mutex_row_count"], 2)
                        self.assertTrue(final_parsed["has_abba_warning"])
                        print(
                            f"\n[pthread_abba] summary={summary_txt!r} mutex_rows={final_parsed['mutex_row_count']} "
                            f"banner={final_parsed['banner_samples']}",
                            flush=True,
                        )
                        _assert_frame_responsive(session.frame)
                    finally:
                        _clean_exit_session(session)
        finally:
            if prev_pthread_env is None:
                os.environ.pop("GRIDLOCK_PTHREAD_SO", None)
            else:
                os.environ["GRIDLOCK_PTHREAD_SO"] = prev_pthread_env
            _assert_zero_thread_orphans(before_pids, "test_03_pthread_ld_preload_abba_lock_order_inversion")


if __name__ == "__main__":
    unittest.main()
