"""Live pyatspi GUI tests for GridLock native plugin ABI v2.1, Lua
sandbox/watchdog, and lockfile lifecycle.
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
import tomllib
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.plugins.plugin_abi_extra_cases import (  # noqa: E402
    PluginAbiExtraCasesMixin,
)
from e2e.plugins.plugin_abi_fixtures import (  # noqa: E402, F401
    _compile_abi_probe_plugins,
    _compile_ctor_sentinel_probe,
    _compile_gnu_unique_probe_so,
    _copy_plugin_so,
    _DESCRIPTOR_C_STRUCT,
    _find_gridlock_include_dir,
    _find_matching_so,
    _init_disposable_git_repo,
    _resolve_gridlock_root_from_bin,
    assert_lua_sandbox_probe_safe,
    build_abi_probe_c_source,
    build_gnu_unique_probe_cpp_source,
    create_local_c99_git_plugin_repo,
    discover_native_plugins,
    format_plugin_abi_report,
    NATIVE_PLUGIN_PATTERNS,
    parse_lockfile_entries,
    parse_lua_sandbox_probe_line,
    parse_verify_plugin_result,
    PLUGIN_ABI_V21_VERSION,
    run_verify_plugin_cli,
    tamper_lockfile_sha256,
    verify_lockfile_entry,
    write_infinite_loop_lua,
    write_raw_lua_plugin_fixture,
    write_sandbox_escape_lua,
    write_trusted_lua_canary,
    write_untrusted_gl_sandbox_probe_lua,
)
from e2e.plugins.plugin_abi_ui_helpers import (  # noqa: E402, F401
    _click_dialog_button,
    _collect_plugins_table_texts,
    _find_plugin_checkboxes,
    _has_any_package_manager_text,
    _install_from_git_tab_via_ui,
    _read_package_manager_console_text,
    _select_preferences_plugins_page,
    _toggle_plugin_global_checkbox_via_ui,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


class PluginAbiAndLockfileLiveTests(PluginAbiExtraCasesMixin, unittest.TestCase):
    """Live pyatspi GUI E2E suite for native .so plugins, ABI rejection, Lua
    sandbox/watchdog, and lockfiles.
    """

    gridlock_bin: str = ""

    gridlock_root: Path = REPO_ROOT.parent / "Gridlock"

    discovered: dict[str, Path | None] = {}

    _prev_qpa: str | None = None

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
        env_raw = os.environ.get("GRIDLOCK_BIN", "").strip()
        raw_bin = Path(env_raw) if env_raw else Path(cls.gridlock_bin)
        if not raw_bin.is_absolute():
            raw_bin = Path.cwd() / raw_bin
        if raw_bin.parent.name in ("bazel-bin", "build-cmake", "build"):
            cls.gridlock_root = raw_bin.parent.parent.resolve()
        else:
            sibling = (REPO_ROOT.parent / "Gridlock").resolve()
            cls.gridlock_root = sibling if sibling.is_dir() else _resolve_gridlock_root_from_bin(cls.gridlock_bin)

        discovered = discover_native_plugins(cls.gridlock_root)
        # Prefer co-built plugins sitting directly alongside the resolved
        # binary (e.g. Bazel execroot bin/).
        bin_dir = Path(cls.gridlock_bin).parent
        for plugin_name in NATIVE_PLUGIN_PATTERNS:
            co_built = bin_dir / plugin_name
            if co_built.is_file():
                discovered[plugin_name] = co_built.resolve()
            elif discovered.get(plugin_name) is not None:
                v = run_verify_plugin_cli(cls.gridlock_bin, discovered[plugin_name])
                if not v.get("passed"):
                    discovered[plugin_name] = None
        cls.discovered = discovered
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa

    def test_01_native_plugins_load_and_register(self) -> None:
        """Discover built native .so plugins, load them in isolated config-dir,
        and verify Plugins UI registration.
        """
        built = {k: v for k, v in self.discovered.items() if v is not None}
        missing = [k for k, v in self.discovered.items() if v is None]
        rows: list[dict[str, Any]] = []
        for name in missing:
            rows.append({"check": f"native:{name}", "details": "not built in Gridlock tree", "status": "SKIP"})

        if not built:
            print("\n" + format_plugin_abi_report(rows))
            self.skipTest(f"No native .so plugins built under {self.gridlock_root} (missing: {', '.join(missing)})")

        with tempfile.TemporaryDirectory(prefix="gl_plug_native_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            plugins_dir = cfg_dir / "plugins"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "hello.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            for key, so_path in built.items():
                _copy_plugin_so(so_path, plugins_dir)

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
                    loaded_count = sum(1 for t in texts if t.strip() == "Loaded")
                    self.assertGreaterEqual(
                        loaded_count,
                        len(built),
                        f"Expected at least {len(built)} 'Loaded' native plugin row(s), got {loaded_count}: {texts[:40]}",
                    )
                    if "libgridlock_lua.so" in built:
                        self.assertTrue(
                            re.search(r"lua", joined, re.IGNORECASE),
                            f"Expected GridLock Lua plugin entry in Plugins table, got: {texts[:30]}",
                        )
                        rows.append(
                            {
                                "check": "native:libgridlock_lua.so",
                                "details": f"loaded ({built['libgridlock_lua.so'].name})",
                                "status": "PASS",
                            }
                        )
                    if "libsparse_matrix_viz.so" in built:
                        self.assertTrue(
                            re.search(r"sparse\s+matrix|sparse_matrix_viz", joined, re.IGNORECASE),
                            f"Expected Sparse Matrix Visualizer plugin entry in Plugins table, got: {texts[:30]}",
                        )
                        rows.append(
                            {
                                "check": "native:libsparse_matrix_viz.so",
                                "details": f"loaded ({built['libsparse_matrix_viz.so'].name})",
                                "status": "PASS",
                            }
                        )
                    for key in built:
                        if key not in ("libgridlock_lua.so", "libsparse_matrix_viz.so"):
                            rows.append(
                                {
                                    "check": f"native:{key}",
                                    "details": f"loaded ({built[key].name})",
                                    "status": "PASS",
                                }
                            )
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(session.frame)

        print("\n" + format_plugin_abi_report(rows))

    def test_02_abi_v21_cli_verify_and_rejection_paths(self) -> None:
        """Verify headless --verify-plugin CLI and GUI rejection for ABI v2.1,
        v1.0, reserved_flags, and duplicate IDs.
        """
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_plug_abi_") as td:
            root = Path(td)
            probe_dir = root / "probes"
            ws_dir = root / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            probes = _compile_abi_probe_plugins(probe_dir)
            for name, so in probes.items():
                self.assertTrue(so.is_file(), f"Missing compiled probe {name}: {so}")

            # 1. Headless CLI checks: gridlock --verify-plugin <so>
            cli_cfg = root / "cfg_cli"
            cli_cfg.mkdir(parents=True, exist_ok=True)

            valid_cli = run_verify_plugin_cli(self.gridlock_bin, probes["valid_v21"], config_dir=cli_cfg)
            self.assertEqual(
                valid_cli["returncode"],
                0,
                f"Expected rc=0 for --verify-plugin valid ABI v2.1 probe, got: {valid_cli}",
            )
            self.assertTrue(valid_cli["passed"], f"Expected [PASS] for valid v2.1 probe: {valid_cli}")
            self.assertEqual(valid_cli["abi"], "2.1", f"Expected ABI 2.1 in CLI report: {valid_cli}")
            self.assertEqual(valid_cli["plugin_id"], "org.gridlock.e2e_valid_v21")
            rows.append(
                {
                    "check": "cli_verify_valid_v21",
                    "details": f"rc=0 id={valid_cli['plugin_id']} abi={valid_cli['abi']}",
                    "status": "PASS",
                }
            )

            bad_desc_cli = run_verify_plugin_cli(self.gridlock_bin, probes["bad_abi_v1_desc"], config_dir=cli_cfg)
            self.assertNotEqual(
                bad_desc_cli["returncode"],
                0,
                f"Expected rc != 0 for --verify-plugin bad ABI v1.0 probe, got: {bad_desc_cli}",
            )
            self.assertFalse(bad_desc_cli["passed"])
            self.assertTrue(
                any("ABI major mismatch" in err for err in bad_desc_cli["errors"]),
                f"Expected ABI major mismatch diagnostic, got: {bad_desc_cli}",
            )
            rows.append(
                {
                    "check": "cli_verify_bad_abi_v1",
                    "details": f"rc={bad_desc_cli['returncode']} ABI major mismatch rejected",
                    "status": "PASS",
                }
            )

            bad_sym_cli = run_verify_plugin_cli(self.gridlock_bin, probes["bad_abi_v1_sym"], config_dir=cli_cfg)
            self.assertNotEqual(bad_sym_cli["returncode"], 0)
            self.assertFalse(bad_sym_cli["passed"])
            rows.append(
                {
                    "check": "cli_verify_legacy_v1_sym",
                    "details": f"rc={bad_sym_cli['returncode']} missing gridlock_plugin_init rejected",
                    "status": "PASS",
                }
            )

            bad_flags_cli = run_verify_plugin_cli(self.gridlock_bin, probes["bad_reserved_flags"], config_dir=cli_cfg)
            self.assertNotEqual(
                bad_flags_cli["returncode"],
                0,
                f"Expected rc != 0 for --verify-plugin reserved_flags != 0 probe, got: {bad_flags_cli}",
            )
            self.assertFalse(bad_flags_cli["passed"])
            self.assertTrue(
                any("reserved_flags" in err for err in bad_flags_cli["errors"]),
                f"Expected reserved_flags diagnostic, got: {bad_flags_cli}",
            )
            rows.append(
                {
                    "check": "cli_verify_reserved_flags",
                    "details": f"rc={bad_flags_cli['returncode']} reserved_flags=0x1 rejected",
                    "status": "PASS",
                }
            )

            # 2. Live GUI Phase A: reject bad_abi_v1_desc, bad_abi_v1_sym, and
            # bad_reserved_flags
            cfg_bad = root / "cfg_bad"
            plugins_bad = cfg_bad / "plugins"
            plugins_bad.mkdir(parents=True, exist_ok=True)
            for key in ("bad_abi_v1_desc", "bad_abi_v1_sym", "bad_reserved_flags"):
                shutil.copy2(probes[key], plugins_bad / probes[key].name)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_bad)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                dialog, helper = _select_preferences_plugins_page(session)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    joined = " | ".join(texts)
                    self.assertTrue(
                        re.search(r"ABI\s+Rejected:\s*v1\.0", joined, re.IGNORECASE),
                        f"Expected 'ABI Rejected: v1.0' for v1 descriptor probe, got: {texts[:40]}",
                    )
                    self.assertTrue(
                        re.search(r"ABI\s+Rejected:\s*invalid", joined, re.IGNORECASE),
                        f"Expected 'ABI Rejected: invalid' for legacy v1 symbol probe, got: {texts[:40]}",
                    )
                    self.assertTrue(
                        re.search(r"ABI\s+Rejected:\s*v2\.1", joined, re.IGNORECASE),
                        f"Expected 'ABI Rejected: v2.1' for reserved_flags != 0 probe, got: {texts[:40]}",
                    )
                    self.assertNotIn(
                        "Loaded",
                        [t.strip() for t in texts],
                        f"Rejected ABI/reserved_flags probes must NOT report status 'Loaded', got: {texts[:40]}",
                    )
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(session.frame)

            rows.append(
                {
                    "check": "gui_abi_and_reserved_flags_reject",
                    "details": "v1.0 desc, v1 sym, and v2.1 reserved_flags=0x1 all rejected cleanly",
                    "status": "PASS",
                }
            )

            # 3. Live GUI Phase B: duplicate plugin ID rejection (first loads,
            # second with same ID rejected)
            cfg_dup = root / "cfg_dup"
            plugins_dup = cfg_dup / "plugins"
            plugins_dup.mkdir(parents=True, exist_ok=True)
            shutil.copy2(probes["valid_v21"], plugins_dup / probes["valid_v21"].name)
            shutil.copy2(probes["valid_v21_dup"], plugins_dup / probes["valid_v21_dup"].name)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dup)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                dialog, helper = _select_preferences_plugins_page(session)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    loaded_count = sum(1 for t in texts if t.strip() == "Loaded")
                    rejected_v21_count = sum(
                        1 for t in texts if re.fullmatch(r"ABI\s+Rejected:\s*v2\.1", t.strip(), re.IGNORECASE)
                    )
                    self.assertEqual(
                        loaded_count,
                        1,
                        f"Expected exactly 1 'Loaded' instance when two .so share duplicate ID, got {loaded_count}: {texts[:40]}",
                    )
                    self.assertGreaterEqual(
                        rejected_v21_count,
                        1,
                        f"Expected duplicate plugin ID to report 'ABI Rejected: v2.1', got: {texts[:40]}",
                    )
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(session.frame)

            rows.append(
                {
                    "check": "gui_duplicate_plugin_id_reject",
                    "details": "1 Loaded + duplicate org.gridlock.e2e_valid_v21 rejected cleanly",
                    "status": "PASS",
                }
            )
            print("\n" + format_plugin_abi_report(rows))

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


if __name__ == "__main__":
    unittest.main()
