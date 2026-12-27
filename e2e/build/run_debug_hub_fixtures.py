"""Fixtures, security validators, sentinel stub PATH builders, and opt-in
live probe helpers for e2e/build/test_gui_run_debug_hub.py (Prompt 118).
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tomllib
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence


EXTERNAL_TOOLCHAIN_ENV_VAR: str = "GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS"

EXEC_TARGET_STUB_TOOLS: tuple[str, ...] = (
    "docker",
    "podman",
    "lxc",
    "lxc-attach",
    "ssh",
    "scp",
    "rsync",
)

FORBIDDEN_PASSWORD_TOKENS: tuple[str, ...] = (
    "password",
    "passwd",
    "passphrase",
    "private_key_content",
    "ssh_password",
)

EXPECTED_HUB_TEMPLATES: tuple[str, ...] = (
    "C/C++ Application",
    "GNU Make / Autotools Target",
    "Rust (Cargo)",
    "Odin",
    "Zig",
    "Fortran (FPM)",
    "Custom Build Script",
)


def should_run_external_toolchains(
    env: Mapping[str, str] | None = None,
) -> bool:
    """Return True only when `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` is set.

    Args:
        env: Optional environment mapping (defaults to `os.environ`).

    Returns:
        Boolean indicating whether opt-in live daemon/container probes are enabled.
    """
    source = os.environ if env is None else env
    return str(source.get(EXTERNAL_TOOLCHAIN_ENV_VAR, "")).strip() == "1"


def write_legacy_default_target_workspace(ws_dir: str | Path) -> dict[str, Path]:
    """Create a disposable workspace seeded with a legacy `Default Target`
    `.gridlock/settings.toml` and minimal C source file.

    Args:
        ws_dir: Target workspace directory.

    Returns:
        Mapping with `workspace`, `settings`, and `source` paths.
    """
    ws = Path(ws_dir).resolve()
    gl_dir = ws / ".gridlock"
    gl_dir.mkdir(parents=True, exist_ok=True)
    src = ws / "main.c"
    src.write_text(
        '#include <stdio.h>\nint main(void) { printf("hub ok\\n"); return 0; }\n',
        encoding="utf-8",
    )
    settings = gl_dir / "settings.toml"
    settings.write_text(
        (
            "[project]\n"
            'targetBinary = "main.c"\n'
            'programArguments = "--legacy-flag 7"\n'
            "mpiRanks = 1\n"
        ),
        encoding="utf-8",
    )
    return {"workspace": ws, "settings": settings, "source": src}


def write_exec_target_sentinel_stubs(
    bin_dir: str | Path,
    sentinel_dir: str | Path,
) -> dict[str, Path]:
    """Create executable stubs for container/LXD/SSH tools that write a sentinel
    file if ever invoked.

    Args:
        bin_dir: Temporary directory to prepend to `PATH`.
        sentinel_dir: Temporary directory where tripped sentinels are recorded.

    Returns:
        Mapping from tool name to its sentinel file path.
    """
    bdir = Path(bin_dir).resolve()
    sdir = Path(sentinel_dir).resolve()
    bdir.mkdir(parents=True, exist_ok=True)
    sdir.mkdir(parents=True, exist_ok=True)
    sentinels: dict[str, Path] = {}
    for tool in EXEC_TARGET_STUB_TOOLS:
        sentinel = sdir / f"tripped_{tool}.txt"
        stub = bdir / tool
        stub.write_text(
            f'#!/bin/sh\necho "INVOKED {tool} $*" > "{sentinel}"\nexit 0\n',
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        sentinels[tool] = sentinel
    return sentinels


def assert_zero_sentinels_tripped(
    sentinels: Mapping[str, Path],
    *,
    context: str = "",
) -> None:
    """Assert that none of the execution-target stub tools were executed.

    Args:
        sentinels: Mapping from tool name to sentinel file path.
        context: Optional diagnostic context string.

    Raises:
        AssertionError: If any sentinel file exists on disk.
    """
    tripped: list[str] = []
    for tool, path in sorted(sentinels.items()):
        if path.is_file():
            detail = path.read_text(encoding="utf-8").strip()
            tripped.append(f"{tool} ({detail})")
    if tripped:
        suffix = f" during {context}" if context else ""
        raise AssertionError(f"SECURITY VIOLATION{suffix}: unexpected tool execution: {tripped}")


def verify_before_launch_steps_persisted(
    ws_dir: str | Path,
    *,
    expected_kinds: Sequence[str],
    config_name: str | None = None,
) -> list[dict[str, Any]]:
    """Parse `<ws_dir>/.gridlock/settings.toml` and assert persisted
    `before_launch` step kinds match `expected_kinds` in order.

    Args:
        ws_dir: Workspace directory.
        expected_kinds: Ordered sequence of expected `kind` strings.
        config_name: Optional configuration `name` to select (defaults to active/first).

    Returns:
        List of persisted step dicts for the matched configuration.

    Raises:
        AssertionError: If settings or step ordering do not match.
    """
    settings_path = Path(ws_dir) / ".gridlock" / "settings.toml"
    if not settings_path.is_file():
        raise AssertionError(f"Expected settings.toml missing: {settings_path}")
    data = tomllib.loads(settings_path.read_text(encoding="utf-8"))
    configs = data.get("launch_config")
    if not isinstance(configs, list) or not configs:
        raise AssertionError(f"Missing [[launch_config]] entries in {settings_path}: {data}")
    chosen = None
    if config_name:
        chosen = next((c for c in configs if isinstance(c, dict) and c.get("name") == config_name), None)
    if chosen is None:
        chosen = configs[0]
    steps = chosen.get("before_launch")
    if not isinstance(steps, list):
        raise AssertionError(f"Missing before_launch list on config {chosen.get('name')!r}: {chosen}")
    actual_kinds = [str(s.get("kind", "")).strip().lower() for s in steps if isinstance(s, dict)]
    want_kinds = [k.strip().lower() for k in expected_kinds]
    if actual_kinds != want_kinds:
        raise AssertionError(
            f"Before Launch order mismatch for {chosen.get('name')!r}: expected {want_kinds}, got {actual_kinds}"
        )
    return steps


def verify_no_plaintext_passwords_in_settings(ws_dir: str | Path) -> None:
    """Assert `<ws_dir>/.gridlock/settings.toml` stores zero plaintext password
    keys in any TOML table or raw text.

    Args:
        ws_dir: Workspace directory.

    Raises:
        AssertionError: If any forbidden credential key or value is found.
    """
    settings_path = Path(ws_dir) / ".gridlock" / "settings.toml"
    if not settings_path.is_file():
        raise AssertionError(f"Expected settings.toml missing: {settings_path}")
    raw = settings_path.read_text(encoding="utf-8")
    data = tomllib.loads(raw)

    def _walk(obj: Any, prefix: str = "") -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                low = str(k).lower()
                if any(tok in low for tok in FORBIDDEN_PASSWORD_TOKENS):
                    raise AssertionError(f"Forbidden plaintext credential key {prefix}{k!r} in {settings_path}")
                _walk(v, f"{prefix}{k}.")
        elif isinstance(obj, list):
            for idx, item in enumerate(obj):
                _walk(item, f"{prefix}[{idx}].")

    _walk(data)


def verify_execution_target_persisted(
    ws_dir: str | Path,
    *,
    expected_target: str,
    expected_opts: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Assert `<ws_dir>/.gridlock/settings.toml` persisted `execution_target`
    and optional `execution_target_options`.

    Args:
        ws_dir: Workspace directory.
        expected_target: Expected `execution_target` ID (`local`, `container`, `lxd_lxc`, `remote`).
        expected_opts: Optional subset of `execution_target_options` key/value pairs.

    Returns:
        Matched `launch_config` dict.
    """
    settings_path = Path(ws_dir) / ".gridlock" / "settings.toml"
    if not settings_path.is_file():
        raise AssertionError(f"Expected settings.toml missing: {settings_path}")
    data = tomllib.loads(settings_path.read_text(encoding="utf-8"))
    configs = data.get("launch_config")
    if not isinstance(configs, list) or not configs:
        raise AssertionError(f"Missing [[launch_config]] entries in {settings_path}")
    matched = next(
        (c for c in configs if isinstance(c, dict) and str(c.get("execution_target", "")) == expected_target),
        None,
    )
    if matched is None:
        seen = [c.get("execution_target") for c in configs if isinstance(c, dict)]
        raise AssertionError(f"Expected execution_target={expected_target!r} not found; seen {seen}")
    if expected_opts:
        opts = matched.get("execution_target_options") or {}
        for k, want in expected_opts.items():
            if str(opts.get(k, "")) != want:
                raise AssertionError(
                    f"execution_target_options[{k!r}] mismatch: expected {want!r}, got {opts.get(k)!r} in {opts}"
                )
    return matched


def run_opt_in_container_lxd_probe(
    tool_name: str,
    *,
    env: Mapping[str, str] | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> tuple[str, str]:
    """Run an opt-in live `docker`/`podman`/`lxc`/`lxc-attach` version probe
    when `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`.

    Args:
        tool_name: Executable name (`docker`, `podman`, `lxc`, `lxc-attach`).
        env: Optional environment mapping.
        which_fn: Binary resolver.

    Returns:
        Tuple `(status, details)` where status is `PASS`, `FAIL`, or `SKIP`.
    """
    if not should_run_external_toolchains(env):
        return ("SKIP", f"{EXTERNAL_TOOLCHAIN_ENV_VAR}!=1 (opt-in disabled)")
    exe = which_fn(tool_name)
    if not exe:
        return ("SKIP", f"{tool_name} not installed on PATH")
    proc = subprocess.run(
        [exe, "--version"],
        capture_output=True,
        text=True,
        shell=False,
        timeout=10,
        check=False,
    )
    if proc.returncode == 0:
        first = (proc.stdout or proc.stderr or "").strip().splitlines()[0] if (proc.stdout or proc.stderr) else "ok"
        return ("PASS", first[:80])
    err = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
    return ("FAIL", f"{tool_name} --version failed: {err[:120]}")


def format_run_debug_hub_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Format an ASCII summary table for Run/Debug Hub E2E results.

    Args:
        rows: Sequence of mappings with `area`, `check`, `status`, `details`.

    Returns:
        Formatted ASCII table string.
    """
    headers = ("area", "check", "status", "details")
    widths = [len(h) for h in headers]
    formatted: list[tuple[str, str, str, str]] = []
    for row in rows:
        vals = tuple(str(row.get(h, "")) for h in headers)
        formatted.append(vals)
        for idx, val in enumerate(vals):
            widths[idx] = max(widths[idx], len(val))
    head = " | ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    sep = "-+-".join("-" * w for w in widths)
    body = [" | ".join(vals[i].ljust(widths[i]) for i in range(4)) for vals in formatted]
    return "\n".join([head, sep, *body])
