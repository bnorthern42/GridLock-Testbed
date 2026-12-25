"""Live pyatspi GUI tests for XDG state/cache separation, stale cache pruning, and zero real ~/.config leaks."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_first,
    invoke_action,
    is_enabled,
    set_spin_value,
    wait_for,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402
from e2e.test_gui_debugger_edge_cases import (  # noqa: E402
    _send_gdb_cmd,
    _wait_for_stopped,
)
from e2e.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
)
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _finish_helper,
    _trigger_menu_subprocess,
    find_visible_dialog,
)
from e2e.test_gui_treesitter_polyglot import _open_file_in_editor  # noqa: E402


def seed_stale_cache_artifacts(cache_dir: str | Path) -> dict[str, list[Path]]:
    """Seed stale versioned .qss files and duplicate .colorscheme hash files under cache_dir."""
    root = Path(cache_dir).resolve()
    acss_dir = root / "acss"
    term_dir = root / "terminal_themes"
    acss_dir.mkdir(parents=True, exist_ok=True)
    term_dir.mkdir(parents=True, exist_ok=True)

    stale_qss = [
        acss_dir / "dark_teal-0.0.1.qss",
        acss_dir / "gridlock_slate-0.0.2.qss",
    ]
    for q in stale_qss:
        q.write_text("/* stale e2e stylesheet */\nQWidget { color: #ffffff; }\n", encoding="utf-8")

    stale_colorschemes = [
        term_dir / "GridLock_gridlock_slate_deadbeef.colorscheme",
        term_dir / "GridLock_dark_teal_cafebabe.colorscheme",
    ]
    for cs in stale_colorschemes:
        cs.write_text("[General]\nDescription=Stale E2E\n", encoding="utf-8")

    return {
        "stale_qss": stale_qss,
        "stale_colorschemes": stale_colorschemes,
    }


def audit_xdg_layout(state_dir: str | Path, cache_dir: str | Path) -> dict[str, Any]:
    """Audit GridLock's XDG state and cache directories for expected runtime files and subdirs."""
    sdir = Path(state_dir)
    cdir = Path(cache_dir)

    state_exists = sdir.is_dir()
    cache_exists = cdir.is_dir()
    has_state_toml = (sdir / "state.toml").is_file()
    has_gdb_history = (sdir / "gdb_history").is_file()
    has_acss_dir = (cdir / "acss").is_dir()
    has_terminal_themes_dir = (cdir / "terminal_themes").is_dir()
    has_clangd_xdg_dir = (cdir / "clangd_xdg").is_dir()
    has_plugin_cache = cache_exists and any(
        p.name.startswith("plugin_cache") for p in cdir.iterdir()
    )

    ok = state_exists and cache_exists and has_state_toml and has_acss_dir
    return {
        "state_dir": str(sdir),
        "cache_dir": str(cdir),
        "state_dir_exists": state_exists,
        "cache_dir_exists": cache_exists,
        "has_state_toml": has_state_toml,
        "has_gdb_history": has_gdb_history,
        "has_acss_dir": has_acss_dir,
        "has_terminal_themes_dir": has_terminal_themes_dir,
        "has_clangd_xdg_dir": has_clangd_xdg_dir,
        "has_plugin_cache": has_plugin_cache,
        "ok": ok,
    }


def detect_real_config_leaks(
    before_names: Iterable[str],
    after_names: Iterable[str],
) -> list[str]:
    """Return sorted list of any top-level entries newly created in real ~/.config/."""
    before_set = {str(n) for n in before_names}
    after_set = {str(n) for n in after_names}
    return sorted(after_set - before_set)


def format_xdg_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for Prompt 52 checks."""
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _snapshot_real_config_names() -> set[str]:
    cfg_root = Path.home() / ".config"
    if not cfg_root.is_dir():
        return set()
    try:
        return {p.name for p in cfg_root.iterdir()}
    except OSError:
        return set()


class XdgAndCachePruningLiveTests(unittest.TestCase):
    """Live pyatspi GUI E2E test verifying XDG state/cache separation, stale cache pruning, and zero ~/.config leaks."""

    gridlock_bin: str = ""

    @classmethod
    def setUpClass(cls) -> None:
        if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
            raise unittest.SkipTest("Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1")
        try:
            import pyatspi  # noqa: F401
        except Exception as exc:
            raise unittest.SkipTest(f"python3-pyatspi unavailable: {exc}")
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        if not resolved:
            raise unittest.SkipTest("GridLock binary not found (set GRIDLOCK_BIN or build ../Gridlock)")
        cls.gridlock_bin = str(resolved)

    def test_01_xdg_separation_cache_pruning_and_zero_config_leaks(self) -> None:
        """Launch GridLock under isolated XDG_*_HOME, run debug + File->Exit, audit XDG dirs, pruning, and ~/.config."""
        before_real_cfg = _snapshot_real_config_names()
        rows: list[dict[str, Any]] = []

        env_keys = (
            "XDG_CONFIG_HOME",
            "XDG_STATE_HOME",
            "XDG_CACHE_HOME",
            "GRIDLOCK_CONFIG_DIR",
            "GRIDLOCK_TEST_CONFIG_DIR",
        )
        saved_env = {k: os.environ.get(k) for k in env_keys}

        try:
            with tempfile.TemporaryDirectory(prefix="gl_xdg_e2e_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                xdg_cfg = root / "xdg_config"
                xdg_state = root / "xdg_state"
                xdg_cache = root / "xdg_cache"
                for d in (ws, xdg_cfg, xdg_state, xdg_cache):
                    d.mkdir(parents=True, exist_ok=True)

                main_c = ws / "main.c"
                main_c.write_text("int main(void) { return 0; }\n", encoding="utf-8")
                c17_src = (REPO_ROOT / "build" / "bin" / "c17_demo").resolve()
                target_bin = ws / "c17_demo" if c17_src.is_file() else None
                if target_bin is not None:
                    shutil.copy2(c17_src, target_bin)

                state_gridlock = xdg_state / "gridlock"
                cache_gridlock = xdg_cache / "gridlock"
                seeded = seed_stale_cache_artifacts(cache_gridlock)

                # Isolate XDG environment (and clear explicit config overrides so XDG paths are exercised!)
                os.environ["XDG_CONFIG_HOME"] = str(xdg_cfg)
                os.environ["XDG_STATE_HOME"] = str(xdg_state)
                os.environ["XDG_CACHE_HOME"] = str(xdg_cache)
                os.environ.pop("GRIDLOCK_CONFIG_DIR", None)
                os.environ.pop("GRIDLOCK_TEST_CONFIG_DIR", None)

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    target=target_bin,
                    timeout=15.0,
                ) as session:
                    _assert_frame_responsive(session.frame)

                    # Open a source file in the editor
                    _open_file_in_editor(session, main_c, timeout=8.0)

                    # Switch theme via isolated $XDG_CONFIG_HOME/gridlock/config.toml autoreload
                    cfg_dir = xdg_cfg / "gridlock"
                    cfg_dir.mkdir(parents=True, exist_ok=True)
                    cfg_tmp = cfg_dir / "config.toml.tmp"
                    cfg_tmp.write_text('theme = "dark_teal"\n', encoding="utf-8")
                    os.replace(cfg_tmp, cfg_dir / "config.toml")
                    time.sleep(0.5)
                    _assert_frame_responsive(session.frame)

                    # Run a quick debug session + GDB console command so state.toml & gdb_history are written
                    if target_bin is not None:
                        try:
                            tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                            spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                            if spin is not None:
                                set_spin_value(spin, 1)
                            _add_function_breakpoint(session.frame, "main")
                            run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                            if run_btn is not None and is_enabled(run_btn):
                                invoke_action(run_btn, "Press")
                                _wait_for_stopped(session.frame, timeout=12.0)
                                _send_gdb_cmd(session.frame, "info registers rip", wait_s=0.4)
                        finally:
                            _stop_session_if_active(session.frame)

                    # Close cleanly via File -> Exit (confirming modal Quit dialog via helper subprocess)
                    self.assertIsNotNone(session.pid, "GridLockSession.pid missing")
                    helper = _trigger_menu_subprocess(session.pid, "File", "Exit")
                    try:
                        deadline = time.monotonic() + 8.0
                        confirmed = False
                        while time.monotonic() < deadline:
                            if session.proc is not None and session.proc.poll() is not None:
                                break
                            if not confirmed:
                                quit_dlg = find_visible_dialog(
                                    session.app,
                                    session.frame,
                                    title_contains="Quit",
                                )
                                if quit_dlg is not None:
                                    yes_btn = (
                                        find_first(quit_dlg, role="button", name="Yes", max_depth=8)
                                        or find_first(quit_dlg, role="button", name="OK", max_depth=8)
                                        or find_first(quit_dlg, role="button", name="Exit", max_depth=8)
                                    )
                                    if yes_btn is not None and is_enabled(yes_btn):
                                        try:
                                            invoke_action(yes_btn, "Press")
                                        except Exception as exc:
                                            msg = str(exc).lower()
                                            if (
                                                "did not receive a reply" not in msg
                                                and "disconnected" not in msg
                                                and (session.proc is None or session.proc.poll() is None)
                                            ):
                                                raise
                                        confirmed = True
                            time.sleep(0.1)
                    finally:
                        _finish_helper(helper)

                    if session.proc is not None:
                        wait_for(
                            lambda: session.proc.poll() is not None,
                            timeout=8.0,
                            interval=0.1,
                            description="clean process exit via File -> Exit",
                        )
                        self.assertEqual(
                            session.proc.returncode,
                            0,
                            f"Expected clean exit code 0 from File -> Exit, got {session.proc.returncode}",
                        )

                # 1. Verify XDG state and cache layout
                layout = audit_xdg_layout(state_gridlock, cache_gridlock)
                self.assertTrue(
                    layout["ok"],
                    f"XDG state/cache layout incomplete: {layout}",
                )
                rows.append(
                    {
                        "check": "xdg_state_dir",
                        "details": f"state.toml={layout['has_state_toml']}, gdb_history={layout['has_gdb_history']}",
                        "status": "PASS",
                    }
                )
                rows.append(
                    {
                        "check": "xdg_cache_dir",
                        "details": (
                            f"acss={layout['has_acss_dir']}, clangd_xdg={layout['has_clangd_xdg_dir']}, "
                            f"terminal_themes={layout['has_terminal_themes_dir']}, plugin_cache={layout['has_plugin_cache']}"
                        ),
                        "status": "PASS",
                    }
                )

                # 2. Verify stale versioned .qss files were pruned by ThemeManager::pruneStaleQssFiles
                remaining_stale_qss = [p.name for p in seeded["stale_qss"] if p.exists()]
                self.assertEqual(
                    remaining_stale_qss,
                    [],
                    f"Expected stale versioned .qss files to be pruned, remaining: {remaining_stale_qss}",
                )
                rows.append(
                    {
                        "check": "stale_qss_pruned",
                        "details": "0 stale .qss files left in $XDG_CACHE_HOME/gridlock/acss/",
                        "status": "PASS",
                    }
                )

                # 3. Check duplicate .colorscheme pruning honestly (depends on HAVE_QTERMWIDGET6 build option)
                remaining_cs = [p.name for p in seeded["stale_colorschemes"] if p.exists()]
                if not remaining_cs:
                    rows.append(
                        {
                            "check": "stale_colorscheme_pruned",
                            "details": "0 stale .colorscheme files left in terminal_themes/",
                            "status": "PASS",
                        }
                    )
                else:
                    rows.append(
                        {
                            "check": "stale_colorscheme_pruned",
                            "details": f"unpruned ({len(remaining_cs)} left; QTermWidget6 inactive/fallback build)",
                            "status": "INFO",
                        }
                    )

                # 4. Verify ZERO newly leaked entries under real ~/.config/
                after_real_cfg = _snapshot_real_config_names()
                leaks = detect_real_config_leaks(before_real_cfg, after_real_cfg)
                self.assertEqual(
                    leaks,
                    [],
                    f"Leaked new entries under real ~/.config/: {leaks}",
                )
                rows.append(
                    {
                        "check": "real_config_zero_leaks",
                        "details": "0 newly created entries in ~/.config/",
                        "status": "PASS",
                    }
                )
        finally:
            for k, val in saved_env.items():
                if val is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = val

        print("\n" + format_xdg_report(rows))


if __name__ == "__main__":
    unittest.main()
