"""Additional live test case mixin for e2e/chrome/test_gui_docks.py."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.docks_helpers import (  # noqa: E402
    _require_columns,
    _require_panel,
    check_watch_dock,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import _safe_node_name  # noqa: E402


class DocksExtraCasesMixin:
    """Additional live test cases mixed into TestGuiDocksLive."""

    def test_09_real_watchpoint_hit_from_watch_dock(self) -> None:
        """Arm a hardware write watchpoint from the Watch dock and assert
        execution pauses on mutation.
        """
        cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
        if not cc:
            self.skipTest("No C compiler available to build disposable watchpoint target")

        from e2e.debugger.test_gui_debugger_edge_cases import _send_gdb_cmd, _wait_for_stopped
        from e2e.debugger.test_gui_hpc_execution import _add_function_breakpoint, _stop_session_if_active

        with tempfile.TemporaryDirectory(prefix="gl_docks_wp_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir()
            cfg.mkdir()
            src = ws / "wp_demo.c"
            src.write_text(
                "volatile int dock_wp_val = 10;\n"
                "int main(void) {\n"
                "  int step = 1;\n"
                "  dock_wp_val = 77;\n"
                "  step += dock_wp_val;\n"
                "  return step - 78;\n"
                "}\n",
                encoding="utf-8",
            )
            wp_bin = ws / "wp_demo"
            comp = subprocess.run([cc, "-g", "-O0", str(src), "-o", str(wp_bin)], capture_output=True, text=True)
            self.assertEqual(comp.returncode, 0, f"Compile failed: {comp.stderr}")

            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=ws,
                target=wp_bin,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as s:
                tb = find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, "Main Toolbar missing")
                try:
                    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                    if spin is not None:
                        set_spin_value(spin, 1)
                    _add_function_breakpoint(s.frame, "main")
                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    self.assertIsNotNone(run_btn)
                    invoke_action(run_btn, "Press")
                    _wait_for_stopped(s.frame, timeout=12.0)

                    # Arm write watchpoint via Watch dock
                    watch_controls = check_watch_dock(s.frame)
                    expr_edit = watch_controls["Watch expression"]
                    wp_btn = watch_controls["+ Watchpoint"]
                    wait_for(lambda: is_enabled(wp_btn), timeout=3.0, interval=0.05, description="+ Watchpoint enabled")
                    set_text(expr_edit, "dock_wp_val")
                    invoke_action(wp_btn, "Press")
                    time.sleep(0.4)

                    # Continue and wait for hardware watchpoint hit
                    cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                    self.assertIsNotNone(cont_btn)
                    wait_for(lambda: is_enabled(cont_btn), timeout=3.0, interval=0.05, description="Continue enabled")
                    invoke_action(cont_btn, "Press")
                    _wait_for_stopped(s.frame, timeout=10.0)

                    # Confirm mutation took effect at the watchpoint stop
                    gdb_out = _send_gdb_cmd(s.frame, "print dock_wp_val", wait_s=0.5)
                    self.assertIn(
                        "77",
                        gdb_out,
                        f"Expected hardware watchpoint hit with dock_wp_val == 77, GDB output:\n{gdb_out}",
                    )
                finally:
                    _stop_session_if_active(s.frame)

    def test_10_registers_simd_lanes_and_fp_traps(self) -> None:
        """Expand AVX/SSE SIMD vector lanes, switch lane format, and exercise
        SIGFPE FP trap checkboxes.
        """
        c17_src_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
        if not c17_src_bin.is_file():
            self.skipTest("build/bin/c17_demo not built")

        from e2e.chrome.test_gui_chrome_and_menus import _find_x11_window_id
        from e2e.debugger.test_gui_debugger_edge_cases import _send_gdb_cmd, _wait_for_stopped
        from e2e.debugger.test_gui_hpc_execution import _add_function_breakpoint, _stop_session_if_active

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gl_docks_simd_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir()
                cfg.mkdir()
                tmp_bin = root / "c17_demo"
                shutil.copy2(c17_src_bin, tmp_bin)

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws,
                    target=tmp_bin,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    tb = find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb, "Main Toolbar missing")
                    try:
                        spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                        if spin is not None:
                            set_spin_value(spin, 1)
                        _add_function_breakpoint(s.frame, "main")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        invoke_action(run_btn, "Press")
                        _wait_for_stopped(s.frame, timeout=12.0)

                        # Advance past sine initialization to main.c:64 so
                        # FP/SIMD registers are live
                        _send_gdb_cmd(s.frame, "break main.c:64", wait_s=0.35)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        self.assertIsNotNone(cont_btn)
                        wait_for(lambda: is_enabled(cont_btn), timeout=4.0, interval=0.05, description="Continue enabled")
                        invoke_action(cont_btn, "Press")
                        _wait_for_stopped(s.frame, timeout=12.0)

                        # Activate BINARY perspective so
                        # autoSurfaceAssemblyInspectionDocks() materializes
                        # and raises RegisterView (Grouped & SIMD tree + FP
                        # Traps bar)
                        bin_btn = find_first(tb, role="check box", name="BINARY", max_depth=2)
                        self.assertIsNotNone(bin_btn, "BINARY perspective button missing")
                        if not is_checked(bin_btn):
                            invoke_action(bin_btn, "Press")
                            wait_for(
                                lambda: is_checked(bin_btn),
                                timeout=4.0,
                                interval=0.05,
                                description="BINARY perspective checked for Registers dock",
                            )

                        reg_tab = find_first(s.frame, role="page tab", name="Registers", max_depth=6)
                        if reg_tab is not None and "selected" not in get_state_names(reg_tab):
                            invoke_action(reg_tab, "Press")
                            time.sleep(0.2)
                        reg_panel = _require_panel(s.frame, "Registers")

                        grouped_tab = wait_for(
                            lambda: find_first(reg_panel, role="page tab", name_regex=r"Grouped.*SIMD", max_depth=8),
                            timeout=5.0,
                            interval=0.1,
                            description="Registers dock 'Grouped & SIMD' tab materialized",
                        )
                        if "selected" not in get_state_names(grouped_tab):
                            invoke_action(grouped_tab, "Press")
                            time.sleep(0.2)

                        reg_tree = wait_for(
                            lambda: find_first(reg_panel, role="tree", max_depth=8),
                            timeout=4.0,
                            interval=0.1,
                            description="RegisterViewSimdTree widget",
                        )
                        _require_columns(reg_tree, "RegisterViewSimdTree", ["REGISTER / LANE", "VALUE / DECODED"])

                        arch_lbl = find_first(reg_panel, role="label", name_regex=r"^ARCH:", max_depth=8)
                        self.assertIsNotNone(arch_lbl, "RegisterView missing ARCH badge label")
                        arch_text = _safe_node_name(arch_lbl)
                        self.assertRegex(arch_text, r"ARCH:\s*\S+", f"Unexpected ARCH badge: {arch_text!r}")

                        # Find SIMD lane format combo (f32 / f64 / i8 / i16 /
                        # i32 / i64 / hex)
                        simd_combo = None
                        for cb in find_all(reg_panel, role="combo box", max_depth=8):
                            items = [_safe_node_name(it).strip() for it in find_all(cb, role="list item", max_depth=4)]
                            if "f32" in items and "f64" in items and "hex" in items:
                                simd_combo = cb
                                break
                        self.assertIsNotNone(simd_combo, "Registers dock missing SIMD lane format combo box")

                        # Filter tree to a vector register (xmm0 on x86_64,
                        # v0/q0 on aarch64)
                        reg_filter = find_first(reg_panel, role="text", max_depth=6)
                        self.assertIsNotNone(reg_filter, "Registers dock missing filter line edit")

                        def _find_vec_reg_cell() -> Any | None:
                            for cell in find_all(reg_tree, role="table cell", max_depth=4):
                                nm = _safe_node_name(cell).strip().lower()
                                if re.match(r"^(xmm|ymm|zmm|v|q)\d+$", nm):
                                    return cell
                            return None

                        vec_prefix = "xmm0" if "x86" in arch_text.lower() else "v0"
                        set_text(reg_filter, vec_prefix)
                        time.sleep(0.25)
                        vec_cell = _find_vec_reg_cell()
                        if vec_cell is None:
                            set_text(reg_filter, "")
                            time.sleep(0.25)
                            vec_cell = wait_for(
                                _find_vec_reg_cell,
                                timeout=6.0,
                                interval=0.15,
                                description="SIMD vector register row (xmm*/ymm*/v*)",
                            )
                            vec_prefix = _safe_node_name(vec_cell).strip().lower()
                            set_text(reg_filter, vec_prefix)
                            time.sleep(0.2)
                            vec_cell = wait_for(
                                _find_vec_reg_cell,
                                timeout=4.0,
                                interval=0.1,
                                description=f"filtered vector register row {vec_prefix}",
                            )

                        wid = _find_x11_window_id(s.pid or 0) if shutil.which("xdotool") else None

                        def _expand_vector_reg() -> None:
                            cell = wait_for(
                                _find_vec_reg_cell,
                                timeout=4.0,
                                interval=0.1,
                                description=f"vector register cell {vec_prefix}",
                            )
                            if "expanded" in get_state_names(cell):
                                return
                            # Keyboard-only expansion avoids XWayland/HiDPI
                            # QTreeWidget cell extent offsets:
                            # when filtered to vec_prefix, row 0 is the SIMD
                            # group and row 1 is vec_prefix.
                            if shutil.which("xdotool"):
                                if wid:
                                    subprocess.run(
                                        ["xdotool", "windowactivate", "--sync", wid],
                                        shell=False,
                                        check=False,
                                        timeout=4.0,
                                    )
                                reg_tree.queryComponent().grabFocus()
                                time.sleep(0.15)
                                subprocess.run(
                                    ["xdotool", "key", "--delay", "60", "Home", "Down", "Right"],
                                    shell=False,
                                    check=False,
                                    timeout=4.0,
                                )
                                time.sleep(0.25)

                        def _lane_cells_for_format(fmt_tag: str) -> list[str]:
                            pat = re.compile(rf"^\[\d+\]\s*\({re.escape(fmt_tag)}\)$")
                            out: list[str] = []
                            for cell in find_all(reg_tree, role="table cell", max_depth=4):
                                nm = _safe_node_name(cell).strip()
                                if pat.match(nm):
                                    out.append(nm)
                            return out

                        _expand_vector_reg()
                        f32_lanes = wait_for(
                            lambda: _lane_cells_for_format("f32") or None,
                            timeout=5.0,
                            interval=0.15,
                            description="expanded SIMD f32 vector lanes",
                        )
                        self.assertGreaterEqual(
                            len(f32_lanes),
                            4,
                            f"Expected >= 4 decoded f32 lanes for {vec_prefix}, got {f32_lanes}",
                        )

                        # Switch SIMD lane format combo: f32 -> f64 -> hex and
                        # assert lanes decode in new format
                        def _select_simd_format(target_fmt: str) -> None:
                            items = find_all(simd_combo, role="list item", max_depth=4)
                            target_idx = next(
                                (i for i, it in enumerate(items) if _safe_node_name(it).strip() == target_fmt),
                                None,
                            )
                            self.assertIsNotNone(target_idx, f"SIMD combo missing format '{target_fmt}'")
                            assert target_idx is not None
                            try:
                                lst = find_first(simd_combo, role="list", max_depth=3)
                                if lst is not None:
                                    lst.querySelection().selectChild(target_idx)
                                    time.sleep(0.15)
                            except Exception:
                                # Best-effort AT-SPI2/UI probe; continue on
                                # transient error.
                                pass
                            if _safe_node_name(simd_combo).strip() != target_fmt and shutil.which("xdotool"):
                                invoke_action(simd_combo)
                                time.sleep(0.15)
                                keys = ["Home"] + ["Down"] * target_idx + ["Return"]
                                subprocess.run(
                                    ["xdotool", "key", "--delay", "40", *keys],
                                    shell=False,
                                    check=False,
                                    timeout=4.0,
                                )
                            wait_for(
                                lambda: _safe_node_name(simd_combo).strip() == target_fmt,
                                timeout=4.0,
                                interval=0.1,
                                description=f"SIMD lane format switched to {target_fmt}",
                            )

                        _select_simd_format("f64")
                        _expand_vector_reg()
                        f64_lanes = wait_for(
                            lambda: _lane_cells_for_format("f64") or None,
                            timeout=5.0,
                            interval=0.15,
                            description="expanded SIMD f64 vector lanes",
                        )
                        self.assertGreaterEqual(
                            len(f64_lanes),
                            2,
                            f"Expected >= 2 decoded f64 lanes for {vec_prefix}, got {f64_lanes}",
                        )

                        _select_simd_format("hex")
                        _expand_vector_reg()
                        hex_lanes = wait_for(
                            lambda: _lane_cells_for_format("hex") or None,
                            timeout=5.0,
                            interval=0.15,
                            description="expanded SIMD hex vector lanes",
                        )
                        self.assertGreaterEqual(len(hex_lanes), 2)

                        # Clear filter back to empty
                        set_text(reg_filter, "")
                        time.sleep(0.15)

                        # Exercise SIGFPE hardware FP trap checkboxes (INV /
                        # DIV0 / OVF / UNF)
                        trap_cbs: dict[str, Any] = {}
                        for trap_name in ("INV", "DIV0", "OVF", "UNF"):
                            cb = find_first(reg_panel, role="check box", name=trap_name, max_depth=8)
                            self.assertIsNotNone(cb, f"Registers dock missing FP Traps checkbox '{trap_name}'")
                            self.assertTrue(is_enabled(cb), f"FP Traps checkbox '{trap_name}' should be enabled")
                            trap_cbs[trap_name] = cb

                        orig_mxcsr: int | None = None
                        if "x86" in arch_text.lower():
                            mx_out = _send_gdb_cmd(s.frame, "print/x $mxcsr", wait_s=0.35)
                            mx_m = re.findall(r"=\s*(0x[0-9a-fA-F]+)", mx_out)
                            if mx_m:
                                orig_mxcsr = int(mx_m[-1], 16)

                        # Toggle INV and DIV0 traps ON and verify live GDB side
                        # effect (SIGFPE Stop + MXCSR mask bits)
                        for trap_name in ("INV", "DIV0"):
                            if not is_checked(trap_cbs[trap_name]):
                                invoke_action(trap_cbs[trap_name], "Press")
                                wait_for(
                                    lambda n=trap_name: is_checked(trap_cbs[n]),
                                    timeout=3.0,
                                    interval=0.05,
                                    description=f"FP trap checkbox '{trap_name}' checked",
                                )

                        time.sleep(0.45)
                        sigfpe_out = _send_gdb_cmd(s.frame, "info handle SIGFPE", wait_s=0.4)
                        self.assertRegex(
                            sigfpe_out,
                            r"SIGFPE\s+Yes\s+Yes",
                            f"Expected SIGFPE Stop=Yes Print=Yes after enabling FP traps, got:\n{sigfpe_out}",
                        )
                        if orig_mxcsr is not None:
                            new_mx_out = _send_gdb_cmd(s.frame, "print/x $mxcsr", wait_s=0.35)
                            new_mx_m = re.findall(r"=\s*(0x[0-9a-fA-F]+)", new_mx_out)
                            self.assertTrue(new_mx_m, f"Failed to read $mxcsr after FP trap toggle: {new_mx_out!r}")
                            new_mxcsr = int(new_mx_m[-1], 16)
                            # On x86_64 MXCSR, bit 7 (0x80)=IM (Invalid mask)
                            # and bit 9 (0x200)=ZM (DivZero mask);
                            # unmasking INV + DIV0 clears both mask bits to 0.
                            self.assertEqual(
                                new_mxcsr & 0x0280,
                                0,
                                f"Expected MXCSR IM/ZM mask bits cleared after enabling INV+DIV0 "
                                f"(before={hex(orig_mxcsr)}, after={hex(new_mxcsr)})",
                            )

                        # Restore INV and DIV0 traps OFF cleanly
                        for trap_name in ("INV", "DIV0"):
                            if is_checked(trap_cbs[trap_name]):
                                invoke_action(trap_cbs[trap_name], "Press")
                                wait_for(
                                    lambda n=trap_name: not is_checked(trap_cbs[n]),
                                    timeout=3.0,
                                    interval=0.05,
                                    description=f"FP trap checkbox '{trap_name}' unchecked",
                                )
                    finally:
                        _stop_session_if_active(s.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa
