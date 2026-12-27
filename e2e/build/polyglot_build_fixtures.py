"""Disposable polyglot build-provider fixtures, stub tool PATH helpers,
sentinel checks, and opt-in external build runners for
e2e/build/test_gui_polyglot_build_providers.py (`T-062`).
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

PROVIDER_FIXTURE_KEYS: tuple[str, ...] = (
    "bazel",
    "ninja",
    "fpm",
    "spack",
    "xmake",
)

PROVIDER_STUB_EXPECTED_TOKENS: dict[str, tuple[str, str]] = {
    "bazel": ("bazel", "GRIDLOCK_STUB_BAZEL"),
    "ninja": ("ninja", "GRIDLOCK_STUB_NINJA"),
    "fpm": ("fpm", "GRIDLOCK_STUB_FPM"),
    "spack": ("spack", "GRIDLOCK_STUB_SPACK"),
    "xmake": ("xmake", "GRIDLOCK_STUB_XMAKE"),
}


def should_run_external_toolchains(
    env: Mapping[str, str] | None = None,
) -> bool:
    """Return True only when `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` is set.

    Args:
        env: Optional environment mapping (defaults to `os.environ`).

    Returns:
        Boolean indicating whether opt-in live external builds are enabled.
    """
    source = os.environ if env is None else env
    return str(source.get(EXTERNAL_TOOLCHAIN_ENV_VAR, "")).strip() == "1"


def write_cargo_project(
    ws_dir: str | Path,
    *,
    pkg_name: str = "demo_rust_pkg",
) -> dict[str, Path]:
    """Write a minimal disposable Cargo/Rust project into `ws_dir`.

    Args:
        ws_dir: Target workspace directory.
        pkg_name: Cargo package and binary name.

    Returns:
        Mapping with `manifest` and `source` paths.
    """
    ws = Path(ws_dir)
    (ws / "src").mkdir(parents=True, exist_ok=True)
    manifest = ws / "Cargo.toml"
    manifest.write_text(
        (
            "[package]\n"
            f'name = "{pkg_name}"\n'
            'version = "0.1.0"\n'
            'edition = "2021"\n\n'
            "[features]\n"
            'default = ["fast_math"]\n'
            "fast_math = []\n"
        ),
        encoding="utf-8",
    )
    src = ws / "src" / "main.rs"
    src.write_text(
        'fn main() {\n    println!("cargo ok");\n}\n',
        encoding="utf-8",
    )
    return {"manifest": manifest, "source": src}


def write_odin_project(
    ws_dir: str | Path,
    *,
    include_sentinel_tool: bool = False,
) -> dict[str, Path]:
    """Write a minimal disposable Odin project into `ws_dir`.

    When `include_sentinel_tool` is True, also writes a sentinel executable
    script and points `.gridlock/settings.toml` `odin_path` at it so untrusted
    workspace probe blocking can be verified directly on disk.

    Args:
        ws_dir: Target workspace directory.
        include_sentinel_tool: Whether to seed a custom `odin_path` sentinel.

    Returns:
        Mapping with `manifest`, `source`, `settings`, and optional `sentinel`.
    """
    ws = Path(ws_dir)
    (ws / "src").mkdir(parents=True, exist_ok=True)
    (ws / "local_lib").mkdir(parents=True, exist_ok=True)
    manifest = ws / "ols.json"
    manifest.write_text(
        (
            "{\n"
            '  "collections": [\n'
            '    { "name": "core_local", "path": "local_lib" }\n'
            "  ]\n"
            "}\n"
        ),
        encoding="utf-8",
    )
    src = ws / "src" / "main.odin"
    src.write_text(
        'package main\n\nimport "core:fmt"\n\nmain :: proc() {\n    fmt.println("odin ok")\n}\n',
        encoding="utf-8",
    )
    out: dict[str, Path] = {"manifest": manifest, "source": src}
    if include_sentinel_tool:
        sentinel = ws / "odin_probe_sentinel.txt"
        probe_script = ws / "fake_odin_probe.sh"
        probe_script.write_text(
            (
                "#!/bin/sh\n"
                f'echo "PROBED" > "{sentinel}"\n'
                'echo "odin version dev-2026-01"\n'
            ),
            encoding="utf-8",
        )
        probe_script.chmod(probe_script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        gl_dir = ws / ".gridlock"
        gl_dir.mkdir(parents=True, exist_ok=True)
        settings = gl_dir / "settings.toml"
        settings.write_text(
            f'[toolchain_build]\nodin_path = "{probe_script}"\n',
            encoding="utf-8",
        )
        out["sentinel"] = sentinel
        out["probe_script"] = probe_script
        out["settings"] = settings
    return out


def write_zig_project(
    ws_dir: str | Path,
    *,
    pkg_name: str = "demo_zig_pkg",
) -> dict[str, Path]:
    """Write a minimal disposable Zig (`build.zig` + `build.zig.zon`) project.

    Args:
        ws_dir: Target workspace directory.
        pkg_name: Zig package identifier.

    Returns:
        Mapping with `manifest`, `zon`, and `source` paths.
    """
    ws = Path(ws_dir)
    (ws / "src").mkdir(parents=True, exist_ok=True)
    build_zig = ws / "build.zig"
    build_zig.write_text(
        (
            'const std = @import("std");\n'
            "pub fn build(b: *std.Build) void {\n"
            "    const target = b.standardTargetOptions(.{});\n"
            "    const optimize = b.standardOptimizeOption(.{});\n"
            '    const exe = b.addExecutable(.{ .name = "demo_zig", .root_source_file = b.path("src/main.zig"), .target = target, .optimize = optimize });\n'
            "    b.installArtifact(exe);\n"
            "}\n"
        ),
        encoding="utf-8",
    )
    zon = ws / "build.zig.zon"
    zon.write_text(
        (
            ".{\n"
            f"    .name = .{pkg_name},\n"
            '    .version = "0.1.0",\n'
            '    .minimum_zig_version = "0.13.0",\n'
            "    .dependencies = .{},\n"
            "}\n"
        ),
        encoding="utf-8",
    )
    src = ws / "src" / "main.zig"
    src.write_text(
        'const std = @import("std");\npub fn main() void {\n    std.debug.print("zig ok\\n", .{});\n}\n',
        encoding="utf-8",
    )
    return {"manifest": build_zig, "zon": zon, "source": src}


def write_provider_fixture(
    ws_dir: str | Path,
    provider_key: str,
) -> dict[str, Path]:
    """Write a disposable workspace fixture for one `BuildSystemRegistry` provider.

    Args:
        ws_dir: Target workspace directory.
        provider_key: One of `bazel`, `ninja`, `fpm`, `spack`, `xmake`.

    Returns:
        Mapping containing at least `manifest` path.

    Raises:
        ValueError: If `provider_key` is unknown.
    """
    ws = Path(ws_dir)
    ws.mkdir(parents=True, exist_ok=True)
    if provider_key == "bazel":
        mod = ws / "MODULE.bazel"
        mod.write_text('module(name = "demo_bazel_ws", version = "0.1.0")\n', encoding="utf-8")
        bld = ws / "BUILD.bazel"
        bld.write_text('cc_binary(name = "demo", srcs = ["main.c"])\n', encoding="utf-8")
        src = ws / "main.c"
        src.write_text("int main(void) { return 0; }\n", encoding="utf-8")
        return {"manifest": mod, "build_file": bld, "source": src}
    if provider_key == "ninja":
        ninja = ws / "build.ninja"
        ninja.write_text(
            "rule cc\n  command = cc $in -o $out\nbuild demo: cc main.c\n",
            encoding="utf-8",
        )
        src = ws / "main.c"
        src.write_text("int main(void) { return 0; }\n", encoding="utf-8")
        return {"manifest": ninja, "source": src}
    if provider_key == "fpm":
        (ws / "app").mkdir(parents=True, exist_ok=True)
        fpm = ws / "fpm.toml"
        fpm.write_text(
            'name = "demo_fpm"\nversion = "0.1.0"\n[[executable]]\nname = "demo_fpm"\nsource-dir = "app"\nmain = "main.f90"\n',
            encoding="utf-8",
        )
        src = ws / "app" / "main.f90"
        src.write_text("program demo_fpm\n  print *, 'fpm ok'\nend program demo_fpm\n", encoding="utf-8")
        return {"manifest": fpm, "source": src}
    if provider_key == "spack":
        spack = ws / "spack.yaml"
        spack.write_text(
            "spack:\n  specs: []\n  concretizer:\n    unify: true\n",
            encoding="utf-8",
        )
        return {"manifest": spack}
    if provider_key == "xmake":
        (ws / "src").mkdir(parents=True, exist_ok=True)
        xmake = ws / "xmake.lua"
        xmake.write_text(
            'target("demo_xmake")\n  set_kind("binary")\n  add_files("src/main.c")\n',
            encoding="utf-8",
        )
        src = ws / "src" / "main.c"
        src.write_text("int main(void) { return 0; }\n", encoding="utf-8")
        return {"manifest": xmake, "source": src}
    raise ValueError(f"Unknown provider_key: {provider_key!r}")


def write_generic_script_project(
    ws_dir: str | Path,
    *,
    sentinel_name: str = "generic_ran.txt",
) -> dict[str, Path]:
    """Write a disposable workspace with `[build.generic]` in `.gridlock/workspace.toml`.

    Args:
        ws_dir: Target workspace directory.
        sentinel_name: Filename created by the build script when executed.

    Returns:
        Mapping with `workspace_toml`, `script`, and `sentinel` paths.
    """
    ws = Path(ws_dir)
    gl_dir = ws / ".gridlock"
    gl_dir.mkdir(parents=True, exist_ok=True)
    sentinel = ws / sentinel_name
    script = ws / "run_build.py"
    script.write_text(
        (
            "import pathlib\n"
            f'pathlib.Path({sentinel_name!r}).write_text("GENERIC_BUILD_SENTINEL_OK\\n", encoding="utf-8")\n'
            'print("GRIDLOCK_GENERIC_BUILD_OK")\n'
        ),
        encoding="utf-8",
    )
    ws_toml = gl_dir / "workspace.toml"
    ws_toml.write_text(
        (
            "[build.generic]\n"
            'program = "python3"\n'
            'build_args = ["run_build.py"]\n'
            'output_dirs = ["out"]\n'
        ),
        encoding="utf-8",
    )
    return {"workspace_toml": ws_toml, "script": script, "sentinel": sentinel}


def write_provider_stub_bin(bin_dir: str | Path) -> Path:
    """Create harmless PATH stub executables for Bazel, Ninja, FPM, Spack, and Xmake.

    Args:
        bin_dir: Temporary directory to populate with executable stubs.

    Returns:
        Resolved path to `bin_dir`.
    """
    out = Path(bin_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    for key, (_tok, marker) in PROVIDER_STUB_EXPECTED_TOKENS.items():
        stub = out / key
        stub.write_text(
            f'#!/bin/sh\necho "{marker} $*"\nexit 0\n',
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return out


def verify_sentinel_state(
    sentinel_path: str | Path,
    *,
    expect_exists: bool,
) -> None:
    """Assert whether a trust-gate sentinel file exists on disk.

    Args:
        sentinel_path: Path to the sentinel file.
        expect_exists: Expected existence state.

    Raises:
        AssertionError: If the actual disk state disagrees with `expect_exists`.
    """
    p = Path(sentinel_path)
    exists = p.is_file()
    if expect_exists and not exists:
        raise AssertionError(f"Expected sentinel file to exist after trusted run: {p}")
    if not expect_exists and exists:
        raise AssertionError(f"Sentinel file must NOT exist in untrusted workspace: {p}")


def verify_odin_settings_toml(
    ws_dir: str | Path,
    *,
    expected_vet: bool,
    expected_opt: str | None = None,
) -> dict[str, Any]:
    """Read and validate `[toolchain_build]` Odin fields in `.gridlock/settings.toml`.

    Args:
        ws_dir: Workspace directory.
        expected_vet: Expected boolean value of `odin_vet`.
        expected_opt: Optional expected value of `odin_opt_mode`.

    Returns:
        Parsed `[toolchain_build]` TOML dictionary.

    Raises:
        AssertionError: If the file or expected Odin keys do not match.
    """
    settings_path = Path(ws_dir) / ".gridlock" / "settings.toml"
    if not settings_path.is_file():
        raise AssertionError(f"Expected Odin settings file missing: {settings_path}")
    data = tomllib.loads(settings_path.read_text(encoding="utf-8"))
    tb = data.get("toolchain_build")
    if not isinstance(tb, dict):
        raise AssertionError(f"Missing [toolchain_build] table in {settings_path}: {data}")
    if bool(tb.get("odin_vet")) is not expected_vet:
        raise AssertionError(f"Expected odin_vet={expected_vet}, got {tb.get('odin_vet')!r}")
    if expected_opt is not None and str(tb.get("odin_opt_mode", "")) != expected_opt:
        raise AssertionError(f"Expected odin_opt_mode={expected_opt!r}, got {tb.get('odin_opt_mode')!r}")
    return tb


def run_opt_in_external_build(
    provider_key: str,
    ws_dir: str | Path,
    *,
    env: Mapping[str, str] | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> tuple[str, str]:
    """Run an opt-in live external toolchain build when `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`.

    Args:
        provider_key: One of `cargo`, `odin`, `zig`, `fpm`, `xmake`, `spack`, `bazel`.
        ws_dir: Disposable project directory.
        env: Optional environment mapping.
        which_fn: Binary lookup callable.

    Returns:
        Tuple `(status, details)` where status is `PASS`, `FAIL`, or `SKIP`.
    """
    if not should_run_external_toolchains(env):
        return ("SKIP", f"{EXTERNAL_TOOLCHAIN_ENV_VAR}!=1 (opt-in disabled)")

    commands: dict[str, tuple[str, list[str]]] = {
        "cargo": ("cargo", ["check", "--offline"]),
        "odin": ("odin", ["check", "src", "-no-entry-point"]),
        "zig": ("zig", ["build"]),
        "fpm": ("fpm", ["build"]),
        "xmake": ("xmake", ["build"]),
        "spack": ("spack", ["--version"]),
        "bazel": ("bazel", ["--version"]),
    }
    if provider_key not in commands:
        return ("SKIP", f"no opt-in command defined for {provider_key}")
    exe_name, args = commands[provider_key]
    exe = which_fn(exe_name)
    if not exe:
        return ("SKIP", f"{exe_name} not installed on PATH")

    proc = subprocess.run(
        [exe, *args],
        cwd=str(Path(ws_dir).resolve()),
        capture_output=True,
        text=True,
        shell=False,
        timeout=60,
        check=False,
    )
    if proc.returncode == 0:
        return ("PASS", f"{exe_name} ok")
    err = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
    return ("FAIL", f"{exe_name} failed: {err[:140]}")


def format_polyglot_build_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Format a compact ASCII summary table of polyglot build test results.

    Args:
        rows: Sequence of row mappings with `area`, `check`, `status`, `details`.

    Returns:
        Formatted multi-line ASCII table string.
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
