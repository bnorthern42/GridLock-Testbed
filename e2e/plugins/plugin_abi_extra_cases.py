"""Additional live test case mixin for
e2e/plugins/test_gui_plugin_abi_and_lockfile.py.
"""

from __future__ import annotations

import hashlib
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

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
)
from e2e.plugins.plugin_abi_fixtures import (  # noqa: E402
    _compile_ctor_sentinel_probe,
    _compile_gnu_unique_probe_so,
    _copy_plugin_so,
    _find_gridlock_include_dir,
    create_local_c99_git_plugin_repo,
    format_plugin_abi_report,
    parse_lockfile_entries,
    tamper_lockfile_sha256,
    verify_lockfile_entry,
    write_raw_lua_plugin_fixture,
)
from e2e.plugins.plugin_abi_ui_helpers import (  # noqa: E402
    _click_dialog_button,
    _collect_plugins_table_texts,
    _install_from_git_tab_via_ui,
    _select_preferences_plugins_page,
    _toggle_plugin_global_checkbox_via_ui,
)
from e2e.pyatspi_smoke import _safe_node_name, _safe_node_role  # noqa: E402


class PluginAbiExtraCasesMixin:
    """Additional live test cases mixed into PluginAbiAndLockfileLiveTests."""

    def test_05_world_writable_and_symlink_plugin_rejection(self) -> None:
        """Verify chmod 0777 plugin files/dirs and escaping symlinks are rejected
        before dlopen, while clean 0755 loads.
        """
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_plug_fs_sec_") as td:
            root = Path(td)
            ws_dir = root / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            # Sub-case A: Positive control (0755 dir + 0755 valid ABI v2.1
            # probe MUST load and fire ctor).
            cfg_ok = root / "cfg_ok"
            plug_ok = cfg_ok / "plugins"
            plug_ok.mkdir(parents=True, exist_ok=True)
            plug_ok.chmod(0o755)
            sent_ok = root / "ctor_ok.sentinel"
            _compile_ctor_sentinel_probe(
                plug_ok / "libclean_v21.so",
                sent_ok,
                "org.gridlock.e2e_clean_v21",
                "E2E Clean Security Probe",
            )
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_ok)],
                timeout=15.0,
            ) as session:
                wait_for(
                    lambda: sent_ok.is_file(),
                    timeout=5.0,
                    interval=0.1,
                    description="clean 0755 ABI v2.1 plugin loaded and executed constructor",
                )
                _assert_frame_responsive(session.frame)
            rows.append({"check": "clean_0755_control", "details": "0755 valid v2.1 loaded cleanly", "status": "PASS"})

            # Sub-case B: World-writable plugin binary (chmod 0777 on .so
            # inside 0755 plugin dir).
            cfg_ww_file = root / "cfg_ww_file"
            plug_ww_file = cfg_ww_file / "plugins"
            plug_ww_file.mkdir(parents=True, exist_ok=True)
            plug_ww_file.chmod(0o755)
            sent_ww_file = root / "ctor_ww_file.sentinel"
            ww_so = _compile_ctor_sentinel_probe(
                plug_ww_file / "libww_file.so",
                sent_ww_file,
                "org.gridlock.e2e_ww_file",
                "E2E World Writable File",
            )
            os.chmod(ww_so, 0o777)
            try:
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_ww_file)],
                    timeout=15.0,
                ) as session:
                    time.sleep(0.6)
                    _assert_frame_responsive(session.frame)
                    self.assertFalse(
                        sent_ww_file.exists(),
                        "SECURITY VIOLATION: world-writable (0777) plugin .so was dlopen'd!",
                    )
                    dialog, helper = _select_preferences_plugins_page(session)
                    try:
                        texts = _collect_plugins_table_texts(dialog)
                        joined = " | ".join(texts)
                        self.assertNotIn(
                            "Loaded",
                            [t.strip() for t in texts],
                            f"World-writable plugin binary must not report 'Loaded': {texts[:30]}",
                        )
                        self.assertTrue(
                            re.search(r"ABI\s+Rejected|Rejected", joined, re.IGNORECASE),
                            f"Expected rejection status for world-writable binary, got: {texts[:30]}",
                        )
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(helper)
            finally:
                os.chmod(ww_so, 0o755)
            rows.append(
                {
                    "check": "reject_chmod_0777_file",
                    "details": "0777 .so rejected before dlopen; 0 sentinel",
                    "status": "PASS",
                }
            )

            # Sub-case C: World-writable plugin directory (chmod 0777 on
            # plugins/ holding 0755 .so).
            cfg_ww_dir = root / "cfg_ww_dir"
            plug_ww_dir = cfg_ww_dir / "plugins"
            plug_ww_dir.mkdir(parents=True, exist_ok=True)
            sent_ww_dir = root / "ctor_ww_dir.sentinel"
            _compile_ctor_sentinel_probe(
                plug_ww_dir / "libww_dir.so",
                sent_ww_dir,
                "org.gridlock.e2e_ww_dir",
                "E2E World Writable Dir",
            )
            os.chmod(plug_ww_dir, 0o777)
            try:
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_ww_dir)],
                    timeout=15.0,
                ) as session:
                    time.sleep(0.6)
                    _assert_frame_responsive(session.frame)
                    self.assertFalse(
                        sent_ww_dir.exists(),
                        "SECURITY VIOLATION: plugin inside world-writable (0777) directory was dlopen'd!",
                    )
                    dialog, helper = _select_preferences_plugins_page(session)
                    try:
                        texts = _collect_plugins_table_texts(dialog)
                        self.assertNotIn(
                            "Loaded",
                            [t.strip() for t in texts],
                            f"Plugin inside 0777 directory must not report 'Loaded': {texts[:30]}",
                        )
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(helper)
            finally:
                os.chmod(plug_ww_dir, 0o755)
            rows.append(
                {
                    "check": "reject_chmod_0777_dir",
                    "details": "0777 plugins/ skipped before dlopen; 0 sentinel",
                    "status": "PASS",
                }
            )

            # Sub-case D: Symlink escape outside plugin root (strictly inside
            # TemporaryDirectory).
            cfg_sym = root / "cfg_sym"
            plug_sym = cfg_sym / "plugins"
            plug_sym.mkdir(parents=True, exist_ok=True)
            plug_sym.chmod(0o755)
            outside_dir = root / "outside_plugin_root"
            outside_dir.mkdir(parents=True, exist_ok=True)
            outside_dir.chmod(0o755)
            sent_sym = root / "ctor_sym.sentinel"
            outside_so = _compile_ctor_sentinel_probe(
                outside_dir / "liboutside_escape.so",
                sent_sym,
                "org.gridlock.e2e_sym_escape",
                "E2E Symlink Escape",
            )
            escape_link = plug_sym / "libescape_link.so"
            escape_link.symlink_to(outside_so)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_sym)],
                timeout=15.0,
            ) as session:
                time.sleep(0.6)
                _assert_frame_responsive(session.frame)
                self.assertFalse(
                    sent_sym.exists(),
                    "SECURITY VIOLATION: symlink escaping plugin directory was dlopen'd!",
                )
                dialog, helper = _select_preferences_plugins_page(session)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    joined = " | ".join(texts)
                    self.assertNotIn(
                        "Loaded",
                        [t.strip() for t in texts],
                        f"Escaping symlink plugin must not report 'Loaded': {texts[:30]}",
                    )
                    self.assertTrue(
                        re.search(r"ABI\s+Rejected|Rejected", joined, re.IGNORECASE),
                        f"Expected rejection status for escaping symlink, got: {texts[:30]}",
                    )
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)
            rows.append(
                {
                    "check": "reject_symlink_escape",
                    "details": "escaping symlink rejected before dlopen; 0 sentinel",
                    "status": "PASS",
                }
            )
            print("\n" + format_plugin_abi_report(rows))

    def test_06_installer_raw_lua_and_git_c99_lockfile_hot_reload_and_gnu_unique(self) -> None:
        """Install raw .lua and local file:// Git C99 plugins via
        PluginSettingsPage, verify lockfile, hot-reload shutdown, and
        STB_GNU_UNIQUE banner.
        """
        inc_dir = _find_gridlock_include_dir(self.gridlock_root)
        if inc_dir is None:
            self.skipTest(f"GridLock include/gridlock/plugin_api.h not found under {self.gridlock_root}")
        if not (shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")):
            self.skipTest("No C compiler (cc/gcc/clang) found for PluginInstaller C99 build")

        prev_inc = os.environ.get("GRIDLOCK_INCLUDE_DIR")
        os.environ["GRIDLOCK_INCLUDE_DIR"] = str(inc_dir)
        rows: list[dict[str, Any]] = []
        try:
            with tempfile.TemporaryDirectory(prefix="gl_plug_inst_t021_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

                raw_lua_src = write_raw_lua_plugin_fixture(root / "raw_src", filename="e2e_raw_plug.lua")
                c99_log = root / "c99_git_lifecycle.log"
                c99_repo = root / "e2e_git_c99_plug"
                create_local_c99_git_plugin_repo(c99_repo, c99_log)

                manifest_path = cfg_dir / "plugins.toml"
                lockfile_path = cfg_dir / "plugins-lock.toml"
                installed_lua = cfg_dir / "plugins" / "e2e_raw_plug" / "init.lua"
                installed_c99 = cfg_dir / "plugins" / "libe2e_git_c99_plug.so"

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                ) as session:
                    initial_pid = session.pid
                    _assert_frame_responsive(session.frame)

                    dialog, helper = _select_preferences_plugins_page(session)
                    try:
                        # 1. Install local file:// Git C99 plugin via
                        # PluginSettingsPage -> Install from Git.
                        _install_from_git_tab_via_ui(dialog, f"file://{c99_repo.resolve()}", git_ref="main")
                        wait_for(
                            lambda: installed_c99.is_file()
                            and any(
                                e.get("binary_name") == installed_c99.name
                                for e in parse_lockfile_entries(lockfile_path)
                            ),
                            timeout=25.0,
                            interval=0.25,
                            description="PluginSettingsPage file:// Git C99 compile + plugins-lock.toml entry",
                        )
                        c99_sha = hashlib.sha256(installed_c99.read_bytes()).hexdigest().lower()
                        lock_entries = parse_lockfile_entries(lockfile_path)
                        c99_lock = next(
                            (e for e in lock_entries if e.get("binary_name") == installed_c99.name),
                            None,
                        )
                        self.assertIsNotNone(c99_lock, f"Missing C99 entry in plugins-lock.toml: {lock_entries}")
                        assert c99_lock is not None
                        self.assertEqual(c99_lock.get("binary_sha256"), c99_sha)
                        self.assertTrue(
                            verify_lockfile_entry(manifest_path, f"file://{c99_repo.resolve()}", True),
                            f"Expected C99 git repo recorded in {manifest_path}",
                        )
                        rows.append(
                            {
                                "check": "install_git_c99_via_ui",
                                "details": f"libe2e_git_c99_plug.so + plugins-lock.toml sha={c99_sha[:10]}...",
                                "status": "PASS",
                            }
                        )

                        # 2. Install disposable raw .lua plugin via
                        # PluginSettingsPage -> Install from Git.
                        _install_from_git_tab_via_ui(dialog, f"file://{raw_lua_src.resolve()}", git_ref="")
                        wait_for(
                            lambda: installed_lua.is_file()
                            and any(
                                "e2e_raw_plug" in str(e.get("binary_name", ""))
                                for e in parse_lockfile_entries(lockfile_path)
                            ),
                            timeout=12.0,
                            interval=0.2,
                            description="PluginSettingsPage raw .lua install + plugins.toml + plugins-lock.toml",
                        )
                        raw_sha = hashlib.sha256(installed_lua.read_bytes()).hexdigest().lower()
                        lock_entries2 = parse_lockfile_entries(lockfile_path)
                        lua_lock = next(
                            (e for e in lock_entries2 if "e2e_raw_plug" in str(e.get("binary_name", ""))),
                            None,
                        )
                        self.assertIsNotNone(lua_lock, f"Missing raw .lua entry in plugins-lock.toml: {lock_entries2}")
                        assert lua_lock is not None
                        self.assertEqual(lua_lock.get("binary_sha256"), raw_sha)
                        rows.append(
                            {
                                "check": "install_raw_lua_via_ui",
                                "details": f"plugins.toml + plugins-lock.toml sha={raw_sha[:10]}...",
                                "status": "PASS",
                            }
                        )

                        # 3. Hot-reload without restarting GridLock and verify
                        # plugin INIT + SHUTDOWN hooks run.
                        inst_tab = find_first(dialog, role="page tab", name="Installed", max_depth=14)
                        self.assertIsNotNone(inst_tab, "Missing 'Installed' tab in Preferences -> Plugins")
                        invoke_action(inst_tab)
                        time.sleep(0.25)

                        reloaded1 = _click_dialog_button(dialog, r"Hot-Reload\s+Now") or _click_dialog_button(
                            dialog, r"Reload\s*/\s*Recompile"
                        )
                        self.assertTrue(reloaded1, "Expected Hot-Reload Now or Reload / Recompile button")
                        wait_for(
                            lambda: c99_log.is_file() and "INIT|ok=1" in c99_log.read_text(encoding="utf-8"),
                            timeout=6.0,
                            interval=0.15,
                            description="C99 plugin INIT fired on live hot-reload without restarting GridLock",
                        )
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(helper)

                    # Trigger second hot-reload (via Tools -> Plugins -> Reload
                    # Plugins if exposed, else Reload / Recompile)
                    # and assert shutdown() runs in-place while GridLock keeps
                    # the exact same PID.
                    mb = find_first(session.frame, role="menu bar", max_depth=3)
                    tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2) if mb else None
                    reload_plugins_item = (
                        find_first(tools_menu, role="menu item", name="Reload Plugins", max_depth=5)
                        if tools_menu is not None
                        else None
                    )
                    if reload_plugins_item is not None and is_enabled(reload_plugins_item):
                        invoke_action(reload_plugins_item)
                    else:
                        dlg2, h2 = _select_preferences_plugins_page(session)
                        try:
                            clicked = _click_dialog_button(dlg2, r"Reload\s*/\s*Recompile")
                            self.assertTrue(clicked, "Expected Reload / Recompile button for hot-reload shutdown test")
                        finally:
                            _dismiss_dialogs(session.app, session.frame)
                            _finish_helper(h2)

                    wait_for(
                        lambda: c99_log.is_file() and "SHUTDOWN|ok=1" in c99_log.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.15,
                        description="C99 plugin shutdown hook invoked on hot-reload without restart",
                    )
                    self.assertEqual(session.pid, initial_pid, "GridLock PID must stay unchanged during hot-reload")
                    _assert_frame_responsive(session.frame)
                    rows.append(
                        {
                            "check": "hot_reload_shutdown_no_restart",
                            "details": "INIT + SHUTDOWN ran in-place; PID unchanged",
                            "status": "PASS",
                        }
                    )

                # 4. STB_GNU_UNIQUE plugin restart banner check.
                cfg_gnu = root / "cfg_gnu_unique"
                plug_gnu = cfg_gnu / "plugins"
                plug_gnu.mkdir(parents=True, exist_ok=True)
                gnu_so = _compile_gnu_unique_probe_so(plug_gnu / "libe2e_gnu_unique.so", inc_dir)
                nm = shutil.which("nm")
                has_u_sym = True
                if nm:
                    nm_proc = subprocess.run(
                        [nm, "-D", "--defined-only", str(gnu_so)],
                        capture_output=True,
                        text=True,
                        shell=False,
                        timeout=10,
                        check=False,
                    )
                    has_u_sym = any(
                        len(ln.split()) >= 2 and ln.split()[1] == "u" for ln in nm_proc.stdout.splitlines()
                    )
                if not has_u_sym and self.discovered.get("libgridlock_lua.so") is not None:
                    gnu_so.unlink(missing_ok=True)
                    _copy_plugin_so(self.discovered["libgridlock_lua.so"], plug_gnu)  # type: ignore[arg-type]
                    has_u_sym = True

                if has_u_sym:
                    with GridLockSession(
                        gridlock_bin=self.gridlock_bin,
                        workspace=ws_dir,
                        extra_args=["--config-dir", str(cfg_gnu)],
                        timeout=15.0,
                    ) as session:
                        _assert_frame_responsive(session.frame)
                        dialog, helper = _select_preferences_plugins_page(session)
                        try:
                            # Stage a toggle + Apply so the restart banner
                            # ("Hot-Reload Now") becomes visible.
                            self.assertTrue(
                                _toggle_plugin_global_checkbox_via_ui(dialog, pid=session.pid),
                                "Failed to toggle STB_GNU_UNIQUE plugin checkbox to trigger restart banner",
                            )
                            self.assertTrue(_click_dialog_button(dialog, r"^Apply$"), "Expected enabled Apply button")
                            wait_for(
                                lambda: (
                                    (b := find_first(dialog, role="button", name="Hot-Reload Now", max_depth=14))
                                    is not None
                                    and "showing" in get_state_names(b)
                                ),
                                timeout=5.0,
                                interval=0.1,
                                description="Hot-Reload Now banner button visible after staging change",
                            )
                            self.assertTrue(
                                _click_dialog_button(dialog, r"^Hot-Reload Now$"),
                                "Failed clicking Hot-Reload Now on STB_GNU_UNIQUE banner",
                            )
                            wait_for(
                                lambda: any(
                                    "STB_GNU_UNIQUE" in t for t in _collect_plugins_table_texts(dialog)
                                ),
                                timeout=5.0,
                                interval=0.1,
                                description="STB_GNU_UNIQUE restart warning banner displayed after Hot-Reload Now",
                            )
                            restart_btn = find_first(dialog, role="button", name="Restart GridLock Now", max_depth=14)
                            self.assertIsNotNone(restart_btn, "Expected 'Restart GridLock Now' button in banner")
                            self.assertIn("showing", get_state_names(restart_btn))
                        finally:
                            _dismiss_dialogs(session.app, session.frame)
                            _finish_helper(helper)
                        _assert_frame_responsive(session.frame)
                    rows.append(
                        {
                            "check": "stb_gnu_unique_restart_banner",
                            "details": "Hot-Reload Now surfaced STB_GNU_UNIQUE + Restart GridLock Now banner",
                            "status": "PASS",
                        }
                    )
                else:
                    rows.append(
                        {
                            "check": "stb_gnu_unique_restart_banner",
                            "details": "SKIP (compiler did not emit STB_GNU_UNIQUE 'u' symbol)",
                            "status": "SKIP",
                        }
                    )
                print("\n" + format_plugin_abi_report(rows))
        finally:
            if prev_inc is None:
                os.environ.pop("GRIDLOCK_INCLUDE_DIR", None)
            else:
                os.environ["GRIDLOCK_INCLUDE_DIR"] = prev_inc

    def test_07_lockfile_sha256_tamper_rejected_or_warned_on_load(self) -> None:
        """Tamper binary_sha256 in plugins-lock.toml and assert GridLock rejects
        or warns cleanly on load.
        """
        inc_dir = _find_gridlock_include_dir(self.gridlock_root)
        if inc_dir is None:
            self.skipTest(f"GridLock include/gridlock/plugin_api.h not found under {self.gridlock_root}")
        if not (shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")):
            self.skipTest("No C compiler (cc/gcc/clang) found for lockfile tamper test")

        prev_inc = os.environ.get("GRIDLOCK_INCLUDE_DIR")
        os.environ["GRIDLOCK_INCLUDE_DIR"] = str(inc_dir)
        try:
            with tempfile.TemporaryDirectory(prefix="gl_plug_tamper_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

                c99_log = root / "lockcheck_lifecycle.log"
                c99_repo = root / "e2e_lockcheck_c99"
                probe_name = "E2E Lockfile Check Probe"
                create_local_c99_git_plugin_repo(
                    c99_repo,
                    c99_log,
                    plugin_id="org.gridlock.e2e_lockcheck_c99",
                    plugin_name=probe_name,
                )
                lockfile_path = cfg_dir / "plugins-lock.toml"
                installed_so = cfg_dir / "plugins" / "libe2e_lockcheck_c99.so"

                # Phase A: Install cleanly via PluginSettingsPage so GridLock
                # generates authentic plugins-lock.toml.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                ) as session:
                    dialog, helper = _select_preferences_plugins_page(session)
                    try:
                        _install_from_git_tab_via_ui(dialog, f"file://{c99_repo.resolve()}", git_ref="main")
                        wait_for(
                            lambda: installed_so.is_file()
                            and any(
                                e.get("binary_name") == installed_so.name
                                for e in parse_lockfile_entries(lockfile_path)
                            ),
                            timeout=25.0,
                            interval=0.25,
                            description="initial authentic C99 plugin install and lockfile generation",
                        )
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(helper)

                # Phase B: Tamper binary_sha256 in plugins-lock.toml and clear
                # lifecycle log.
                tamper_lockfile_sha256(lockfile_path, installed_so.name, fake_sha256="0" * 64)
                c99_log.unlink(missing_ok=True)

                # Phase C: Relaunch and assert GridLock rejects OR warns
                # cleanly on load.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                ) as session:
                    time.sleep(0.8)
                    _assert_frame_responsive(session.frame)
                    dialog, helper = _select_preferences_plugins_page(session)
                    try:
                        showing_texts = [
                            _safe_node_name(n).strip()
                            for n in find_all(dialog, max_depth=14)
                            if _safe_node_role(n).lower() in ("table cell", "label")
                            and "showing" in get_state_names(n)
                            and _safe_node_name(n).strip()
                        ]
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(helper)

                    non_title_texts = [t for t in showing_texts if t != probe_name]
                    joined = " | ".join(non_title_texts)
                    plugin_ran = c99_log.is_file() and "INIT|ok=1" in c99_log.read_text(encoding="utf-8")
                    tamper_warning_present = bool(
                        re.search(
                            r"sha[-_ ]?256|checksum|tamper|mismatch|integrity|lockfile\s+(error|warning|mismatch)|rejected",
                            joined,
                            re.IGNORECASE,
                        )
                    )
                    reported_loaded = "Loaded" in non_title_texts
                    self.assertTrue(
                        (not plugin_ran and not reported_loaded) or tamper_warning_present,
                        "UPSTREAM SECURITY GAP (PluginManager.cpp:559-615): GridLock loaded libe2e_lockcheck_c99.so "
                        "silently without rejection or warning after binary_sha256 in plugins-lock.toml was tampered "
                        f"to all-zeroes (plugin_ran={plugin_ran}, reported_loaded={reported_loaded}, "
                        f"showing_plugins_texts={showing_texts})",
                    )
        finally:
            if prev_inc is None:
                os.environ.pop("GRIDLOCK_INCLUDE_DIR", None)
            else:
                os.environ["GRIDLOCK_INCLUDE_DIR"] = prev_inc
