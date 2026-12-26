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
from e2e.debugger.threading_locks_helpers import (  # noqa: E402, F401
    _assert_zero_thread_orphans,
    _collect_showing_texts,
    _compile_pthread_fixture,
    _execute_palette_command,
    _find_gcc,
    _find_openmp_inspector_root,
    _find_os_threads_root,
    _live_prereqs,
    _select_inner_tab,
    OMP_CPU_AFFINITY_RE,
    OMP_DATA_OPAQUE_RE,
    ORPHAN_THREAD_COMMS,
    parse_openmp_inspector_state,
    parse_os_threads_lock_warning,
    parse_unpacked_omp_variables,
    write_pthread_abba_fixture,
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
