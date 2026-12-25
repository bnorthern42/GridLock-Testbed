"""Live pyatspi GUI tests for GridLock native plugin ABI v2.1, Lua sandbox/watchdog, and lockfile lifecycle."""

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

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_checked,
    is_enabled,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.test_gui_config_autoreload import atomic_write_text  # noqa: E402
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402

PLUGIN_ABI_V21_VERSION: int = 0x00020001

NATIVE_PLUGIN_PATTERNS: dict[str, tuple[str, ...]] = {
    "libgridlock_lua.so": ("libgridlock_lua.so",),
    "libsparse_matrix_viz.so": ("libsparse_matrix_viz.so",),
}


def _find_matching_so(search_roots: Sequence[Path], filenames: Sequence[str]) -> Path | None:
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


def discover_native_plugins(gridlock_root: str | Path | None = None) -> dict[str, Path | None]:
    """Discover built native GridLock .so plugins (preferring bazel-bin over build-cmake)."""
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


def write_infinite_loop_lua(tmp_dir: str | Path, *, filename: str = "init.lua") -> Path:
    """Write an isolated Lua script containing an infinite loop to test the instruction watchdog."""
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
    """Write an isolated Lua script attempting os.execute and io.popen sandbox escapes."""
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
    """Write a workspace init.lua canary proving execution and full API visibility when trusted."""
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
    """Write an untrusted workspace init.lua probing os/io, gl.git.*, gl.dbg.send_mi_async, and gl.mcp.register_tool."""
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
    """Parse the last GL_SANDBOX_PROBE|k=v|... diagnostic line from console/log text."""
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
    """Return security violation descriptions for an untrusted workspace Lua sandbox probe."""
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


def verify_lockfile_entry(path: str | Path, plugin_id: str, expected_enabled: bool) -> bool:
    """Validate plugin lockfile/manifest/config TOML enablement state for plugin_id."""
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

    # Case 1 & 2: [[plugins]] array-of-tables (plugins.toml or plugins-lock.toml)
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
            # Lockfile entry without explicit enabled flag is active iff pinned with a SHA-256 hash.
            has_pin = bool(str(entry.get("binary_sha256", "")).strip())
            return has_pin is bool(expected_enabled)
        return False

    # Case 3: [plugins] table in config.toml (disabled_ids / workspace_disabled_ids)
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
    """Render a compact summary table for plugin ABI, Lua watchdog/sandbox, and lockfile checks."""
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
    """Generate pure-C99 source for GridLock ABI v2.1 (0x00020001u) probe shared libraries."""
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


def parse_verify_plugin_result(returncode: int, stdout: str, stderr: str) -> dict[str, Any]:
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
    """Invoke gridlock --verify-plugin <so_path> headlessly and parse its structured report."""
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
    """Compile C99 ABI v2.1 valid, mismatch, reserved_flags, and duplicate-ID probe .so libraries."""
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


def _select_preferences_plugins_page(session: GridLockSession) -> tuple[Any, subprocess.Popen[str]]:
    """Open Tools -> Plugins -> Manage Plugins... directly to the Preferences Plugins page."""
    dialog, helper = _open_menu_dialog(
        session.app, session.frame, session.pid, "Tools", "Plugins", "Manage Plugins...", timeout=6.0
    )
    wait_for(
        lambda: find_first(dialog, role="button", name_regex=r"Reload\s*/\s*Recompile", max_depth=14) is not None,
        timeout=5.0,
        description="Plugins settings page 'Reload / Recompile' button",
    )
    return dialog, helper


def _collect_plugins_table_texts(dialog: Any) -> list[str]:
    """Collect visible cell and label text from the Preferences Plugins Installed tab."""
    texts: list[str] = []
    for node in find_all(dialog, max_depth=14):
        role = _safe_node_role(node).lower()
        if role in ("table cell", "label", "check box", "button", "push button"):
            nm = _safe_node_name(node).strip()
            if nm:
                texts.append(nm)
            if role in ("table cell", "label"):
                try:
                    t = node.queryText()
                    raw = t.getText(0, t.characterCount).strip()
                    if raw and raw != nm:
                        texts.append(raw)
                except Exception:
                    pass
    return texts


def _find_plugin_checkboxes(dialog: Any) -> list[Any]:
    """Find interactive plugin enablement check boxes inside the Plugins settings page."""
    # Scope to the Installed tab / page tab list so we do not touch unrelated Preferences checkboxes.
    scope = find_first(dialog, role="page tab", name="Installed", max_depth=14) or dialog
    boxes: list[Any] = []
    for node in find_all(scope, role="check box", max_depth=14):
        states = get_state_names(node)
        if ("showing" in states or "visible" in states) and is_enabled(node):
            boxes.append(node)
    return boxes


def _toggle_plugin_global_checkbox_via_ui(dialog: Any, *, pid: int | None = None) -> bool:
    """Toggle the Global checkbox on the first Loaded plugin row via AT-SPI2 or cell-center click."""
    # First try direct AT-SPI2 check box inside the Plugins table (if exposed by Qt style/version).
    for cb in _find_plugin_checkboxes(dialog):
        if is_checked(cb):
            invoke_action(cb)
            return True

    # Fallback for Qt QTableWidget::setCellWidget() checkboxes hidden from QAccessibleTable:
    # intersect the 'Global' column header X-center with the 'Loaded' cell Y-center.
    xdotool = shutil.which("xdotool")
    if not xdotool:
        return False

    global_hdr = find_first(dialog, role="table column header", name="Global", max_depth=16) or find_first(
        dialog, role="column header", name="Global", max_depth=16
    )
    loaded_cell = find_first(dialog, role="table cell", name="Loaded", max_depth=16)
    if global_hdr is None or loaded_cell is None:
        return False
    try:
        hdr_ext = global_hdr.queryComponent().getExtents(0)
        row_ext = loaded_cell.queryComponent().getExtents(0)
        dlg_ext = dialog.queryComponent().getExtents(0)
    except Exception:
        return False
    if hdr_ext.width <= 0 or row_ext.height <= 0:
        return False

    cx = int(hdr_ext.x + hdr_ext.width // 2)
    cy = int(row_ext.y + row_ext.height // 2)

    pref_wid: str | None = None
    if pid:
        wproc = subprocess.run(
            [xdotool, "search", "--onlyvisible", "--pid", str(pid)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=4.0,
            check=False,
        )
        wids = [w.strip() for w in (wproc.stdout or "").splitlines() if w.strip().isdigit()]
        for wid in wids:
            wn = subprocess.run(
                [xdotool, "getwindowname", wid],
                capture_output=True,
                text=True,
                shell=False,
                timeout=3.0,
                check=False,
            )
            if "preferences" in (wn.stdout or "").lower():
                pref_wid = wid
                break
        if pref_wid is None and wids:
            pref_wid = wids[-1]

    if pref_wid and dlg_ext.width > 0 and dlg_ext.height > 0:
        rx = max(4, cx - int(dlg_ext.x))
        ry = max(4, cy - int(dlg_ext.y))
        subprocess.run(
            [xdotool, "windowactivate", "--sync", pref_wid],
            capture_output=True,
            shell=False,
            timeout=4.0,
            check=False,
        )
        subprocess.run(
            [xdotool, "mousemove", "--window", pref_wid, str(rx), str(ry), "click", "1"],
            capture_output=True,
            shell=False,
            timeout=5.0,
            check=False,
        )
    else:
        subprocess.run([xdotool, "mousemove", str(cx), str(cy), "click", "1"], shell=False, check=False, timeout=5)
    return True


def _click_dialog_button(dialog: Any, name_regex: str) -> bool:
    btn = find_first(dialog, role="button", name_regex=name_regex, max_depth=12)
    if btn is None or not is_enabled(btn):
        return False
    invoke_action(btn, "Press")
    return True


def _compile_ctor_sentinel_probe(out_so: Path, sentinel_path: Path, plugin_id: str, plugin_name: str) -> Path:
    """Compile a valid ABI v2.1 .so whose ELF constructor creates sentinel_path iff dlopen() runs."""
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


def _read_package_manager_console_text(frame: Any) -> str:
    """Collect text from HpcConsoleWidget's output QPlainTextEdit (including stacked Raw Log view)."""
    chunks: list[str] = []
    for node in find_all(frame, role="text", max_depth=16):
        try:
            qt = node.queryText()
            txt = qt.getText(0, qt.characterCount)
        except Exception:
            continue
        if txt and ("GL_SANDBOX_PROBE" in txt or "[PluginLog:" in txt or "[HPC]" in txt):
            chunks.append(txt)
    return "\n".join(chunks)


def _has_any_package_manager_text(frame: Any) -> bool:
    """Return True once HpcConsoleWidget's initial background package fetch has populated m_outputArea."""
    for node in find_all(frame, role="text", max_depth=16):
        try:
            qt = node.queryText()
            if qt.characterCount > 0:
                txt = qt.getText(0, min(qt.characterCount, 256))
                if "rpm" in txt or "spack" in txt.lower() or "installed" in txt.lower() or "[HPC]" in txt:
                    return True
        except Exception:
            continue
    return False


def _init_disposable_git_repo(repo_dir: Path) -> None:
    """Create a minimal 1-commit git repository strictly inside a temporary directory."""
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
    ):
        proc = subprocess.run(cmd, cwd=str(repo_dir), env=env, capture_output=True, text=True, shell=False, timeout=15)
        if proc.returncode != 0:
            raise RuntimeError(f"git command failed ({cmd}): {proc.stderr or proc.stdout}")


def _resolve_gridlock_root_from_bin(gridlock_bin: str) -> Path:
    p = Path(gridlock_bin).resolve()
    for parent in p.parents:
        if (parent / "MODULE.bazel").is_file() or (parent / "plugins").is_dir():
            return parent
    return (REPO_ROOT.parent / "Gridlock").resolve()


class PluginAbiAndLockfileLiveTests(unittest.TestCase):
    """Live pyatspi GUI E2E suite for native .so plugins, ABI rejection, Lua sandbox/watchdog, and lockfiles."""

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
        cls.gridlock_root = _resolve_gridlock_root_from_bin(cls.gridlock_bin)
        cls.discovered = discover_native_plugins(cls.gridlock_root)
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
        """Discover built native .so plugins, load them in isolated config-dir, and verify Plugins UI registration."""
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
                shutil.copy2(so_path, plugins_dir / so_path.name)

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
        """Verify headless --verify-plugin CLI and GUI rejection for ABI v2.1, v1.0, reserved_flags, and duplicate IDs."""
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

            # 2. Live GUI Phase A: reject bad_abi_v1_desc, bad_abi_v1_sym, and bad_reserved_flags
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

            # 3. Live GUI Phase B: duplicate plugin ID rejection (first loads, second with same ID rejected)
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
        """Verify positive Lua canary, untrusted os/io + gl.* sandbox enforcement, and runaway-loop watchdog."""
        lua_so = self.discovered.get("libgridlock_lua.so")
        rows: list[dict[str, Any]] = []

        with tempfile.TemporaryDirectory(prefix="gl_plug_lua_sec_") as td:
            root = Path(td)

            # Phase A: Positive canary proving .gridlock/init.lua actually executes under libgridlock_lua.so
            # when the workspace and script SHA-256 are explicitly trusted.
            if lua_so is not None:
                cfg_trusted = root / "cfg_trusted"
                ws_trusted = root / "ws_trusted"
                (cfg_trusted / "plugins").mkdir(parents=True, exist_ok=True)
                (ws_trusted / ".gridlock").mkdir(parents=True, exist_ok=True)
                (ws_trusted / "app.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
                shutil.copy2(lua_so, cfg_trusted / "plugins" / lua_so.name)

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

                # Phase B: Untrusted workspace security regression probe for os/io + gl.git.* /
                # gl.dbg.send_mi_async / gl.mcp.register_tool + read-only proxy hardening.
                cfg_untrusted = root / "cfg_untrusted"
                ws_untrusted = root / "ws_untrusted"
                (cfg_untrusted / "plugins").mkdir(parents=True, exist_ok=True)
                (ws_untrusted / ".gridlock").mkdir(parents=True, exist_ok=True)
                (ws_untrusted / "app.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
                shutil.copy2(lua_so, cfg_untrusted / "plugins" / lua_so.name)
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
                    # Open Package Manager tab (HpcConsoleDock) so pluginLogReceived messages render to console,
                    # and wait briefly for its initial background package scan to settle so setPlainText() does not
                    # overwrite freshly appended [PluginLog:...] lines during reload.
                    select_bottom_tab(session.frame, "Package Manager", timeout=6.0)
                    deadline_init = time.monotonic() + 2.0
                    while time.monotonic() < deadline_init and not _has_any_package_manager_text(session.frame):
                        time.sleep(0.1)
                    time.sleep(0.35)

                    # Trigger Plugins -> Reload / Recompile so libgridlock_lua re-runs untrusted .gridlock/init.lua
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

            # Phase C: Runaway infinite-loop watchdog check (workspace plugin + user init.lua).
            cfg_dir = root / "cfg_loop"
            ws_dir = root / "ws_loop"
            plugins_dir = cfg_dir / "plugins"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_gridlock_dir = ws_dir / ".gridlock"
            ws_gridlock_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "app.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            if lua_so is not None:
                shutil.copy2(lua_so, plugins_dir / lua_so.name)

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
        """Verify plugins.toml, plugins-lock.toml, and disabling/re-enabling a native plugin cleanly updates config & unloads."""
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

            installed_so = plugins_dir / lua_so.name
            shutil.copy2(lua_so, installed_so)
            sha256_hex = hashlib.sha256(installed_so.read_bytes()).hexdigest().lower()

            # Seed declarative plugins.toml & pinned plugins-lock.toml inside isolated --config-dir.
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

            # Phase A: Launch with plugin enabled, toggle Global enable OFF via Preferences -> Plugins -> Apply.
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
                    # Trigger Hot-Reload Now if visible to test live unload without restart.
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

            # Phase B: Relaunch with disabled_ids persisted -> confirm clean unloaded/Disabled state.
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

    def test_05_world_writable_and_symlink_plugin_rejection(self) -> None:
        """Verify chmod 0777 plugin files/dirs and escaping symlinks are rejected before dlopen, while clean 0755 loads."""
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_plug_fs_sec_") as td:
            root = Path(td)
            ws_dir = root / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            # Sub-case A: Positive control (0755 dir + 0755 valid ABI v2.1 probe MUST load and fire ctor).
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

            # Sub-case B: World-writable plugin binary (chmod 0777 on .so inside 0755 plugin dir).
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

            # Sub-case C: World-writable plugin directory (chmod 0777 on plugins/ holding 0755 .so).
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

            # Sub-case D: Symlink escape outside plugin root (strictly inside TemporaryDirectory).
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


if __name__ == "__main__":
    unittest.main()
