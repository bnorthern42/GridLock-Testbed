"""Helper utilities for e2e/plugins/test_gui_plugin_abi_and_lockfile.py."""

from __future__ import annotations

import hashlib
import os
import re
import sys
import tomllib
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.plugins.plugin_abi_c_probes import (  # noqa: E402, F401
    _compile_abi_probe_plugins,
    _compile_ctor_sentinel_probe,
    _compile_gnu_unique_probe_so,
    _copy_plugin_so,
    _DESCRIPTOR_C_STRUCT,
    _find_gridlock_include_dir,
    _init_disposable_git_repo,
    _resolve_gridlock_root_from_bin,
    build_abi_probe_c_source,
    build_gnu_unique_probe_cpp_source,
    create_local_c99_git_plugin_repo,
    parse_verify_plugin_result,
    PLUGIN_ABI_V21_VERSION,
    run_verify_plugin_cli,
)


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
