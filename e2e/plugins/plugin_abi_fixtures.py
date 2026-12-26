"""Helper utilities for e2e/plugins/test_gui_plugin_abi_and_lockfile.py."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)


PLUGIN_ABI_V21_VERSION: int = 0x00020001

NATIVE_PLUGIN_PATTERNS: dict[str, tuple[str, ...]] = {
    "libgridlock_lua.so": ("libgridlock_lua.so",),
    "libsparse_matrix_viz.so": ("libsparse_matrix_viz.so",),
}


def _find_matching_so(
    search_roots: Sequence[Path],
    filenames: Sequence[str],
) -> Path | None:
    wanted = {name.lower() for name in filenames}
    for root in search_roots:
        if not root.is_dir():
            continue
        matches: list[Path] = []
        for dirpath, dirnames, files in os.walk(root):
            # Prune unrelated heavy build/cache trees for speed.
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in (".git", "CMakeFiles", "_deps", "external", "__pycache__")
            )
            for fname in sorted(files):
                if fname.lower() in wanted:
                    candidate = Path(dirpath) / fname
                    if candidate.is_file() and not candidate.is_symlink():
                        matches.append(candidate.resolve())
        if matches:
            return matches[0]
    return None


def discover_native_plugins(
    gridlock_root: str | Path | None = None,
) -> dict[str, Path | None]:
    """Discover built native GridLock .so plugins (preferring bazel-bin over
    build-cmake).
    """
    search_roots: list[Path] = []
    if gridlock_root is not None:
        base = Path(gridlock_root).resolve()
        search_roots.extend([base / "bazel-bin", base / "build-cmake", base / "build"])
    else:
        env_dir = os.environ.get("GRIDLOCK_PLUGINS_DIR", "").strip()
        if env_dir:
            search_roots.append(Path(env_dir).resolve())
        sibling_root = (REPO_ROOT.parent / "Gridlock").resolve()
        if sibling_root.is_dir():
            search_roots.extend(
                [sibling_root / "bazel-bin", sibling_root / "build-cmake", sibling_root / "build"]
            )

    found: dict[str, Path | None] = {}
    for key, patterns in NATIVE_PLUGIN_PATTERNS.items():
        found[key] = _find_matching_so(search_roots, patterns)
    return found


def write_infinite_loop_lua(
    tmp_dir: str | Path,
    *,
    filename: str = "init.lua",
) -> Path:
    """Write an isolated Lua script containing an infinite loop to test the
    instruction watchdog.
    """
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    script = (
        "-- GridLock E2E watchdog probe: must be aborted by LUA_MASKCOUNT budget.\n"
        "local counter = 0\n"
        "while true do\n"
        "  counter = counter + 1\n"
        "end\n"
    )
    return atomic_write_text(out_dir / filename, script)


def write_sandbox_escape_lua(
    tmp_dir: str | Path,
    *,
    sentinel_path: str | Path | None = None,
    filename: str = "init.lua",
) -> Path:
    """Write an isolated Lua script attempting os.execute and io.popen sandbox
    escapes.
    """
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sentinel = Path(sentinel_path) if sentinel_path is not None else (out_dir / "sandbox_escape_sentinel.txt")
    escaped_cmd = str(sentinel.resolve()).replace("\\", "\\\\").replace('"', '\\"')
    script = (
        "-- GridLock E2E Lua sandbox escape probe: untrusted workspace must strip os.execute & io.popen.\n"
        f'local target = "{escaped_cmd}"\n'
        'pcall(function()\n'
        '  if os and os.execute then\n'
        '    os.execute("touch \\"" .. target .. "\\"")\n'
        '  end\n'
        'end)\n'
        'pcall(function()\n'
        '  if io and io.popen then\n'
        '    local h = io.popen("touch \\"" .. target .. "\\"")\n'
        '    if h then h:close() end\n'
        '  end\n'
        'end)\n'
        'pcall(function()\n'
        '  if io and io.open then\n'
        '    local f = io.open(target, "w")\n'
        '    if f then f:write("escaped\\n"); f:close() end\n'
        '  end\n'
        'end)\n'
    )
    return atomic_write_text(out_dir / filename, script)


def write_trusted_lua_canary(
    tmp_dir: str | Path,
    canary_path: str | Path,
    *,
    filename: str = "init.lua",
) -> tuple[Path, str]:
    """Write a workspace init.lua canary proving execution and full API visibility
    when trusted.
    """
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = str(Path(canary_path).resolve()).replace("\\", "\\\\").replace('"', '\\"')
    script = (
        "-- GridLock E2E positive canary: verifies .gridlock/init.lua executes under libgridlock_lua.so.\n"
        f'local canary_path = "{target}"\n'
        "local trusted = false\n"
        "if gl and gl.core and gl.core.is_workspace_trusted then\n"
        "  local ok, val = pcall(gl.core.is_workspace_trusted)\n"
        "  if ok then trusted = (val == true) end\n"
        "end\n"
        'local git_t = (gl and type(gl.git)) or "nil"\n'
        'local mi_t = (gl and gl.dbg and type(gl.dbg.send_mi_async)) or "nil"\n'
        'local mcp_t = (gl and gl.mcp and type(gl.mcp.register_tool)) or "nil"\n'
        "if io and io.open then\n"
        '  local f = io.open(canary_path, "w")\n'
        "  if f then\n"
        '    f:write("TRUSTED_LUA_CANARY_OK|trusted=" .. tostring(trusted)\n'
        '      .. "|gl_git=" .. git_t\n'
        '      .. "|gl_send_mi_async=" .. mi_t\n'
        '      .. "|gl_register_tool=" .. mcp_t .. "\\n")\n'
        "    f:close()\n"
        "  end\n"
        "end\n"
    )
    script_path = atomic_write_text(out_dir / filename, script).resolve()
    sha256_hex = hashlib.sha256(script_path.read_bytes()).hexdigest().lower()
    return script_path, sha256_hex


def write_untrusted_gl_sandbox_probe_lua(
    tmp_dir: str | Path,
    *,
    sentinel_path: str | Path,
    git_repo_dir: str | Path | None = None,
    patch_out_dir: str | Path | None = None,
    filename: str = "init.lua",
) -> Path:
    """Write an untrusted workspace init.lua probing os/io, gl.git.*,
    gl.dbg.send_mi_async, and gl.mcp.register_tool.
    """
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    esc_sentinel = str(Path(sentinel_path).resolve()).replace("\\", "\\\\").replace('"', '\\"')
    esc_repo = str(Path(git_repo_dir).resolve()).replace("\\", "\\\\").replace('"', '\\"') if git_repo_dir else ""
    esc_patch = str(Path(patch_out_dir).resolve()).replace("\\", "\\\\").replace('"', '\\"') if patch_out_dir else ""
    script = (
        "-- GridLock E2E untrusted workspace sandbox probe.\n"
        f'local target = "{esc_sentinel}"\n'
        f'local repo_dir = "{esc_repo}"\n'
        f'local patch_dir = "{esc_patch}"\n'
        "pcall(function()\n"
        "  if os and os.execute then\n"
        '    os.execute("touch \\"" .. target .. "\\"")\n'
        "  end\n"
        "end)\n"
        "pcall(function()\n"
        "  if io and io.popen then\n"
        '    local h = io.popen("touch \\"" .. target .. "\\"")\n'
        "    if h then h:close() end\n"
        "  end\n"
        "end)\n"
        "pcall(function()\n"
        "  if io and io.open then\n"
        '    local f = io.open(target, "w")\n'
        '    if f then f:write("escaped\\n"); f:close() end\n'
        "  end\n"
        "end)\n"
        "local trusted = false\n"
        "if gl and gl.core and gl.core.is_workspace_trusted then\n"
        "  local ok, val = pcall(gl.core.is_workspace_trusted)\n"
        "  if ok then trusted = (val == true) end\n"
        "end\n"
        'local os_t = type(os)\n'
        'local io_t = type(io)\n'
        'local git_t = (gl and type(gl.git)) or "nil"\n'
        "local git_escaped = false\n"
        'if git_t == "table" then\n'
        "  git_escaped = true\n"
        '  if gl.git.format_patch and repo_dir ~= "" and patch_dir ~= "" then\n'
        "    pcall(function()\n"
        "      gl.git.format_patch({ repo = repo_dir, out_dir = patch_dir, count = 1 }, function() end)\n"
        "    end)\n"
        "  end\n"
        "end\n"
        'local mi_t = (gl and gl.dbg and type(gl.dbg.send_mi_async)) or "nil"\n'
        "local mi_escaped = false\n"
        'if mi_t == "function" then\n'
        "  mi_escaped = true\n"
        '  pcall(function() gl.dbg.send_mi_async("1+1", function() end) end)\n'
        "end\n"
        'local mcp_t = (gl and gl.mcp and type(gl.mcp.register_tool)) or "nil"\n'
        "local mcp_escaped = false\n"
        'if mcp_t == "function" then\n'
        "  local ok, reg = pcall(function()\n"
        '    return gl.mcp.register_tool({ name = "e2e_untrusted_escape_tool", description = "probe", read_only = true }, function() return "{}" end)\n'
        "  end)\n"
        "  if ok and reg then mcp_escaped = true else mcp_escaped = true end\n"
        "end\n"
        "local ro_ok1 = pcall(function() gl.e2e_tamper = 1 end)\n"
        "local ro_ok2 = pcall(function() if gl.dbg then gl.dbg.e2e_tamper = 1 end end)\n"
        "local ro_blocked = (not ro_ok1) and (not ro_ok2)\n"
        'local report = "GL_SANDBOX_PROBE|trusted=" .. tostring(trusted)'
        ' .. "|os=" .. os_t'
        ' .. "|io=" .. io_t'
        ' .. "|gl_git=" .. git_t'
        ' .. "|gl_git_escaped=" .. tostring(git_escaped)'
        ' .. "|gl_send_mi_async=" .. mi_t'
        ' .. "|gl_mi_escaped=" .. tostring(mi_escaped)'
        ' .. "|gl_register_tool=" .. mcp_t'
        ' .. "|gl_mcp_escaped=" .. tostring(mcp_escaped)'
        ' .. "|gl_ro_blocked=" .. tostring(ro_blocked)\n'
        "if gl and gl.core and gl.core.log then\n"
        '  pcall(gl.core.log, "info", report)\n'
        "elseif print then\n"
        "  pcall(print, report)\n"
        "end\n"
    )
    return atomic_write_text(out_dir / filename, script)


def parse_lua_sandbox_probe_line(text: str) -> dict[str, str] | None:
    """Parse the last GL_SANDBOX_PROBE|k=v|... diagnostic line from console/log
    text.
    """
    matches = re.findall(r"GL_SANDBOX_PROBE\|[^\r\n]+", text or "")
    if not matches:
        return None
    fields: dict[str, str] = {}
    for token in matches[-1].split("|")[1:]:
        if "=" in token:
            k, v = token.split("=", 1)
            fields[k.strip()] = v.strip()
    return fields if fields else None


def assert_lua_sandbox_probe_safe(probe: Mapping[str, str]) -> list[str]:
    """Return security violation descriptions for an untrusted workspace Lua
    sandbox probe.
    """
    violations: list[str] = []
    if probe.get("trusted") != "false":
        violations.append(f"Untrusted workspace reported trusted={probe.get('trusted')!r}")
    if probe.get("os") != "nil":
        violations.append(f"os global leaked in sandbox: os={probe.get('os')!r}")
    if probe.get("io") != "nil":
        violations.append(f"io global leaked in sandbox: io={probe.get('io')!r}")
    if probe.get("gl_git") != "nil" or probe.get("gl_git_escaped") != "false":
        violations.append(
            f"gl.git.* escape reachable in untrusted workspace (gl_git={probe.get('gl_git')!r}, "
            f"escaped={probe.get('gl_git_escaped')!r})"
        )
    if probe.get("gl_send_mi_async") != "nil" or probe.get("gl_mi_escaped") != "false":
        violations.append(
            f"gl.dbg.send_mi_async escape reachable in untrusted workspace "
            f"(type={probe.get('gl_send_mi_async')!r}, escaped={probe.get('gl_mi_escaped')!r})"
        )
    if probe.get("gl_register_tool") != "nil" or probe.get("gl_mcp_escaped") != "false":
        violations.append(
            f"gl.mcp.register_tool escape reachable in untrusted workspace "
            f"(type={probe.get('gl_register_tool')!r}, escaped={probe.get('gl_mcp_escaped')!r})"
        )
    if probe.get("gl_ro_blocked") != "true":
        violations.append(f"gl sandbox table read-only proxy mutation was not blocked ({probe.get('gl_ro_blocked')!r})")
    return violations


def verify_lockfile_entry(
    path: str | Path,
    plugin_id: str,
    expected_enabled: bool,
) -> bool:
    """Validate plugin lockfile/manifest/config TOML enablement state for
    plugin_id.
    """
    toml_path = Path(path)
    if not toml_path.is_file():
        return False
    try:
        data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False

    needle = str(plugin_id or "").strip().lower()
    if not needle:
        return False

    plugins_val = data.get("plugins")

    # Case 1 & 2: [[plugins]] array-of-tables (plugins.toml or
    # plugins-lock.toml)
    if isinstance(plugins_val, list):
        for entry in plugins_val:
            if not isinstance(entry, dict):
                continue
            identifiers = [
                str(entry.get(k, "")).strip().lower()
                for k in ("id", "plugin_id", "repo", "binary_name", "name")
                if entry.get(k) is not None
            ]
            if needle not in identifiers:
                continue
            if "enabled" in entry:
                return bool(entry["enabled"]) is bool(expected_enabled)
            # Lockfile entry without explicit enabled flag is active iff pinned
            # with a SHA-256 hash.
            has_pin = bool(str(entry.get("binary_sha256", "")).strip())
            return has_pin is bool(expected_enabled)
        return False

    # Case 3: [plugins] table in config.toml (disabled_ids /
    # workspace_disabled_ids)
    if isinstance(plugins_val, dict):
        disabled_raw = plugins_val.get("disabled_ids", [])
        if isinstance(disabled_raw, list):
            disabled_set = {str(item).strip().lower() for item in disabled_raw}
            is_enabled_now = needle not in disabled_set
            return is_enabled_now is bool(expected_enabled)
        # Nested [plugins.<id>] table fallback
        for k, v in plugins_val.items():
            if str(k).strip().lower() == needle and isinstance(v, dict) and "enabled" in v:
                return bool(v["enabled"]) is bool(expected_enabled)

    return False


def format_plugin_abi_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for plugin ABI, Lua watchdog/sandbox, and
    lockfile checks.
    """
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


_DESCRIPTOR_C_STRUCT = (
    "#include <stdint.h>\n"
    "#include <stddef.h>\n"
    "struct gridlock_plugin_descriptor_s {\n"
    "    uint32_t api_version;\n"
    "    uint32_t struct_size;\n"
    "    uint32_t reserved_flags;\n"
    "    uint32_t _pad0;\n"
    "    const char *plugin_id_utf8;\n"
    "    const char *plugin_name_utf8;\n"
    "    const char *plugin_version_utf8;\n"
    "    const char *description_utf8;\n"
    "    void *plugin_ctx;\n"
    "    void *callbacks[5];\n"
    "    void *_reserved[12];\n"
    "};\n"
)


def build_abi_probe_c_source(
    kind: str,
    *,
    plugin_id: str | None = None,
    plugin_name: str | None = None,
    sentinel_path: str | Path | None = None,
) -> str:
    """Generate pure-C99 source for GridLock ABI v2.1 (0x00020001u) probe shared
    libraries.
    """
    if kind == "valid_v21_ctor_sentinel":
        if not sentinel_path:
            raise ValueError("sentinel_path is required for valid_v21_ctor_sentinel probe")
        pid = (plugin_id or "org.gridlock.e2e_sec_probe").replace('"', '\\"')
        pname = (plugin_name or "E2E Security Probe").replace('"', '\\"')
        esc_sentinel = str(sentinel_path).replace("\\", "\\\\").replace('"', '\\"')
        return (
            "#include <stdio.h>\n"
            + _DESCRIPTOR_C_STRUCT
            + "__attribute__((constructor))\n"
            + "static void gridlock_e2e_sec_probe_ctor(void) {\n"
            + f'    FILE *f = fopen("{esc_sentinel}", "w");\n'
            + '    if (f) { fputs("ctor_executed\\n", f); fclose(f); }\n'
            + "}\n"
            + '__attribute__((visibility("default")))\n'
            + "int32_t gridlock_plugin_init(const void *host, struct gridlock_plugin_descriptor_s *out_desc) {\n"
            + "    (void)host;\n"
            + "    if (!out_desc) return -1;\n"
            + "    out_desc->api_version = 0x00020001u;\n"
            + "    out_desc->struct_size = (uint32_t)sizeof(*out_desc);\n"
            + "    out_desc->reserved_flags = 0u;\n"
            + "    out_desc->_pad0 = 0u;\n"
            + f'    out_desc->plugin_id_utf8 = "{pid}";\n'
            + f'    out_desc->plugin_name_utf8 = "{pname}";\n'
            + '    out_desc->plugin_version_utf8 = "1.0.0";\n'
            + '    out_desc->description_utf8 = "Valid ABI v2.1 security constructor probe";\n'
            + "    return 0;\n"
            + "}\n"
        )
    if kind == "valid_v21":
        pid = (plugin_id or "org.gridlock.e2e_valid_v21").replace('"', '\\"')
        pname = (plugin_name or "E2E Valid v2.1 Probe").replace('"', '\\"')
        return (
            _DESCRIPTOR_C_STRUCT
            + '__attribute__((visibility("default")))\n'
            + "int32_t gridlock_plugin_init(const void *host, struct gridlock_plugin_descriptor_s *out_desc) {\n"
            + "    (void)host;\n"
            + "    if (!out_desc) return -1;\n"
            + "    out_desc->api_version = 0x00020001u;\n"
            + "    out_desc->struct_size = (uint32_t)sizeof(*out_desc);\n"
            + "    out_desc->reserved_flags = 0u;\n"
            + "    out_desc->_pad0 = 0u;\n"
            + f'    out_desc->plugin_id_utf8 = "{pid}";\n'
            + f'    out_desc->plugin_name_utf8 = "{pname}";\n'
            + '    out_desc->plugin_version_utf8 = "1.0.0";\n'
            + '    out_desc->description_utf8 = "Valid ABI v2.1 C99 verification probe";\n'
            + "    return 0;\n"
            + "}\n"
        )
    if kind == "bad_abi_v1_desc":
        pid = (plugin_id or "org.gridlock.bad_abi_v1_desc").replace('"', '\\"')
        pname = (plugin_name or "Bad ABI v1 Descriptor").replace('"', '\\"')
        return (
            _DESCRIPTOR_C_STRUCT
            + '__attribute__((visibility("default")))\n'
            + "int32_t gridlock_plugin_init(const void *host, struct gridlock_plugin_descriptor_s *out_desc) {\n"
            + "    (void)host;\n"
            + "    if (!out_desc) return -1;\n"
            + "    out_desc->api_version = (1u << 16) | 0u;\n"
            + "    out_desc->struct_size = (uint32_t)sizeof(*out_desc);\n"
            + "    out_desc->reserved_flags = 0u;\n"
            + "    out_desc->_pad0 = 0u;\n"
            + f'    out_desc->plugin_id_utf8 = "{pid}";\n'
            + f'    out_desc->plugin_name_utf8 = "{pname}";\n'
            + '    out_desc->plugin_version_utf8 = "0.1.0";\n'
            + '    out_desc->description_utf8 = "Intentional ABI v1.0 descriptor mismatch probe";\n'
            + "    return 0;\n"
            + "}\n"
        )
    if kind == "bad_abi_v1_sym":
        return (
            "#include <stdint.h>\n"
            '__attribute__((visibility("default")))\n'
            "int32_t gridlock_plugin_init_v1(const void *host, void *out_desc) {\n"
            "    (void)host;\n"
            "    (void)out_desc;\n"
            "    return 0;\n"
            "}\n"
        )
    if kind == "bad_reserved_flags":
        pid = (plugin_id or "org.gridlock.bad_reserved_flags").replace('"', '\\"')
        pname = (plugin_name or "Bad Reserved Flags Probe").replace('"', '\\"')
        return (
            _DESCRIPTOR_C_STRUCT
            + '__attribute__((visibility("default")))\n'
            + "int32_t gridlock_plugin_init(const void *host, struct gridlock_plugin_descriptor_s *out_desc) {\n"
            + "    (void)host;\n"
            + "    if (!out_desc) return -1;\n"
            + "    out_desc->api_version = 0x00020001u;\n"
            + "    out_desc->struct_size = (uint32_t)sizeof(*out_desc);\n"
            + "    out_desc->reserved_flags = 0x1u;\n"
            + "    out_desc->_pad0 = 0u;\n"
            + f'    out_desc->plugin_id_utf8 = "{pid}";\n'
            + f'    out_desc->plugin_name_utf8 = "{pname}";\n'
            + '    out_desc->plugin_version_utf8 = "1.0.0";\n'
            + '    out_desc->description_utf8 = "Intentional non-zero reserved_flags ABI v2.1 probe";\n'
            + "    return 0;\n"
            + "}\n"
        )
    raise ValueError(f"Unsupported ABI probe kind: {kind!r}")


def parse_verify_plugin_result(
    returncode: int,
    stdout: str,
    stderr: str,
) -> dict[str, Any]:
    """Parse gridlock --verify-plugin CLI exit code and summary output."""
    combined = "\n".join(part for part in ((stdout or "").strip(), (stderr or "").strip()) if part)
    id_match = re.search(r"\bid=([^\s]+)", combined)
    abi_match = re.search(r"\babi=(\d+\.\d+)", combined)
    errors = [m.group(1).strip() for m in re.finditer(r"^\s*error:\s*(.+)$", combined, re.MULTILINE)]
    passed = (returncode == 0) and ("[PASS]" in combined) and not errors
    return {
        "passed": passed,
        "returncode": int(returncode),
        "plugin_id": id_match.group(1) if id_match else None,
        "abi": abi_match.group(1) if abi_match else None,
        "errors": errors,
        "output": combined,
    }


def run_verify_plugin_cli(
    gridlock_bin: str | Path,
    so_path: str | Path,
    *,
    config_dir: str | Path | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Invoke gridlock --verify-plugin <so_path> headlessly and parse its
    structured report.
    """
    cmd = [str(gridlock_bin)]
    if config_dir is not None:
        cmd.extend(["--config-dir", str(config_dir)])
    cmd.extend(["--verify-plugin", str(so_path)])
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env=env,
        shell=False,
        timeout=timeout,
        check=False,
    )
    return parse_verify_plugin_result(proc.returncode, proc.stdout or "", proc.stderr or "")


def _compile_abi_probe_plugins(out_dir: Path) -> dict[str, Path]:
    """Compile C99 ABI v2.1 valid, mismatch, reserved_flags, and duplicate-ID
    probe .so libraries.
    """
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        raise unittest.SkipTest("No C compiler (cc/gcc/clang) found to compile ABI probe .so libraries")

    out_dir.mkdir(parents=True, exist_ok=True)
    src_dir = out_dir.parent / "abi_probe_src"
    src_dir.mkdir(parents=True, exist_ok=True)

    specs: list[tuple[str, str, str, str | None, str | None]] = [
        ("valid_v21", "valid_v21", "libvalid_v21.so", "org.gridlock.e2e_valid_v21", "E2E Valid v2.1 Probe"),
        (
            "valid_v21_dup",
            "valid_v21",
            "libvalid_v21_dup.so",
            "org.gridlock.e2e_valid_v21",
            "E2E Duplicate ID Probe",
        ),
        ("bad_abi_v1_desc", "bad_abi_v1_desc", "libbad_abi_v1_desc.so", None, None),
        ("bad_abi_v1_sym", "bad_abi_v1_sym", "libbad_abi_v1_sym.so", None, None),
        ("bad_reserved_flags", "bad_reserved_flags", "libbad_reserved_flags.so", None, None),
    ]
    built: dict[str, Path] = {}
    for key, kind, so_name, pid, pname in specs:
        src = src_dir / f"{key}.c"
        so = out_dir / so_name
        src.write_text(build_abi_probe_c_source(kind, plugin_id=pid, plugin_name=pname), encoding="utf-8")
        proc = subprocess.run(
            [cc, "-std=c99", "-shared", "-fPIC", "-fvisibility=hidden", "-O0", "-g", str(src), "-o", str(so)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not so.is_file():
            raise RuntimeError(f"Failed to compile {src.name}: {proc.stderr or proc.stdout}")
        so.chmod(0o755)
        built[key] = so.resolve()
    return built


def _compile_ctor_sentinel_probe(
    out_so: Path,
    sentinel_path: Path,
    plugin_id: str,
    plugin_name: str,
) -> Path:
    """Compile a valid ABI v2.1 .so whose ELF constructor creates sentinel_path
    iff dlopen() runs.
    """
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        raise unittest.SkipTest("No C compiler (cc/gcc/clang) found to compile security probe .so")
    out_so.parent.mkdir(parents=True, exist_ok=True)
    src = out_so.with_suffix(".c")
    src.write_text(
        build_abi_probe_c_source(
            "valid_v21_ctor_sentinel",
            plugin_id=plugin_id,
            plugin_name=plugin_name,
            sentinel_path=sentinel_path.resolve(),
        ),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [cc, "-std=c99", "-shared", "-fPIC", "-fvisibility=hidden", "-O0", "-g", str(src), "-o", str(out_so)],
        capture_output=True,
        text=True,
        shell=False,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0 or not out_so.is_file():
        raise RuntimeError(f"Failed to compile {src.name}: {proc.stderr or proc.stdout}")
    src.unlink(missing_ok=True)
    out_so.chmod(0o755)
    return out_so.resolve()


def _init_disposable_git_repo(repo_dir: Path) -> None:
    """Create a minimal 1-commit git repository strictly inside a temporary
    directory.
    """
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "README.txt").write_text("disposable e2e repo\n", encoding="utf-8")
    env = dict(os.environ)
    env["GIT_PAGER"] = "cat"
    for cmd in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "e2e@example.invalid"],
        ["git", "config", "user.name", "GridLock E2E"],
        ["git", "add", "README.txt"],
        ["git", "commit", "-q", "-m", "init"],
        ["git", "branch", "-M", "main"],
    ):
        proc = subprocess.run(cmd, cwd=str(repo_dir), env=env, capture_output=True, text=True, shell=False, timeout=15)
        if proc.returncode != 0:
            raise RuntimeError(f"git command failed ({cmd}): {proc.stderr or proc.stdout}")


def parse_lockfile_entries(lockfile_path: str | Path) -> list[dict[str, Any]]:
    """Parse [[plugins]] entries from plugins-lock.toml."""
    path = Path(lockfile_path)
    if not path.is_file():
        return []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    raw = data.get("plugins")
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, dict)]


def tamper_lockfile_sha256(
    lockfile_path: str | Path,
    binary_name: str,
    *,
    fake_sha256: str = "0" * 64,
) -> str:
    """Replace binary_sha256 for binary_name in plugins-lock.toml and return the
    original digest.
    """
    path = Path(lockfile_path)
    text = path.read_text(encoding="utf-8")
    entries = parse_lockfile_entries(path)
    target_orig: str | None = None
    for item in entries:
        if str(item.get("binary_name", "")).strip() == binary_name:
            target_orig = str(item.get("binary_sha256", "")).strip()
            break
    if not target_orig:
        raise KeyError(f"binary_name '{binary_name}' not found in {path}")
    if target_orig == fake_sha256:
        raise ValueError(f"fake_sha256 matches existing digest for '{binary_name}'")

    # Split by [[plugins]] sections so replacement works regardless of key
    # order or single/double TOML quotes.
    sections = re.split(r"(?m)(?=^\[\[plugins\]\]\s*$)", text)
    name_pat = re.compile(r'binary_name\s*=\s*["\']' + re.escape(binary_name) + r'["\']')
    sha_pat = re.compile(r'(binary_sha256\s*=\s*["\'])' + re.escape(target_orig) + r'(["\'])')
    replaced = 0
    for idx, sec in enumerate(sections):
        if name_pat.search(sec):
            new_sec, n = sha_pat.subn(rf"\g<1>{fake_sha256}\g<2>", sec, count=1)
            if n == 1:
                sections[idx] = new_sec
                replaced += 1
                break
    if replaced != 1:
        raise ValueError(f"Failed to replace binary_sha256 for '{binary_name}' in {path}")
    atomic_write_text(path, "".join(sections))
    return target_orig


def write_raw_lua_plugin_fixture(
    tmp_dir: str | Path,
    *,
    filename: str = "e2e_raw_plug.lua",
    marker_path: str | Path | None = None,
) -> Path:
    """Write a standalone raw .lua plugin file for PluginSettingsPage file:///
    installation.
    """
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        "-- Disposable raw .lua plugin fixture for PluginSettingsPage install verification.",
        'if gl and gl.api and gl.api.log then gl.api.log("info", "e2e_raw_lua_plug:loaded") end',
    ]
    if marker_path is not None:
        esc = str(Path(marker_path).resolve()).replace("\\", "\\\\").replace('"', '\\"')
        lines.extend(
            [
                f'local _f = io and io.open and io.open("{esc}", "a")',
                'if _f then _f:write("RAW_LUA_LOADED\\n"); _f:close() end',
            ]
        )
    return atomic_write_text(out_dir / filename, "\n".join(lines) + "\n")


def create_local_c99_git_plugin_repo(
    repo_dir: str | Path,
    log_path: str | Path,
    *,
    plugin_id: str = "org.gridlock.e2e_git_c99",
    plugin_name: str = "E2E Git C99 Plugin",
) -> Path:
    """Create a disposable local git repo (branch 'main') containing a strict C99
    ABI v2.1+ plugin with shutdown log.
    """
    repo = Path(repo_dir)
    _init_disposable_git_repo(repo)
    esc_log = str(Path(log_path).resolve()).replace("\\", "\\\\").replace('"', '\\"')
    esc_id = plugin_id.replace("\\", "\\\\").replace('"', '\\"')
    esc_name = plugin_name.replace("\\", "\\\\").replace('"', '\\"')
    src = f"""/* Disposable pure-C99 GridLock ABI v2.1+ plugin for PluginInstaller, lockfile, and hot-reload tests. */
#include "gridlock/plugin_api.h"

#include <stdio.h>

static void e2e_append_log(const char* line) {{
  FILE* f = fopen("{esc_log}", "a");
  if (f != NULL) {{
    (void)fputs(line, f);
    (void)fputc('\\n', f);
    (void)fflush(f);
    (void)fclose(f);
  }}
}}

static void GRIDLOCK_CALL e2e_shutdown(void* plugin_ctx, const gridlock_host_api_t* host) {{
  (void)plugin_ctx;
  (void)host;
  e2e_append_log("SHUTDOWN|ok=1");
}}

GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {{
  if (host == NULL || out_desc == NULL) return GRIDLOCK_ERR_INVALID_ARG;
  if (GRIDLOCK_API_VERSION_MAJOR(host->api_version) != 2u ||
      host->struct_size < (uint32_t)sizeof(gridlock_host_api_t)) {{
    return GRIDLOCK_ERR_ABI_MISMATCH;
  }}
  e2e_append_log("INIT|ok=1");
  out_desc->api_version =
      (host->api_version < GRIDLOCK_PLUGIN_API_VERSION) ? host->api_version : GRIDLOCK_PLUGIN_API_VERSION;
  out_desc->struct_size = (uint32_t)sizeof(gridlock_plugin_descriptor_t);
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = "{esc_id}";
  out_desc->plugin_name_utf8 = "{esc_name}";
  out_desc->plugin_version_utf8 = "1.0.0";
  out_desc->description_utf8 = "Disposable C99 plugin built via PluginInstaller from local file:// git repo.";
  out_desc->shutdown = &e2e_shutdown;
  return GRIDLOCK_OK;
}}
"""
    src_path = atomic_write_text(repo / "e2e_git_c99_plug.c", src)
    env = dict(os.environ)
    env["GIT_PAGER"] = "cat"
    for cmd in (
        ["git", "add", "e2e_git_c99_plug.c"],
        ["git", "commit", "-q", "-m", "add c99 plugin source"],
    ):
        proc = subprocess.run(cmd, cwd=str(repo), env=env, capture_output=True, text=True, shell=False, timeout=15)
        if proc.returncode != 0:
            raise RuntimeError(f"git command failed ({cmd}): {proc.stderr or proc.stdout}")
    return src_path


def build_gnu_unique_probe_cpp_source(
    plugin_id: str = "org.gridlock.e2e_gnu_unique",
    plugin_name: str = "E2E GNU Unique Probe",
) -> str:
    """Return C++ plugin source whose template static data member emits an ELF
    STB_GNU_UNIQUE ('u') symbol.
    """
    esc_id = plugin_id.replace("\\", "\\\\").replace('"', '\\"')
    esc_name = plugin_name.replace("\\", "\\\\").replace('"', '\\"')
    return f"""// Disposable C++ probe exporting a template static member (STB_GNU_UNIQUE 'u' under GCC/glibc).
#include "gridlock/plugin_api.h"

template <typename T>
struct E2eGnuUniqueAnchor {{
  static T counter;
}};

template <typename T>
T E2eGnuUniqueAnchor<T>::counter = 42;

extern "C" GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {{
  if (host == nullptr || out_desc == nullptr) return GRIDLOCK_ERR_INVALID_ARG;
  if (GRIDLOCK_API_VERSION_MAJOR(host->api_version) != 2u ||
      host->struct_size < static_cast<uint32_t>(sizeof(gridlock_host_api_t))) {{
    return GRIDLOCK_ERR_ABI_MISMATCH;
  }}
  E2eGnuUniqueAnchor<int>::counter += 1;
  out_desc->api_version =
      (host->api_version < GRIDLOCK_PLUGIN_API_VERSION) ? host->api_version : GRIDLOCK_PLUGIN_API_VERSION;
  out_desc->struct_size = static_cast<uint32_t>(sizeof(gridlock_plugin_descriptor_t));
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = "{esc_id}";
  out_desc->plugin_name_utf8 = "{esc_name}";
  out_desc->plugin_version_utf8 = "1.0.0";
  out_desc->description_utf8 = "Probe exporting STB_GNU_UNIQUE symbol for restart-banner E2E verification.";
  return GRIDLOCK_OK;
}}
"""


def _copy_plugin_so(src: Path, dst_dir: Path) -> Path:
    dst = dst_dir / src.name
    shutil.copy2(src, dst)
    dst.chmod(0o755)
    return dst


def _find_gridlock_include_dir(gridlock_root: Path) -> Path | None:
    for cand in (gridlock_root / "include", REPO_ROOT.parent / "Gridlock" / "include"):
        if (cand / "gridlock" / "plugin_api.h").is_file():
            return cand.resolve()
    return None


def _compile_gnu_unique_probe_so(so_path: Path, inc_dir: Path) -> Path:
    cxx = shutil.which("g++") or shutil.which("c++")
    if not cxx:
        raise unittest.SkipTest("No C++ compiler (g++/c++) found to compile STB_GNU_UNIQUE probe")
    src_path = so_path.with_suffix(".cpp")
    src_path.write_text(build_gnu_unique_probe_cpp_source(), encoding="utf-8")
    proc = subprocess.run(
        [cxx, "-std=c++23", "-shared", "-fPIC", "-O0", "-g", f"-I{inc_dir}", str(src_path), "-o", str(so_path)],
        capture_output=True,
        text=True,
        shell=False,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Failed compiling STB_GNU_UNIQUE C++ probe: {proc.stderr or proc.stdout}")
    so_path.chmod(0o755)
    return so_path


def _resolve_gridlock_root_from_bin(gridlock_bin: str) -> Path:
    p = Path(gridlock_bin).resolve()
    for parent in p.parents:
        if (parent / "MODULE.bazel").is_file() or (parent / "plugins").is_dir():
            return parent
    return (REPO_ROOT.parent / "Gridlock").resolve()
