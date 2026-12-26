"""Helper utilities for e2e/plugins/test_gui_c99_plugin_abi_v21.py."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import find_all  # noqa: E402
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.plugins.c99_abi_probe_source import (  # noqa: E402, F401
    _c_escape,
    write_c99_abi_v21_probe_source,
)
from e2e.plugins.test_gui_plugin_abi_and_lockfile import (  # noqa: E402
    _find_matching_so,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


EXPECTED_LIFECYCLE_HOOKS: tuple[str, ...] = (
    "on_session_start",
    "on_rank_stopped",
    "on_session_end",
    "on_theme_changed",
    "shutdown",
)


EXPECTED_HOST_VTABLES: tuple[str, ...] = (
    "core",
    "buf",
    "keymap",
    "autocmd",
    "dbg",
    "ui",
    "marks_regs",
    "diag",
    "mcp",
)


EXPECTED_DBG_NULL_SLOTS: tuple[str, ...] = (
    "read_memory",
    "write_memory",
    "query_type_info",
    "resolve_contiguous_range",
    "register_variable_action",
)


def find_sparse_matrix_viz_so(
    gridlock_root: str | Path | None = None,
) -> Path | None:
    """Locate built libsparse_matrix_viz.so under sibling Gridlock bazel-bin /
    build-cmake / build.
    """
    roots: list[Path] = []
    if gridlock_root is not None:
        base = Path(gridlock_root).resolve()
        roots.extend([base / "bazel-bin", base / "build-cmake", base / "build"])
    else:
        env_dir = os.environ.get("GRIDLOCK_PLUGINS_DIR", "").strip()
        if env_dir:
            roots.append(Path(env_dir).resolve())
        sibling = (REPO_ROOT.parent / "Gridlock").resolve()
        if sibling.is_dir():
            roots.extend([sibling / "bazel-bin", sibling / "build-cmake", sibling / "build"])
    return _find_matching_so(roots, ("libsparse_matrix_viz.so",))


def write_single_file_cpp_plugin_source(
    tmp_dir: str | Path,
    sentinel_path: str | Path,
) -> Path:
    """Write a minimal single-file C++23 extern \"C\" ABI v2.1 plugin for PluginInstaller compilation."""
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    esc_sentinel = _c_escape(str(Path(sentinel_path).resolve()))
    src = f"""// Minimal single-file C++23 GridLock ABI v2.1 plugin for PluginInstaller E2E verification.
#include "gridlock/plugin_api.h"

#include <cstdio>
#include <string_view>

namespace {{
constexpr std::string_view kPluginId = "org.gridlock.e2e_cpp23_single";
constexpr std::string_view kSentinelPath = "{esc_sentinel}";
}}  // namespace

extern "C" GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {{
  if (host == nullptr || out_desc == nullptr) return GRIDLOCK_ERR_INVALID_ARG;
  if (GRIDLOCK_API_VERSION_MAJOR(host->api_version) != 2u ||
      host->struct_size < static_cast<uint32_t>(sizeof(gridlock_host_api_t))) {{
    return GRIDLOCK_ERR_ABI_MISMATCH;
  }}
  if (FILE* f = std::fopen(kSentinelPath.data(), "w")) {{
    std::fputs("cpp23_single_file_loaded\\n", f);
    std::fclose(f);
  }}
  out_desc->api_version =
      (host->api_version < GRIDLOCK_PLUGIN_API_VERSION) ? host->api_version : GRIDLOCK_PLUGIN_API_VERSION;
  out_desc->struct_size = static_cast<uint32_t>(sizeof(gridlock_plugin_descriptor_t));
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = kPluginId.data();
  out_desc->plugin_name_utf8 = "E2E C++23 Single-File Plugin";
  out_desc->plugin_version_utf8 = "1.0.0";
  out_desc->description_utf8 = "Compiled from a single .cpp via PluginInstaller (-std=c++23).";
  return GRIDLOCK_OK;
}}
"""
    return atomic_write_text(out_dir / "e2e_cpp23_single.cpp", src)


def parse_probe_log(log_text: str) -> dict[str, Any]:
    """Parse structured pipe-delimited records emitted by the pure-C99 ABI v2.1
    probe plugin.
    """
    api_version = ""
    lifecycle_seen: dict[str, dict[str, str]] = {}
    vtables_seen: dict[str, dict[str, str]] = {}
    dbg_null_slots: dict[str, str] = {}
    f023: dict[str, str] = {}
    cmd_invoked = False
    launch_hook_fired = False
    defer_fired = False
    focus_rank_rc: str | None = None
    autocmd_events: list[dict[str, str]] = []

    def _kv(tokens: Sequence[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for tok in tokens:
            if "=" in tok:
                k, v = tok.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    for raw_line in (log_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("|")
        tag = parts[0]
        if tag == "INIT":
            fields = _kv(parts[1:])
            api_version = fields.get("api_version", api_version)
        elif tag == "LIFECYCLE" and len(parts) >= 2:
            lifecycle_seen[parts[1]] = _kv(parts[2:])
        elif tag == "VTABLE" and len(parts) >= 2:
            vname = parts[1]
            fields = _kv(parts[2:])
            if vname == "core_defer" and fields.get("fired") == "1":
                defer_fired = True
            elif vname == "dbg_v21_focus_rank":
                focus_rank_rc = fields.get("rc")
            else:
                vtables_seen[vname] = fields
        elif tag == "DBG_NULL_SLOTS":
            dbg_null_slots.update(_kv(parts[1:]))
        elif tag == "F023_MISMATCH":
            f023.update(_kv(parts[1:]))
        elif tag == "CMD_INVOKED":
            cmd_invoked = True
        elif tag == "LAUNCH_HOOK_FIRED":
            launch_hook_fired = True
        elif tag == "AUTOCMD_FIRED":
            autocmd_events.append(_kv(parts[1:]))

    missing_lifecycle = [h for h in EXPECTED_LIFECYCLE_HOOKS if h not in lifecycle_seen]
    missing_vtables = [v for v in EXPECTED_HOST_VTABLES if v not in vtables_seen]
    return {
        "api_version": api_version,
        "lifecycle": lifecycle_seen,
        "vtables": vtables_seen,
        "missing_lifecycle": missing_lifecycle,
        "missing_vtables": missing_vtables,
        "dbg_null_slots": dbg_null_slots,
        "f023": f023,
        "cmd_invoked": cmd_invoked,
        "launch_hook_fired": launch_hook_fired,
        "defer_fired": defer_fired,
        "focus_rank_rc": focus_rank_rc,
        "autocmd_events": autocmd_events,
    }


def format_c99_abi_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for C99 ABI v2.1 probe, sparse_matrix_viz,
    and PluginInstaller checks.
    """
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _find_gridlock_include_dir(gridlock_root: Path) -> Path | None:
    for cand in (gridlock_root / "include", REPO_ROOT.parent / "Gridlock" / "include"):
        if (cand / "gridlock" / "plugin_api.h").is_file():
            return cand.resolve()
    return None


def _read_all_editor_texts(frame: Any) -> str:
    chunks: list[str] = []
    for node in find_all(frame, role="text", max_depth=14):
        try:
            qt = node.queryText()
            if qt.characterCount > 0:
                chunks.append(qt.getText(0, min(qt.characterCount, 8192)))
        except Exception:
            continue
    return "\n".join(chunks)


def _prepare_c17_target(ws_dir: Path) -> Path:
    src_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
    if src_bin.is_file() and os.access(src_bin, os.X_OK):
        dst = ws_dir / "c17_demo"
        shutil.copy2(src_bin, dst)
        dst.chmod(0o755)
        return dst
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        raise unittest.SkipTest("Neither build/bin/c17_demo nor a C compiler is available")
    c_src = ws_dir / "tiny_target.c"
    c_src.write_text("int main(void) { volatile int x = 42; return x - 42; }\n", encoding="utf-8")
    dst = ws_dir / "tiny_target"
    subprocess.run([cc, "-O0", "-g", str(c_src), "-o", str(dst)], check=True, shell=False, timeout=15)
    return dst


def _live_prereqs() -> tuple[bool, str]:
    if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
        return False, "Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1"
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError as exc:
        return False, f"python3-pyatspi unavailable: {exc}"
    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""
