#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for pure-C99 Plugin ABI v2.1 host vtables,
libsparse_matrix_viz.so, and C++23 PluginInstaller.
"""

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

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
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
    _dismiss_dialogs,
    _finish_helper,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
)
from e2e.editor.test_gui_explorer_and_editor_safety import (  # noqa: E402
    _read_active_editor_buffer,
)
from e2e.editor.test_gui_search_everywhere import (  # noqa: E402
    _open_toolbar_search_everywhere,
)
from e2e.plugins.c99_plugin_abi_helpers import (  # noqa: E402, F401
    _c_escape,
    _find_gridlock_include_dir,
    _live_prereqs,
    _prepare_c17_target,
    _read_all_editor_texts,
    EXPECTED_DBG_NULL_SLOTS,
    EXPECTED_HOST_VTABLES,
    EXPECTED_LIFECYCLE_HOOKS,
    find_sparse_matrix_viz_so,
    format_c99_abi_report,
    parse_probe_log,
    write_c99_abi_v21_probe_source,
    write_single_file_cpp_plugin_source,
)
from e2e.plugins.test_gui_plugin_abi_and_lockfile import (  # noqa: E402
    _click_dialog_button,
    _collect_plugins_table_texts,
    _find_matching_so,
    _init_disposable_git_repo,
    _resolve_gridlock_root_from_bin,
    _select_preferences_plugins_page,
    run_verify_plugin_cli,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiC99PluginAbiV21Live(unittest.TestCase):
    """Live pyatspi E2E tests for pure-C99 ABI v2.1 host vtables,
    libsparse_matrix_viz.so, and C++23 PluginInstaller.
    """

    gridlock_bin: str = ""
    gridlock_root: Path = REPO_ROOT.parent / "Gridlock"
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
        cls.gridlock_root = _resolve_gridlock_root_from_bin(cls.gridlock_bin)
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(f"\n[c99_abi_v21] Coverage Summary:\n{format_c99_abi_report(cls._rows)}\n", flush=True)

    def test_01_c99_abi_v21_probe_all_callbacks_vtables_and_f023_tracking(self) -> None:
        """Compile strict pure-C99 ABI v2.1 probe, verify all 5 lifecycle hooks, 9
        host vtables, and F-023 audit.
        """
        cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("No C compiler (cc/gcc/clang) found for pure-C99 ABI v2.1 probe compilation")
        inc_dir = _find_gridlock_include_dir(self.gridlock_root)
        if inc_dir is None:
            self.skipTest(f"GridLock include/gridlock/plugin_api.h not found under {self.gridlock_root}")

        with tempfile.TemporaryDirectory(prefix="gl_c99_abi_v21_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            plugins_dir = cfg_dir / "plugins"
            ws_dir = root / "ws"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            target_bin = _prepare_c17_target(ws_dir)

            probe_log = root / "probe_events.log"
            src_path = write_c99_abi_v21_probe_source(root / "src", probe_log)
            so_path = plugins_dir / "libe2e_c99_abi_v21_probe.so"

            comp = subprocess.run(
                [
                    cc,
                    "-std=c99",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-shared",
                    "-fPIC",
                    "-fvisibility=hidden",
                    "-O0",
                    "-g",
                    f"-I{inc_dir}",
                    str(src_path),
                    "-o",
                    str(so_path),
                ],
                capture_output=True,
                text=True,
                shell=False,
                timeout=20,
                check=False,
            )
            self.assertEqual(
                comp.returncode,
                0,
                f"Pure-C99 (-std=c99 -Wall -Wextra -Werror) compilation failed:\n{comp.stderr}\n{comp.stdout}",
            )
            so_path.chmod(0o755)

            # Verify --verify-plugin CLI passes ABI v2.1 sandbox before GUI
            # launch.
            verify_cfg = root / "cfg_verify"
            verify_cfg.mkdir(parents=True, exist_ok=True)
            vcli = run_verify_plugin_cli(self.gridlock_bin, so_path, config_dir=verify_cfg)
            self.assertTrue(vcli["passed"], f"Expected --verify-plugin [PASS] for C99 ABI v2.1 probe: {vcli}")
            self.assertEqual(vcli["abi"], "2.1")
            probe_log.unlink(missing_ok=True)

            # Seed initial schema v1 config.toml with gridlock_slate theme.
            atomic_write_text(
                cfg_dir / "config.toml",
                'schema_version = 1\n\n[appearance]\ntheme = "gridlock_slate"\n',
            )

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir), str(target_bin)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _assert_frame_responsive(sess.frame)

                # 1. Wait for INIT + deferred core->defer_fn callback in probe
                # log.
                wait_for(
                    lambda: probe_log.is_file()
                    and "VTABLE|core_defer|fired=1" in probe_log.read_text(encoding="utf-8"),
                    timeout=6.0,
                    interval=0.1,
                    description="C99 probe INIT and core->defer_fn log markers",
                )

                # 2. Verify observable UI side effect: status bar segment
                # "C99-ABI-2.1" from ui->set_status_segment.
                wait_for(
                    lambda: any("C99-ABI-2.1" in t for t in _read_status_bar_texts(sess.frame)),
                    timeout=5.0,
                    interval=0.1,
                    description="plugin status segment 'C99-ABI-2.1' in status bar",
                )

                # 3. Trigger live theme change via config.toml hot-reload ->
                # fires on_theme_changed!
                atomic_write_text(
                    cfg_dir / "config.toml",
                    'schema_version = 1\n\n[appearance]\ntheme = "solarized_light"\n',
                )
                wait_for(
                    lambda: "LIFECYCLE|on_theme_changed|" in probe_log.read_text(encoding="utf-8"),
                    timeout=6.0,
                    interval=0.15,
                    description="LIFECYCLE|on_theme_changed callback after theme hot-reload",
                )

                # 4. Run target debug session -> fires launch_hook,
                # on_session_start, on_rank_stopped, focus_rank,
                # on_session_end!
                _add_function_breakpoint(sess.frame, "main")
                tb = find_first(sess.frame, role="tool bar", name="Main Toolbar", max_depth=3) or sess.frame
                run_btn = find_first(tb, role="button", name="Run", max_depth=4) or find_first(
                    tb, role="push button", name="Run", max_depth=4
                )
                self.assertIsNotNone(run_btn, "Toolbar 'Run' button not found")
                invoke_action(run_btn)
                wait_for(
                    lambda: "LIFECYCLE|on_rank_stopped|" in probe_log.read_text(encoding="utf-8"),
                    timeout=14.0,
                    interval=0.15,
                    description="LIFECYCLE|on_rank_stopped callback after launching c17_demo",
                )
                _stop_session_if_active(sess.frame)
                wait_for(
                    lambda: "LIFECYCLE|on_session_end" in probe_log.read_text(encoding="utf-8"),
                    timeout=8.0,
                    interval=0.15,
                    description="LIFECYCLE|on_session_end callback",
                )

                # 5. Trigger Reload / Recompile -> exercises live plugin unload -> fires LIFECYCLE|shutdown cleanly!
                dialog, helper = _select_preferences_plugins_page(sess)
                try:
                    reloaded = _click_dialog_button(dialog, r"Reload\s*/\s*Recompile")
                    self.assertTrue(reloaded, "Expected enabled 'Reload / Recompile' button")
                    wait_for(
                        lambda: "LIFECYCLE|shutdown" in probe_log.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.15,
                        description="LIFECYCLE|shutdown callback on plugin unload/reload",
                    )
                finally:
                    _dismiss_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(sess.frame)

            raw_log = probe_log.read_text(encoding="utf-8")
            parsed = parse_probe_log(raw_log)
            self.assertIn(
                parsed["api_version"],
                ("0x00020001", "0x00020002"),
                f"Unexpected host ABI version reported to C99 probe: {parsed['api_version']}",
            )
            self.assertEqual(
                parsed["missing_lifecycle"],
                [],
                f"Missing C99 lifecycle callbacks: {parsed['missing_lifecycle']}\nLOG:\n{raw_log}",
            )
            self.assertEqual(
                parsed["missing_vtables"],
                [],
                f"Missing host vtable probes: {parsed['missing_vtables']}\nLOG:\n{raw_log}",
            )
            self.assertTrue(parsed["cmd_invoked"], f"keymap->invoke_command did not fire callback:\n{raw_log}")
            self.assertTrue(parsed["defer_fired"], f"core->defer_fn did not fire callback:\n{raw_log}")
            self.assertTrue(parsed["launch_hook_fired"], f"dbg->register_launch_hook did not fire:\n{raw_log}")
            self.assertIsNotNone(parsed["focus_rank_rc"], f"dbg->focus_rank was not invoked:\n{raw_log}")

            # Verify representative return codes across key ABI v2.1 additions.
            self.assertEqual(parsed["vtables"]["marks_regs"].get("reg_val"), "e2e_c99_reg_value")
            self.assertEqual(parsed["vtables"]["diag"].get("file_diag_rc"), "0")
            self.assertEqual(parsed["vtables"]["ui"].get("status_rc"), "0")
            self.assertEqual(parsed["vtables"]["ui"].get("prof_ds_rc"), "0")
            self.assertEqual(parsed["vtables"]["ui"].get("prof_art_rc"), "0")
            self.assertEqual(parsed["vtables"]["mcp"].get("tool_rc"), "0")
            self.assertEqual(parsed["vtables"]["mcp"].get("res_rc"), "0")

            # F-019 fixed in GridLock a9335860: strictly assert all 5 dbg ABI
            # slots (read_memory, write_memory, query_type_info,
            # resolve_contiguous_range, register_variable_action) are non-null.
            null_cnt = parsed["dbg_null_slots"].get("null_count", "?")
            self.assertEqual(
                null_cnt,
                "0",
                f"F-019 regression: expected 0 null dbg ABI v2.1 slots, got {parsed['dbg_null_slots']}\nLOG:\n{raw_log}",
            )
            # F-023 explicit upstream tracking (recorded honestly).
            f023_summary = (
                f"buf_line0_rc={parsed['f023'].get('buf_line_zero_rc', '?')}, "
                f"buf_line1_rc={parsed['f023'].get('buf_line_one_rc', '?')}, "
                f"focus_tab_ignored={parsed['f023'].get('focus_tab_ignored', '?')}"
            )
            self._rows.extend(
                [
                    {
                        "check": "c99_abi_v21_compile_and_verify",
                        "details": "-std=c99 -Wall -Wextra -Werror + --verify-plugin [PASS] abi=2.1",
                        "status": "PASS",
                    },
                    {
                        "check": "c99_5_lifecycle_callbacks",
                        "details": "session_start, rank_stopped, session_end, theme_changed, shutdown",
                        "status": "PASS",
                    },
                    {
                        "check": "c99_9_host_vtables_and_v21",
                        "details": "core/buf/keymap/autocmd/dbg(lhook+focus)/ui(panel+canvas+status+prof)/marks/diag(file)/mcp",
                        "status": "PASS",
                    },
                    {
                        "check": "f019_dbg_abi_slots_non_null",
                        "details": f"null_dbg_slots={null_cnt}/5 (all 5 dbg ABI v2.1 slots populated)",
                        "status": "PASS",
                    },
                    {
                        "check": "f023_upstream_tracking",
                        "details": f023_summary,
                        "status": "TRACKED",
                    },
                ]
            )

    def test_02_sparse_matrix_viz_plugin_loads_and_opens_virtual_buffer(self) -> None:
        """Load built libsparse_matrix_viz.so, invoke its registered command, and
        verify virtual buffer opens.
        """
        sparse_so = find_sparse_matrix_viz_so(self.gridlock_root)
        if sparse_so is None:
            self.skipTest(f"libsparse_matrix_viz.so not built under {self.gridlock_root}")

        with tempfile.TemporaryDirectory(prefix="gl_sparse_viz_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            plugins_dir = cfg_dir / "plugins"
            ws_dir = root / "ws"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            shutil.copy2(sparse_so, plugins_dir / sparse_so.name)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _assert_frame_responsive(sess.frame)

                # 1. Confirm Loaded in Preferences -> Plugins.
                dialog, helper = _select_preferences_plugins_page(sess)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    joined = " | ".join(texts)
                    self.assertIn("Loaded", [t.strip() for t in texts], f"Expected Loaded status: {texts[:30]}")
                    self.assertTrue(
                        re.search(r"Sparse\s+Matrix", joined, re.IGNORECASE),
                        f"Expected Sparse Matrix plugin entry in table: {texts[:30]}",
                    )
                finally:
                    _dismiss_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)

                # 2. Invoke 'Matrix Viz: Open Sparse Matrix Summary' via Tools
                # -> Plugins submenu or Search Everywhere.
                invoked_cmd = False
                mb = find_first(sess.frame, role="menu bar", max_depth=3)
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2) if mb else None
                plugins_sub = (
                    find_first(tools_menu, role="menu", name="Plugins", max_depth=3)
                    or find_first(tools_menu, role="menu item", name="Plugins", max_depth=3)
                    if tools_menu
                    else None
                )
                if plugins_sub is not None:
                    viz_act = find_first(
                        plugins_sub,
                        role="menu item",
                        name_regex=r"Open Sparse Matrix Summary|Sparse Matrix Summary|Matrix Viz",
                        max_depth=5,
                    )
                    if viz_act is not None and is_enabled(viz_act):
                        invoke_action(viz_act)
                        invoked_cmd = True

                if not invoked_cmd:
                    wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                    dlg, search_edit, _plist, _esc = _open_toolbar_search_everywhere(sess, wid)
                    search_edit.queryEditableText().setTextContents(">Matrix Viz: Open Sparse Matrix Summary")
                    time.sleep(0.35)
                    xdotool = shutil.which("xdotool")
                    if xdotool:
                        subprocess.run([xdotool, "key", "Return"], shell=False, check=False, timeout=4.0)
                    else:
                        item = find_first(dlg, role="list item", name_regex=r"Matrix Viz", max_depth=8)
                        self.assertIsNotNone(item, "Search Everywhere missing 'Matrix Viz: Open Sparse Matrix Summary'")
                        invoke_action(item)
                    time.sleep(0.35)

                # 3. Verify virtual buffer tab & content rendered in editor.
                wait_for(
                    lambda: (
                        find_first(sess.frame, role="page tab", name_regex=r"Sparse Matrix Summary", max_depth=10)
                        is not None
                    ),
                    timeout=6.0,
                    interval=0.15,
                    description="'Sparse Matrix Summary' virtual buffer tab opened by libsparse_matrix_viz.so",
                )
                wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                if wid:
                    editor_text = _read_active_editor_buffer(sess, wid, "Sparse Matrix Summary")
                else:
                    editor_text = _read_all_editor_texts(sess.frame)
                self.assertIn(
                    "GridLock Sparse Matrix Visualizer Summary",
                    editor_text,
                    f"Expected Sparse Matrix virtual buffer body text, got: {editor_text[:300]}",
                )
                _assert_frame_responsive(sess.frame)

        self._rows.append(
            {
                "check": "libsparse_matrix_viz_virtual_buf",
                "details": f"loaded {sparse_so.name}, ran command -> opened Sparse Matrix Summary buffer",
                "status": "PASS",
            }
        )

    def test_03_single_file_cpp23_plugin_compile_via_plugin_installer(self) -> None:
        """Compile and install a disposable single-file .cpp ABI v2.1 plugin via
        PluginInstaller (file:// repo).
        """
        cxx = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
        if not cxx:
            self.skipTest("No C++ compiler (c++/g++/clang++) found for single-file .cpp PluginInstaller test")
        inc_dir = _find_gridlock_include_dir(self.gridlock_root)
        if inc_dir is None:
            self.skipTest(f"GridLock include/gridlock/plugin_api.h not found under {self.gridlock_root}")

        prev_inc = os.environ.get("GRIDLOCK_INCLUDE_DIR")
        os.environ["GRIDLOCK_INCLUDE_DIR"] = str(inc_dir)
        try:
            with tempfile.TemporaryDirectory(prefix="gl_cpp23_inst_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws"
                repo_dir = root / "e2e_cpp_plug"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

                sentinel = root / "cpp23_single_loaded.sentinel"
                _init_disposable_git_repo(repo_dir)
                write_single_file_cpp_plugin_source(repo_dir, sentinel)
                git_env = dict(os.environ)
                git_env["GIT_PAGER"] = "cat"
                for cmd in (
                    ["git", "add", "e2e_cpp23_single.cpp"],
                    ["git", "commit", "-q", "-m", "add single-file cpp23 plugin"],
                    ["git", "branch", "-M", "main"],
                ):
                    subprocess.run(cmd, cwd=str(repo_dir), env=git_env, check=True, shell=False, timeout=15)

                repo_url = f"file://{repo_dir.resolve()}"
                atomic_write_text(
                    cfg_dir / "plugins.toml",
                    "# E2E single-file C++23 plugin manifest\n\n"
                    "[[plugins]]\n"
                    f'repo = "{repo_url}"\n'
                    'ref = "main"\n'
                    'build = "auto"\n'
                    "enabled = true\n",
                )

                # Phase A: Open Preferences -> Plugins -> Install from Git ->
                # Sync plugins.toml to compile & install .so.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _assert_frame_responsive(sess.frame)
                    dialog, helper = _select_preferences_plugins_page(sess)
                    try:
                        install_tab = find_first(dialog, role="page tab", name="Install from Git", max_depth=14)
                        self.assertIsNotNone(install_tab, "Missing 'Install from Git' tab in Plugins page")
                        invoke_action(install_tab)
                        time.sleep(0.25)

                        synced = _click_dialog_button(dialog, r"^Sync\s+plugins\.toml$")
                        self.assertTrue(synced, "Missing/disabled 'Sync plugins.toml' button")

                        installed_so = cfg_dir / "plugins" / "libe2e_cpp_plug.so"
                        wait_for(
                            lambda: installed_so.is_file() and (cfg_dir / "plugins-lock.toml").is_file(),
                            timeout=25.0,
                            interval=0.25,
                            description="PluginInstaller single-file C++23 compile & install of libe2e_cpp_plug.so",
                        )
                    finally:
                        _dismiss_dialogs(sess.app, sess.frame)
                        _finish_helper(helper)

                # Phase B: Relaunch to verify the freshly compiled C++23 .so
                # loads cleanly and writes sentinel.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    wait_for(
                        lambda: sentinel.is_file(),
                        timeout=6.0,
                        interval=0.1,
                        description="PluginInstaller-compiled C++23 plugin loaded and wrote sentinel",
                    )
                    self.assertIn("cpp23_single_file_loaded", sentinel.read_text(encoding="utf-8"))
                    dialog, helper = _select_preferences_plugins_page(sess)
                    try:
                        texts = _collect_plugins_table_texts(dialog)
                        self.assertIn("Loaded", [t.strip() for t in texts])
                        self.assertTrue(
                            any("E2E C++23 Single-File Plugin" in t for t in texts),
                            f"Expected E2E C++23 Single-File Plugin row, got: {texts[:30]}",
                        )
                    finally:
                        _dismiss_dialogs(sess.app, sess.frame)
                        _finish_helper(helper)
                    _assert_frame_responsive(sess.frame)

            self._rows.append(
                {
                    "check": "plugin_installer_single_cpp23",
                    "details": "file:// repo compiled -std=c++23 -> verified, locked & Loaded",
                    "status": "PASS",
                }
            )
        finally:
            if prev_inc is None:
                os.environ.pop("GRIDLOCK_INCLUDE_DIR", None)
            else:
                os.environ["GRIDLOCK_INCLUDE_DIR"] = prev_inc


if __name__ == "__main__":
    unittest.main()
