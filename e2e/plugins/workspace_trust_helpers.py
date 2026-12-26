"""Helper utilities for e2e/plugins/test_gui_workspace_trust.py."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
import tomllib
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
from e2e.common.pyatspi_harness import GridLockSession  # noqa: E402
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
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
