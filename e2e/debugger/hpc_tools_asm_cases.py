"""Live E2E mixin for hpc_asm_parallel debugging (T-052).

Mixed into ``TestGuiHpcToolsAndPatchingLive`` in
``e2e/debugger/test_gui_hpc_tools_and_patching.py``.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path

from e2e.chrome.test_gui_tabs_and_views import select_bottom_tab
from e2e.common.pyatspi_harness import (
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_spin_value,
    wait_for,
)
from e2e.config.sessions_resilience_helpers import (
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.debugger.execution_center_helpers import _gdb_console_cmd_delta
from e2e.debugger.hpc_tools_helpers import (
    _read_node_text,
    _stop_if_active,
)
from e2e.debugger.test_gui_debugger_edge_cases import _wait_for_stopped
from e2e.debugger.test_gui_hpc_execution import _add_function_breakpoint
from e2e.pyatspi_smoke import _safe_node_name, resolve_gridlock_bin

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent


class HpcToolsAsmCasesMixin:
    """Live debugging test for host-arch SIMD + OpenMP hpc_asm_parallel."""

    def test_live_hpc_asm_parallel_debugging(self) -> None:
        """Debug temp copy of hpc_asm_parallel, break in SIMD kernel, and assert output."""
        asm_src = (REPO_ROOT / "build" / "bin" / "hpc_asm_parallel").resolve()
        if not asm_src.is_file():
            self.skipTest("build/bin/hpc_asm_parallel not built")
        if not shutil.which("gdb"):
            self.skipTest("gdb is required for hpc_asm_parallel debugging")

        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        with tempfile.TemporaryDirectory(prefix="gl_hpc_asm_") as td:
            root = Path(td).resolve()
            ws, cfg = root / "ws", root / "cfg"
            ws.mkdir()
            cfg.mkdir()
            target_bin = ws / "hpc_asm_parallel"
            shutil.copy2(asm_src, target_bin)

            with GridLockSession(
                gridlock_bin=str(gridlock_bin),
                workspace=ws,
                target=target_bin,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as s:
                tb = find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, "Main Toolbar missing")
                spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                if spin is not None:
                    set_spin_value(spin, 1)

                try:
                    # Break inside the host-arch SIMD assembly kernel invoked from
                    # the #pragma omp parallel for region.
                    _add_function_breakpoint(s.frame, "hpc_asm_scale_pair")
                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    self.assertIsNotNone(run_btn, "Run button missing")
                    invoke_action(run_btn, "Press")
                    _wait_for_stopped(s.frame, timeout=12.0)

                    # 1. Verify Call Stack paused inside hpc_asm_scale_pair.
                    cs_panel = find_first(
                        s.frame, role="panel", name="Call Stack", max_depth=4
                    )
                    self.assertIsNotNone(cs_panel, "Call Stack panel missing")
                    wait_for(
                        lambda: any(
                            "hpc_asm_scale_pair" in _safe_node_name(c)
                            for c in find_all(cs_panel, role="table cell", max_depth=6)
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Call Stack shows hpc_asm_scale_pair",
                    )

                    # 2. Verify Registers dock populated live register values.
                    reg_panel = find_first(
                        s.frame, role="panel", name="Registers", max_depth=4
                    )
                    self.assertIsNotNone(reg_panel, "Registers panel missing")
                    wait_for(
                        lambda: any(
                            "0x" in _safe_node_name(c).lower()
                            for c in find_all(reg_panel, role="table cell", max_depth=7)
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Registers dock populated with hex values",
                    )

                    # 3. Verify GDB reports live OpenMP thread(s), clear BP, and continue to completion.
                    threads_out = _gdb_console_cmd_delta(
                        s.frame, "info threads", wait_s=0.4
                    )
                    self.assertIn(
                        "hpc_asm_scale_pair",
                        threads_out,
                        f"Expected hpc_asm_scale_pair in GDB info threads: {threads_out!r}",
                    )
                    _gdb_console_cmd_delta(s.frame, "delete breakpoints", wait_s=0.3)

                    cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                    self.assertIsNotNone(cont_btn, "Continue button missing")
                    wait_for(
                        lambda: is_enabled(cont_btn),
                        timeout=3.0,
                        interval=0.05,
                        description="Continue button enabled",
                    )
                    invoke_action(cont_btn, "Press")

                    # 4. Assert deterministic Program Output (total=408.00 out[0]=3.0 out[15]=48.0).
                    select_bottom_tab(s.frame, "Program Output", timeout=5.0)

                    def _read_program_output() -> str:
                        best = ""
                        for tnode in find_all(s.frame, role="text", max_depth=9):
                            txt = _read_node_text(tnode)
                            if "hpc_asm_parallel:" in txt and len(txt) > len(best):
                                best = txt
                        return best

                    prog_out = wait_for(
                        lambda: (
                            txt
                            if "total=408.00" in (txt := _read_program_output())
                            else None
                        ),
                        timeout=10.0,
                        interval=0.15,
                        description="hpc_asm_parallel total=408.00 in Program Output",
                    )
                    self.assertIn("out[0]=3.0", prog_out)
                    self.assertIn("out[15]=48.0", prog_out)
                finally:
                    _stop_if_active(s.frame)

        time.sleep(0.3)
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes: {leaked}")
