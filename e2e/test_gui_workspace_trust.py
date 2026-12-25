"""Live pyatspi GUI tests for GridLock workspace plugin trust gating and config-dir override precedence."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_first,
    invoke_action,
    wait_for,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402
from e2e.test_gui_config_autoreload import atomic_write_text  # noqa: E402
from e2e.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.test_gui_search_everywhere import (  # noqa: E402
    _dismiss_search_everywhere,
    _node_bounds,
    _open_toolbar_search_everywhere,
)
from e2e.test_gui_sessions_and_resilience import _assert_frame_responsive  # noqa: E402


def build_precedence_env(
    base_env: Mapping[str, str],
    gridlock_cfg: str | Path | None = None,
    test_cfg: str | Path | None = None,
) -> dict[str, str]:
    """Build a copy of base_env with GRIDLOCK_CONFIG_DIR and GRIDLOCK_TEST_CONFIG_DIR cleanly set/cleared."""
    env = dict(base_env)
    env.pop("GRIDLOCK_CONFIG_DIR", None)
    env.pop("GRIDLOCK_TEST_CONFIG_DIR", None)
    if gridlock_cfg is not None and str(gridlock_cfg).strip():
        env["GRIDLOCK_CONFIG_DIR"] = str(gridlock_cfg)
    if test_cfg is not None and str(test_cfg).strip():
        env["GRIDLOCK_TEST_CONFIG_DIR"] = str(test_cfg)
    return env


def verify_untrusted_blocked(sentinel_path: str | Path) -> dict[str, Any]:
    """Verify an untrusted workspace plugin/binary did NOT execute side effects on disk."""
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
    """Atomically write an isolated config.toml containing [plugins] workspace trust and optional [ui] settings."""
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


def format_trust_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for workspace trust and config-dir precedence checks."""
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _compile_probe_plugin_so(ws_dir: Path, sentinel_path: Path) -> tuple[Path, str]:
    """Compile a minimal harmless .so whose ELF constructor writes sentinel_path ONLY if dlopen'd."""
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
    """Launch GridLock under exact CLI/env config precedence and measure Search Everywhere popup geometry."""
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
    """Live AT-SPI2 security tests for workspace plugin SHA-256 trust gating and config-dir precedence."""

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
        """Verify untrusted workspace .so ELF constructor never executes, while SHA-256 trusted .so loads cleanly."""
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-trust-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            sentinel = tmp_path / "plugin_ctor_executed.sentinel"
            so_path, sha256_hex = _compile_probe_plugin_so(ws_dir, sentinel)

            # 1. Untrusted workspace: empty trust table -> .so MUST NOT be dlopen'd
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

            # 3. Explicitly trusted workspace + matching canonical path & SHA-256 -> ALLOWED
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
        """Verify strict precedence: --config-dir > GRIDLOCK_CONFIG_DIR > GRIDLOCK_TEST_CONFIG_DIR."""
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
            # Distinct observable search_popup_size presets: small (760x440) < medium (860x500) < xlarge (1120x650)
            write_trust_config(cfg_cli, extra_ui={"search_popup_size": "small"})
            write_trust_config(cfg_env, extra_ui={"search_popup_size": "medium"})
            write_trust_config(cfg_test, extra_ui={"search_popup_size": "xlarge"})

            # 1. Triple: --config-dir + GRIDLOCK_CONFIG_DIR + GRIDLOCK_TEST_CONFIG_DIR -> --config-dir (small) wins
            b_triple = _measure_popup_bounds(
                gridlock_bin,
                ws_dir,
                cli_config_dir=cfg_cli,
                gridlock_cfg_env=cfg_env,
                test_cfg_env=cfg_test,
            )

            # 2. Pair: --config-dir + GRIDLOCK_TEST_CONFIG_DIR -> --config-dir (small) wins
            b_cli_test = _measure_popup_bounds(
                gridlock_bin,
                ws_dir,
                cli_config_dir=cfg_cli,
                gridlock_cfg_env=None,
                test_cfg_env=cfg_test,
            )

            # 3. Pair: GRIDLOCK_CONFIG_DIR + GRIDLOCK_TEST_CONFIG_DIR (no --config-dir) -> GRIDLOCK_CONFIG_DIR (medium) wins
            b_env_test = _measure_popup_bounds(
                gridlock_bin,
                ws_dir,
                cli_config_dir=None,
                gridlock_cfg_env=cfg_env,
                test_cfg_env=cfg_test,
            )

            # 4. Single: GRIDLOCK_TEST_CONFIG_DIR only -> GRIDLOCK_TEST_CONFIG_DIR (xlarge) wins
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


if __name__ == "__main__":
    unittest.main()
