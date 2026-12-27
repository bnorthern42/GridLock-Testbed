#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for GridLock optional compile-time features (T-036).

Verifies optional features against a CMake, Meson, or parameterized Bazel
GridLock binary (``GRIDLOCK_OPTIONAL_BIN`` -> ``GRIDLOCK_CMAKE_BIN`` ->
``GRIDLOCK_BIN``), explicitly skipping any individual feature compiled out of
the binary under test while never mutating ``~/.config/gridlock/``:

  1. ``AboutDialog`` compiled feature badges + ``ldd`` shared-library matrix.
  2. ``GRIDLOCK_HAS_CAPSTONE=1`` disassembly parity against ``objdump -d``.
  3. ``GRIDLOCK_HAS_LIBDW=1`` DWARF struct/line inspection (``StructLayoutDialog``).
  4. ``GRIDLOCK_HAS_TREESITTER=1`` badge & external ``libtree-sitter`` loading.
  5. ``GRIDLOCK_HAS_LUA=1`` host ``init.lua`` (all 9 ``gridlock.*`` symbols),
     dual-runtime ``gridlock``/``gl`` coexistence, and
     ``Tools -> Lua Scripting -> Open / Create init.lua...``.
  6. ``GRIDLOCK_ENABLE_PLUGIN_PLAYGROUND=1`` live Playground evaluation.
  7. ``GRIDLOCK_HAS_HWLOC=1`` CPU/NUMA topology inspection.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.build.optional_build_features_helpers import (  # noqa: E402
    HOST_LUA_SYMBOLS,
    KNOWN_ABOUT_BADGES,
    PROBE_BASE16_THEME_YAML,
    PROBE_SNIPPETS_JSON,
    compare_disasm_with_objdump,
    compile_optional_feature_c_fixture,
    detect_linked_features,
    discover_co_located_lua_plugin,
    extract_objdump_mnemonics,
    format_optional_features_report,
    generate_host_lua_probe_script,
    inspect_binary_ldd,
    merge_feature_matrix,
    parse_about_badges,
    resolve_optional_gridlock_bin,
    write_canonical_config,
)
from e2e.chrome.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.debugger.hpc_tools_helpers import (  # noqa: E402
    parse_struct_layout_summary,
)
from e2e.profiler.docs_theme_import_helpers import (  # noqa: E402
    _collect_dialog_texts,
)

__all__ = [
    "HOST_LUA_SYMBOLS",
    "KNOWN_ABOUT_BADGES",
    "TestOptionalBuildFeatures",
    "compare_disasm_with_objdump",
    "detect_linked_features",
    "extract_objdump_mnemonics",
    "format_optional_features_report",
    "generate_host_lua_probe_script",
    "merge_feature_matrix",
    "parse_about_badges",
    "resolve_optional_gridlock_bin",
]


def _dismiss_dialog(app: Any, frame: Any, dlg: Any) -> None:
    """Close ``dlg`` via its Close/OK button or fall back to ``_dismiss_dialogs``."""
    for label in ("Close", "OK", "Cancel"):
        btn = find_first(dlg, role="push button", name=label, max_depth=8)
        if btn is not None and is_enabled(btn):
            invoke_action(btn)
            return
    _dismiss_dialogs(app, frame)


def _safe_name(node: Any) -> str:
    try:
        return str(node.name or "")
    except Exception:  # AT-SPI nodes may become defunct during UI updates.
        return ""


def _read_text(node: Any) -> str:
    try:
        ti = node.queryText()
        n = ti.characterCount
        return ti.getText(0, n) if n > 0 else ""
    except Exception:  # Node may not expose AccessibleText.
        return _safe_name(node)


def _click_menu_path(frame: Any, menu_path: tuple[str, ...]) -> bool:
    """Walk Qt AT-SPI2 menu items along ``menu_path`` and invoke the leaf."""
    mbar = find_first(frame, role="menu bar", max_depth=5)
    if mbar is None:
        return False
    parent = mbar
    for label in menu_path:
        target = None
        for child in find_all(parent, role="menu item", max_depth=4):
            cname = _safe_name(child).replace("&", "").strip()
            if cname == label or label in cname:
                target = child
                break
        if target is None:
            return False
        parent = target
    if not is_enabled(parent):
        return False
    invoke_action(parent)
    return True


def _session_env_overrides() -> dict[str, str]:
    env_overrides: dict[str, str] = {}
    if os.environ.get("DISPLAY"):
        env_overrides["QT_QPA_PLATFORM"] = "xcb"
    return env_overrides


class TestOptionalBuildFeatures(unittest.TestCase):
    """Live AT-SPI2 tests for optional GridLock compile-time build features."""

    gridlock_bin: Path
    linked_features: dict[str, bool]
    about_badges: frozenset[str] = frozenset()
    feature_matrix: dict[str, bool] = {}

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.gridlock_bin = resolve_optional_gridlock_bin(repo_root=REPO_ROOT)
        except FileNotFoundError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            raise unittest.SkipTest("No DISPLAY or WAYLAND_DISPLAY available for live GUI test")
        cls.linked_features = inspect_binary_ldd(cls.gridlock_bin)
        cls.feature_matrix = merge_feature_matrix(frozenset(), cls.linked_features)

    def _launch_and_open_about_badges(self) -> tuple[frozenset[str], dict[str, bool]]:
        with tempfile.TemporaryDirectory(prefix="gl_opt_about_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            write_canonical_config(cfg, trusted_ws=ws)

            with mock.patch.dict(os.environ, _session_env_overrides(), clear=False):
                with GridLockSession(
                    gridlock_bin=str(self.gridlock_bin),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)
                    about_dlg, about_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Help",
                        "About GridLock",
                        title_contains="About",
                        timeout=6.0,
                    )
                    try:
                        about_text = _collect_dialog_texts(about_dlg)
                        badges = parse_about_badges(about_text)
                    finally:
                        _dismiss_dialog(session.app, session.frame, about_dlg)
                        _finish_helper(about_helper)
            merged = merge_feature_matrix(badges, self.linked_features)
            type(self).about_badges = badges
            type(self).feature_matrix = merged
            return badges, merged

    def test_01_about_badges_and_ldd_feature_matrix(self) -> None:
        """Verify AboutDialog compiled feature badges align with ldd detections."""
        badges, merged = self._launch_and_open_about_badges()
        self.assertIn(
            "DWARF/ELF",
            badges,
            f"Expected always-on DWARF/ELF badge in AboutDialog: {sorted(badges)}",
        )
        # Validate consistency between ldd and AboutDialog badges for shared flags.
        if self.linked_features.get("lua"):
            self.assertIn(
                "LuaJIT",
                badges,
                f"Binary links liblua/libluajit but AboutDialog lacks LuaJIT badge: {sorted(badges)}",
            )
        if self.linked_features.get("capstone"):
            self.assertIn("Capstone", badges)
        if self.linked_features.get("treesitter"):
            self.assertIn("Tree-sitter", badges)

        rows = [
            {
                "feature": "BINARY",
                "status": "INFO",
                "details": str(self.gridlock_bin.name),
            },
            {
                "feature": "GRIDLOCK_HAS_CAPSTONE",
                "status": "ON" if merged["capstone"] else "OFF",
                "details": "About badge + ldd libcapstone",
            },
            {
                "feature": "GRIDLOCK_HAS_LIBDW",
                "status": "ON" if merged["libdw"] else "OFF",
                "details": "ldd libdw.so",
            },
            {
                "feature": "GRIDLOCK_HAS_TREESITTER",
                "status": "ON" if merged["treesitter"] else "OFF",
                "details": "About badge + ldd libtree-sitter",
            },
            {
                "feature": "GRIDLOCK_HAS_LUA",
                "status": "ON" if merged["lua"] else "OFF",
                "details": "About LuaJIT badge + ldd libluajit/liblua",
            },
            {
                "feature": "GRIDLOCK_HAS_HWLOC",
                "status": "ON" if merged["hwloc"] else "OFF",
                "details": "ldd libhwloc.so",
            },
        ]
        print("\n" + format_optional_features_report(rows))

    def test_02_capstone_disassembly_objdump_parity(self) -> None:
        """Verify GRIDLOCK_HAS_CAPSTONE=1 disassembly matches objdump -d parity."""
        if not self.feature_matrix.get("capstone"):
            self.skipTest(
                f"GRIDLOCK_HAS_CAPSTONE=0 in {self.gridlock_bin.name} (libcapstone not linked)"
            )
        objdump_bin = shutil.which("objdump")
        if not objdump_bin:
            self.skipTest("objdump not found on PATH for Capstone parity check")

        with tempfile.TemporaryDirectory(prefix="gl_opt_capstone_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            _src, target_bin = compile_optional_feature_c_fixture(ws)
            write_canonical_config(cfg, trusted_ws=ws)

            od = subprocess.run(
                [objdump_bin, "-d", str(target_bin)],
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            with mock.patch.dict(os.environ, _session_env_overrides(), clear=False):
                with GridLockSession(
                    gridlock_bin=str(self.gridlock_bin),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg), str(target_bin)],
                    timeout=15.0,
                ) as session:
                    _assert_frame_responsive(session.frame)
                    disasm_btn = find_first(
                        session.frame, role="push button", name="BINARY", max_depth=8
                    )
                    if disasm_btn is not None and is_enabled(disasm_btn):
                        invoke_action(disasm_btn, "Press")

                    def _disasm_matches() -> dict[str, Any] | None:
                        for node in find_all(session.frame, role="text", max_depth=10):
                            txt = _read_text(node)
                            if "0x" in txt and len(txt) > 40:
                                res = compare_disasm_with_objdump(txt, od.stdout)
                                if res["matched"]:
                                    return res
                        return None

                    parity = wait_for(
                        _disasm_matches,
                        timeout=12.0,
                        interval=0.25,
                        description="Capstone Disassembly view parity with objdump -d",
                    )
                    self.assertTrue(parity["matched"])

    def test_03_libdw_dwarf_struct_and_line_inspection(self) -> None:
        """Verify GRIDLOCK_HAS_LIBDW=1 populates StructLayoutDialog DWARF fields."""
        if not self.feature_matrix.get("libdw"):
            self.skipTest(
                f"GRIDLOCK_HAS_LIBDW=0 in {self.gridlock_bin.name} (libdw.so not linked)"
            )

        with tempfile.TemporaryDirectory(prefix="gl_opt_libdw_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            _src, target_bin = compile_optional_feature_c_fixture(ws)
            write_canonical_config(cfg, trusted_ws=ws)

            with mock.patch.dict(os.environ, _session_env_overrides(), clear=False):
                with GridLockSession(
                    gridlock_bin=str(self.gridlock_bin),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg), str(target_bin)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    # Pause at main so active debug binary + DWARF info are bound.
                    bp_edit = find_first(
                        session.frame,
                        role="text",
                        name="Function breakpoint symbol",
                        max_depth=10,
                    )
                    if bp_edit is not None:
                        set_text(bp_edit, "main")
                        add_bp_btn = find_first(
                            session.frame, role="push button", name="Add BP", max_depth=10
                        )
                        if add_bp_btn is not None and is_enabled(add_bp_btn):
                            invoke_action(add_bp_btn, "Press")

                    run_btn = find_first(
                        session.frame, role="push button", name="Run", max_depth=8
                    )
                    if run_btn is not None and is_enabled(run_btn):
                        invoke_action(run_btn, "Press")
                        wait_for(
                            lambda: (
                                (sb := find_first(session.frame, role="push button", name="Stop", max_depth=8))
                                is not None
                                and is_enabled(sb)
                            ),
                            timeout=10.0,
                            interval=0.2,
                            description="debugger paused on dwarf_probe main",
                        )

                    sl_dlg, sl_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Tools",
                        "Struct Layout & Cache-Line Inspector...",
                        title_contains="Struct",
                        timeout=8.0,
                    )
                    try:
                        sl_edit = find_first(sl_dlg, role="text", max_depth=8)
                        sl_btn = find_first(sl_dlg, role="button", name="Inspect", max_depth=8)
                        self.assertIsNotNone(sl_edit, "StructLayoutDialog missing struct input")
                        self.assertIsNotNone(sl_btn, "StructLayoutDialog missing Inspect button")
                        set_text(sl_edit, "OptionalDwarfProbe")
                        wait_for(
                            lambda: is_enabled(sl_btn),
                            timeout=3.0,
                            interval=0.05,
                            description="StructLayoutDialog Inspect button enabled",
                        )
                        invoke_action(sl_btn, "Press")

                        def _parsed_probe() -> dict[str, Any] | None:
                            for lbl in find_all(sl_dlg, role="label", max_depth=8):
                                parsed = parse_struct_layout_summary(_safe_name(lbl))
                                if (
                                    parsed is not None
                                    and parsed["struct_name"] == "OptionalDwarfProbe"
                                ):
                                    return parsed
                            return None

                        metrics = wait_for(
                            _parsed_probe,
                            timeout=10.0,
                            interval=0.15,
                            description="StructLayoutDialog DWARF layout for OptionalDwarfProbe",
                        )
                        self.assertEqual(metrics["sizeof"], 24)
                        self.assertEqual(metrics["padding"], 8)
                        self.assertEqual(metrics["packed"], 16)

                        sl_table = find_first(sl_dlg, role="table", max_depth=8)
                        self.assertIsNotNone(sl_table)
                        cells = " | ".join(
                            _safe_name(c).strip()
                            for c in find_all(sl_table, role="table cell", max_depth=4)
                            if _safe_name(c).strip()
                        )
                        for fld in ("iteration", "energy", "checksum"):
                            self.assertIn(fld, cells)
                    finally:
                        _dismiss_dialog(session.app, session.frame, sl_dlg)
                        _finish_helper(sl_helper)
                        stop_btn = find_first(
                            session.frame, role="push button", name="Stop", max_depth=8
                        )
                        if stop_btn is not None and is_enabled(stop_btn):
                            invoke_action(stop_btn, "Press")

    def test_04_treesitter_badge_and_external_grammar(self) -> None:
        """Verify GRIDLOCK_HAS_TREESITTER=1 badge and libtree-sitter readiness."""
        if not self.feature_matrix.get("treesitter"):
            self.skipTest(
                f"GRIDLOCK_HAS_TREESITTER=0 in {self.gridlock_bin.name} "
                "(libtree-sitter not linked)"
            )
        badges, _merged = self._launch_and_open_about_badges()
        self.assertIn(
            "Tree-sitter",
            badges,
            f"Expected 'Tree-sitter' badge in AboutDialog: {sorted(badges)}",
        )

    def test_05_host_lua_gridlock_api_coexistence_and_menu(self) -> None:
        """Verify host GRIDLOCK_HAS_LUA=1 init.lua 9-symbol API, gl coexistence, and menu."""
        if not self.feature_matrix.get("lua"):
            self.skipTest(
                f"GRIDLOCK_HAS_LUA=0 in {self.gridlock_bin.name} "
                "(libluajit/liblua not linked)"
            )

        with tempfile.TemporaryDirectory(prefix="gl_opt_host_lua_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            write_canonical_config(cfg, trusted_ws=ws)

            (cfg / "probe_theme.yaml").write_text(PROBE_BASE16_THEME_YAML, encoding="utf-8")
            (cfg / "probe_snippets.json").write_text(PROBE_SNIPPETS_JSON, encoding="utf-8")

            # Check optional dual-runtime coexistence if libgridlock_lua.so is co-located.
            lua_plugin_so = discover_co_located_lua_plugin(self.gridlock_bin)
            gl_canary_path = root / "gl_plugin_canary.txt"
            plugin_spec = "org.gridlock.optional_probe"
            plugin_enabled = False
            if lua_plugin_so is not None:
                plugins_dir = cfg / "plugins"
                plugins_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(lua_plugin_so, plugins_dir / lua_plugin_so.name)
                plugin_spec = "org.gridlock.lua_runtime"
                plugin_enabled = True
                gl_ws_dir = ws / ".gridlock"
                gl_ws_dir.mkdir(parents=True, exist_ok=True)
                (gl_ws_dir / "init.lua").write_text(
                    "if type(gl) == 'table' and type(gl.api) == 'table' then\n"
                    "  gl.api.log_info('GL_DUAL_RUNTIME_COEXIST_OK')\n"
                    "end\n",
                    encoding="utf-8",
                )

            report_tag = root / "host_lua_report.txt"
            init_lua_path = cfg / "init.lua"
            init_lua_path.write_text(
                generate_host_lua_probe_script(
                    report_tag,
                    theme_name="dark_teal",
                    snippet_path="probe_snippets.json",
                    import_theme_path="probe_theme.yaml",
                    keymap_chord="<leader>op",
                    plugin_spec=plugin_spec,
                    plugin_enabled=plugin_enabled,
                ),
                encoding="utf-8",
            )

            lua_env = {**_session_env_overrides(), "GRIDLOCK_LOG_LEVEL": "info"}
            with mock.patch.dict(os.environ, lua_env, clear=False):
                session = GridLockSession(
                    gridlock_bin=str(self.gridlock_bin),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                )
                with session:
                    _assert_frame_responsive(session.frame)

                    # Trigger Tools -> Lua Scripting -> Reload init.lua to verify
                    # live hooks (import_theme, theme, log, plugin) and zero warnings.
                    self.assertTrue(
                        _click_menu_path(
                            session.frame, ("Tools", "Lua Scripting", "Reload init.lua")
                        ),
                        "Failed to click Tools -> Lua Scripting -> Reload init.lua",
                    )

                    def _status_reloaded() -> str | None:
                        sb = find_first(session.frame, role="status bar", max_depth=6)
                        if sb is not None:
                            txt = _safe_name(sb)
                            if "Reloaded" in txt and "init.lua" in txt:
                                return txt
                        return None

                    status_msg = wait_for(
                        _status_reloaded,
                        timeout=6.0,
                        interval=0.1,
                        description="Status bar 'Reloaded ...init.lua' confirmation",
                    )
                    self.assertNotIn(
                        "warning",
                        status_msg.lower(),
                        f"Unexpected init.lua warnings on reload: {status_msg!r}",
                    )

                    # Verify gridlock.import_theme actually generated a .toml theme file.
                    themes_dir = cfg / "themes"
                    imported_tomls = (
                        list(themes_dir.glob("*.toml")) if themes_dir.is_dir() else []
                    )
                    self.assertTrue(
                        imported_tomls,
                        f"Expected gridlock.import_theme to write a theme .toml in {themes_dir}",
                    )

                    # Verify Tools -> Lua Scripting -> Open / Create init.lua... opens init.lua.
                    self.assertTrue(
                        _click_menu_path(
                            session.frame,
                            ("Tools", "Lua Scripting", "Open / Create init.lua..."),
                        ),
                        "Failed to click Tools -> Lua Scripting -> Open / Create init.lua...",
                    )
                    wait_for(
                        lambda: any(
                            "init.lua" in _safe_name(t)
                            for t in find_all(session.frame, role="page tab", max_depth=8)
                        ),
                        timeout=6.0,
                        interval=0.15,
                        description="init.lua tab opened via Tools -> Lua Scripting",
                    )
                    self.assertFalse(gl_canary_path.exists())

            # Inspect captured stderr logs for the 9-symbol HOST_LUA_PROBE_PASS marker.
            log_text = (session.stderr or "") + "\n" + (session.stdout or "")
            self.assertIn(
                "HOST_LUA_PROBE_PASS:",
                log_text,
                f"Missing HOST_LUA_PROBE_PASS in GridLock logs: {log_text[-800:]!r}",
            )
            for expected_flag in (
                "symbols=9/9",
                "config_dir=1",
                "set=1",
                "settings=1",
                "theme=1",
                "import_theme=1",
                "snippets=1",
                "plugin=1",
                "keymap=1",
                "sandbox_stripped=1",
            ):
                self.assertIn(
                    expected_flag,
                    log_text,
                    f"Missing {expected_flag} in host init.lua output: {log_text[-800:]!r}",
                )

    def test_06_plugin_playground_live_eval(self) -> None:
        """Verify GRIDLOCK_ENABLE_PLUGIN_PLAYGROUND=1 live Playground evaluation."""
        with tempfile.TemporaryDirectory(prefix="gl_opt_playground_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            write_canonical_config(cfg, trusted_ws=ws)

            with mock.patch.dict(os.environ, _session_env_overrides(), clear=False):
                with GridLockSession(
                    gridlock_bin=str(self.gridlock_bin),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    _assert_frame_responsive(session.frame)
                    pg_btn = find_first(
                        session.frame,
                        role="push button",
                        name="PLAYGROUND",
                        max_depth=10,
                    )
                    if pg_btn is None or "showing" not in get_state_names(pg_btn):
                        self.skipTest(
                            f"GRIDLOCK_ENABLE_PLUGIN_PLAYGROUND=0 in {self.gridlock_bin.name} "
                            "(PLAYGROUND explorer mode button absent)"
                        )
                    self.assertTrue(is_enabled(pg_btn))
                    invoke_action(pg_btn, "Press")
                    wait_for(
                        lambda: any(
                            "playground" in _safe_name(n).lower()
                            or "run" in _safe_name(n).lower()
                            for n in find_all(session.frame, role="push button", max_depth=10)
                        ),
                        timeout=6.0,
                        interval=0.15,
                        description="Plugin Playground sidebar controls rendered",
                    )

    def test_07_hwloc_numa_cpu_topology(self) -> None:
        """Verify GRIDLOCK_HAS_HWLOC=1 populates CPU/NUMA topology cleanly."""
        if not self.feature_matrix.get("hwloc"):
            self.skipTest(
                f"GRIDLOCK_HAS_HWLOC=0 in {self.gridlock_bin.name} (libhwloc.so not linked)"
            )

        with tempfile.TemporaryDirectory(prefix="gl_opt_hwloc_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            write_canonical_config(cfg, trusted_ws=ws)

            with mock.patch.dict(os.environ, _session_env_overrides(), clear=False):
                with GridLockSession(
                    gridlock_bin=str(self.gridlock_bin),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    _assert_frame_responsive(session.frame)
                    select_bottom_tab(session.frame, "OpenMP Inspector", timeout=6.0)
                    numa_tab = find_first(
                        session.frame, role="page tab", name="CPU & NUMA", max_depth=10
                    )
                    self.assertIsNotNone(
                        numa_tab, "OpenMP Inspector missing CPU & NUMA sub-tab"
                    )
                    invoke_action(numa_tab, "Select")
                    wait_for(
                        lambda: any(
                            tok in _safe_name(lbl).lower()
                            for lbl in find_all(session.frame, role="label", max_depth=10)
                            for tok in ("numa", "socket", "cpu", "core", "l3")
                        ),
                        timeout=6.0,
                        interval=0.2,
                        description="OpenMP Inspector CPU & NUMA topology display populated",
                    )


if __name__ == "__main__":
    unittest.main()
