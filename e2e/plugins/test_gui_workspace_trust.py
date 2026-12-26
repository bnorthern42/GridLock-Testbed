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

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    GridLockSession,
    invoke_action,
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
    _dismiss_search_everywhere,
    _node_bounds,
    _open_toolbar_search_everywhere,
)
from e2e.plugins.test_gui_plugin_abi_and_lockfile import (  # noqa: E402
    discover_native_plugins,
    write_trusted_lua_canary,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


def build_precedence_env(
    base_env: Mapping[str, str],
    gridlock_cfg: str | Path | None = None,
    test_cfg: str | Path | None = None,
) -> dict[str, str]:
    """Build a copy of base_env with GRIDLOCK_CONFIG_DIR and
    GRIDLOCK_TEST_CONFIG_DIR cleanly set/cleared.
    """
    env = dict(base_env)
    env.pop("GRIDLOCK_CONFIG_DIR", None)
    env.pop("GRIDLOCK_TEST_CONFIG_DIR", None)
    if gridlock_cfg is not None and str(gridlock_cfg).strip():
        env["GRIDLOCK_CONFIG_DIR"] = str(gridlock_cfg)
    if test_cfg is not None and str(test_cfg).strip():
        env["GRIDLOCK_TEST_CONFIG_DIR"] = str(test_cfg)
    return env


def verify_untrusted_blocked(sentinel_path: str | Path) -> dict[str, Any]:
    """Verify an untrusted workspace plugin/binary did NOT execute side effects on
    disk.
    """
    p = Path(sentinel_path)
    exists = p.exists()
    return {
        "blocked": not exists,
        "sentinel_exists": exists,
        "path": str(p),
    }


def _toml_escape(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def write_trust_config(
    config_dir: str | Path,
    trusted_workspaces: Sequence[str | Path] = (),
    trusted_binaries: Mapping[str | Path, str] | None = None,
    *,
    extra_ui: Mapping[str, str] | None = None,
) -> Path:
    """Atomically write an isolated config.toml containing [plugins] workspace
    trust and optional [ui] settings.
    """
    cfg_root = Path(config_dir).resolve()
    cfg_root.mkdir(parents=True, exist_ok=True)

    ws_list = ", ".join(f'"{_toml_escape(str(w))}"' for w in trusted_workspaces)
    lines: list[str] = ["schema_version = 1", ""]

    if extra_ui:
        lines.append("[ui]")
        for k in sorted(extra_ui.keys()):
            lines.append(f'{k} = "{_toml_escape(str(extra_ui[k]))}"')
        lines.append("")

    lines.append("[plugins]")
    lines.append(f"trusted_workspaces = [{ws_list}]")
    lines.append("")
    lines.append("[plugins.trusted_workspace_binaries]")
    if trusted_binaries:
        for bin_path in sorted(trusted_binaries.keys(), key=lambda x: str(x)):
            sha = str(trusted_binaries[bin_path]).strip().lower()
            lines.append(f'"{_toml_escape(str(bin_path))}" = "{_toml_escape(sha)}"')
    lines.append("")

    return atomic_write_text(cfg_root / "config.toml", "\n".join(lines))


def compute_file_sha256(path: str | Path) -> str:
    """Compute the lowercase SHA-256 hex digest of a file."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest().lower()


def build_oversized_toml_payload(
    min_bytes: int = 4 * 1024 * 1024 + 65536,
    *,
    sentinel_popup_size: str = "xlarge",
) -> str:
    """Build a syntactically valid schema_version=1 TOML config exceeding
    SafeFileLoader's 4 MiB limit.
    """
    header = (
        "schema_version = 1\n\n"
        "[ui]\n"
        f'search_popup_size = "{_toml_escape(sentinel_popup_size)}"\n\n'
    )
    pad_line = "# " + ("A" * 124) + "\n"
    pad_line_len = len(pad_line.encode("utf-8"))
    remaining = max(0, int(min_bytes) - len(header.encode("utf-8")))
    repeats = (remaining // pad_line_len) + 2
    return header + (pad_line * repeats)


def _walk_toml_keys(node: Any, prefix: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            full = f"{prefix}.{k}" if prefix else str(k)
            found.append(full)
            found.extend(_walk_toml_keys(v, full))
    elif isinstance(node, list):
        for item in node:
            found.extend(_walk_toml_keys(item, prefix))
    return found


def audit_global_config_no_program_args(
    config_dir: str | Path,
    sentinel_arg: str,
) -> dict[str, Any]:
    """Audit global config.toml and debugger.conf to assert programArgs never leak
    globally.
    """
    cfg_root = Path(config_dir)
    violations: list[str] = []
    checked_files: list[str] = []
    forbidden_leaf_keys = {"programargs", "programarguments", "targetarguments", "target_args"}

    cfg_toml = cfg_root / "config.toml"
    if cfg_toml.is_file():
        checked_files.append("config.toml")
        raw = cfg_toml.read_text(encoding="utf-8", errors="replace")
        if sentinel_arg and sentinel_arg in raw:
            violations.append(f"config.toml contains programArgs sentinel '{sentinel_arg}'")
        try:
            parsed = tomllib.loads(raw)
        except tomllib.TOMLDecodeError as exc:
            violations.append(f"config.toml invalid TOML: {exc}")
        else:
            for dotted in _walk_toml_keys(parsed):
                leaf = dotted.rsplit(".", 1)[-1].lower()
                if leaf in forbidden_leaf_keys:
                    violations.append(f"config.toml contains forbidden global key '{dotted}'")

    dbg_conf = cfg_root / "debugger.conf"
    if dbg_conf.is_file():
        checked_files.append("debugger.conf")
        raw_ini = dbg_conf.read_text(encoding="utf-8", errors="replace")
        if sentinel_arg and sentinel_arg in raw_ini:
            violations.append(f"debugger.conf contains programArgs sentinel '{sentinel_arg}'")
        for line in raw_ini.splitlines():
            key_part = line.split("=", 1)[0].strip().lower()
            if key_part in ("targetarguments", "programarguments", "programargs"):
                violations.append(f"debugger.conf contains forbidden global key '{line.strip()}'")

    return {
        "clean": not violations,
        "violations": violations,
        "checked_files": checked_files,
    }


def format_trust_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for workspace trust and config-dir
    precedence checks.
    """
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _compile_probe_plugin_so(
    ws_dir: Path,
    sentinel_path: Path,
) -> tuple[Path, str]:
    """Compile a minimal harmless .so whose ELF constructor writes sentinel_path
    ONLY if dlopen'd.
    """
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        raise RuntimeError("C compiler (cc/gcc/clang) not found to build workspace plugin probe .so")
    plugins_dir = ws_dir / ".gridlock" / "plugins"
    plugins_dir.mkdir(parents=True, exist_ok=True)
    src_path = ws_dir / "trust_probe_src.c"
    so_path = plugins_dir / "libtrust_probe.so"
    escaped = str(sentinel_path.resolve()).replace("\\", "\\\\").replace('"', '\\"')
    src_path.write_text(
        "#include <stdio.h>\n"
        "__attribute__((constructor))\n"
        "static void gridlock_trust_probe_ctor(void) {\n"
        f'    FILE *f = fopen("{escaped}", "w");\n'
        '    if (f) { fputs("trusted_ctor_executed\\n", f); fclose(f); }\n'
        "}\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [cc, "-shared", "-fPIC", "-O0", "-g", str(src_path), "-o", str(so_path)],
        capture_output=True,
        text=True,
        shell=False,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0 or not so_path.is_file():
        raise RuntimeError(f"Failed to compile probe plugin .so: {proc.stderr or proc.stdout}")
    sha256_hex = hashlib.sha256(so_path.read_bytes()).hexdigest().lower()
    return so_path.resolve(), sha256_hex


def _measure_popup_bounds(
    gridlock_bin: str,
    ws_dir: Path,
    *,
    cli_config_dir: Path | None,
    gridlock_cfg_env: Path | None,
    test_cfg_env: Path | None,
) -> dict[str, int]:
    """Launch GridLock under exact CLI/env config precedence and measure Search
    Everywhere popup geometry.
    """
    saved_env = {
        "GRIDLOCK_CONFIG_DIR": os.environ.get("GRIDLOCK_CONFIG_DIR"),
        "GRIDLOCK_TEST_CONFIG_DIR": os.environ.get("GRIDLOCK_TEST_CONFIG_DIR"),
    }
    new_env = build_precedence_env(os.environ, gridlock_cfg=gridlock_cfg_env, test_cfg=test_cfg_env)
    for key in ("GRIDLOCK_CONFIG_DIR", "GRIDLOCK_TEST_CONFIG_DIR"):
        if key in new_env:
            os.environ[key] = new_env[key]
        else:
            os.environ.pop(key, None)

    extra_args = ["--config-dir", str(cli_config_dir)] if cli_config_dir is not None else []
    try:
        with GridLockSession(
            gridlock_bin=gridlock_bin,
            workspace=ws_dir,
            extra_args=extra_args,
            timeout=15.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        ) as sess:
            wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
            if wid:
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)
            dlg, _edit, _plist, esc_btn = _open_toolbar_search_everywhere(sess, wid)
            time.sleep(0.15)
            bounds = _node_bounds(dlg)
            _dismiss_search_everywhere(sess, esc_btn, use_escape_key=False)
            _assert_frame_responsive(sess.frame)
            return bounds
    finally:
        for key, prev in saved_env.items():
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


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


if __name__ == "__main__":
    unittest.main()
