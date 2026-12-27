"""Pure-C99 ABI v2.1/v2.2 compatibility, negative, and untrusted fixture
generators, compiler helper, and log parsers for
e2e/plugins/test_gui_plugin_abi_v22.py.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.plugins.c99_abi_probe_source import _c_escape  # noqa: E402
from e2e.plugins.plugin_abi_v22_lang_source import (  # noqa: E402, F401
    EXPECTED_FOO_DROPPED_OUTLINE_LABELS,
    EXPECTED_FOO_VALID_OUTLINE_LABELS,
    FOO_NESTED_HELPER_JUMP_LINE,
    write_foo_lang_provider_plugin_source,
)


def write_abi_v21_compat_plugin_source(
    out_dir: str | Path,
    log_path: str | Path,
) -> Path:
    """Write a pure-C99 ABI v2.1 (0x00020001u) plugin verifying backward
    compatibility on the ABI v2.2 host.

    Args:
        out_dir: Directory where the `.c` file is written.
        log_path: File path where lifecycle markers are appended.

    Returns:
        Path to the generated C99 source file.
    """
    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    esc_log = _c_escape(str(Path(log_path).resolve()))
    src = f"""/* Pure-C99 ABI v2.1 backward-compatibility probe for ABI v2.2 host. */
#include "gridlock/plugin_api.h"

#include <stdint.h>
#include <stdio.h>
#include <string.h>

static const char* const kLogPath = "{esc_log}";

static void log_line(const char* line) {{
  FILE* f = fopen(kLogPath, "a");
  if (!f) return;
  fputs(line, f);
  fputc('\\n', f);
  fclose(f);
}}

static void GRIDLOCK_CALL on_shutdown(void* plugin_ctx, const gridlock_host_api_t* host) {{
  (void)plugin_ctx;
  (void)host;
  log_line("SHUTDOWN|ok=1");
}}

GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {{
  char buf[160];
  gridlock_status_segment_desc_t sseg;
  if (!host || !out_desc) return GRIDLOCK_ERR_INVALID_ARG;
  if (GRIDLOCK_API_VERSION_MAJOR(host->api_version) != 2u ||
      host->struct_size < (uint32_t)sizeof(gridlock_host_api_t)) {{
    return GRIDLOCK_ERR_ABI_MISMATCH;
  }}

  snprintf(
      buf,
      sizeof(buf),
      "INIT|host_abi=0x%08x|reported_abi=0x%08x",
      (unsigned)host->api_version,
      0x00020001u);
  log_line(buf);

  if (host->ui && host->ui->set_status_segment) {{
    (void)memset(&sseg, 0, sizeof(sseg));
    sseg.struct_size = (uint32_t)sizeof(sseg);
    sseg.priority = 10;
    sseg.segment_id_utf8 = "e2e.v21.compat";
    sseg.text_utf8 = "ABI21-COMPAT";
    sseg.tooltip_utf8 = "ABI v2.1 compat probe";
    sseg.color_token_utf8 = "accent";
    (void)host->ui->set_status_segment(host->host_ctx, &sseg);
  }}

  out_desc->api_version = 0x00020001u;
  out_desc->struct_size = (uint32_t)sizeof(gridlock_plugin_descriptor_t);
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = "org.gridlock.e2e_v21_compat";
  out_desc->plugin_name_utf8 = "E2E ABI v2.1 Compat Probe";
  out_desc->plugin_version_utf8 = "1.0.0";
  out_desc->description_utf8 = "Verifies ABI v2.1 plugin runs unmodified on v2.2 host";
  out_desc->shutdown = on_shutdown;
  return GRIDLOCK_OK;
}}
"""
    src_path = dst / "e2e_abi_v21_compat.c"
    src_path.write_text(src, encoding="utf-8")
    return src_path


def write_abi_v10_rejected_plugin_source(out_dir: str | Path) -> Path:
    """Write a pure-C99 plugin declaring rejected ABI v1.0 (0x00010000u).

    Args:
        out_dir: Directory where the `.c` file is written.

    Returns:
        Path to the generated C99 source file.
    """
    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    src = """/* Pure-C99 ABI v1.0 negative fixture (must be rejected by v2.2 host). */
#include "gridlock/plugin_api.h"

#include <stdint.h>

GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {
  (void)host;
  if (!out_desc) return GRIDLOCK_ERR_INVALID_ARG;
  out_desc->api_version = 0x00010000u;
  out_desc->struct_size = (uint32_t)sizeof(gridlock_plugin_descriptor_t);
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = "org.gridlock.e2e_v10_rejected";
  out_desc->plugin_name_utf8 = "E2E ABI v1.0 Rejected";
  out_desc->plugin_version_utf8 = "0.1.0";
  return GRIDLOCK_OK;
}
"""
    src_path = dst / "e2e_abi_v10_rejected.c"
    src_path.write_text(src, encoding="utf-8")
    return src_path


def write_undersized_struct_plugin_source(out_dir: str | Path) -> Path:
    """Write a pure-C99 ABI v2.2 plugin reporting an undersized struct_size.

    Args:
        out_dir: Directory where the `.c` file is written.

    Returns:
        Path to the generated C99 source file.
    """
    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    src = """/* Pure-C99 undersized struct_size negative fixture (must be rejected). */
#include "gridlock/plugin_api.h"

#include <stdint.h>

GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {
  (void)host;
  if (!out_desc) return GRIDLOCK_ERR_INVALID_ARG;
  out_desc->api_version = 0x00020002u;
  out_desc->struct_size = 16u;
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = "org.gridlock.e2e_undersized_desc";
  out_desc->plugin_name_utf8 = "E2E Undersized Struct Descriptor";
  out_desc->plugin_version_utf8 = "1.0.0";
  return GRIDLOCK_OK;
}
"""
    src_path = dst / "e2e_undersized_struct.c"
    src_path.write_text(src, encoding="utf-8")
    return src_path


def write_untrusted_sentinel_v22_plugin_source(
    out_dir: str | Path,
    sentinel_path: str | Path,
) -> Path:
    """Write a pure-C99 ABI v2.2 plugin that writes a sentinel in both ELF
    constructor and `gridlock_plugin_init` and registers `.foo` providers.

    Args:
        out_dir: Directory where the `.c` file is written.
        sentinel_path: Sentinel file created if the `.so` is ever loaded.

    Returns:
        Path to the generated C99 source file.
    """
    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    esc_sent = _c_escape(str(Path(sentinel_path).resolve()))
    src = f"""/* Pure-C99 untrusted workspace gate probe (must never be dlopen'd). */
#include "gridlock/plugin_api.h"

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static const char* const kSentinelPath = "{esc_sent}";

static void write_marker(const char* tag) {{
  FILE* f = fopen(kSentinelPath, "a");
  if (!f) return;
  fputs(tag, f);
  fputc('\\n', f);
  fclose(f);
}}

__attribute__((constructor)) static void untrusted_ctor_marker(void) {{
  write_marker("CTOR_RAN");
}}

static GridLockStatus GRIDLOCK_CALL provide_untrusted_outline(
    void* user_data,
    const gridlock_lang_doc_snapshot_t* snapshot,
    const gridlock_lang_outline_sink_t* sink) {{
  gridlock_outline_entry_t entry;
  (void)user_data;
  (void)snapshot;
  if (!sink || !sink->emit_entries) return GRIDLOCK_ERR_INVALID_ARG;
  memset(&entry, 0, sizeof(entry));
  entry.parent_index = -1;
  entry.level = 1u;
  entry.kind = GRIDLOCK_OUTLINE_FUNCTION;
  entry.start_line = 0u;
  entry.end_line = 1u;
  entry.selection_line = 0u;
  entry.label_utf8 = "UntrustedFooSymbol";
  (void)sink->emit_entries(sink->sink_ctx, &entry, 1u);
  return GRIDLOCK_OK;
}}

GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {{
  static const char* const kExts[1] = {{".foo"}};
  gridlock_lang_outline_provider_desc_t odesc;
  uint64_t oid = 0u;
  write_marker("INIT_RAN");
  if (!host || !out_desc) return GRIDLOCK_ERR_INVALID_ARG;
  if (host->lang && host->lang->register_outline_provider) {{
    memset(&odesc, 0, sizeof(odesc));
    odesc.struct_size = (uint32_t)sizeof(odesc);
    odesc.priority = 50;
    odesc.provider_id_utf8 = "e2e.untrusted.outline";
    odesc.extensions_utf8 = kExts;
    odesc.extension_count = 1u;
    odesc.provide_outline = provide_untrusted_outline;
    (void)host->lang->register_outline_provider(host->host_ctx, &odesc, &oid);
  }}
  out_desc->api_version = 0x00020002u;
  out_desc->struct_size = (uint32_t)sizeof(gridlock_plugin_descriptor_t);
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = "org.gridlock.e2e_untrusted_v22";
  out_desc->plugin_name_utf8 = "E2E Untrusted Workspace v2.2 Probe";
  out_desc->plugin_version_utf8 = "1.0.0";
  return GRIDLOCK_OK;
}}
"""
    src_path = dst / "e2e_untrusted_v22_probe.c"
    src_path.write_text(src, encoding="utf-8")
    return src_path


def write_sample_foo_document(
    out_dir: str | Path,
    filename: str = "demo.foo",
) -> Path:
    """Write a deterministic 24-line `.foo` document exercising semantic spans,
    folding, outline jump targets, and nested `"cpp"` injection.

    Args:
        out_dir: Directory where the `.foo` document is created.
        filename: Output filename (default `demo.foo`).

    Returns:
        Path to the written `.foo` file.
    """
    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    lines = [
        "# FooRootSection",
        "keyword_alpha FooMatrixType = 424242;",
        'title = "hello_foo_string";',
        "// foo semantic comment line",
        "status = DIAG_ERR_TOKEN;",
        "value_one = 100;",
        "value_two = 200;",
        "value_three = 300;",
        "end_header;",
        "section FooNestedHelper {",
        "  // nested body line",
        "  return compute_foo(424242);",
        "  extra_line_a = 1;",
        "  extra_line_b = 2;",
        "  extra_line_c = 3;",
        "}",
        "[[BEGIN_CPP]]",
        "int compute_kernel(double x) {",
        "  // Embedded C++ injection block",
        '  const char* tag = "cpp_injected_token";',
        "  for (int i = 0; i < 16; ++i) { x += static_cast<double>(i) * 3.14; }",
        "  return (tag != nullptr) ? static_cast<int>(x) : 0;",
        "}",
        "[[END_CPP]]",
    ]
    path = dst / filename
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_cpp_only_injection_foo_document(
    out_dir: str | Path,
    filename: str = "demo_cpp_only.foo",
) -> Path:
    """Write a `.foo` document containing only an embedded `"cpp"` injection
    block (zero outer semantic spans emitted by the probe plugin).

    Args:
        out_dir: Directory where the `.foo` document is created.
        filename: Output filename containing `cpp_only`.

    Returns:
        Path to the written `.foo` file.
    """
    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    lines = [
        "[[BEGIN_CPP]]",
        "#include <cstdint>",
        "// Embedded C++ syntax highlight test under GRIDLOCK_HAS_TREESITTER=0",
        "namespace demo_inj {",
        "struct SolverState { double norm; int iter; };",
        "static double relax_step(SolverState* st, double alpha) {",
        '  const char* label = "injected_cpp_literal";',
        "  if (st == nullptr || st->iter < 0) return 0.0;",
        "  for (int k = 0; k < 32; ++k) { st->norm += alpha * 1.25; }",
        "  return (label[0] != '\\0') ? st->norm : 42.0;",
        "}",
        "}  // namespace demo_inj",
        "[[END_CPP]]",
    ]
    path = dst / filename
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def compile_c99_plugin(
    cc: str,
    src_path: str | Path,
    out_so: str | Path,
    include_dir: str | Path,
) -> subprocess.CompletedProcess[str]:
    """Compile a pure-C99 GridLock plugin shared library with strict warnings.

    Args:
        cc: Path or command name of C compiler (`cc`/`gcc`/`clang`).
        src_path: Path to `.c` source file.
        out_so: Output `.so` shared library path.
        include_dir: GridLock `include/` root containing `gridlock/*.h`.

    Returns:
        Completed subprocess result from compilation.
    """
    so_path = Path(out_so)
    so_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            cc,
            "-std=c99",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-shared",
            "-fPIC",
            "-fvisibility=hidden",
            "-O0",
            "-g",
            f"-I{Path(include_dir).resolve()}",
            str(Path(src_path).resolve()),
            "-o",
            str(so_path),
        ],
        capture_output=True,
        text=True,
        shell=False,
        timeout=20,
        check=False,
    )
    if proc.returncode == 0 and so_path.is_file():
        so_path.chmod(0o755)
    return proc


def parse_v22_probe_log(raw_text: str) -> dict[str, Any]:
    """Parse structured pipe-delimited markers written by ABI v2.1/v2.2 probes.

    Args:
        raw_text: Raw UTF-8 text read from the probe log file.

    Returns:
        Dict summarizing ABI versions, provider handles, callback counts, and
        teardown markers.
    """
    parsed: dict[str, Any] = {
        "host_abi": None,
        "reported_abi": None,
        "highlight_rc": None,
        "highlight_id": None,
        "outline_rc": None,
        "outline_id": None,
        "provide_doc_count": 0,
        "provide_outline_count": 0,
        "destroy_highlight": False,
        "destroy_outline": False,
        "shutdown": False,
        "events": [],
    }
    for raw_line in str(raw_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parsed["events"].append(line)
        parts = line.split("|")
        tag = parts[0]
        kv: dict[str, str] = {}
        for item in parts[1:]:
            if "=" in item:
                k, v = item.split("=", 1)
                kv[k.strip()] = v.strip()
        if tag == "INIT":
            parsed["host_abi"] = kv.get("host_abi")
            parsed["reported_abi"] = kv.get("reported_abi")
        elif tag == "REGISTER":
            parsed["highlight_rc"] = kv.get("highlight_rc")
            parsed["highlight_id"] = kv.get("highlight_id")
            parsed["outline_rc"] = kv.get("outline_rc")
            parsed["outline_id"] = kv.get("outline_id")
        elif tag == "PROVIDE_DOC":
            parsed["provide_doc_count"] += 1
        elif tag == "PROVIDE_OUTLINE":
            parsed["provide_outline_count"] += 1
        elif tag == "DESTROY_HIGHLIGHT" and kv.get("ok") == "1":
            parsed["destroy_highlight"] = True
        elif tag == "DESTROY_OUTLINE" and kv.get("ok") == "1":
            parsed["destroy_outline"] = True
        elif tag == "SHUTDOWN" and kv.get("ok") == "1":
            parsed["shutdown"] = True
    return parsed


def format_v22_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Format a compact ASCII summary table for ABI v2.2 E2E test results.

    Args:
        rows: Sequence of row dicts containing `check`, `details`, `status`.

    Returns:
        Multi-line aligned table string.
    """
    headers = ("check", "details", "status")
    widths = [len(h) for h in headers]
    norm_rows: list[tuple[str, str, str]] = []
    for r in rows:
        vals = (
            str(r.get("check", "")),
            str(r.get("details", "")),
            str(r.get("status", "")),
        )
        norm_rows.append(vals)
        for i, v in enumerate(vals):
            widths[i] = max(widths[i], len(v))
    sep = "-+-".join("-" * w for w in widths)
    out = [" | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)), sep]
    for vals in norm_rows:
        out.append(" | ".join(vals[i].ljust(widths[i]) for i in range(3)))
    return "\n".join(out)
