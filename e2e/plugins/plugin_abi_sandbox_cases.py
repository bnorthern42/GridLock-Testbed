"""Additional live test case mixin for
e2e/plugins/test_gui_plugin_abi_and_lockfile.py.
"""

from __future__ import annotations

import hashlib
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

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
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
)
from e2e.plugins.plugin_abi_fixtures import (  # noqa: E402
    _copy_plugin_so,
    _init_disposable_git_repo,
    assert_lua_sandbox_probe_safe,
    format_plugin_abi_report,
    parse_lua_sandbox_probe_line,
    verify_lockfile_entry,
    write_infinite_loop_lua,
    write_sandbox_escape_lua,
    write_trusted_lua_canary,
    write_untrusted_gl_sandbox_probe_lua,
)
from e2e.plugins.plugin_abi_ui_helpers import (  # noqa: E402
    _click_dialog_button,
    _collect_plugins_table_texts,
    _has_any_package_manager_text,
    _read_package_manager_console_text,
    _select_preferences_plugins_page,
    _toggle_plugin_global_checkbox_via_ui,
)


class PluginAbiSandboxCasesMixin:
    """Additional live test cases mixed into PluginAbiAndLockfileLiveTests."""

    def test_03_lua_infinite_loop_timeout_and_sandbox_escape(self) -> None:
        """Verify positive Lua canary, untrusted os/io + gl.* sandbox enforcement,
        and runaway-loop watchdog.
        """
        lua_so = self.discovered.get("libgridlock_lua.so")
        rows: list[dict[str, Any]] = []

        with tempfile.TemporaryDirectory(prefix="gl_plug_lua_sec_") as td:
            root = Path(td)

            # Phase A: Positive canary proving .gridlock/init.lua actually
            # executes under libgridlock_lua.so
            # when the workspace and script SHA-256 are explicitly trusted.
            if lua_so is not None:
                cfg_trusted = root / "cfg_trusted"
                ws_trusted = root / "ws_trusted"
                (cfg_trusted / "plugins").mkdir(parents=True, exist_ok=True)
                (ws_trusted / ".gridlock").mkdir(parents=True, exist_ok=True)
                (ws_trusted / "app.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
                _copy_plugin_so(lua_so, cfg_trusted / "plugins")

                canary_file = root / "trusted_lua_canary.txt"
                init_lua_path, init_lua_sha = write_trusted_lua_canary(
                    ws_trusted / ".gridlock", canary_file, filename="init.lua"
                )
                ws_canon = str(ws_trusted.resolve()).replace("\\", "\\\\").replace('"', '\\"')
                init_canon = str(init_lua_path.resolve()).replace("\\", "\\\\").replace('"', '\\"')
                atomic_write_text(
                    cfg_trusted / "config.toml",
                    "schema_version = 1\n\n"
                    "[plugins]\n"
                    f'trusted_workspaces = ["{ws_canon}"]\n\n'
                    "[plugins.trusted_workspace_binaries]\n"
                    f'"{init_canon}" = "{init_lua_sha}"\n',
                )
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_trusted,
                    extra_args=["--config-dir", str(cfg_trusted)],
                    timeout=15.0,
                ) as session:
                    _assert_frame_responsive(session.frame)
                    wait_for(
                        lambda: canary_file.is_file(),
                        timeout=6.0,
                        interval=0.1,
                        description="trusted .gridlock/init.lua positive canary written via libgridlock_lua.so",
                    )
                    canary_text = canary_file.read_text(encoding="utf-8").strip()
                    self.assertIn("TRUSTED_LUA_CANARY_OK", canary_text)
                    self.assertIn("trusted=true", canary_text)
                    self.assertIn("gl_git=table", canary_text)
                    self.assertIn("gl_send_mi_async=function", canary_text)
                    self.assertIn("gl_register_tool=function", canary_text)
                rows.append(
                    {
                        "check": "lua_trusted_positive_canary",
                        "details": f"init.lua ran trusted (sha={init_lua_sha[:10]}..., gl.git/mi/mcp visible)",
                        "status": "PASS",
                    }
                )

                # Phase B: Untrusted workspace security regression probe for
                # os/io + gl.git.* /
                # gl.dbg.send_mi_async / gl.mcp.register_tool + read-only proxy
                # hardening.
                cfg_untrusted = root / "cfg_untrusted"
                ws_untrusted = root / "ws_untrusted"
                (cfg_untrusted / "plugins").mkdir(parents=True, exist_ok=True)
                (ws_untrusted / ".gridlock").mkdir(parents=True, exist_ok=True)
                (ws_untrusted / "app.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
                _copy_plugin_so(lua_so, cfg_untrusted / "plugins")
                atomic_write_text(
                    cfg_untrusted / "config.toml",
                    "schema_version = 1\n\n[plugins]\ntrusted_workspaces = []\n",
                )

                git_repo = root / "probe_git_repo"
                patch_out = root / "probe_patch_out"
                patch_out.mkdir(parents=True, exist_ok=True)
                _init_disposable_git_repo(git_repo)

                escape_sentinel = root / "lua_gl_sandbox_escape.sentinel"
                write_untrusted_gl_sandbox_probe_lua(
                    ws_untrusted / ".gridlock",
                    sentinel_path=escape_sentinel,
                    git_repo_dir=git_repo,
                    patch_out_dir=patch_out,
                    filename="init.lua",
                )

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_untrusted,
                    extra_args=["--config-dir", str(cfg_untrusted)],
                    timeout=15.0,
                ) as session:
                    _assert_frame_responsive(session.frame)
                    # Open Package Manager tab (HpcConsoleDock) so
                    # pluginLogReceived messages render to console,
                    # and wait briefly for its initial background package scan
                    # to settle so setPlainText() does not
                    # overwrite freshly appended [PluginLog:...] lines during
                    # reload.
                    select_bottom_tab(session.frame, "Package Manager", timeout=6.0)
                    deadline_init = time.monotonic() + 2.0
                    while time.monotonic() < deadline_init and not _has_any_package_manager_text(session.frame):
                        time.sleep(0.1)
                    time.sleep(0.35)

                    # Trigger Plugins -> Reload / Recompile so libgridlock_lua
                    # re-runs untrusted .gridlock/init.lua
                    # after HpcConsoleDock is mounted and listening.
                    dialog, helper = _select_preferences_plugins_page(session)
                    try:
                        reloaded = _click_dialog_button(dialog, r"Reload\s*/\s*Recompile")
                        self.assertTrue(reloaded, "Expected enabled 'Reload / Recompile' button in Plugins page")
                        time.sleep(0.6)
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(helper)

                    select_bottom_tab(session.frame, "Package Manager", timeout=6.0)
                    wait_for(
                        lambda: parse_lua_sandbox_probe_line(_read_package_manager_console_text(session.frame))
                        is not None,
                        timeout=6.0,
                        interval=0.15,
                        description="GL_SANDBOX_PROBE log line in Package Manager console",
                    )
                    console_text = _read_package_manager_console_text(session.frame)
                    probe = parse_lua_sandbox_probe_line(console_text)
                    self.assertIsNotNone(probe, f"Missing GL_SANDBOX_PROBE line in console: {console_text[:400]}")
                    assert probe is not None
                    violations = assert_lua_sandbox_probe_safe(probe)
                    self.assertEqual(
                        violations,
                        [],
                        f"SECURITY REGRESSION in untrusted Lua sandbox! Violations: {violations} | probe={probe}",
                    )
                    self.assertFalse(
                        escape_sentinel.exists(),
                        f"Untrusted Lua sandbox escape created sentinel file: {escape_sentinel}",
                    )
                    self.assertEqual(
                        list(patch_out.glob("*.patch")),
                        [],
                        f"Untrusted gl.git.format_patch escaped sandbox and wrote patches in {patch_out}",
                    )
                rows.append(
                    {
                        "check": "lua_untrusted_gl_sandbox_probe",
                        "details": "os/io/gl.git/send_mi_async/register_tool=nil; gl proxy read-only",
                        "status": "PASS",
                    }
                )
            else:
                rows.append(
                    {
                        "check": "lua_trusted_positive_canary",
                        "details": "SKIP (libgridlock_lua.so not built)",
                        "status": "SKIP",
                    }
                )

            # Phase C: Runaway infinite-loop watchdog check (workspace plugin +
            # user init.lua).
            cfg_dir = root / "cfg_loop"
            ws_dir = root / "ws_loop"
            plugins_dir = cfg_dir / "plugins"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_gridlock_dir = ws_dir / ".gridlock"
            ws_gridlock_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "app.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            if lua_so is not None:
                _copy_plugin_so(lua_so, plugins_dir)

            atomic_write_text(cfg_dir / "config.toml", "schema_version = 1\n\n[plugins]\ntrusted_workspaces = []\n")

            sentinel = root / "lua_sandbox_escape_sentinel.txt"
            escape_script = write_sandbox_escape_lua(ws_gridlock_dir, sentinel_path=sentinel, filename="init.lua")
            loop_plugin_dir = ws_gridlock_dir / "plugins" / "runaway_loop_probe"
            loop_script = write_infinite_loop_lua(loop_plugin_dir, filename="init.lua")
            user_loop_script = write_infinite_loop_lua(cfg_dir, filename="init.lua")

            self.assertTrue(escape_script.is_file())
            self.assertTrue(loop_script.is_file())
            self.assertTrue(user_loop_script.is_file())

            t0 = time.monotonic()
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                startup_s = time.monotonic() - t0
                _assert_frame_responsive(session.frame)

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2) if mb else None
                reload_item = (
                    find_first(tools_menu, role="menu item", name_regex=r"Reload\s+init\.lua", max_depth=4)
                    if tools_menu
                    else None
                )
                if reload_item is not None and is_enabled(reload_item):
                    invoke_action(reload_item)
                    time.sleep(0.5)
                    _assert_frame_responsive(session.frame)

                self.assertFalse(
                    sentinel.exists(),
                    f"Lua sandbox escape succeeded! Sentinel unexpectedly created at {sentinel}",
                )

            rows.extend(
                [
                    {
                        "check": "lua_infinite_loop_watchdog",
                        "details": f"responsive in {startup_s:.2f}s (lua_so={'yes' if lua_so else 'core-only'})",
                        "status": "PASS",
                    },
                    {
                        "check": "lua_sandbox_escape_blocked",
                        "details": "os.execute/io.popen/io.open blocked (sentinel absent)",
                        "status": "PASS",
                    },
                ]
            )
            print("\n" + format_plugin_abi_report(rows))

    def test_04_manifest_lockfile_and_toggle_disable_unload(self) -> None:
        """Verify plugins.toml, plugins-lock.toml, and disabling/re-enabling a
        native plugin cleanly updates config & unloads.
        """
        lua_so = self.discovered.get("libgridlock_lua.so")
        if lua_so is None:
            self.skipTest("libgridlock_lua.so not built; skipping native enable/disable/unload lifecycle check")

        with tempfile.TemporaryDirectory(prefix="gl_plug_life_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            plugins_dir = cfg_dir / "plugins"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            installed_so = _copy_plugin_so(lua_so, plugins_dir)
            sha256_hex = hashlib.sha256(installed_so.read_bytes()).hexdigest().lower()

            # Seed declarative plugins.toml & pinned plugins-lock.toml inside
            # isolated --config-dir.
            manifest_path = atomic_write_text(
                cfg_dir / "plugins.toml",
                '# GridLock Declarative Plugin Manifest (plugins.toml)\n\n'
                '[[plugins]]\n'
                'repo = "bnorthern42/gridlock-lua"\n'
                'ref = "main"\n'
                'build = "auto"\n'
                'enabled = true\n',
            )
            lockfile_path = atomic_write_text(
                cfg_dir / "plugins-lock.toml",
                '# GridLock Plugin Lockfile\n\n'
                '[[plugins]]\n'
                'repo = "https://github.com/bnorthern42/gridlock-lua.git"\n'
                'scope = "global"\n'
                'ref = "main"\n'
                'commit_sha = "0123456789abcdef0123456789abcdef01234567"\n'
                f'binary_name = "{lua_so.name}"\n'
                f'binary_sha256 = "{sha256_hex}"\n',
            )
            self.assertTrue(verify_lockfile_entry(manifest_path, "bnorthern42/gridlock-lua", True))
            self.assertTrue(verify_lockfile_entry(lockfile_path, lua_so.name, True))

            cfg_toml = cfg_dir / "config.toml"

            # Phase A: Launch with plugin enabled, toggle Global enable OFF via
            # Preferences -> Plugins -> Apply.
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                dialog, helper = _select_preferences_plugins_page(session)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    self.assertIn("Loaded", " | ".join(texts), f"Expected Loaded before toggle, got: {texts[:30]}")

                    toggled = _toggle_plugin_global_checkbox_via_ui(dialog, pid=session.pid)
                    self.assertTrue(
                        toggled,
                        "Failed to toggle Global plugin enable checkbox via Preferences -> Plugins UI",
                    )
                    wait_for(
                        lambda: "Staged: Disabled Globally" in " | ".join(_collect_plugins_table_texts(dialog)),
                        timeout=4.0,
                        description="Plugins table row staged as Disabled Globally",
                    )
                    applied = _click_dialog_button(dialog, r"^Apply$") or _click_dialog_button(dialog, r"^OK$")
                    self.assertTrue(applied, "Expected enabled Apply or OK button in Preferences dialog")
                    wait_for(
                        lambda: verify_lockfile_entry(cfg_toml, "org.gridlock.lua", False),
                        timeout=5.0,
                        description="config.toml [plugins] disabled_ids containing org.gridlock.lua",
                    )
                    # Trigger Hot-Reload Now if visible to test live unload
                    # without restart.
                    if _click_dialog_button(dialog, r"Hot-Reload\s+Now"):
                        time.sleep(0.6)
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(session.frame)

            self.assertTrue(
                verify_lockfile_entry(cfg_toml, "org.gridlock.lua", False),
                f"Expected org.gridlock.lua disabled in {cfg_toml} via Preferences UI",
            )

            # Phase B: Relaunch with disabled_ids persisted -> confirm clean
            # unloaded/Disabled state.
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                dialog, helper = _select_preferences_plugins_page(session)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    joined = " | ".join(texts)
                    self.assertTrue(
                        re.search(r"Disabled", joined, re.IGNORECASE),
                        f"Expected 'Disabled' status for org.gridlock.lua after disable, got: {texts[:30]}",
                    )
                    self.assertNotIn(
                        "Loaded",
                        [t.strip() for t in texts],
                        f"Disabled plugin must not report 'Loaded', got: {texts[:30]}",
                    )
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(session.frame)

            rows = [
                {"check": "plugins.toml_manifest", "details": "bnorthern42/gridlock-lua enabled=true", "status": "PASS"},
                {"check": "plugins-lock.toml_sha256", "details": f"{lua_so.name} pinned", "status": "PASS"},
                {
                    "check": "plugin_disable_and_unload",
                    "details": "disabled_ids persisted via Preferences UI -> Disabled",
                    "status": "PASS",
                },
            ]
            print("\n" + format_plugin_abi_report(rows))
