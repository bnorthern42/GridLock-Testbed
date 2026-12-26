#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for GridLock's Lua plugin runtime (libgridlock_lua.so):
14 gl.* namespaces (103 APIs), mpi_workflow_lua example, 4 init discovery locations,
offline require(), and lua.reload_init cleanup with zero duplicate menus or commands."""

from __future__ import annotations

import hashlib
import json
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

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    _read_status_bar_texts,
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
)
from e2e.editor.test_gui_search_everywhere import (  # noqa: E402
    _open_toolbar_search_everywhere,
)
from e2e.plugins.lua_gl_api_helpers import (  # noqa: E402, F401
    _count_menu_items_matching,
    _count_search_everywhere_command_hits,
    _invoke_reload_lua_configuration,
    _live_prereqs,
    _lua_escape,
    find_mpi_workflow_example,
    format_lua_gl_report,
    generate_gl_probe_script,
    LUA_GL_NAMESPACES,
    parse_gl_probe_report,
)
from e2e.plugins.test_gui_plugin_abi_and_lockfile import (  # noqa: E402
    _find_matching_so,
    _resolve_gridlock_root_from_bin,
    discover_native_plugins,
    run_verify_plugin_cli,
)
from e2e.plugins.test_gui_workspace_trust import (  # noqa: E402
    write_trust_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiLuaGlApiLive(unittest.TestCase):
    """Live pyatspi E2E tests for libgridlock_lua.so across all 14 gl.*
    namespaces, discovery, require(), and reload.
    """

    gridlock_bin: str = ""
    gridlock_root: Path = REPO_ROOT.parent / "Gridlock"
    lua_so: Path | None = None
    _prev_qpa: str | None = None
    _last_table: str = ""

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
        env_raw = os.environ.get("GRIDLOCK_BIN", "").strip()
        raw_bin = Path(env_raw) if env_raw else Path(cls.gridlock_bin)
        if not raw_bin.is_absolute():
            raw_bin = Path.cwd() / raw_bin
        # Preserve symlinked build directory name (e.g. bazel-bin vs
        # build-cmake) for source root discovery.
        if raw_bin.parent.name in ("bazel-bin", "build-cmake", "build"):
            cls.gridlock_root = raw_bin.parent.parent.resolve()
            same_tree_dir = raw_bin.parent
        else:
            sibling = (REPO_ROOT.parent / "Gridlock").resolve()
            cls.gridlock_root = sibling if sibling.is_dir() else _resolve_gridlock_root_from_bin(cls.gridlock_bin)
            same_tree_dir = None

        candidates: list[Path] = []
        # 1. Exact co-built .so sitting alongside the resolved binary (handles
        # Bazel execroot bin/).
        co_built = Path(cls.gridlock_bin).parent / "libgridlock_lua.so"
        if co_built.is_file():
            candidates.append(co_built.resolve())
        # 2. Same build tree directory (handles
        # build-cmake/plugins/gridlock_lua/libgridlock_lua.so).
        if same_tree_dir is not None and same_tree_dir.is_dir():
            hit = _find_matching_so([same_tree_dir], ("libgridlock_lua.so",))
            if hit is not None and hit not in candidates:
                candidates.append(hit)
        # 3. General discovery across bazel-bin, build-cmake, build.
        default_hit = discover_native_plugins(cls.gridlock_root).get("libgridlock_lua.so")
        if default_hit is not None and default_hit not in candidates:
            candidates.append(default_hit)
        for sub in ("bazel-bin", "build-cmake", "build"):
            sub_dir = cls.gridlock_root / sub
            if sub_dir.is_dir():
                hit = _find_matching_so([sub_dir], ("libgridlock_lua.so",))
                if hit is not None and hit not in candidates:
                    candidates.append(hit)

        cls.lua_so = None
        for cand in candidates:
            v = run_verify_plugin_cli(cls.gridlock_bin, cand)
            if v.get("passed"):
                cls.lua_so = cand
                break
        if cls.lua_so is None and candidates:
            cls.lua_so = candidates[0]
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._last_table = ""

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._last_table:
            print(f"\n[lua_gl_api] 14-Namespace Summary:\n{cls._last_table}\n", flush=True)

    def _require_lua_so(self) -> Path:
        if self.lua_so is None or not self.lua_so.is_file():
            self.skipTest(f"libgridlock_lua.so not built under {self.gridlock_root}")
        return self.lua_so

    def test_01_all_14_gl_namespaces_and_mpi_workflow_example(self) -> None:
        """Exercise all 14 gl.* namespaces (103 APIs) and load
        mpi_workflow_lua/init.lua cleanly.
        """
        lua_so = self._require_lua_so()
        mpi_example = find_mpi_workflow_example(self.gridlock_root)

        with tempfile.TemporaryDirectory(prefix="gl_lua_14ns_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            plugins_dir = cfg_dir / "plugins"
            ws_dir = root / "ws"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            dst_so = plugins_dir / lua_so.name
            shutil.copy2(lua_so, dst_so)
            dst_so.chmod(0o755)
            if mpi_example is not None:
                ex_dir = plugins_dir / "mpi_workflow_lua"
                ex_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(mpi_example, ex_dir / "init.lua")

            report_path = root / "gl_probe_report.json"
            defer_sentinel = root / "gl_defer.sentinel"
            generate_gl_probe_script(cfg_dir, report_path, defer_sentinel_path=defer_sentinel)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _assert_frame_responsive(sess.frame)

                wait_for(
                    lambda: report_path.is_file() and report_path.stat().st_size > 20,
                    timeout=8.0,
                    interval=0.1,
                    description="Lua 14-namespace probe JSON report written",
                )
                wait_for(
                    lambda: defer_sentinel.is_file()
                    and "defer_fired=1" in defer_sentinel.read_text(encoding="utf-8"),
                    timeout=6.0,
                    interval=0.1,
                    description="gl.api.defer callback fired",
                )
                wait_for(
                    lambda: any("LUA-GL-14" in t for t in _read_status_bar_texts(sess.frame)),
                    timeout=6.0,
                    interval=0.1,
                    description="gl.ui.set_status_segment 'LUA-GL-14' visible in status bar",
                )

                if mpi_example is not None:
                    wait_for(
                        lambda: any("MPI Lua:" in t for t in _read_status_bar_texts(sess.frame)),
                        timeout=6.0,
                        interval=0.1,
                        description="mpi_workflow_lua status segment 'MPI Lua:' visible in status bar",
                    )
                    self.assertIsNotNone(
                        find_first(sess.frame, role="page tab", name_regex=r"MPI Overview", max_depth=10),
                        "Expected 'MPI Overview' virtual buffer tab from mpi_workflow_lua/init.lua",
                    )
                _assert_frame_responsive(sess.frame)

            parsed = parse_gl_probe_report(report_path)
            self.__class__._last_table = format_lua_gl_report(parsed)
            self.assertEqual(parsed["missing_namespaces"], [], f"Missing gl.* namespaces:\n{self.__class__._last_table}")
            self.assertEqual(parsed["missing_apis"], [], f"Missing gl.* APIs:\n{self.__class__._last_table}")
            self.assertEqual(parsed["failing_namespaces"], [], f"Failing gl.* probes:\n{self.__class__._last_table}")
            self.assertTrue(parsed["aliases"]["core"], "gl.core alias missing")
            self.assertTrue(parsed["aliases"]["mpi"], "gl.mpi alias missing")
            self.assertTrue(parsed["aliases"]["ui_panes"], "gl.ui.panes alias missing")
            self.assertTrue(parsed["all_passed"], f"Lua gl.* probe failed:\n{self.__class__._last_table}")

    def test_02_four_init_discovery_locations_and_lua_require(self) -> None:
        """Verify all 4 init script discovery locations and offline
        <config_dir>/lua/?.lua require().
        """
        lua_so = self._require_lua_so()

        with tempfile.TemporaryDirectory(prefix="gl_lua_4locs_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            plugins_dir = cfg_dir / "plugins"
            ws_dir = root / "ws"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            dst_so = plugins_dir / lua_so.name
            shutil.copy2(lua_so, dst_so)
            dst_so.chmod(0o755)

            discovery_log = root / "discovery.log"
            esc_log = _lua_escape(str(discovery_log.resolve()))

            # Offline <config_dir>/lua/?.lua module
            atomic_write_text(
                cfg_dir / "lua" / "e2e_cfg_mod.lua",
                'return { answer = 42, origin = "cfg_lua_dir" }\n',
            )
            # Plugin-local <config_dir>/plugins/<slug>/lua/?.lua module
            atomic_write_text(
                plugins_dir / "e2e_user_plug" / "lua" / "e2e_plug_mod.lua",
                'return { tag = "user_plug_mod_ok" }\n',
            )

            # Location 1: <config_dir>/init.lua
            atomic_write_text(
                cfg_dir / "init.lua",
                f'local m = require("e2e_cfg_mod")\n'
                f'local f = assert(io.open("{esc_log}", "a"))\n'
                f'f:write("LOC1_USER_INIT|answer=" .. tostring(m.answer) .. "|origin=" .. tostring(m.origin) .. "\\n")\n'
                f'f:close()\n',
            )
            # Location 2: <config_dir>/plugins/<slug>/init.lua
            atomic_write_text(
                plugins_dir / "e2e_user_plug" / "init.lua",
                f'local pm = require("e2e_plug_mod")\n'
                f'local f = assert(io.open("{esc_log}", "a"))\n'
                f'f:write("LOC2_USER_PLUGIN|tag=" .. tostring(pm.tag) .. "\\n")\n'
                f'f:close()\n',
            )
            # Location 3: <workspace>/.gridlock/init.lua
            ws_init_path = atomic_write_text(
                ws_dir / ".gridlock" / "init.lua",
                f'local f = assert(io.open("{esc_log}", "a"))\n'
                f'f:write("LOC3_WS_INIT|trusted=" .. tostring(gl.api.is_workspace_trusted()) .. "\\n")\n'
                f'f:close()\n',
            )
            # Location 4: <workspace>/.gridlock/plugins/<slug>/init.lua
            ws_plug_path = atomic_write_text(
                ws_dir / ".gridlock" / "plugins" / "e2e_ws_plug" / "init.lua",
                f'local f = assert(io.open("{esc_log}", "a"))\n'
                f'f:write("LOC4_WS_PLUGIN|trusted=" .. tostring(gl.api.is_workspace_trusted()) .. "\\n")\n'
                f'f:close()\n',
            )

            # Pin SHA-256 hashes of workspace Lua scripts per
            # cbIsWorkspaceTrusted security policy.
            write_trust_config(
                cfg_dir,
                trusted_workspaces=[ws_dir.resolve()],
                trusted_binaries={
                    ws_init_path.resolve(): hashlib.sha256(ws_init_path.read_bytes()).hexdigest(),
                    ws_plug_path.resolve(): hashlib.sha256(ws_plug_path.read_bytes()).hexdigest(),
                },
            )

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=16.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _assert_frame_responsive(sess.frame)
                wait_for(
                    lambda: discovery_log.is_file()
                    and all(
                        tok in discovery_log.read_text(encoding="utf-8")
                        for tok in (
                            "LOC1_USER_INIT|answer=42|origin=cfg_lua_dir",
                            "LOC2_USER_PLUGIN|tag=user_plug_mod_ok",
                            "LOC3_WS_INIT|trusted=true",
                            "LOC4_WS_PLUGIN|trusted=true",
                        )
                    ),
                    timeout=8.0,
                    interval=0.1,
                    description="all 4 Lua init script discovery locations and offline require() executed",
                )

    def test_03_reload_lua_configuration_cleanup_no_duplicates(self) -> None:
        """Invoke lua.reload_init ('Reload Lua Configuration') repeatedly and
        assert zero duplicate menus or commands.
        """
        lua_so = self._require_lua_so()

        with tempfile.TemporaryDirectory(prefix="gl_lua_reload_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            plugins_dir = cfg_dir / "plugins"
            ws_dir = root / "ws"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            dst_so = plugins_dir / lua_so.name
            shutil.copy2(lua_so, dst_so)
            dst_so.chmod(0o755)

            tick_log = root / "reload_ticks.log"
            esc_tick = _lua_escape(str(tick_log.resolve()))
            atomic_write_text(
                cfg_dir / "init.lua",
                f'local f = assert(io.open("{esc_tick}", "a"))\n'
                f'f:write("TICK\\n")\n'
                f'f:close()\n'
                f'gl.keymap.register_command("e2e.lua.reload_cmd", "E2E Lua Reload Command", function() end, "Reload test")\n'
                f'gl.ui.add_menu_item("Tools/E2E Reload Group", "E2E Lua Reload Menu Action", function() end, {{ id = "e2e.lua.reload_menu_act" }})\n'
                f'gl.ui.set_status_segment("e2e.lua.reload_seg", "LUA-RELOAD-SEG", {{ color = "accent" }})\n',
            )

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=16.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _assert_frame_responsive(sess.frame)

                def _tick_count() -> int:
                    if not tick_log.is_file():
                        return 0
                    return len([ln for ln in tick_log.read_text(encoding="utf-8").splitlines() if ln.strip() == "TICK"])

                wait_for(lambda: _tick_count() == 1, timeout=6.0, interval=0.1, description="initial Lua load tick #1")
                wait_for(
                    lambda: _count_menu_items_matching(sess.frame, "E2E Lua Reload Menu Action") == 1,
                    timeout=6.0,
                    interval=0.15,
                    description="initial E2E Lua Reload Menu Action count == 1",
                )
                self.assertEqual(
                    _count_menu_items_matching(sess.frame, "E2E Lua Reload Command"),
                    1,
                    "Expected exactly 1 initial 'E2E Lua Reload Command' menu item",
                )
                initial_cmd_hits = _count_search_everywhere_command_hits(
                    sess, ">E2E Lua Reload Command", "E2E Lua Reload Command"
                )
                self.assertGreaterEqual(initial_cmd_hits, 1, f"Expected >= 1 initial command hit, got {initial_cmd_hits}")

                # Reload twice via lua.reload_init ('Reload Lua Configuration').
                for expected_ticks in (2, 3):
                    _invoke_reload_lua_configuration(sess)
                    wait_for(
                        lambda target=expected_ticks: _tick_count() >= target,
                        timeout=6.0,
                        interval=0.1,
                        description=f"Lua reload tick #{expected_ticks}",
                    )
                    time.sleep(0.3)

                self.assertEqual(_tick_count(), 3, f"Expected exactly 3 init.lua runs (1 initial + 2 reloads), got {_tick_count()}")
                menu_count = _count_menu_items_matching(sess.frame, "E2E Lua Reload Menu Action")
                self.assertEqual(menu_count, 1, f"Duplicate menu items after lua.reload_init: count={menu_count}")
                cmd_menu_count = _count_menu_items_matching(sess.frame, "E2E Lua Reload Command")
                self.assertEqual(cmd_menu_count, 1, f"Duplicate command menu items after lua.reload_init: count={cmd_menu_count}")
                cmd_count = _count_search_everywhere_command_hits(
                    sess, ">E2E Lua Reload Command", "E2E Lua Reload Command"
                )
                self.assertEqual(
                    cmd_count,
                    initial_cmd_hits,
                    f"Duplicate commands in palette after lua.reload_init: before={initial_cmd_hits} after={cmd_count}",
                )
                seg_count = sum(1 for t in _read_status_bar_texts(sess.frame) if "LUA-RELOAD-SEG" in t)
                self.assertEqual(seg_count, 1, f"Duplicate status segments after lua.reload_init: count={seg_count}")
                _assert_frame_responsive(sess.frame)


if __name__ == "__main__":
    unittest.main()
