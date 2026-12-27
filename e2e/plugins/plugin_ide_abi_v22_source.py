"""Pure-C99 ABI v2.2 `plugin_ide_api.h` 7-hook probe source generator for
e2e/plugins/test_gui_plugin_ide_abi_v22.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.plugins.c99_abi_probe_source import _c_escape  # noqa: E402


IDE_HOOK_PAIRS: tuple[tuple[str, str], ...] = (
    ("register_build_provider", "unregister_build_provider"),
    ("register_refactor_provider", "unregister_refactor_provider"),
    ("register_lsp_server_profile", "unregister_lsp_server_profile"),
    ("register_formatter", "unregister_formatter"),
    ("register_file_icon", "unregister_file_icon"),
    ("register_language_metadata", "unregister_language_metadata"),
    ("register_diagnostic_parser", "unregister_diagnostic_parser"),
)


def write_ide_abi_v22_probe_source(
    out_dir: str | Path,
    log_path: str | Path,
) -> Path:
    """Write a pure-C99 ABI v2.2 plugin exercising all 7 `gridlock_ide_api_t`
    hook pairs and clean pre-`dlclose` teardown.

    Args:
        out_dir: Directory where the `.c` file is written.
        log_path: File path where hook, callback, and teardown markers append.

    Returns:
        Path to the generated C99 source file.
    """
    dst = Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    esc_log = _c_escape(str(Path(log_path).resolve()))
    src = f"""/* Pure-C99 ABI v2.2 plugin_ide_api.h 7-hook probe plugin. */
#include "gridlock/plugin_api.h"

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char* const kLogPath = "{esc_log}";
static int g_build_ctx = 1;
static int g_refactor_ctx = 2;
static int g_formatter_ctx = 3;
static int g_diag_ctx = 4;

typedef struct IdeProbeState_s {{
  uint64_t build_h;
  uint64_t refactor_h;
  uint64_t lsp_h;
  uint64_t formatter_h;
  uint64_t icon_h;
  uint64_t meta_h;
  uint64_t diag_h;
}} IdeProbeState;

static void log_line(const char* line) {{
  FILE* f = fopen(kLogPath, "a");
  if (!f) return;
  fputs(line, f);
  fputc('\\n', f);
  fclose(f);
}}

static void GRIDLOCK_CALL destroy_build(void* user_data) {{
  (void)user_data;
  log_line("DESTROY|build|ok=1");
}}

static void GRIDLOCK_CALL destroy_refactor(void* user_data) {{
  (void)user_data;
  log_line("DESTROY|refactor|ok=1");
}}

static void GRIDLOCK_CALL destroy_formatter(void* user_data) {{
  (void)user_data;
  log_line("DESTROY|formatter|ok=1");
}}

static void GRIDLOCK_CALL destroy_diag_parser(void* user_data) {{
  (void)user_data;
  log_line("DESTROY|diag_parser|ok=1");
}}

/* Hook 1: Build provider ("Barfile" -> argv-only echo emitting custom diag). */
static GridLockStatus GRIDLOCK_CALL bar_build_detect(
    void* user_data,
    const char* dir_utf8,
    void* snapshot_ctx,
    const gridlock_build_fs_ops_t* fs_ops,
    gridlock_build_detect_result_t* out_result) {{
  bool has_manifest = false;
  (void)user_data;
  if (!dir_utf8 || !fs_ops || !fs_ops->dir_has_file || !out_result) {{
    return GRIDLOCK_ERR_INVALID_ARG;
  }}
  has_manifest = fs_ops->dir_has_file(snapshot_ctx, dir_utf8, "Barfile");
  out_result->matched = has_manifest;
  out_result->is_fallback = false;
  out_result->manifest_name_utf8 = has_manifest ? "Barfile" : NULL;
  if (has_manifest) {{
    log_line("CALLBACK|build_detect|matched=1");
  }}
  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL bar_build_emit_steps(
    void* user_data,
    uint32_t action_kind,
    const gridlock_build_ctx_snapshot_t* ctx,
    const gridlock_build_cmd_sink_t* cmd_sink) {{
  static const char* const kArgs[1] = {{
      "demo.bar:4:3: barerror[B01]: synthetic plugin diag",
  }};
  gridlock_build_cmd_t cmd;
  char buf[128];
  (void)user_data;
  if (!ctx || !cmd_sink || !cmd_sink->emit_command) return GRIDLOCK_ERR_INVALID_ARG;
  snprintf(buf, sizeof(buf), "CALLBACK|build_emit|action=%u", (unsigned)action_kind);
  log_line(buf);
  memset(&cmd, 0, sizeof(cmd));
  cmd.struct_size = (uint32_t)sizeof(cmd);
  cmd.program_utf8 = "echo";
  cmd.args_utf8 = kArgs;
  cmd.arg_count = 1u;
  cmd.working_dir_utf8 = ctx->project_root_utf8 ? ctx->project_root_utf8 : ctx->workspace_root_utf8;
  cmd.display_label_utf8 = "BarBuild synthetic diag emit";
  return cmd_sink->emit_command(cmd_sink->sink_ctx, &cmd);
}}

/* Hook 2: Refactor provider ("BarLang: Insert Banner"). */
static GridLockStatus GRIDLOCK_CALL bar_refactor_check(
    void* user_data,
    const char* action_id_utf8,
    const gridlock_refactor_ctx_snapshot_t* ctx,
    uint32_t* out_availability,
    const gridlock_utf8_sink_t* out_reason_sink) {{
  (void)user_data;
  (void)out_reason_sink;
  if (!action_id_utf8 || !ctx || !out_availability) return GRIDLOCK_ERR_INVALID_ARG;
  if (ctx->read_only) {{
    *out_availability = GRIDLOCK_REFACTOR_AVAIL_READ_ONLY;
    return GRIDLOCK_OK;
  }}
  if (strcmp(action_id_utf8, "bar.insert_banner") == 0) {{
    *out_availability = GRIDLOCK_REFACTOR_AVAIL_AVAILABLE;
    return GRIDLOCK_OK;
  }}
  *out_availability = GRIDLOCK_REFACTOR_AVAIL_UNSUPPORTED;
  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL bar_refactor_plan(
    void* user_data,
    const char* action_id_utf8,
    const gridlock_refactor_ctx_snapshot_t* ctx,
    const gridlock_refactor_args_snapshot_t* args,
    const volatile bool* cancel_flag,
    const gridlock_refactor_plan_sink_t* plan_sink) {{
  static const char kBanner[] = "## BAR_REFACTOR_BANNER\\n";
  (void)user_data;
  (void)action_id_utf8;
  (void)args;
  (void)cancel_flag;
  if (!ctx || !plan_sink || !plan_sink->add_text_edit) return GRIDLOCK_ERR_INVALID_ARG;
  log_line("CALLBACK|refactor_plan|ok=1");
  if (plan_sink->set_metadata) {{
    (void)plan_sink->set_metadata(
        plan_sink->sink_ctx,
        "BarLang: Insert Banner",
        "Prepend synthetic banner line",
        false);
  }}
  return plan_sink->add_text_edit(
      plan_sink->sink_ctx,
      ctx->file_path_utf8,
      0u,
      0u,
      kBanner,
      sizeof(kBanner) - 1u);
}}

/* Hook 4: In-process code formatter (replaces UNFORMATTED_BAR_LINE -> FORMATTED_BAR_OK). */
static GridLockStatus GRIDLOCK_CALL bar_format_utf8(
    void* user_data,
    const char* file_path_utf8,
    const char* utf8_text,
    size_t byte_len,
    const char* workspace_root_utf8,
    const volatile bool* cancel_flag,
    const gridlock_utf8_sink_t* out_sink) {{
  static const char kOld[] = "UNFORMATTED_BAR_LINE";
  static const char kNew[] = "FORMATTED_BAR_OK";
  const char* hit;
  char* out_buf;
  size_t prefix_len;
  size_t suffix_len;
  size_t new_len;
  GridLockStatus rc;

  (void)user_data;
  (void)file_path_utf8;
  (void)workspace_root_utf8;
  (void)cancel_flag;
  if (!utf8_text || !out_sink || !out_sink->set_utf8) return GRIDLOCK_ERR_INVALID_ARG;
  log_line("CALLBACK|formatter|ok=1");

  hit = strstr(utf8_text, kOld);
  if (!hit) {{
    return out_sink->set_utf8(out_sink->sink_ctx, utf8_text, byte_len);
  }}
  prefix_len = (size_t)(hit - utf8_text);
  suffix_len = byte_len - prefix_len - (sizeof(kOld) - 1u);
  new_len = prefix_len + (sizeof(kNew) - 1u) + suffix_len;
  out_buf = (char*)malloc(new_len + 1u);
  if (!out_buf) return GRIDLOCK_ERR_BUFFER_TOO_SMALL;
  memcpy(out_buf, utf8_text, prefix_len);
  memcpy(out_buf + prefix_len, kNew, sizeof(kNew) - 1u);
  memcpy(out_buf + prefix_len + (sizeof(kNew) - 1u), hit + (sizeof(kOld) - 1u), suffix_len);
  out_buf[new_len] = '\\0';
  rc = out_sink->set_utf8(out_sink->sink_ctx, out_buf, new_len);
  free(out_buf);
  return rc;
}}

/* Hook 7: Diagnostic parser matching "demo.bar:4:3: barerror[B01]: synthetic plugin diag". */
static GridLockStatus GRIDLOCK_CALL bar_parse_diag_line(
    void* user_data,
    const char* line_utf8,
    size_t byte_len,
    const char* working_dir_utf8,
    const gridlock_diag_parse_sink_t* diag_sink,
    bool* out_matched) {{
  gridlock_parsed_diagnostic_t diag;
  (void)user_data;
  (void)byte_len;
  (void)working_dir_utf8;
  if (!line_utf8 || !diag_sink || !diag_sink->emit_diagnostic || !out_matched) {{
    return GRIDLOCK_ERR_INVALID_ARG;
  }}
  *out_matched = false;
  if (!strstr(line_utf8, "barerror[B01]:")) {{
    return GRIDLOCK_OK;
  }}
  log_line("CALLBACK|diag_parse|matched=1");
  memset(&diag, 0, sizeof(diag));
  diag.struct_size = (uint32_t)sizeof(diag);
  diag.severity = GRIDLOCK_DIAG_PARSER_ERROR;
  diag.line = 4;
  diag.col = 3;
  diag.file_path_utf8 = "demo.bar";
  diag.code_utf8 = "B01";
  diag.message_utf8 = "synthetic plugin diag";
  *out_matched = true;
  return diag_sink->emit_diagnostic(diag_sink->sink_ctx, &diag);
}}

static void GRIDLOCK_CALL ide_probe_shutdown(
    void* plugin_ctx,
    const gridlock_host_api_t* host) {{
  IdeProbeState* st = (IdeProbeState*)plugin_ctx;
  log_line("SHUTDOWN|ok=1");
  if (st && host && host->ide) {{
    if (st->diag_h && host->ide->unregister_diagnostic_parser) {{
      (void)host->ide->unregister_diagnostic_parser(host->host_ctx, st->diag_h);
    }}
    if (st->meta_h && host->ide->unregister_language_metadata) {{
      (void)host->ide->unregister_language_metadata(host->host_ctx, st->meta_h);
    }}
    if (st->icon_h && host->ide->unregister_file_icon) {{
      (void)host->ide->unregister_file_icon(host->host_ctx, st->icon_h);
    }}
    if (st->formatter_h && host->ide->unregister_formatter) {{
      (void)host->ide->unregister_formatter(host->host_ctx, st->formatter_h);
    }}
    if (st->lsp_h && host->ide->unregister_lsp_server_profile) {{
      (void)host->ide->unregister_lsp_server_profile(host->host_ctx, st->lsp_h);
    }}
    if (st->refactor_h && host->ide->unregister_refactor_provider) {{
      (void)host->ide->unregister_refactor_provider(host->host_ctx, st->refactor_h);
    }}
    if (st->build_h && host->ide->unregister_build_provider) {{
      (void)host->ide->unregister_build_provider(host->host_ctx, st->build_h);
    }}
  }}
  free(st);
}}

GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {{
  static const char* const kBarExts[1] = {{"bar"}};
  static const char* const kBarDotExts[1] = {{".bar"}};
  static const char* const kBarManifests[1] = {{"Barfile"}};
  static const char* const kBarIgnored[1] = {{"bar-out"}};
  static const char* const kBarLspArgs[1] = {{"--stdio"}};
  static const gridlock_bracket_pair_t kBarBrackets[2] = {{{{"{{", "}}"}}, {{"(", ")"}}}};
  IdeProbeState* st;
  char buf[200];
  GridLockStatus rc;

  if (!host || !out_desc) return GRIDLOCK_ERR_INVALID_ARG;
  if (GRIDLOCK_API_VERSION_MAJOR(host->api_version) != 2u ||
      GRIDLOCK_API_VERSION_MINOR(host->api_version) < 2u ||
      host->struct_size < (uint32_t)(offsetof(gridlock_host_api_t, ide) + sizeof(host->ide)) ||
      !host->ide ||
      host->ide->struct_size < (uint32_t)sizeof(gridlock_ide_api_t)) {{
    return GRIDLOCK_ERR_ABI_MISMATCH;
  }}

  st = (IdeProbeState*)calloc(1u, sizeof(IdeProbeState));
  if (!st) return GRIDLOCK_ERR_BUFFER_TOO_SMALL;

  snprintf(
      buf, sizeof(buf),
      "INIT|host_abi=0x%08x|reported_abi=0x%08x",
      (unsigned)host->api_version, 0x00020002u);
  log_line(buf);

  /* 1. register_build_provider */
  {{
    gridlock_build_provider_desc_t bp;
    memset(&bp, 0, sizeof(bp));
    bp.struct_size = (uint32_t)sizeof(bp);
    bp.precedence = 75;
    bp.requires_workspace_trust = true;
    bp.supports_reconfigure = false;
    bp.is_project_build_system = true;
    bp.provider_id_utf8 = "barbuild";
    bp.display_name_utf8 = "BarBuild";
    bp.manifest_markers_utf8 = kBarManifests;
    bp.manifest_marker_count = 1u;
    bp.ignored_build_dirs_utf8 = kBarIgnored;
    bp.ignored_build_dir_count = 1u;
    bp.user_data = &g_build_ctx;
    bp.detect = bar_build_detect;
    bp.emit_steps = bar_build_emit_steps;
    bp.destroy_user_data = destroy_build;
    rc = host->ide->register_build_provider(host->host_ctx, &bp, &st->build_h);
    snprintf(buf, sizeof(buf), "HOOK|build|rc=%d|handle=%llu", (int)rc, (unsigned long long)st->build_h);
    log_line(buf);
  }}

  /* 2. register_refactor_provider */
  {{
    gridlock_refactor_action_desc_t act;
    gridlock_refactor_provider_desc_t rp;
    memset(&act, 0, sizeof(act));
    act.struct_size = (uint32_t)sizeof(act);
    act.action_id_utf8 = "bar.insert_banner";
    act.title_utf8 = "BarLang: Insert Banner";
    act.category_utf8 = "BarLang";
    act.canonical_intent_utf8 = "bar.insert_banner";
    act.requires_preview = false;
    act.supports_multi_file = false;
    act.input_spec.struct_size = (uint32_t)sizeof(act.input_spec);
    act.input_spec.kind = GRIDLOCK_REFACTOR_INPUT_NONE;

    memset(&rp, 0, sizeof(rp));
    rp.struct_size = (uint32_t)sizeof(rp);
    rp.priority = 60;
    rp.provider_id_utf8 = "bar-refactor";
    rp.language_id_utf8 = "bar";
    rp.extensions_utf8 = kBarExts;
    rp.extension_count = 1u;
    rp.actions = &act;
    rp.action_count = 1u;
    rp.user_data = &g_refactor_ctx;
    rp.check_availability = bar_refactor_check;
    rp.plan_action = bar_refactor_plan;
    rp.destroy_user_data = destroy_refactor;
    rc = host->ide->register_refactor_provider(host->host_ctx, &rp, &st->refactor_h);
    snprintf(buf, sizeof(buf), "HOOK|refactor|rc=%d|handle=%llu", (int)rc, (unsigned long long)st->refactor_h);
    log_line(buf);
  }}

  /* 3. register_lsp_server_profile */
  {{
    const char* init_json = "{{\\"barStrict\\":true}}";
    gridlock_lsp_server_profile_desc_t lsp;
    memset(&lsp, 0, sizeof(lsp));
    lsp.struct_size = (uint32_t)sizeof(lsp);
    lsp.capability_flags = GRIDLOCK_LSP_CAP_HOVER | GRIDLOCK_LSP_CAP_FORMATTING;
    lsp.requires_workspace_trust = true;
    lsp.server_id_utf8 = "bar-lsp";
    lsp.language_id_utf8 = "bar";
    lsp.extensions_utf8 = kBarExts;
    lsp.extension_count = 1u;
    lsp.root_markers_utf8 = kBarManifests;
    lsp.root_marker_count = 1u;
    lsp.executable_utf8 = "bar-lsp-nonexistent";
    lsp.default_args_utf8 = kBarLspArgs;
    lsp.default_arg_count = 1u;
    lsp.init_options_json_utf8 = init_json;
    lsp.init_options_json_len = strlen(init_json);
    rc = host->ide->register_lsp_server_profile(host->host_ctx, &lsp, &st->lsp_h);
    snprintf(buf, sizeof(buf), "HOOK|lsp|rc=%d|handle=%llu", (int)rc, (unsigned long long)st->lsp_h);
    log_line(buf);
  }}

  /* 4. register_formatter */
  {{
    gridlock_formatter_desc_t fmt;
    memset(&fmt, 0, sizeof(fmt));
    fmt.struct_size = (uint32_t)sizeof(fmt);
    fmt.priority = 60;
    fmt.mode = GRIDLOCK_FORMATTER_MODE_IN_PROCESS;
    fmt.timeout_ms = 2000u;
    fmt.formatter_id_utf8 = "bar-fmt";
    fmt.language_id_utf8 = "bar";
    fmt.extensions_utf8 = kBarExts;
    fmt.extension_count = 1u;
    fmt.user_data = &g_formatter_ctx;
    fmt.format_utf8 = bar_format_utf8;
    fmt.destroy_user_data = destroy_formatter;
    rc = host->ide->register_formatter(host->host_ctx, &fmt, &st->formatter_h);
    snprintf(buf, sizeof(buf), "HOOK|formatter|rc=%d|handle=%llu", (int)rc, (unsigned long long)st->formatter_h);
    log_line(buf);
  }}

  /* 5. register_file_icon */
  {{
    gridlock_file_icon_desc_t ic;
    memset(&ic, 0, sizeof(ic));
    ic.struct_size = (uint32_t)sizeof(ic);
    ic.priority = 60;
    ic.payload_kind = GRIDLOCK_FILE_ICON_BADGE;
    ic.case_sensitive = false;
    ic.icon_id_utf8 = "bar-lang-icon";
    ic.exact_filenames_utf8 = kBarManifests;
    ic.exact_filename_count = 1u;
    ic.extensions_utf8 = kBarDotExts;
    ic.extension_count = 1u;
    ic.badge_text_utf8 = "BAR";
    ic.badge_bg_role = GRIDLOCK_ICON_COLOR_ACCENT;
    ic.badge_fg_role = GRIDLOCK_ICON_COLOR_INVERSE_TEXT;
    rc = host->ide->register_file_icon(host->host_ctx, &ic, &st->icon_h);
    snprintf(buf, sizeof(buf), "HOOK|file_icon|rc=%d|handle=%llu", (int)rc, (unsigned long long)st->icon_h);
    log_line(buf);
  }}

  /* 6. register_language_metadata */
  {{
    gridlock_lang_metadata_desc_t meta;
    memset(&meta, 0, sizeof(meta));
    meta.struct_size = (uint32_t)sizeof(meta);
    meta.tab_width_hint = 2u;
    meta.use_spaces_hint = GRIDLOCK_LANG_USE_SPACES_SPACES;
    meta.language_id_utf8 = "bar";
    meta.display_name_utf8 = "BarLang";
    meta.extensions_utf8 = kBarDotExts;
    meta.extension_count = 1u;
    meta.exact_filenames_utf8 = kBarManifests;
    meta.exact_filename_count = 1u;
    meta.line_comment_prefix_utf8 = "##";
    meta.block_comment_start_utf8 = "/*";
    meta.block_comment_end_utf8 = "*/";
    meta.bracket_pairs = kBarBrackets;
    meta.bracket_pair_count = 2u;
    rc = host->ide->register_language_metadata(host->host_ctx, &meta, &st->meta_h);
    snprintf(buf, sizeof(buf), "HOOK|lang_metadata|rc=%d|handle=%llu", (int)rc, (unsigned long long)st->meta_h);
    log_line(buf);
  }}

  /* 7. register_diagnostic_parser */
  {{
    gridlock_diag_parser_desc_t dp;
    memset(&dp, 0, sizeof(dp));
    dp.struct_size = (uint32_t)sizeof(dp);
    dp.priority = 60;
    dp.parser_id_utf8 = "bar-diag";
    dp.language_id_utf8 = "bar";
    dp.build_provider_id_utf8 = "barbuild";
    dp.user_data = &g_diag_ctx;
    dp.parse_line = bar_parse_diag_line;
    dp.destroy_user_data = destroy_diag_parser;
    rc = host->ide->register_diagnostic_parser(host->host_ctx, &dp, &st->diag_h);
    snprintf(buf, sizeof(buf), "HOOK|diag_parser|rc=%d|handle=%llu", (int)rc, (unsigned long long)st->diag_h);
    log_line(buf);
  }}

  out_desc->api_version = 0x00020002u;
  out_desc->struct_size = (uint32_t)sizeof(gridlock_plugin_descriptor_t);
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = "org.gridlock.e2e_ide_v22_probe";
  out_desc->plugin_name_utf8 = "E2E IDE Provider ABI v2.2 Probe";
  out_desc->plugin_version_utf8 = "2.2.0";
  out_desc->description_utf8 = "Exercises all 7 gridlock_ide_api_t hook pairs and teardown";
  out_desc->plugin_ctx = st;
  out_desc->shutdown = ide_probe_shutdown;
  return GRIDLOCK_OK;
}}
"""
    src_path = dst / "e2e_ide_v22_probe.c"
    src_path.write_text(src, encoding="utf-8")
    return src_path
