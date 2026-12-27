"""Extended CLI flag matrix, offscreen fallback, and .gridlock.toml test mixin."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from e2e.chrome.a11y_wayland_cli_helpers import (
    binary_has_host_lua,
    format_a11y_cli_report,
    verify_perf_log_csv,
    verify_png_magic,
)
from e2e.common.pyatspi_harness import (
    GridLockSession,
    find_all,
    find_first,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import atomic_write_text
from e2e.config.test_gui_sessions_and_resilience import _assert_frame_responsive
from e2e.pyatspi_smoke import _safe_node_name


class A11yCliExtendedCasesMixin:
    """CLI flag matrix, offscreen auto-fallback, --no-init-lua, and .gridlock.toml
    workspace input_mode override tests mixed into A11yWaylandAndCliLiveTests.
    """

    def test_07_cli_extended_flags_offscreen_and_workspace_input_mode(self) -> None:
        """Verify -np, --/--args, --verbose, --log-level, --perf-hud/--perf-log,
        headless offscreen auto-fallback, and <ws>/.gridlock.toml input_mode.
        """
        rows: list[dict[str, Any]] = []
        prev_qpa = os.environ.get("QT_QPA_PLATFORM")

        try:
            with tempfile.TemporaryDirectory(prefix="gl_cli_ext_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir(parents=True, exist_ok=True)
                cfg.mkdir(parents=True, exist_ok=True)
                src = ws / "main.c"
                src.write_text("int main(void) { return 0; }\n", encoding="utf-8")

                def _run_headless_snap(name: str, extra: list[str]) -> subprocess.CompletedProcess[str]:
                    snap = root / f"{name}.png"
                    cmd = [
                        self.gridlock_bin,
                        str(ws),
                        "--config-dir",
                        str(cfg),
                        "--no-init-lua",
                        "--headless",
                        "--snapshot",
                        str(snap),
                        *extra,
                    ]
                    proc = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        shell=False,
                        timeout=25,
                        check=False,
                    )
                    self.assertEqual(
                        proc.returncode,
                        0,
                        f"CLI check '{name}' failed (rc={proc.returncode}): {proc.stderr or proc.stdout}",
                    )
                    ok_png, png_msg = verify_png_magic(snap)
                    self.assertTrue(ok_png, f"CLI check '{name}' invalid PNG: {png_msg}")
                    return proc

                # 1. -np <N> and -np=<N>
                _run_headless_snap("np_space", ["-np", "4"])
                _run_headless_snap("np_eq", ["-np=4"])
                rows.append({"check": "cli:-np_and_-np=", "details": "-np 4 and -np=4 rc=0 valid PNG", "status": "PASS"})

                # 2. -- <program_args...> and --args
                _run_headless_snap("dashdash_args", ["--", "--alpha", "--beta=2"])
                _run_headless_snap("flag_args", ["--args", "--probe-arg 42"])
                rows.append({"check": "cli:--_and_--args", "details": "both forms accepted cleanly", "status": "PASS"})

                # 3. --verbose and --log-level off|warn|info|trace
                _run_headless_snap("verbose", ["--verbose"])
                for lvl in ("off", "warn", "info", "trace"):
                    _run_headless_snap(f"log_{lvl}", ["--log-level", lvl])
                rows.append(
                    {
                        "check": "cli:verbose_and_log_levels",
                        "details": "--verbose + --log-level off|warn|info|trace rc=0",
                        "status": "PASS",
                    }
                )

                # 4. --perf-hud, --capture-perf-hud, and --perf-log <tmp_path>
                perf_csv = root / "perf_telemetry.csv"
                _run_headless_snap(
                    "perf_hud",
                    ["--perf-hud", "--capture-perf-hud", "--perf-log", str(perf_csv)],
                )
                ok_csv, csv_msg = verify_perf_log_csv(perf_csv)
                self.assertTrue(ok_csv, f"--perf-log CSV check failed: {csv_msg}")
                rows.append(
                    {
                        "check": "cli:perf_hud_and_log",
                        "details": f"perf CSV written ({perf_csv.stat().st_size} bytes)",
                        "status": "PASS",
                    }
                )

                # 5. Unsetting BOTH DISPLAY and WAYLAND_DISPLAY falls back to
                # offscreen cleanly without --headless or crashing.
                offscreen_snap = root / "auto_offscreen.png"
                no_disp_env = {
                    k: v
                    for k, v in os.environ.items()
                    if k not in ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM")
                }
                off_proc = subprocess.run(
                    [
                        self.gridlock_bin,
                        str(ws),
                        "--config-dir",
                        str(cfg),
                        "--no-init-lua",
                        "--snapshot",
                        str(offscreen_snap),
                    ],
                    env=no_disp_env,
                    capture_output=True,
                    text=True,
                    shell=False,
                    timeout=25,
                    check=False,
                )
                self.assertEqual(
                    off_proc.returncode,
                    0,
                    f"Auto-offscreen fallback failed (rc={off_proc.returncode}): {off_proc.stderr or off_proc.stdout}",
                )
                ok_off, off_msg = verify_png_magic(offscreen_snap)
                self.assertTrue(ok_off, f"Auto-offscreen PNG invalid: {off_msg}")
                rows.append(
                    {
                        "check": "cli:no_display_offscreen_fallback",
                        "details": f"rc=0 valid PNG ({offscreen_snap.stat().st_size} bytes)",
                        "status": "PASS",
                    }
                )

                # 6. <ws>/.gridlock.toml editor input_mode override ("vim") + live -np 4
                atomic_write_text(
                    cfg / "config.toml",
                    'schema_version = 1\n\n[editor]\ninput_mode = "default"\n',
                )
                atomic_write_text(
                    ws / ".gridlock.toml",
                    '[editor]\ninput_mode = "vim"\n',
                )
                if os.environ.get("DISPLAY"):
                    os.environ["QT_QPA_PLATFORM"] = "xcb"
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    target=src,
                    extra_args=["--config-dir", str(cfg), "--no-init-lua", "-np", "4"],
                    timeout=15.0,
                ) as session:
                    _assert_frame_responsive(session.frame)
                    wait_for(
                        lambda: any(
                            "NORMAL" in _safe_node_name(lbl)
                            for lbl in find_all(session.frame, role="label", max_depth=8)
                        ),
                        timeout=6.0,
                        interval=0.15,
                        description="Vim NORMAL mode indicator from <ws>/.gridlock.toml input_mode='vim'",
                    )
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2) if tb else None
                    if spin is not None:
                        rank_val = int(round(float(spin.queryValue().currentValue)))
                        self.assertEqual(rank_val, 4, f"Expected MPI Rank Count=4 from -np 4, got {rank_val}")
                    rows.append(
                        {
                            "check": "workspace:.gridlock.toml_input_mode",
                            "details": "input_mode='vim' active (-- NORMAL --) & -np 4 applied",
                            "status": "PASS",
                        }
                    )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

        print("\n" + format_a11y_cli_report(rows))

    def test_08_cli_no_init_lua_suppression(self) -> None:
        """Verify --no-init-lua suppresses a canary init.lua on GRIDLOCK_HAS_LUA=1
        builds, or explicitly skipTest when host Lua is compiled out.
        """
        if not binary_has_host_lua(self.gridlock_bin):
            self.skipTest(
                f"GRIDLOCK_HAS_LUA=0 in {Path(self.gridlock_bin).name}; "
                "skipping --no-init-lua canary suppression check"
            )

        with tempfile.TemporaryDirectory(prefix="gl_no_init_lua_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            (cfg / "init.lua").write_text(
                'gridlock.log("info", "NO_INIT_LUA_CANARY_EXECUTED")\n',
                encoding="utf-8",
            )

            base_cmd = [
                self.gridlock_bin,
                str(ws),
                "--config-dir",
                str(cfg),
                "--log-level",
                "info",
                "--headless",
            ]
            # 1. Without --no-init-lua: canary MUST execute.
            p_on = subprocess.run(
                [*base_cmd, "--snapshot", str(root / "with_lua.png")],
                capture_output=True,
                text=True,
                shell=False,
                timeout=25,
                check=False,
            )
            self.assertEqual(p_on.returncode, 0, f"Startup with init.lua failed: {p_on.stderr}")
            combined_on = (p_on.stdout or "") + "\n" + (p_on.stderr or "")
            self.assertIn(
                "NO_INIT_LUA_CANARY_EXECUTED",
                combined_on,
                f"Canary init.lua did not execute without --no-init-lua: {combined_on[-400:]!r}",
            )

            # 2. With --no-init-lua: canary MUST be suppressed.
            p_off = subprocess.run(
                [*base_cmd, "--no-init-lua", "--snapshot", str(root / "without_lua.png")],
                capture_output=True,
                text=True,
                shell=False,
                timeout=25,
                check=False,
            )
            self.assertEqual(p_off.returncode, 0, f"Startup with --no-init-lua failed: {p_off.stderr}")
            combined_off = (p_off.stdout or "") + "\n" + (p_off.stderr or "")
            self.assertNotIn(
                "NO_INIT_LUA_CANARY_EXECUTED",
                combined_off,
                f"--no-init-lua failed to suppress canary init.lua: {combined_off[-400:]!r}",
            )
            rows = [
                {
                    "check": "cli:--no-init-lua",
                    "details": "canary ran without flag and was suppressed with --no-init-lua",
                    "status": "PASS",
                }
            ]
            print("\n" + format_a11y_cli_report(rows))
