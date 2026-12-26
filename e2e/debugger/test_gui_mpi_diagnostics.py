#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for GridLock PMPI sidecar, all 6 MpiDiagnosticsWidget subviews,
DifferentialGrid rank divergence + FP NaN/Inf detection, ServerRackView live rank tiles, and
MpiCartesianGridWidget 2D Cartesian topology rendering."""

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
from typing import Any, Mapping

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
from e2e.debugger.mpi_diagnostics_extra_cases import (  # noqa: E402
    MpiDiagnosticsExtraCasesMixin,
)
from e2e.debugger.mpi_diagnostics_helpers import (  # noqa: E402, F401
    _add_breakpoint_via_dock,
    _assert_zero_mpi_orphans,
    _clean_exit_session,
    _collect_showing_texts,
    _compile_mpi_fixture,
    _find_mpi_diagnostics_root,
    _find_mpicc,
    _invoke_menu_item,
    _live_prereqs,
    _select_combo_by_text,
    _select_mpi_subview_btn,
    _wait_paused,
    detect_fp_nan_inf_marker,
    discover_pmpi_library,
    format_mpi_subview_checklist,
    FP_NAN_INF_RE,
    MPI_DIAGNOSTICS_SUBVIEWS,
    ORPHAN_MPI_COMMS,
    write_pmpi_rich_mpi_fixture,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _stop_session_if_active,
)
from e2e.plugins.test_gui_workspace_trust import (  # noqa: E402
    write_trust_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiMpiDiagnosticsLive(MpiDiagnosticsExtraCasesMixin, unittest.TestCase):
    """Live pyatspi E2E tests for PMPI sidecar, 6 MpiDiagnosticsWidget subviews,
    DifferentialGrid, and ServerRackView.
    """

    gridlock_bin: str = ""

    pmpi_so: Path | None = None

    _prev_env: dict[str, str | None] = {}

    _subview_results: dict[str, dict[str, Any]] = {}

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
        cls.pmpi_so = discover_pmpi_library()
        cls._prev_env = {
            "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM"),
            "GRIDLOCK_PMPI_SO": os.environ.get("GRIDLOCK_PMPI_SO"),
            "GRIDLOCK_ENABLE_PMPI_SIDECAR": os.environ.get("GRIDLOCK_ENABLE_PMPI_SIDECAR"),
        }
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        if cls.pmpi_so is not None:
            os.environ["GRIDLOCK_PMPI_SO"] = str(cls.pmpi_so)
            os.environ["GRIDLOCK_ENABLE_PMPI_SIDECAR"] = "1"
        cls._subview_results = {}

    @classmethod
    def tearDownClass(cls) -> None:
        for k, v in cls._prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if cls._subview_results:
            print(
                f"\n[mpi_diagnostics] 6-Subview Checklist:\n{format_mpi_subview_checklist(cls._subview_results)}\n",
                flush=True,
            )

    def _require_pmpi_and_mpicc(self) -> Path:
        if self.pmpi_so is None:
            self.skipTest(
                f"libgridlock_pmpi.so not built under {REPO_ROOT.parent / 'Gridlock'} "
                "(set GRIDLOCK_PMPI_SO or build libgridlock_pmpi.so)"
            )
        if _find_mpicc() is None:
            self.skipTest("mpicc not available on PATH to build disposable 4-rank PMPI fixture")
        return self.pmpi_so

    def test_01_pmpi_sidecar_and_six_mpi_diagnostics_subviews(self) -> None:
        """Debug 4-rank MPI fixture with libgridlock_pmpi.so active and verify all
        6 MpiDiagnosticsWidget subviews.
        """
        self._require_pmpi_and_mpicc()
        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_mpi_pmpi_e2e_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws_pmpi"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                src_path = write_pmpi_rich_mpi_fixture(ws_dir)
                bin_path = _compile_mpi_fixture(src_path)
                write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])
                atomic_write_text(
                    ws_dir / ".gridlock" / "settings.toml",
                    "[project]\nenablePmpiQueueSidecar = true\nmpiRanks = 4\nmpiReplayMode = 'off'\n",
                )

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    target=bin_path,
                    extra_args=["--config-dir", str(cfg_dir), "--ranks", "4"],
                    timeout=20.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        _assert_frame_responsive(session.frame)
                        # Open MPI Diagnostics bottom tab and select Replay:
                        # Record BEFORE launch.
                        select_bottom_tab(session.frame, "MPI Diagnostics", timeout=6.0)
                        replay_combo = wait_for(
                            lambda: next(
                                (
                                    c
                                    for c in find_all(session.frame, role="combo box", max_depth=14)
                                    if "showing" in get_state_names(c)
                                    and any(
                                        "Replay: Record" in _safe_node_name(it)
                                        for it in find_all(c, role="list item", max_depth=4)
                                    )
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="MpiDiagnosticsWidget Replay Mode combo box",
                        )
                        _select_combo_by_text(replay_combo, "Replay: Record")

                        # Break at pmpi_checkpoint_active where Cart, RMA,
                        # Persistent reqs, and Isend/Irecv are all live!
                        _add_breakpoint_via_dock(session.frame, "pmpi_checkpoint_active")
                        _invoke_menu_item(session.frame, "Debug", "Run Target")
                        _wait_paused(session.frame, timeout=28.0)
                        time.sleep(0.9)  # allow PMPI SHM ingestion across all 4 ranks

                        select_bottom_tab(session.frame, "MPI Diagnostics", timeout=6.0)
                        mpi_root, mode_row = _find_mpi_diagnostics_root(session.frame)

                        # Subview 1: Deadlock (6-column rank wait-state table
                        # populated with Rank 0..3 + STATUS badge)
                        _select_mpi_subview_btn(mode_row, r"^Deadlock$")

                        def _deadlock_ready() -> list[str] | None:
                            txts = _collect_showing_texts(mpi_root, max_depth=16)
                            has_status = any("STATUS:" in t for t in txts)
                            ranks_hit = [r for r in range(4) if any(f"Rank {r}" in t for t in txts)]
                            return txts if (has_status and len(ranks_hit) >= 2) else None

                        deadlock_texts = wait_for(
                            _deadlock_ready,
                            timeout=10.0,
                            interval=0.2,
                            description="Deadlock subview populated with rank rows and STATUS badge",
                        )
                        ranks_seen = [r for r in range(4) if any(f"Rank {r}" in t for t in deadlock_texts)]
                        self._subview_results["Deadlock"] = {
                            "populated": True,
                            "details": f"STATUS badge + ranks {ranks_seen}",
                            "status": "PASS",
                        }

                        # Subview 2: Network Log (non-empty timestamped/MPI
                        # traffic rows)
                        _select_mpi_subview_btn(mode_row, r"^Network Log$")

                        def _netlog_ready() -> list[str] | None:
                            txts = _collect_showing_texts(mpi_root, max_depth=16)
                            hits = [
                                t
                                for t in txts
                                if re.search(r"\b\d{2}:\d{2}:\d{2}\.\d{3}\b", t)
                                or any(k in t.lower() for k in ("point-to-point", "all traffic", "mpi_", "rank "))
                            ]
                            return hits if any(re.search(r"\b\d{2}:\d{2}:\d{2}\.\d{3}\b", h) for h in hits) else None

                        net_texts = wait_for(
                            _netlog_ready,
                            timeout=8.0,
                            interval=0.2,
                            description="Network Log subview populated with timestamped MPI telemetry",
                        )
                        self._subview_results["Network Log"] = {
                            "populated": True,
                            "details": f"{len(net_texts)} timestamped/log entries",
                            "status": "PASS",
                        }

                        # Subview 3: Collectives (CollectiveAlignmentWidget
                        # populated)
                        _select_mpi_subview_btn(mode_row, r"^Collectives$")

                        def _collectives_ready() -> str | None:
                            lbl = find_first(mpi_root, role="label", name_regex=r"COLLECTIVE ALIGNMENT:", max_depth=16)
                            if lbl is not None and "showing" in get_state_names(lbl):
                                return _safe_node_name(lbl).strip()
                            return None

                        coll_banner = wait_for(
                            _collectives_ready,
                            timeout=8.0,
                            interval=0.2,
                            description="Collectives subview showing COLLECTIVE ALIGNMENT banner",
                        )
                        self._subview_results["Collectives"] = {
                            "populated": True,
                            "details": coll_banner,
                            "status": "PASS",
                        }

                        # Subview 4: Message Queues (PMPI-ingested MPI_Isend /
                        # MPI_Irecv / Active Requests)
                        _select_mpi_subview_btn(mode_row, r"^Message Queues$")

                        def _queues_ready() -> list[str] | None:
                            hits = [
                                _safe_node_name(n).strip()
                                for n in find_all(mpi_root, max_depth=18)
                                if _safe_node_role(n).lower() in ("table cell", "list item", "label")
                                and any(
                                    k in _safe_node_name(n)
                                    for k in ("MPI_Isend", "MPI_Irecv", "Unwaited MPI_Request", "POSTED RECV")
                                )
                            ]
                            return hits if hits else None

                        queue_hits = wait_for(
                            _queues_ready,
                            timeout=10.0,
                            interval=0.25,
                            description="Message Queues subview populated from libgridlock_pmpi.so",
                        )
                        self._subview_results["Message Queues"] = {
                            "populated": True,
                            "details": f"Live PMPI entries: {queue_hits[0][:64]} (+{max(0, len(queue_hits) - 1)} more)",
                            "status": "PASS",
                        }

                        # Subview 5: RMA & Requests (Qt strips '&' mnemonic ->
                        # matches 'RMA  Requests' or 'RMA & Requests')
                        _select_mpi_subview_btn(mode_row, r"^RMA\s*&?\s*Requests$")

                        def _rma_ready() -> str | None:
                            lbl = find_first(mpi_root, role="label", name_regex=r"^RMA Windows:", max_depth=18)
                            if lbl is None:
                                return None
                            txt = _safe_node_name(lbl).strip()
                            if re.search(r"RMA Windows:\s*[1-9]\d*", txt):
                                return txt
                            return None

                        rma_summary = wait_for(
                            _rma_ready,
                            timeout=10.0,
                            interval=0.25,
                            description="RMA & Requests subview showing RMA Windows >= 1 from libgridlock_pmpi.so",
                        )
                        self._subview_results["RMA & Requests"] = {
                            "populated": True,
                            "details": rma_summary,
                            "status": "PASS",
                        }

                        # Subview 6: Deterministic Replay Record -> flush
                        # .gridlock/mpi_replay_rank_*.bin -> Enforce run!
                        def _continue_if_enabled() -> bool:
                            mb = find_first(session.frame, role="menu bar", max_depth=3)
                            dbg = find_first(mb, role="menu item", name="Debug", max_depth=2) if mb is not None else None
                            cont = find_first(dbg, role="menu item", name="Continue", max_depth=5) if dbg is not None else None
                            if cont is not None and is_enabled(cont):
                                invoke_action(cont)
                                return True
                            return False

                        _invoke_menu_item(session.frame, "Debug", "Continue")
                        last_cont = [time.monotonic()]
                        replay_dir = ws_dir / ".gridlock"

                        def _replay_traces_flushed() -> list[Path] | None:
                            bins = sorted(replay_dir.glob("mpi_replay_rank_*.bin"))
                            if len(bins) >= 4 and all(rb.stat().st_size > 24 for rb in bins):
                                return bins
                            now = time.monotonic()
                            if now - last_cont[0] >= 1.0 and _continue_if_enabled():
                                last_cont[0] = now
                            return None

                        try:
                            replay_bins = wait_for(
                                _replay_traces_flushed,
                                timeout=20.0,
                                interval=0.25,
                                description="PMPI Deterministic Replay Record flushed non-empty mpi_replay_rank_*.bin traces",
                            )
                        except TimeoutError as exc:
                            settings_path = replay_dir / "settings.toml"
                            settings_txt = settings_path.read_text(encoding="utf-8", errors="replace") if settings_path.is_file() else "<missing>"
                            replay_line = next(
                                (ln.strip() for ln in settings_txt.splitlines() if "mpiReplayMode" in ln),
                                "<no mpiReplayMode key>",
                            )
                            existing = [(rb.name, rb.stat().st_size) for rb in sorted(replay_dir.glob("mpi_replay_rank_*.bin"))]
                            raise AssertionError(
                                f"{exc}; settings.toml has {replay_line!r}, replay files={existing!r}"
                            ) from exc
                        self.assertGreaterEqual(len(replay_bins), 4)
                        for rb in replay_bins:
                            self.assertGreater(
                                rb.stat().st_size,
                                24,
                                f"Replay trace header has zero recorded wildcard events: {rb}",
                            )

                        _stop_session_if_active(session.frame)
                        time.sleep(0.4)

                        # Switch to Replay: Enforce and re-run to verify
                        # deterministic replay enforcement completes cleanly!
                        select_bottom_tab(session.frame, "MPI Diagnostics", timeout=6.0)
                        replay_combo_2 = wait_for(
                            lambda: next(
                                (
                                    c
                                    for c in find_all(session.frame, role="combo box", max_depth=14)
                                    if "showing" in get_state_names(c)
                                    and any(
                                        "Replay: Enforce" in _safe_node_name(it)
                                        for it in find_all(c, role="list item", max_depth=4)
                                    )
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="Replay Mode combo box for Enforce pass",
                        )
                        _select_combo_by_text(replay_combo_2, "Replay: Enforce")
                        wait_for(
                            lambda: "replay" in (replay_dir / "settings.toml").read_text(encoding="utf-8", errors="replace").lower(),
                            timeout=5.0,
                            interval=0.1,
                            description="settings.toml persisted mpiReplayMode = 'replay'",
                        )
                        _invoke_menu_item(session.frame, "Debug", "Run Target")
                        _wait_paused(session.frame, timeout=28.0)
                        _invoke_menu_item(session.frame, "Debug", "Continue")
                        last_cont_en = [time.monotonic()]
                        select_bottom_tab(session.frame, "Program Output", timeout=6.0)

                        def _enforce_completed() -> bool:
                            for tn in find_all(session.frame, role="text", max_depth=10):
                                if "showing" not in get_state_names(tn):
                                    continue
                                try:
                                    txt = tn.queryText().getText(0, -1)
                                except Exception:
                                    txt = ""
                                if "pmpi_full_probe: size=4" in txt:
                                    return True
                            now = time.monotonic()
                            if now - last_cont_en[0] >= 1.0 and _continue_if_enabled():
                                last_cont_en[0] = now
                            return False

                        wait_for(
                            _enforce_completed,
                            timeout=20.0,
                            interval=0.25,
                            description="Deterministic Replay Enforce pass reached MPI_Finalize cleanly",
                        )
                        _assert_frame_responsive(session.frame)

                        self._subview_results["Deterministic Replay"] = {
                            "populated": True,
                            "details": f"Record wrote {len(replay_bins)} trace(s) ({replay_bins[0].stat().st_size}B each); Enforce completed cleanly",
                            "status": "PASS",
                        }
                    finally:
                        _clean_exit_session(session)
        finally:
            _assert_zero_mpi_orphans(before_pids, "test_01_pmpi_sidecar_and_six_mpi_diagnostics_subviews")


if __name__ == "__main__":
    unittest.main()
