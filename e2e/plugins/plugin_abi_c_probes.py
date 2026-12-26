"""C99/C++23 ABI v2.1 probe compilers and disposable Git plugin repos."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)


PLUGIN_ABI_V21_VERSION: int = 0x00020001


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
