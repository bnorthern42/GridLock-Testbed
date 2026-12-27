"""Pure-C99 ABI v2.2 `plugin_lang_api.h` `.foo` provider source generator for
e2e/plugins/test_gui_plugin_abi_v22.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.plugins.c99_abi_probe_source import _c_escape  # noqa: E402


EXPECTED_FOO_VALID_OUTLINE_LABELS: tuple[str, ...] = (
    "FooRootSection",
    "FooNestedHelper",
    "FooEmbeddedCppBlock",
)

EXPECTED_FOO_DROPPED_OUTLINE_LABELS: tuple[str, ...] = (
    "MalformedForwardParent",
    "MalformedCycleChild",
    "MalformedSelfCycle",
    "MalformedPastEof",
)

FOO_NESTED_HELPER_JUMP_LINE: int = 12


def write_foo_lang_provider_plugin_source(
    out_dir: str | Path,
    log_path: str | Path,
) -> Path:
    """Write a pure-C99 ABI v2.2 `.foo` plugin exercising `plugin_lang_api.h`.

    Registers highlight spans, nested `"cpp"` injection, fold ranges, valid
    hierarchical outline entries, malformed/out-of-bounds spans, cyclic outline
    entries, and pre-`dlclose` `destroy_user_data` + `shutdown` hooks.

    Args:
        out_dir: Directory where the `.c` file is written.
        log_path: File path where lifecycle and callback markers are appended.

    Returns:
        Path to the generated C99 source file.
    """
    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    esc_log = _c_escape(str(Path(log_path).resolve()))
    jump_line_zero = FOO_NESTED_HELPER_JUMP_LINE - 1
    src = f"""/* Pure-C99 ABI v2.2 plugin_lang_api.h .foo highlight/injection/fold/outline probe. */
#include "gridlock/plugin_api.h"

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static const char* const kLogPath = "{esc_log}";
static int g_highlight_ctx = 101;
static int g_outline_ctx = 202;

static void log_line(const char* line) {{
  FILE* f = fopen(kLogPath, "a");
  if (!f) return;
  fputs(line, f);
  fputc('\\n', f);
  fclose(f);
}}

static void GRIDLOCK_CALL destroy_highlight_ctx(void* user_data) {{
  (void)user_data;
  log_line("DESTROY_HIGHLIGHT|ok=1");
}}

static void GRIDLOCK_CALL destroy_outline_ctx(void* user_data) {{
  (void)user_data;
  log_line("DESTROY_OUTLINE|ok=1");
}}

static void GRIDLOCK_CALL on_shutdown(void* plugin_ctx, const gridlock_host_api_t* host) {{
  (void)plugin_ctx;
  (void)host;
  log_line("SHUTDOWN|ok=1");
}}

static void append_substr_span(
    const char* text,
    size_t text_len,
    const char* needle,
    uint16_t token_kind,
    uint16_t flags,
    gridlock_highlight_span_t* out,
    size_t* count,
    size_t cap) {{
  const char* pos;
  size_t nlen;
  size_t off;
  if (!text || !needle || !out || !count || *count >= cap) return;
  pos = strstr(text, needle);
  if (!pos) return;
  nlen = strlen(needle);
  off = (size_t)(pos - text);
  if (off + nlen > text_len) return;
  out[*count].start_byte = (uint32_t)off;
  out[*count].end_byte = (uint32_t)(off + nlen);
  out[*count].token_kind = token_kind;
  out[*count].flags = flags;
  (*count)++;
}}

static GridLockStatus GRIDLOCK_CALL provide_foo_doc_data(
    void* user_data,
    const gridlock_lang_doc_snapshot_t* snapshot,
    const gridlock_lang_document_sink_t* sink) {{
  char buf[160];
  gridlock_highlight_span_t spans[24];
  size_t span_count = 0u;
  const char* begin_cpp;
  const char* end_cpp;
  int injection_only = 0;

  (void)user_data;
  if (!snapshot || !sink || !snapshot->utf8_text) return GRIDLOCK_ERR_INVALID_ARG;

  snprintf(
      buf,
      sizeof(buf),
      "PROVIDE_DOC|rev=%llu|len=%zu",
      (unsigned long long)snapshot->revision,
      snapshot->byte_len);
  log_line(buf);

  if (snapshot->file_path_utf8 && strstr(snapshot->file_path_utf8, "cpp_only")) {{
    injection_only = 1;
  }}

  if (!injection_only) {{
    append_substr_span(
        snapshot->utf8_text, snapshot->byte_len, "# FooRootSection",
        GRIDLOCK_SEM_HEADING_1, GRIDLOCK_SPAN_FLAG_BOLD, spans, &span_count, 24u);
    append_substr_span(
        snapshot->utf8_text, snapshot->byte_len, "keyword_alpha",
        GRIDLOCK_SEM_KEYWORD, GRIDLOCK_SPAN_FLAG_BOLD, spans, &span_count, 24u);
    append_substr_span(
        snapshot->utf8_text, snapshot->byte_len, "\\"hello_foo_string\\"",
        GRIDLOCK_SEM_STRING, GRIDLOCK_SPAN_FLAG_NONE, spans, &span_count, 24u);
    append_substr_span(
        snapshot->utf8_text, snapshot->byte_len, "// foo semantic comment line",
        GRIDLOCK_SEM_COMMENT, GRIDLOCK_SPAN_FLAG_ITALIC, spans, &span_count, 24u);
    append_substr_span(
        snapshot->utf8_text, snapshot->byte_len, "compute_foo",
        GRIDLOCK_SEM_FUNCTION, GRIDLOCK_SPAN_FLAG_NONE, spans, &span_count, 24u);
    append_substr_span(
        snapshot->utf8_text, snapshot->byte_len, "424242",
        GRIDLOCK_SEM_NUMBER, GRIDLOCK_SPAN_FLAG_NONE, spans, &span_count, 24u);
    append_substr_span(
        snapshot->utf8_text, snapshot->byte_len, "FooMatrixType",
        GRIDLOCK_SEM_TYPE, GRIDLOCK_SPAN_FLAG_NONE, spans, &span_count, 24u);
    append_substr_span(
        snapshot->utf8_text, snapshot->byte_len, "DIAG_ERR_TOKEN",
        GRIDLOCK_SEM_DIAG_ERROR, GRIDLOCK_SPAN_FLAG_UNDERLINE, spans, &span_count, 24u);

    /* Intentional malformed & out-of-bounds spans (host must drop/clamp safely). */
    if (span_count + 3u <= 24u) {{
      spans[span_count].start_byte = 30u;
      spans[span_count].end_byte = 10u;
      spans[span_count].token_kind = GRIDLOCK_SEM_KEYWORD;
      spans[span_count].flags = GRIDLOCK_SPAN_FLAG_NONE;
      span_count++;

      spans[span_count].start_byte = 999999u;
      spans[span_count].end_byte = 1000010u;
      spans[span_count].token_kind = GRIDLOCK_SEM_STRING;
      spans[span_count].flags = GRIDLOCK_SPAN_FLAG_NONE;
      span_count++;

      spans[span_count].start_byte = 0u;
      spans[span_count].end_byte = 999999u;
      spans[span_count].token_kind = 9999u;
      spans[span_count].flags = 0xFFFFu;
      span_count++;
    }}

    if (sink->emit_spans && span_count > 0u) {{
      (void)sink->emit_spans(sink->sink_ctx, spans, span_count);
    }}
  }}

  /* Nested "cpp" injection between [[BEGIN_CPP]] and [[END_CPP]]. */
  begin_cpp = strstr(snapshot->utf8_text, "[[BEGIN_CPP]]");
  end_cpp = strstr(snapshot->utf8_text, "[[END_CPP]]");
  if (begin_cpp && end_cpp && end_cpp > begin_cpp) {{
    const char* code_start = strchr(begin_cpp, '\\n');
    if (code_start && code_start + 1 < end_cpp && sink->emit_injections) {{
      gridlock_injection_span_t inj;
      inj.start_byte = (uint32_t)((size_t)((code_start + 1) - snapshot->utf8_text));
      inj.end_byte = (uint32_t)((size_t)(end_cpp - snapshot->utf8_text));
      inj.lang_id_utf8 = "cpp";
      (void)sink->emit_injections(sink->sink_ctx, &inj, 1u);
    }}
  }}

  /* Fold ranges (valid + malformed inverted range). */
  if (!injection_only && sink->emit_folds) {{
    gridlock_fold_range_t folds[3];
    folds[0].start_line = 0u;
    folds[0].end_line = 8u;
    folds[0].kind = GRIDLOCK_FOLD_HEADING;
    folds[0].flags = GRIDLOCK_FOLD_FLAG_NONE;

    folds[1].start_line = 9u;
    folds[1].end_line = 15u;
    folds[1].kind = GRIDLOCK_FOLD_BLOCK;
    folds[1].flags = GRIDLOCK_FOLD_FLAG_NONE;

    folds[2].start_line = 999u;
    folds[2].end_line = 10u;
    folds[2].kind = GRIDLOCK_FOLD_REGION;
    folds[2].flags = GRIDLOCK_FOLD_FLAG_NONE;

    (void)sink->emit_folds(sink->sink_ctx, folds, 3u);
  }}

  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL provide_foo_outline(
    void* user_data,
    const gridlock_lang_doc_snapshot_t* snapshot,
    const gridlock_lang_outline_sink_t* sink) {{
  char buf[160];
  gridlock_outline_entry_t entries[8];

  (void)user_data;
  if (!snapshot || !sink || !sink->emit_entries) return GRIDLOCK_ERR_INVALID_ARG;

  snprintf(
      buf,
      sizeof(buf),
      "PROVIDE_OUTLINE|rev=%llu|len=%zu",
      (unsigned long long)snapshot->revision,
      snapshot->byte_len);
  log_line(buf);

  memset(entries, 0, sizeof(entries));

  entries[0].parent_index = -1;
  entries[0].level = 1u;
  entries[0].kind = GRIDLOCK_OUTLINE_HEADING;
  entries[0].start_line = 0u;
  entries[0].end_line = 22u;
  entries[0].selection_line = 0u;
  entries[0].label_utf8 = "FooRootSection";
  entries[0].detail_utf8 = "root";

  entries[1].parent_index = 0;
  entries[1].level = 2u;
  entries[1].kind = GRIDLOCK_OUTLINE_FUNCTION;
  entries[1].start_line = 9u;
  entries[1].end_line = 15u;
  entries[1].selection_line = {jump_line_zero}u;
  entries[1].label_utf8 = "FooNestedHelper";
  entries[1].detail_utf8 = "v2.2 child";

  entries[2].parent_index = 0;
  entries[2].level = 2u;
  entries[2].kind = GRIDLOCK_OUTLINE_BLOCK;
  entries[2].start_line = 16u;
  entries[2].end_line = 22u;
  entries[2].selection_line = 17u;
  entries[2].label_utf8 = "FooEmbeddedCppBlock";
  entries[2].detail_utf8 = "cpp injection";

  /* Forward parent + mutual cycle (3 <-> 4): must be dropped. */
  entries[3].parent_index = 4;
  entries[3].level = 2u;
  entries[3].kind = GRIDLOCK_OUTLINE_SECTION;
  entries[3].start_line = 2u;
  entries[3].end_line = 4u;
  entries[3].selection_line = 2u;
  entries[3].label_utf8 = "MalformedForwardParent";

  entries[4].parent_index = 3;
  entries[4].level = 3u;
  entries[4].kind = GRIDLOCK_OUTLINE_SECTION;
  entries[4].start_line = 3u;
  entries[4].end_line = 4u;
  entries[4].selection_line = 3u;
  entries[4].label_utf8 = "MalformedCycleChild";

  /* Self-referential cycle (parent_index == 5): must be dropped. */
  entries[5].parent_index = 5;
  entries[5].level = 2u;
  entries[5].kind = GRIDLOCK_OUTLINE_OTHER;
  entries[5].start_line = 4u;
  entries[5].end_line = 5u;
  entries[5].selection_line = 4u;
  entries[5].label_utf8 = "MalformedSelfCycle";

  /* Past-EOF start_line: must be dropped. */
  entries[6].parent_index = -1;
  entries[6].level = 1u;
  entries[6].kind = GRIDLOCK_OUTLINE_SECTION;
  entries[6].start_line = 99999u;
  entries[6].end_line = 100005u;
  entries[6].selection_line = 99999u;
  entries[6].label_utf8 = "MalformedPastEof";

  /* Empty label: must be dropped. */
  entries[7].parent_index = -1;
  entries[7].level = 1u;
  entries[7].kind = GRIDLOCK_OUTLINE_OTHER;
  entries[7].start_line = 1u;
  entries[7].end_line = 2u;
  entries[7].selection_line = 1u;
  entries[7].label_utf8 = "";

  (void)sink->emit_entries(sink->sink_ctx, entries, 8u);
  return GRIDLOCK_OK;
}}

GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {{
  static const char* const kExts[1] = {{".foo"}};
  static const char* const kLangIds[1] = {{"foo"}};
  gridlock_lang_highlight_provider_desc_t hdesc;
  gridlock_lang_outline_provider_desc_t odesc;
  uint64_t hid = 0u;
  uint64_t oid = 0u;
  GridLockStatus hrc = GRIDLOCK_ERR_UNSUPPORTED;
  GridLockStatus orc = GRIDLOCK_ERR_UNSUPPORTED;
  char buf[200];

  if (!host || !out_desc) return GRIDLOCK_ERR_INVALID_ARG;
  if (GRIDLOCK_API_VERSION_MAJOR(host->api_version) != 2u ||
      GRIDLOCK_API_VERSION_MINOR(host->api_version) < 2u ||
      host->struct_size < (uint32_t)(offsetof(gridlock_host_api_t, lang) + sizeof(host->lang))) {{
    return GRIDLOCK_ERR_ABI_MISMATCH;
  }}

  snprintf(
      buf,
      sizeof(buf),
      "INIT|host_abi=0x%08x|reported_abi=0x%08x",
      (unsigned)host->api_version,
      0x00020002u);
  log_line(buf);

  if (host->lang && host->lang->struct_size >= (uint32_t)sizeof(gridlock_lang_api_t)) {{
    memset(&hdesc, 0, sizeof(hdesc));
    hdesc.struct_size = (uint32_t)sizeof(hdesc);
    hdesc.priority = 100;
    hdesc.provider_id_utf8 = "e2e.foo.highlight";
    hdesc.extensions_utf8 = kExts;
    hdesc.extension_count = 1u;
    hdesc.language_ids_utf8 = kLangIds;
    hdesc.language_id_count = 1u;
    hdesc.user_data = &g_highlight_ctx;
    hdesc.provide_document_data = provide_foo_doc_data;
    hdesc.destroy_user_data = destroy_highlight_ctx;
    hrc = host->lang->register_highlight_provider(host->host_ctx, &hdesc, &hid);

    memset(&odesc, 0, sizeof(odesc));
    odesc.struct_size = (uint32_t)sizeof(odesc);
    odesc.priority = 100;
    odesc.provider_id_utf8 = "e2e.foo.outline";
    odesc.extensions_utf8 = kExts;
    odesc.extension_count = 1u;
    odesc.language_ids_utf8 = kLangIds;
    odesc.language_id_count = 1u;
    odesc.user_data = &g_outline_ctx;
    odesc.provide_outline = provide_foo_outline;
    odesc.destroy_user_data = destroy_outline_ctx;
    orc = host->lang->register_outline_provider(host->host_ctx, &odesc, &oid);
  }}

  snprintf(
      buf,
      sizeof(buf),
      "REGISTER|highlight_rc=%d|highlight_id=%llu|outline_rc=%d|outline_id=%llu",
      (int)hrc,
      (unsigned long long)hid,
      (int)orc,
      (unsigned long long)oid);
  log_line(buf);

  out_desc->api_version = 0x00020002u;
  out_desc->struct_size = (uint32_t)sizeof(gridlock_plugin_descriptor_t);
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = "org.gridlock.e2e_foo_lang_v22";
  out_desc->plugin_name_utf8 = "E2E Foo Lang Provider v2.2";
  out_desc->plugin_version_utf8 = "2.2.0";
  out_desc->description_utf8 = "Synthetic .foo ABI v2.2 highlight/injection/fold/outline probe";
  out_desc->shutdown = on_shutdown;
  return GRIDLOCK_OK;
}}
"""
    src_path = dst / "e2e_foo_lang_v22.c"
    src_path.write_text(src, encoding="utf-8")
    return src_path
