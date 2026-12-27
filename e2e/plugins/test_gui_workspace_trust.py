"""Live pyatspi GUI tests for GridLock workspace plugin trust gating and
config-dir override precedence.
"""

from __future__ import annotations

import hashlib
import os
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

from e2e.chrome.all_dialogs_helpers import _is_showing, collect_dialog_label_texts  # noqa: E402
from e2e.chrome.chrome_menu_hygiene_helpers import audit_menu_bar_hygiene  # noqa: E402
from e2e.chrome.test_gui_resolutions_and_ocr import _find_x11_window_id, _resize_x11_window  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import _read_status_bar_texts, atomic_write_text  # noqa: E402
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _finish_helper,
    _open_menu_dialog,
    find_visible_dialog,
)
from e2e.editor.test_gui_search_everywhere import (  # noqa: E402
    _dismiss_search_everywhere,
    _node_bounds,
    _open_toolbar_search_everywhere,
)
from e2e.plugins.test_gui_plugin_abi_and_lockfile import (  # noqa: E402
    discover_native_plugins,
    write_trusted_lua_canary,
)
from e2e.plugins.workspace_trust_helpers import (  # noqa: E402, F401
    _compile_probe_plugin_so,
    _live_prereqs,
    _measure_popup_bounds,
    _toml_escape,
    _walk_toml_keys,
    audit_global_config_no_program_args,
    build_oversized_toml_payload,
    build_precedence_env,
    compute_file_sha256,
    format_trust_report,
    verify_untrusted_blocked,
    write_trust_config,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


def read_trusted_workspaces(config_dir: str | Path) -> list[str]:
    """Return ``[plugins].trusted_workspaces`` entries from isolated ``config.toml``.

    Args:
        config_dir: Directory containing GridLock's isolated ``config.toml``.

    Returns:
        List of canonical workspace path strings, or an empty list if absent.
    """
    cfg_path = Path(config_dir) / "config.toml"
    if not cfg_path.is_file():
        return []
    raw = tomllib.loads(cfg_path.read_text(encoding="utf-8")).get("plugins", {}).get("trusted_workspaces", [])
    return [str(entry) for entry in raw] if isinstance(raw, list) else []


def validate_trust_dialog_content(
    texts: Sequence[str],
    workspace_path: str | Path,
    *,
    expect_capabilities: bool = True,
) -> None:
    """Assert the Trust / Manage Workspace Trust dialog displays the exact path.

    Args:
        texts: Label strings collected from the active confirmation dialog.
        workspace_path: Canonical workspace directory path expected in the body.
        expect_capabilities: When True, also require LSP, formatter, and
            debugger init-script descriptions to appear.

    Raises:
        AssertionError: If the exact workspace path or capability text is absent.
    """
    joined = "\n".join(str(t) for t in texts if t)
    if str(workspace_path) not in joined:
        raise AssertionError(f"Trust dialog missing workspace path {str(workspace_path)!r}: {joined!r}")
    if expect_capabilities:
        low = joined.lower()
        for token in ("lsp", "formatter", "gdbinit"):
            if token not in low:
                raise AssertionError(f"Trust dialog missing capability detail {token!r}: {joined!r}")


def _assert_launch_dialog_trust_banner(sess: GridLockSession, *, expected_visible: bool) -> None:
    """Open Run / Debug Configurations and verify WorkspaceTrustBannerWidget state."""
    assert sess.pid is not None
    dlg, helper = _open_menu_dialog(
        sess.app, sess.frame, sess.pid,
        "Debug", "Attach & Launch", "Run / Debug Configurations...",
        title_contains="Run / Debug", timeout=8.0,
    )
    try:
        banner_btn = find_first(
            dlg, role="button", name="Trust this workspace for build tools and launch probes", max_depth=12
        )
        showing = banner_btn is not None and _is_showing(banner_btn)
        if showing != expected_visible:
            raise AssertionError(f"Expected WorkspaceTrustBannerWidget visible={expected_visible}, got {showing}")
    finally:
        close_btn = find_first(dlg, role="button", name="Cancel", max_depth=10) or find_first(
            dlg, role="button", name="Close", max_depth=10
        )
        if close_btn is not None:
            invoke_action(close_btn, "Press")
        wait_for(
            lambda: find_visible_dialog(sess.app, sess.frame, title_contains="Run / Debug") is None,
            timeout=5.0, interval=0.1, description="Run / Debug Configurations closed",
        )
        _finish_helper(helper)


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiWorkspaceTrustLive(unittest.TestCase):
    """Live AT-SPI2 security tests for workspace plugin SHA-256 trust gating and
    config-dir precedence.
    """

    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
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
            print(f"\n[workspace_trust] Coverage Summary:\n{format_trust_report(cls._rows)}\n", flush=True)

    def test_01_untrusted_workspace_binary_blocked_and_trusted_allowed(self) -> None:
        """Verify untrusted workspace .so ELF constructor never executes, while
        SHA-256 trusted .so loads cleanly.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-trust-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            sentinel = tmp_path / "plugin_ctor_executed.sentinel"
            so_path, sha256_hex = _compile_probe_plugin_so(ws_dir, sentinel)

            # 1. Untrusted workspace: empty trust table -> .so MUST NOT be
            # dlopen'd
            write_trust_config(cfg_dir, trusted_workspaces=[], trusted_binaries={})
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                time.sleep(1.0)
                _assert_frame_responsive(sess.frame)
                untrusted_res = verify_untrusted_blocked(sentinel)
                self.assertTrue(
                    untrusted_res["blocked"],
                    f"SECURITY VIOLATION: untrusted workspace .so executed constructor! {untrusted_res}",
                )
            self._rows.append(
                {
                    "check": "Untrusted .so Blocked",
                    "details": "ELF .init_array blocked before dlopen; 0 sentinel",
                    "status": "PASS",
                }
            )

            # 2. Tampered SHA-256 mismatch -> MUST STILL BE BLOCKED
            bad_sha = ("0" if sha256_hex[0] != "0" else "1") + sha256_hex[1:]
            write_trust_config(
                cfg_dir,
                trusted_workspaces=[str(ws_dir.resolve())],
                trusted_binaries={str(so_path): bad_sha},
            )
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                time.sleep(0.8)
                _assert_frame_responsive(sess.frame)
                self.assertTrue(
                    verify_untrusted_blocked(sentinel)["blocked"],
                    "SECURITY VIOLATION: workspace .so loaded despite SHA-256 mismatch!",
                )
            self._rows.append(
                {
                    "check": "SHA-256 Mismatch Blocked",
                    "details": "mismatched digest rejected; 0 sentinel",
                    "status": "PASS",
                }
            )

            # 3. Explicitly trusted workspace + matching canonical path &
            # SHA-256 -> ALLOWED
            write_trust_config(
                cfg_dir,
                trusted_workspaces=[str(ws_dir.resolve())],
                trusted_binaries={str(so_path): sha256_hex},
            )
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wait_for(
                    lambda: sentinel.is_file(),
                    timeout=5.0,
                    interval=0.1,
                    description="trusted workspace .so loaded and wrote sentinel",
                )
                self.assertIn("trusted_ctor_executed", sentinel.read_text(encoding="utf-8"))
                _assert_frame_responsive(sess.frame)
            self._rows.append(
                {
                    "check": "Trusted .so Allowed",
                    "details": f"exact SHA-256 match ({sha256_hex[:12]}...) loaded cleanly",
                    "status": "PASS",
                }
            )

    def test_02_config_dir_override_precedence(self) -> None:
        """Verify strict precedence: --config-dir > GRIDLOCK_CONFIG_DIR >
        GRIDLOCK_TEST_CONFIG_DIR.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-precedence-e2e-") as tmp:
            tmp_path = Path(tmp)
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            cfg_cli = tmp_path / "cfg_cli"
            cfg_env = tmp_path / "cfg_env"
            cfg_test = tmp_path / "cfg_test"
            # Distinct observable search_popup_size presets: small (760x440) <
            # medium (860x500) < xlarge (1120x650)
            write_trust_config(cfg_cli, extra_ui={"search_popup_size": "small"})
            write_trust_config(cfg_env, extra_ui={"search_popup_size": "medium"})
            write_trust_config(cfg_test, extra_ui={"search_popup_size": "xlarge"})

            # 1. Triple: --config-dir + GRIDLOCK_CONFIG_DIR +
            # GRIDLOCK_TEST_CONFIG_DIR -> --config-dir (small) wins
            b_triple = _measure_popup_bounds(
                gridlock_bin,
                ws_dir,
                cli_config_dir=cfg_cli,
                gridlock_cfg_env=cfg_env,
                test_cfg_env=cfg_test,
            )

            # 2. Pair: --config-dir + GRIDLOCK_TEST_CONFIG_DIR -> --config-dir
            # (small) wins
            b_cli_test = _measure_popup_bounds(
                gridlock_bin,
                ws_dir,
                cli_config_dir=cfg_cli,
                gridlock_cfg_env=None,
                test_cfg_env=cfg_test,
            )

            # 3. Pair: GRIDLOCK_CONFIG_DIR + GRIDLOCK_TEST_CONFIG_DIR (no
            # --config-dir) -> GRIDLOCK_CONFIG_DIR (medium) wins
            b_env_test = _measure_popup_bounds(
                gridlock_bin,
                ws_dir,
                cli_config_dir=None,
                gridlock_cfg_env=cfg_env,
                test_cfg_env=cfg_test,
            )

            # 4. Single: GRIDLOCK_TEST_CONFIG_DIR only ->
            # GRIDLOCK_TEST_CONFIG_DIR (xlarge) wins
            b_test_only = _measure_popup_bounds(
                gridlock_bin,
                ws_dir,
                cli_config_dir=None,
                gridlock_cfg_env=None,
                test_cfg_env=cfg_test,
            )

            self.assertEqual(
                b_triple["width"],
                b_cli_test["width"],
                f"Expected --config-dir to win consistently: triple={b_triple}, cli+test={b_cli_test}",
            )
            self.assertLess(
                b_triple["width"],
                b_env_test["width"],
                f"Expected --config-dir (small={b_triple}) < GRIDLOCK_CONFIG_DIR (medium={b_env_test})",
            )
            self.assertLess(
                b_env_test["width"],
                b_test_only["width"],
                f"Expected GRIDLOCK_CONFIG_DIR (medium={b_env_test}) < GRIDLOCK_TEST_CONFIG_DIR (xlarge={b_test_only})",
            )
            self._rows.append(
                {
                    "check": "Config Precedence",
                    "details": (
                        f"--config-dir ({b_triple['width']}px) > "
                        f"GRIDLOCK_CONFIG_DIR ({b_env_test['width']}px) > "
                        f"GRIDLOCK_TEST_CONFIG_DIR ({b_test_only['width']}px)"
                    ),
                    "status": "PASS",
                }
            )

    def test_03_workspace_init_lua_sha256_pinning_cb_is_workspace_trusted(self) -> None:
        """Verify cbIsWorkspaceTrusted enforces SHA-256 pinning of
        .gridlock/init.lua in trusted_workspace_binaries.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        discovered = discover_native_plugins()
        lua_so = discovered.get("libgridlock_lua.so")
        if lua_so is None:
            self.skipTest("libgridlock_lua.so not built; skipping .gridlock/init.lua SHA-256 pinning test")

        with tempfile.TemporaryDirectory(prefix="gridlock-lua-pin-e2e-") as tmp:
            root = Path(tmp)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            (cfg_dir / "plugins").mkdir(parents=True, exist_ok=True)
            (ws_dir / ".gridlock").mkdir(parents=True, exist_ok=True)
            (ws_dir / "app.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            shutil.copy2(lua_so, cfg_dir / "plugins" / lua_so.name)

            canary = root / "lua_pin_canary.txt"
            init_path, init_sha = write_trusted_lua_canary(ws_dir / ".gridlock", canary, filename="init.lua")
            self.assertEqual(init_sha, compute_file_sha256(init_path))

            # 1. Workspace in trusted_workspaces, but .gridlock/init.lua NOT
            # SHA-256 pinned -> cbIsWorkspaceTrusted == false
            write_trust_config(cfg_dir, trusted_workspaces=[str(ws_dir.resolve())], trusted_binaries={})
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                time.sleep(0.8)
                _assert_frame_responsive(sess.frame)
                self.assertTrue(
                    verify_untrusted_blocked(canary)["blocked"],
                    "SECURITY VIOLATION: unpinned .gridlock/init.lua bypassed cbIsWorkspaceTrusted SHA-256 gate!",
                )
            self._rows.append(
                {
                    "check": "init.lua Unpinned Blocked",
                    "details": "trusted_workspaces alone denied io.open without SHA-256 pin",
                    "status": "PASS",
                }
            )

            # 2. Workspace in trusted_workspaces AND exact canonical
            # .gridlock/init.lua SHA-256 pinned -> trusted
            write_trust_config(
                cfg_dir,
                trusted_workspaces=[str(ws_dir.resolve())],
                trusted_binaries={str(init_path.resolve()): init_sha},
            )
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wait_for(
                    lambda: canary.is_file(),
                    timeout=6.0,
                    interval=0.1,
                    description="SHA-256 pinned .gridlock/init.lua executed trusted and wrote canary",
                )
                txt = canary.read_text(encoding="utf-8")
                self.assertIn("TRUSTED_LUA_CANARY_OK", txt)
                self.assertIn("trusted=true", txt)
                _assert_frame_responsive(sess.frame)
            self._rows.append(
                {
                    "check": "init.lua SHA-256 Pinned",
                    "details": f"cbIsWorkspaceTrusted=true ({init_sha[:12]}...)",
                    "status": "PASS",
                }
            )

            # 3. Tamper .gridlock/init.lua after pinning (digest mismatch) ->
            # MUST revert to sandboxed
            canary.unlink()
            atomic_write_text(init_path, init_path.read_text(encoding="utf-8") + "\n-- tampered post-pin\n")
            self.assertNotEqual(compute_file_sha256(init_path), init_sha)
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                time.sleep(0.8)
                _assert_frame_responsive(sess.frame)
                self.assertTrue(
                    verify_untrusted_blocked(canary)["blocked"],
                    "SECURITY VIOLATION: tampered .gridlock/init.lua remained trusted despite SHA-256 mismatch!",
                )
            self._rows.append(
                {
                    "check": "init.lua Tamper Blocked",
                    "details": "post-pin SHA-256 drift revoked cbIsWorkspaceTrusted",
                    "status": "PASS",
                }
            )

    def test_04_safe_file_loader_4mib_refusal_and_no_global_program_args(self) -> None:
        """Verify SafeFileLoader refuses >4 MiB configs on reload/startup and
        programArgs never leak to config.toml.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-safe-loader-e2e-") as tmp:
            root = Path(tmp)
            ws_dir = root / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            # Part A1: Live hot-reload refusal of >4 MiB config.toml (keeping
            # last valid small settings).
            cfg_live = root / "cfg_live_4mib"
            write_trust_config(cfg_live, extra_ui={"search_popup_size": "small"})
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_live)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                if wid:
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.25)
                dlg_before, _, _, esc_before = _open_toolbar_search_everywhere(sess, wid)
                time.sleep(0.15)
                w_before = _node_bounds(dlg_before)["width"]
                _dismiss_search_everywhere(sess, esc_before, use_escape_key=False)

                oversized_reload = build_oversized_toml_payload(sentinel_popup_size="xlarge")
                self.assertGreater(len(oversized_reload.encode("utf-8")), 4 * 1024 * 1024)
                atomic_write_text(cfg_live / "config.toml", oversized_reload)

                wait_for(
                    lambda: any(
                        ("Config reload failed" in txt)
                        and ("exceeds safe text limit" in txt or "4.0 MiB" in txt)
                        for txt in _read_status_bar_texts(sess.frame)
                    ),
                    timeout=6.0,
                    interval=0.15,
                    description="SafeFileLoader >4 MiB config reload refusal in status bar",
                )
                dlg_after, _, _, esc_after = _open_toolbar_search_everywhere(sess, wid)
                time.sleep(0.15)
                w_after = _node_bounds(dlg_after)["width"]
                _dismiss_search_everywhere(sess, esc_after, use_escape_key=False)
                self.assertEqual(
                    w_after,
                    w_before,
                    f"Oversized >4 MiB config reload must keep last valid small preset ({w_before}px), got {w_after}px",
                )
                _assert_frame_responsive(sess.frame)
            self._rows.append(
                {
                    "check": "SafeFileLoader >4MiB Reload",
                    "details": f"refused >4 MiB reload; kept small ({w_after}px)",
                    "status": "PASS",
                }
            )

            # Part A2: Startup refusal of >4 MiB config.toml (falls back to
            # default large instead of small).
            cfg_boot = root / "cfg_boot_4mib"
            cfg_boot.mkdir(parents=True, exist_ok=True)
            oversized_boot = build_oversized_toml_payload(sentinel_popup_size="small")
            atomic_write_text(cfg_boot / "config.toml", oversized_boot)
            b_boot = _measure_popup_bounds(
                gridlock_bin,
                ws_dir,
                cli_config_dir=cfg_boot,
                gridlock_cfg_env=None,
                test_cfg_env=None,
            )
            self.assertGreater(
                b_boot["width"],
                w_before,
                f"Startup >4 MiB config.toml (small) must be refused and fall back to default large > {w_before}px, got {b_boot}",
            )
            self._rows.append(
                {
                    "check": "SafeFileLoader >4MiB Startup",
                    "details": f"refused >4 MiB config; default width {b_boot['width']}px > {w_before}px",
                    "status": "PASS",
                }
            )

            # Part B: programArgs scoped to workspace .gridlock/settings.toml
            # and NEVER written to global config.toml.
            cfg_args = root / "cfg_prog_args"
            cfg_args.mkdir(parents=True, exist_ok=True)
            ws_args = root / "ws_prog_args"
            ws_args.mkdir(parents=True, exist_ok=True)
            src_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
            if src_bin.is_file():
                target_bin = ws_args / "c17_demo_probe"
                shutil.copy2(src_bin, target_bin)
            else:
                cc = shutil.which("cc") or shutil.which("gcc")
                if not cc:
                    self.skipTest("No target binary or C compiler available for programArgs isolation test")
                c_src = ws_args / "tiny.c"
                c_src.write_text("int main(int argc, char **argv) { (void)argv; return argc - argc; }\n", encoding="utf-8")
                target_bin = ws_args / "tiny_probe"
                subprocess.run([cc, "-O0", "-g", str(c_src), "-o", str(target_bin)], check=True, shell=False, timeout=15)

            sentinel_arg = "NO_GLOBAL_LEAK_74"
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_args,
                extra_args=[
                    "--config-dir",
                    str(cfg_args),
                    str(target_bin),
                    "--",
                    f"--e2e-arg-sentinel={sentinel_arg}",
                    "--beta",
                ],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _assert_frame_responsive(sess.frame)
                ws_settings = ws_args / ".gridlock" / "settings.toml"
                wait_for(
                    lambda: ws_settings.is_file() and sentinel_arg in ws_settings.read_text(encoding="utf-8"),
                    timeout=6.0,
                    interval=0.15,
                    description="workspace .gridlock/settings.toml persisting programArgs",
                )

            audit = audit_global_config_no_program_args(cfg_args, sentinel_arg)
            self.assertTrue(
                audit["clean"],
                f"SECURITY VIOLATION: programArgs leaked into global config! {audit}",
            )
            self.assertIn("config.toml", audit["checked_files"])
            self._rows.append(
                {
                    "check": "programArgs Isolation",
                    "details": "saved in .gridlock/settings.toml; 0 leak in global config.toml",
                    "status": "PASS",
                }
            )

    def test_05_file_menu_trust_workspace_grant_cancel_and_revoke(self) -> None:
        """Verify File -> Project & Config -> Trust Workspace grant, cancel,
        label transitions, config.toml persistence, and live banner revocation.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-file-trust-e2e-") as tmp:
            cfg_dir = Path(tmp) / "cfg"
            ws_dir = Path(tmp) / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            ws_canon = str(ws_dir.resolve())
            write_trust_config(cfg_dir, trusted_workspaces=[], trusted_binaries={})

            with GridLockSession(
                gridlock_bin=gridlock_bin, workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)], timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                assert sess.pid is not None
                mb = find_first(sess.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb, "Menu bar not found")
                file_report = audit_menu_bar_hygiene(
                    mb, expected_menus=("File",), max_direct_items=12, max_submenu_depth=1
                )
                self.assertIn("Project & Config", file_report["File"]["submenus"])
                file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                proj_cfg = find_first(file_menu, role="menu item", name="Project & Config", max_depth=4)
                self.assertIsNotNone(proj_cfg, "File -> Project & Config submenu missing")

                def _trust_item(expected_name: str) -> Any:
                    return wait_for(
                        lambda: find_first(proj_cfg, role="menu item", name=expected_name, max_depth=4),
                        timeout=4.0, interval=0.05, description=f"File -> Project & Config -> {expected_name}",
                    )

                def _click_trust_dialog(menu_label: str, dlg_title: str, btn_name: str, *, caps: bool) -> None:
                    dlg, helper = _open_menu_dialog(
                        sess.app, sess.frame, sess.pid, "File", "Project & Config", menu_label,
                        title_contains=dlg_title, timeout=6.0,
                    )
                    try:
                        validate_trust_dialog_content(
                            collect_dialog_label_texts(dlg), ws_canon, expect_capabilities=caps
                        )
                        btn = find_first(dlg, role="button", name=btn_name, max_depth=8)
                        self.assertIsNotNone(btn, f"Button {btn_name!r} missing in {dlg_title!r}")
                        invoke_action(btn, "Press")
                        wait_for(
                            lambda: find_visible_dialog(sess.app, sess.frame, title_contains=dlg_title) is None,
                            timeout=5.0, interval=0.1, description=f"{dlg_title} closed via {btn_name}",
                        )
                    finally:
                        _finish_helper(helper)

                # 1. Untrusted: label reads 'Trust Workspace...', banner is visible; Cancel leaves untrusted
                self.assertTrue(is_enabled(_trust_item("Trust Workspace...")))
                _assert_launch_dialog_trust_banner(sess, expected_visible=True)
                _click_trust_dialog("Trust Workspace...", "Trust Workspace", "Cancel", caps=True)
                self.assertNotIn(ws_canon, read_trusted_workspaces(cfg_dir))
                self.assertIsNotNone(_trust_item("Trust Workspace..."))

                # 2. Confirm trust -> persisted in config.toml, label flips, untrusted banner hides
                _click_trust_dialog("Trust Workspace...", "Trust Workspace", "Trust Workspace", caps=True)
                wait_for(
                    lambda: ws_canon in read_trusted_workspaces(cfg_dir),
                    timeout=5.0, interval=0.1, description="trusted_workspaces persisted in config.toml",
                )
                self.assertTrue(is_enabled(_trust_item("Manage Workspace Trust...")))
                _assert_launch_dialog_trust_banner(sess, expected_visible=False)

                # 3. Keep Trusted preserves trust; Revoke Trust removes it & restores untrusted banner
                _click_trust_dialog("Manage Workspace Trust...", "Manage Workspace Trust", "Keep Trusted", caps=False)
                self.assertIn(ws_canon, read_trusted_workspaces(cfg_dir))
                self.assertIsNotNone(_trust_item("Manage Workspace Trust..."))
                _click_trust_dialog("Manage Workspace Trust...", "Manage Workspace Trust", "Revoke Trust", caps=False)
                wait_for(
                    lambda: ws_canon not in read_trusted_workspaces(cfg_dir),
                    timeout=5.0, interval=0.1, description="workspace removed from trusted_workspaces",
                )
                self.assertTrue(is_enabled(_trust_item("Trust Workspace...")))
                _assert_launch_dialog_trust_banner(sess, expected_visible=True)
                _assert_frame_responsive(sess.frame)

            self._rows.append({
                "check": "File Menu Trust Flow",
                "details": "Cancel -> Trust -> Keep -> Revoke synced config.toml & banner",
                "status": "PASS",
            })


if __name__ == "__main__":
    unittest.main()
