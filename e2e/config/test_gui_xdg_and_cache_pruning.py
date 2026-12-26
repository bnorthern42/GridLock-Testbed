"""Live pyatspi GUI tests for XDG state/cache separation, stale cache pruning, and
zero real ~/.config leaks.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_spin_value,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _finish_helper,
    _trigger_menu_subprocess,
    find_visible_dialog,
)
from e2e.debugger.test_gui_debugger_edge_cases import (  # noqa: E402
    _send_gdb_cmd,
    _wait_for_stopped,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
)
from e2e.editor.test_gui_treesitter_polyglot import (  # noqa: E402
    _open_file_in_editor,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


def build_xdg_theme_config_toml(theme: str = "dark_teal") -> str:
    """Build canonical schema_version = 1 config.toml content setting
    [appearance].theme.
    """
    safe_theme = str(theme).strip() or "dark_teal"
    return f'schema_version = 1\n\n[appearance]\ntheme = "{safe_theme}"\n'


def seed_stale_cache_artifacts(cache_dir: str | Path) -> dict[str, list[Path]]:
    """Seed stale versioned .qss files and duplicate .colorscheme hash files under
    cache_dir.
    """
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


def audit_xdg_layout(
    state_dir: str | Path,
    cache_dir: str | Path,
) -> dict[str, Any]:
    """Audit GridLock's XDG state and cache directories for all expected runtime
    files and subdirs.
    """
    sdir = Path(state_dir)
    cdir = Path(cache_dir)

    state_exists = sdir.is_dir()
    cache_exists = cdir.is_dir()
    has_state_toml = (sdir / "state.toml").is_file()
    has_gdb_history = (sdir / "gdb_history").is_file()
    has_acss_dir = (cdir / "acss").is_dir()
    has_terminal_themes_dir = (cdir / "terminal_themes").is_dir()
    has_clangd_xdg_dir = (cdir / "clangd_xdg").is_dir()
    plugin_cache_files = (
        sorted(p.name for p in cdir.iterdir() if p.name.startswith("plugin_cache"))
        if cache_exists
        else []
    )
    has_plugin_cache = bool(plugin_cache_files)

    ok = (
        state_exists
        and cache_exists
        and has_state_toml
        and has_gdb_history
        and has_acss_dir
        and has_clangd_xdg_dir
        and has_plugin_cache
    )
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
        "plugin_cache_files": plugin_cache_files,
        "ok": ok,
    }


def verify_cache_pruning(
    seeded: Mapping[str, Sequence[Path]],
    cache_dir: str | Path,
) -> dict[str, Any]:
    """Verify stale .qss files are pruned and duplicate .colorscheme hashes are
    pruned when generated.
    """
    cdir = Path(cache_dir)
    term_dir = cdir / "terminal_themes"

    stale_qss_paths = [Path(p) for p in seeded.get("stale_qss", ())]
    stale_cs_paths = [Path(p) for p in seeded.get("stale_colorschemes", ())]

    remaining_stale_qss = sorted(p.name for p in stale_qss_paths if p.exists())
    remaining_stale_colorschemes = sorted(p.name for p in stale_cs_paths if p.exists())
    seeded_cs_names = {p.name for p in stale_cs_paths}

    generated_colorschemes: list[str] = []
    if term_dir.is_dir():
        generated_colorschemes = sorted(
            p.name
            for p in term_dir.iterdir()
            if p.is_file() and p.name.endswith(".colorscheme") and p.name not in seeded_cs_names
        )

    terminal_theme_generated = bool(generated_colorschemes)
    qss_ok = len(remaining_stale_qss) == 0
    colorscheme_ok = (len(remaining_stale_colorschemes) == 0) if terminal_theme_generated else True
    return {
        "remaining_stale_qss": remaining_stale_qss,
        "remaining_stale_colorschemes": remaining_stale_colorschemes,
        "generated_colorschemes": generated_colorschemes,
        "terminal_theme_generated": terminal_theme_generated,
        "qss_ok": qss_ok,
        "colorscheme_ok": colorscheme_ok,
        "ok": qss_ok and colorscheme_ok,
    }


def detect_real_config_leaks(
    before_names: Iterable[str],
    after_names: Iterable[str],
) -> list[str]:
    """Return sorted list of any top-level entries newly created in real
    ~/.config/.
    """
    before_set = {str(n) for n in before_names}
    after_set = {str(n) for n in after_names}
    return sorted(after_set - before_set)


def snapshot_real_config_state(
    config_root: str | Path | None = None,
) -> dict[str, Any]:
    """Read-only snapshot of ~/.config top-level names plus nested
    ~/.config/gridlock/ file list and mtimes.
    """
    root = Path(config_root) if config_root is not None else (Path.home() / ".config")
    top_level_names: list[str] = []
    workstation_conf_paths: set[str] = set()

    if root.is_dir():
        try:
            top_level_names = sorted(p.name for p in root.iterdir())
        except OSError:
            top_level_names = []
        top_ws = root / "workstation.conf"
        if top_ws.exists() or top_ws.is_symlink():
            workstation_conf_paths.add("workstation.conf")

    gl_dir = root / "gridlock"
    gridlock_dir_exists = gl_dir.exists() or gl_dir.is_symlink()
    gridlock_entries: dict[str, dict[str, int | bool]] = {}

    if gl_dir.is_dir() and not gl_dir.is_symlink():
        try:
            root_st = os.lstat(gl_dir)
            gridlock_entries["."] = {
                "is_dir": True,
                "mtime_ns": int(root_st.st_mtime_ns),
                "size": 0,
            }
        except OSError:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass

        for dirpath, dirnames, filenames in os.walk(gl_dir, followlinks=False):
            dirnames.sort()
            filenames.sort()
            cur = Path(dirpath)
            for name in list(dirnames) + list(filenames):
                entry = cur / name
                rel_posix = entry.relative_to(gl_dir).as_posix()
                try:
                    st = os.lstat(entry)
                except OSError:
                    continue
                is_dir = entry.is_dir() and not entry.is_symlink()
                gridlock_entries[rel_posix] = {
                    "is_dir": is_dir,
                    "mtime_ns": int(st.st_mtime_ns),
                    "size": 0 if is_dir else int(st.st_size),
                }
                if name == "workstation.conf":
                    workstation_conf_paths.add(f"gridlock/{rel_posix}")

    return {
        "config_root": str(root),
        "top_level_names": top_level_names,
        "gridlock_dir_exists": gridlock_dir_exists,
        "gridlock_entries": gridlock_entries,
        "workstation_conf_paths": sorted(workstation_conf_paths),
    }


def diff_real_config_snapshots(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> dict[str, Any]:
    """Compare before/after snapshots of ~/.config and nested ~/.config/gridlock/
    for writes or leaks.
    """
    new_top_level = detect_real_config_leaks(
        before.get("top_level_names", ()),
        after.get("top_level_names", ()),
    )
    before_gl = dict(before.get("gridlock_entries", {}))
    after_gl = dict(after.get("gridlock_entries", {}))

    before_keys = set(before_gl.keys())
    after_keys = set(after_gl.keys())
    added_gl = sorted(after_keys - before_keys)
    removed_gl = sorted(before_keys - after_keys)
    modified_gl = sorted(k for k in (before_keys & after_keys) if before_gl[k] != after_gl[k])

    before_ws = set(before.get("workstation_conf_paths", ()))
    after_ws = set(after.get("workstation_conf_paths", ()))
    ws_created = set(after_ws - before_ws)
    for rel in modified_gl:
        if Path(rel).name == "workstation.conf":
            ws_created.add(f"gridlock/{rel}")
    workstation_conf_created = sorted(ws_created)

    ok = not (
        new_top_level
        or added_gl
        or removed_gl
        or modified_gl
        or workstation_conf_created
    )
    return {
        "new_top_level_entries": new_top_level,
        "added_gridlock_entries": added_gl,
        "removed_gridlock_entries": removed_gl,
        "modified_gridlock_entries": modified_gl,
        "workstation_conf_created": workstation_conf_created,
        "ok": ok,
    }


def find_workstation_conf_files(*roots: str | Path) -> list[str]:
    """Return sorted paths of any legacy workstation.conf files under the given
    directories.
    """
    found: list[str] = []
    for root_raw in roots:
        root = Path(root_raw)
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            for fname in sorted(filenames):
                if fname == "workstation.conf":
                    found.append(str(Path(dirpath) / fname))
    return sorted(found)


def _compile_valid_xdg_probe_plugin(plugins_dir: Path, build_dir: Path) -> Path:
    """Compile a minimal ABI v2.1 C99 plugin .so into plugins_dir so PluginManager
    writes plugin_cache.json.
    """
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        raise RuntimeError("No C compiler (cc/gcc/clang) found to compile ABI v2 XDG plugin cache probe")

    plugins_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(plugins_dir, 0o755)
    build_dir.mkdir(parents=True, exist_ok=True)

    src_path = build_dir / "xdg_cache_probe.c"
    so_path = plugins_dir / "libxdg_cache_probe.so"
    src_path.write_text(
        "#include <stdint.h>\n"
        "#include <stddef.h>\n"
        "struct gridlock_plugin_descriptor_s {\n"
        "    uint32_t api_version;\n"
        "    uint32_t struct_size;\n"
        "    uint32_t reserved_flags;\n"
        "    uint32_t _pad0;\n"
        "    const char *plugin_id_utf8;\n"
        "    const char *plugin_name_utf8;\n"
        "    const char *plugin_version_utf8;\n"
        "    const char *description_utf8;\n"
        "    void *plugin_ctx;\n"
        "    void *callbacks[5];\n"
        "    void *_reserved[12];\n"
        "};\n"
        "int32_t gridlock_plugin_init(const void *host, struct gridlock_plugin_descriptor_s *out_desc) {\n"
        "    (void)host;\n"
        "    if (!out_desc) return -1;\n"
        "    out_desc->api_version = (2u << 16) | 1u;\n"
        "    out_desc->struct_size = (uint32_t)sizeof(*out_desc);\n"
        "    out_desc->reserved_flags = 0u;\n"
        "    out_desc->_pad0 = 0u;\n"
        '    out_desc->plugin_id_utf8 = "org.gridlock.e2e.xdg_cache_probe";\n'
        '    out_desc->plugin_name_utf8 = "XDG Cache Probe";\n'
        '    out_desc->plugin_version_utf8 = "1.0.0";\n'
        '    out_desc->description_utf8 = "Harmless ABI v2 E2E probe to trigger plugin_cache.json";\n'
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )

    proc = subprocess.run(
        [cc, "-std=c99", "-shared", "-fPIC", "-O0", "-g", str(src_path), "-o", str(so_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    if proc.returncode != 0 or not so_path.is_file():
        raise RuntimeError(f"Failed to compile {src_path.name}: {proc.stderr or proc.stdout}")
    os.chmod(so_path, 0o755)
    return so_path.resolve()


def format_xdg_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for XDG separation, pruning, and zero-leak
    checks.
    """
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


class XdgAndCachePruningLiveTests(unittest.TestCase):
    """Live pyatspi GUI E2E test verifying XDG state/cache separation, stale cache
    pruning, and zero ~/.config leaks.
    """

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
        """Launch GridLock under isolated XDG_*_HOME, run debug + File->Exit,
        audit XDG dirs, pruning, and ~/.config.
        """
        before_real_snap = snapshot_real_config_state()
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

                # Stage a harmless ABI v2 user-global plugin so PluginManager
                # populates plugin_cache.json
                cfg_gridlock = xdg_cfg / "gridlock"
                cfg_gridlock.mkdir(parents=True, exist_ok=True)
                _compile_valid_xdg_probe_plugin(cfg_gridlock / "plugins", root / "plugin_probe_src")

                state_gridlock = xdg_state / "gridlock"
                cache_gridlock = xdg_cache / "gridlock"
                seeded = seed_stale_cache_artifacts(cache_gridlock)

                # Isolate XDG environment (and clear explicit config overrides
                # so XDG paths are exercised)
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

                    # Open a source file in the editor so clangd initializes
                    # $XDG_CACHE_HOME/gridlock/clangd_xdg
                    _open_file_in_editor(session, main_c, timeout=8.0)
                    wait_for(
                        lambda: (cache_gridlock / "clangd_xdg").is_dir(),
                        timeout=8.0,
                        interval=0.1,
                        description="$XDG_CACHE_HOME/gridlock/clangd_xdg creation",
                    )

                    # Select the Terminal tab while on default gridlock_slate
                    # so QTermWidget6 builds
                    # instantiate TerminalDockWidget and prune gridlock_slate
                    # stale .colorscheme hashes.
                    select_bottom_tab(session.frame, "Terminal", timeout=5.0)
                    time.sleep(0.3)

                    # Switch theme via isolated
                    # $XDG_CONFIG_HOME/gridlock/config.toml canonical schema v1
                    # autoreload
                    cfg_tmp = cfg_gridlock / "config.toml.tmp"
                    cfg_tmp.write_text(build_xdg_theme_config_toml("dark_teal"), encoding="utf-8")
                    os.replace(cfg_tmp, cfg_gridlock / "config.toml")
                    time.sleep(0.7)
                    _assert_frame_responsive(session.frame)

                    # Run a quick debug session + GDB console command so
                    # state.toml & gdb_history are written
                    self.assertIsNotNone(target_bin, "Expected build/bin/c17_demo fixture to exist")
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                        if spin is not None:
                            set_spin_value(spin, 1)
                        _add_function_breakpoint(session.frame, "main")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        self.assertIsNotNone(run_btn, "Main Toolbar 'Run' button not found")
                        self.assertTrue(is_enabled(run_btn), "Main Toolbar 'Run' button disabled")
                        invoke_action(run_btn, "Press")
                        _wait_for_stopped(session.frame, timeout=12.0)
                        _send_gdb_cmd(session.frame, "info registers rip", wait_s=0.4)
                    finally:
                        _stop_session_if_active(session.frame)

                    # Close cleanly via File -> Exit (confirming modal Quit
                    # dialog via helper subprocess)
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

                # 1. Strictly verify XDG state and cache layout (state.toml,
                # gdb_history, clangd_xdg/, plugin_cache*)
                layout = audit_xdg_layout(state_gridlock, cache_gridlock)
                self.assertTrue(layout["has_state_toml"], f"Missing state.toml in {state_gridlock}: {layout}")
                self.assertTrue(layout["has_gdb_history"], f"Missing gdb_history in {state_gridlock}: {layout}")
                self.assertTrue(layout["has_clangd_xdg_dir"], f"Missing clangd_xdg/ in {cache_gridlock}: {layout}")
                self.assertTrue(layout["has_plugin_cache"], f"Missing plugin_cache* in {cache_gridlock}: {layout}")
                self.assertTrue(layout["ok"], f"XDG state/cache layout incomplete: {layout}")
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
                            f"terminal_themes={layout['has_terminal_themes_dir']}, "
                            f"plugin_cache={layout['plugin_cache_files']}"
                        ),
                        "status": "PASS",
                    }
                )

                # 2. Strictly verify stale .qss pruning and duplicate
                # .colorscheme pruning when terminal theme generated
                pruning = verify_cache_pruning(seeded, cache_gridlock)
                self.assertEqual(
                    pruning["remaining_stale_qss"],
                    [],
                    f"Expected stale versioned .qss files to be pruned, remaining: {pruning['remaining_stale_qss']}",
                )
                rows.append(
                    {
                        "check": "stale_qss_pruned",
                        "details": "0 stale .qss files left in $XDG_CACHE_HOME/gridlock/acss/",
                        "status": "PASS",
                    }
                )

                if pruning["terminal_theme_generated"]:
                    self.assertEqual(
                        pruning["remaining_stale_colorschemes"],
                        [],
                        "Expected duplicate .colorscheme hash files to be pruned once terminal theme was generated, "
                        f"remaining: {pruning['remaining_stale_colorschemes']} "
                        f"(generated: {pruning['generated_colorschemes']})",
                    )
                    rows.append(
                        {
                            "check": "stale_colorscheme_pruned",
                            "details": (
                                f"0 stale .colorscheme files left; generated={pruning['generated_colorschemes']}"
                            ),
                            "status": "PASS",
                        }
                    )
                else:
                    rows.append(
                        {
                            "check": "stale_colorscheme_pruned",
                            "details": "no dynamic .colorscheme generated (HAVE_QTERMWIDGET6=0 fallback build)",
                            "status": "SKIP",
                        }
                    )
                self.assertTrue(pruning["ok"], f"Cache pruning check failed: {pruning}")

                # 3. Verify ZERO legacy workstation.conf files in isolated XDG
                # directories or workspace
                isolated_ws_conf = find_workstation_conf_files(xdg_cfg, xdg_state, xdg_cache, ws)
                self.assertEqual(
                    isolated_ws_conf,
                    [],
                    f"Legacy workstation.conf must not be created: {isolated_ws_conf}",
                )
                rows.append(
                    {
                        "check": "zero_workstation_conf",
                        "details": "0 workstation.conf files under isolated XDG dirs/workspace",
                        "status": "PASS",
                    }
                )

                # 4. Verify ZERO newly leaked entries or writes inside real
                # ~/.config/ and ~/.config/gridlock/
                after_real_snap = snapshot_real_config_state()
                cfg_diff = diff_real_config_snapshots(before_real_snap, after_real_snap)
                self.assertEqual(
                    cfg_diff["new_top_level_entries"],
                    [],
                    f"Leaked new entries under real ~/.config/: {cfg_diff['new_top_level_entries']}",
                )
                self.assertEqual(
                    cfg_diff["added_gridlock_entries"],
                    [],
                    f"Created entries inside real ~/.config/gridlock/: {cfg_diff['added_gridlock_entries']}",
                )
                self.assertEqual(
                    cfg_diff["removed_gridlock_entries"],
                    [],
                    f"Removed entries inside real ~/.config/gridlock/: {cfg_diff['removed_gridlock_entries']}",
                )
                self.assertEqual(
                    cfg_diff["modified_gridlock_entries"],
                    [],
                    f"Modified mtime/size inside real ~/.config/gridlock/: {cfg_diff['modified_gridlock_entries']}",
                )
                self.assertEqual(
                    cfg_diff["workstation_conf_created"],
                    [],
                    f"Created/modified workstation.conf in real ~/.config/: {cfg_diff['workstation_conf_created']}",
                )
                self.assertTrue(cfg_diff["ok"], f"Real ~/.config/ leak/write detected: {cfg_diff}")
                rows.append(
                    {
                        "check": "real_config_zero_leaks",
                        "details": (
                            f"0 top-level leaks, 0 writes in ~/.config/gridlock/ "
                            f"(tracked={len(before_real_snap['gridlock_entries'])} entries), 0 workstation.conf"
                        ),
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
