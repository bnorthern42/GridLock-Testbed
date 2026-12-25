#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for pure-C99 Plugin ABI v2.1 host vtables, libsparse_matrix_viz.so, and C++23 PluginInstaller."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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
    is_enabled,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.test_gui_config_autoreload import (  # noqa: E402
    _read_status_bar_texts,
    atomic_write_text,
)
from e2e.test_gui_explorer_and_editor_safety import _read_active_editor_buffer  # noqa: E402
from e2e.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
)
from e2e.test_gui_plugin_abi_and_lockfile import (  # noqa: E402
    _click_dialog_button,
    _collect_plugins_table_texts,
    _find_matching_so,
    _init_disposable_git_repo,
    _resolve_gridlock_root_from_bin,
    _select_preferences_plugins_page,
    run_verify_plugin_cli,
)
from e2e.test_gui_resolutions_and_ocr import _find_x11_window_id  # noqa: E402
from e2e.test_gui_search_everywhere import _open_toolbar_search_everywhere  # noqa: E402
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
)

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


def _c_escape(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace('"', '\\"')


def find_sparse_matrix_viz_so(gridlock_root: str | Path | None = None) -> Path | None:
    """Locate built libsparse_matrix_viz.so under sibling Gridlock bazel-bin / build-cmake / build."""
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


def write_c99_abi_v21_probe_source(tmp_dir: str | Path, log_path: str | Path) -> Path:
    """Generate a strict pure-C99 (-std=c99 -Wall -Wextra -Werror) ABI v2.1 host-vtable & lifecycle probe plugin."""
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    esc_log = _c_escape(str(Path(log_path).resolve()))
    esc_diag_file = _c_escape(str((out_dir / "probe_diag_target.c").resolve()))

    src = f"""/* Pure-C99 ABI v2.1 (0x00020001u) host-vtable and lifecycle probe plugin. */
#include "gridlock/plugin_api.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define PROBE_LOG_PATH "{esc_log}"
#define PROBE_DIAG_FILE "{esc_diag_file}"

typedef struct ProbeState {{
  const gridlock_host_api_t* host;
  gridlock_buf_id_t buf_id;
  uint32_t ns_id;
  gridlock_panel_id_t table_panel_id;
  gridlock_panel_id_t canvas_panel_id;
  uint64_t ac_theme_id;
  uint64_t ac_stop_id;
  int32_t veto_second_ran;
}} ProbeState;

static void probe_log_line(const char* line) {{
  FILE* f = fopen(PROBE_LOG_PATH, "a");
  if (f != NULL) {{
    (void)fputs(line, f);
    (void)fputc('\\n', f);
    (void)fflush(f);
    (void)fclose(f);
  }}
}}

static void GRIDLOCK_CALL on_deferred_timer(void* user_data) {{
  (void)user_data;
  probe_log_line("VTABLE|core_defer|fired=1");
}}

static GridLockStatus GRIDLOCK_CALL probe_cmd_handler(
    void* plugin_ctx,
    const char* command_id_utf8,
    const char* args_utf8) {{
  char line[256];
  (void)plugin_ctx;
  (void)snprintf(line, sizeof(line), "CMD_INVOKED|id=%s|args=%s",
                 command_id_utf8 != NULL ? command_id_utf8 : "",
                 args_utf8 != NULL ? args_utf8 : "");
  probe_log_line(line);
  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL probe_autocmd_cb(
    void* plugin_ctx,
    const gridlock_autocmd_event_t* event) {{
  char line[256];
  (void)plugin_ctx;
  if (event == NULL) return GRIDLOCK_OK;
  (void)snprintf(line, sizeof(line), "AUTOCMD_FIRED|kind=%d|theme=%s",
                 (int)event->event_kind,
                 event->theme_id_utf8 != NULL ? event->theme_id_utf8 : "");
  probe_log_line(line);
  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL probe_vis_format(
    void* plugin_ctx,
    const gridlock_host_api_t* host,
    const gridlock_visualizer_input_t* input,
    gridlock_visualizer_output_t* output) {{
  (void)plugin_ctx;
  (void)host;
  (void)input;
  if (output != NULL && output->set_summary != NULL) {{
    (void)output->set_summary(output->writer_ctx, "c99_probe_vis");
  }}
  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL probe_launch_hook(
    void* plugin_ctx,
    const gridlock_host_api_t* host,
    gridlock_launch_mutation_ctx_t* launch_ctx) {{
  char line[320];
  (void)plugin_ctx;
  (void)host;
  if (launch_ctx != NULL) {{
    if (launch_ctx->set_env != NULL) {{
      (void)launch_ctx->set_env(launch_ctx->writer_ctx, "GRIDLOCK_C99_V21_HOOK", "applied", 1);
    }}
    (void)snprintf(line, sizeof(line), "LAUNCH_HOOK_FIRED|ranks=%d|target=%s",
                   (int)launch_ctx->rank_count,
                   launch_ctx->target_path_utf8 != NULL ? launch_ctx->target_path_utf8 : "");
    probe_log_line(line);
  }}
  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL probe_mcp_tool(
    const char* args_json,
    char* out_json_buf,
    size_t out_json_buf_cap,
    size_t* out_written_len,
    void* user_data) {{
  const char* payload = "{{\\"ok\\":true,\\"source\\":\\"c99_abi_v21\\"}}";
  const size_t n = strlen(payload);
  (void)args_json;
  (void)user_data;
  if (out_written_len != NULL) *out_written_len = n;
  if (out_json_buf == NULL || out_json_buf_cap < n + 1u) {{
    return GRIDLOCK_ERR_BUFFER_TOO_SMALL;
  }}
  (void)memcpy(out_json_buf, payload, n + 1u);
  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL probe_mcp_resource(
    char* out_buf,
    size_t out_buf_cap,
    size_t* out_written_len,
    void* user_data) {{
  const char* payload = "{{\\"abi\\":\\"2.1\\"}}";
  const size_t n = strlen(payload);
  (void)user_data;
  if (out_written_len != NULL) *out_written_len = n;
  if (out_buf == NULL || out_buf_cap < n + 1u) {{
    return GRIDLOCK_ERR_BUFFER_TOO_SMALL;
  }}
  (void)memcpy(out_buf, payload, n + 1u);
  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL probe_on_session_start(
    void* plugin_ctx,
    const gridlock_host_api_t* host,
    int32_t rank_count) {{
  char line[128];
  (void)plugin_ctx;
  (void)host;
  (void)snprintf(line, sizeof(line), "LIFECYCLE|on_session_start|ranks=%d", (int)rank_count);
  probe_log_line(line);
  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL probe_on_rank_stopped(
    void* plugin_ctx,
    const gridlock_host_api_t* host,
    const GridLockStopInfo* stop_info) {{
  char line[256];
  int32_t rank = (stop_info != NULL) ? stop_info->rank : 0;
  int32_t stop_line = (stop_info != NULL) ? stop_info->line : 0;
  const char* fn = (stop_info != NULL && stop_info->function_utf8 != NULL) ? stop_info->function_utf8 : "";
  (void)plugin_ctx;
  (void)snprintf(line, sizeof(line), "LIFECYCLE|on_rank_stopped|rank=%d|line=%d|func=%s",
                 (int)rank, (int)stop_line, fn);
  probe_log_line(line);
  if (host != NULL && host->dbg != NULL && host->dbg->focus_rank != NULL) {{
    GridLockStatus frc = host->dbg->focus_rank(host->host_ctx, rank, 0);
    (void)snprintf(line, sizeof(line), "VTABLE|dbg_v21_focus_rank|rc=%d", (int)frc);
    probe_log_line(line);
  }}
  return GRIDLOCK_OK;
}}

static GridLockStatus GRIDLOCK_CALL probe_on_session_end(
    void* plugin_ctx,
    const gridlock_host_api_t* host) {{
  (void)plugin_ctx;
  (void)host;
  probe_log_line("LIFECYCLE|on_session_end");
  return GRIDLOCK_OK;
}}

static void GRIDLOCK_CALL probe_on_theme_changed(
    void* plugin_ctx,
    const GridLockThemeInfo* theme) {{
  char line[256];
  (void)plugin_ctx;
  (void)snprintf(line, sizeof(line), "LIFECYCLE|on_theme_changed|theme=%s|dark=%d",
                 (theme != NULL) ? theme->theme_id_utf8 : "",
                 (theme != NULL) ? (int)theme->is_dark : 0);
  probe_log_line(line);
}}

static void GRIDLOCK_CALL probe_shutdown(
    void* plugin_ctx,
    const gridlock_host_api_t* host) {{
  ProbeState* st = (ProbeState*)plugin_ctx;
  probe_log_line("LIFECYCLE|shutdown");
  if (host != NULL && host->dbg != NULL && host->dbg->unregister_launch_hook != NULL) {{
    (void)host->dbg->unregister_launch_hook(host->host_ctx, "e2e.c99.launch_hook");
  }}
  if (st != NULL && host != NULL && host->core != NULL && host->core->free_bytes != NULL) {{
    host->core->free_bytes(host->host_ctx, st);
  }}
}}

GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {{
  ProbeState* st = NULL;
  char line[512];
  char dir_buf[256];
  size_t out_len = 0u;
  bool trusted = false;
  GridLockStatus rc_cfg = GRIDLOCK_ERR_UNSUPPORTED;
  GridLockStatus rc_data = GRIDLOCK_ERR_UNSUPPORTED;
  GridLockStatus rc_ws = GRIDLOCK_ERR_UNSUPPORTED;
  GridLockStatus rc_trust = GRIDLOCK_ERR_UNSUPPORTED;
  GridLockStatus rc_defer = GRIDLOCK_ERR_UNSUPPORTED;

  if (host == NULL || out_desc == NULL) return GRIDLOCK_ERR_INVALID_ARG;
  if (GRIDLOCK_API_VERSION_MAJOR(host->api_version) != 2u ||
      GRIDLOCK_API_VERSION_MINOR(host->api_version) < 1u ||
      host->struct_size < (uint32_t)sizeof(gridlock_host_api_t)) {{
    return GRIDLOCK_ERR_ABI_MISMATCH;
  }}
  if (host->core == NULL || host->buf == NULL || host->keymap == NULL ||
      host->autocmd == NULL || host->dbg == NULL || host->ui == NULL ||
      host->marks_regs == NULL || host->diag == NULL || host->mcp == NULL) {{
    return GRIDLOCK_ERR_ABI_MISMATCH;
  }}

  (void)snprintf(line, sizeof(line), "INIT|api_version=0x%08x", (unsigned)host->api_version);
  probe_log_line(line);

  /* 1. core vtable */
  st = (ProbeState*)host->core->alloc_bytes(host->host_ctx, sizeof(ProbeState));
  if (st == NULL) return GRIDLOCK_ERR_MEMORY_READ_FAILED;
  (void)memset(st, 0, sizeof(*st));
  st->host = host;

  (void)host->core->log_message(host->host_ctx, GRIDLOCK_LOG_INFO, "c99_abi_v21_probe:init");
  rc_cfg = host->core->get_config_dir(host->host_ctx, dir_buf, sizeof(dir_buf), &out_len);
  rc_data = host->core->get_data_dir(host->host_ctx, dir_buf, sizeof(dir_buf), &out_len);
  rc_ws = host->core->get_workspace_root(host->host_ctx, dir_buf, sizeof(dir_buf), &out_len);
  rc_trust = host->core->is_workspace_trusted(host->host_ctx, &trusted);
  rc_defer = host->core->defer_fn(host->host_ctx, 50u, &on_deferred_timer, st);
  (void)snprintf(line, sizeof(line),
                 "VTABLE|core|ok=1|cfg_rc=%d|data_rc=%d|ws_rc=%d|trust_rc=%d|defer_rc=%d",
                 (int)rc_cfg, (int)rc_data, (int)rc_ws, (int)rc_trust, (int)rc_defer);
  probe_log_line(line);

  /* 2. buf vtable (+ F-023 0-based line & FOCUS_TAB checks) */
  {{
    const char* vlines[3] = {{"line one", "line two", "line three"}};
    uint32_t lcount = 0u;
    gridlock_buf_id_t active_id = GRIDLOCK_INVALID_BUF_ID;
    gridlock_buf_id_t found_id = GRIDLOCK_INVALID_BUF_ID;
    GridLockStatus rc_open = host->buf->open_virtual(
        host->host_ctx, "gridlock://e2e-c99-probe", "C99 ABI v2.1 Probe",
        GRIDLOCK_BUF_FLAG_SCRATCH, &st->buf_id);
    GridLockStatus rc_set = host->buf->set_lines(host->host_ctx, st->buf_id, 0, -1, vlines, 3u);
    GridLockStatus rc_cnt = host->buf->get_line_count(host->host_ctx, st->buf_id, &lcount);
    GridLockStatus rc_find = host->buf->find_buffer(host->host_ctx, "gridlock://e2e-c99-probe", &found_id);
    GridLockStatus rc_act = host->buf->get_active_buffer(host->host_ctx, &active_id);
    GridLockStatus rc_cur0 = host->buf->set_cursor(host->host_ctx, st->buf_id, 0u, 0u);
    GridLockStatus rc_cur1 = host->buf->set_cursor(host->host_ctx, st->buf_id, 1u, 0u);
    GridLockStatus rc_ns = host->buf->create_namespace(host->host_ctx, "e2e.c99.probe", &st->ns_id);
    gridlock_extmark_desc_t ext;
    uint32_t ext_id = 0u;
    GridLockStatus rc_ext = GRIDLOCK_ERR_UNSUPPORTED;
    gridlock_inlay_hint_desc_t hint;
    uint64_t inlay_id = 0u;

    (void)memset(&ext, 0, sizeof(ext));
    ext.struct_size = (uint32_t)sizeof(ext);
    ext.line = 1u;
    ext.col = 0u;
    ext.sign_text_utf8 = "C9";
    ext.sign_hl_token_utf8 = "accent";
    ext.virt_text_utf8 = "[C99 ABI v2.1]";
    ext.virt_text_hl_token_utf8 = "info";
    ext.virt_text_pos = GRIDLOCK_VIRT_TEXT_EOL;
    rc_ext = host->buf->set_extmark(host->host_ctx, st->buf_id, st->ns_id, &ext, &ext_id);

    (void)memset(&hint, 0, sizeof(hint));
    hint.struct_size = (uint32_t)sizeof(hint);
    hint.kind = GRIDLOCK_INLAY_HINT_TYPE;
    hint.line_one_based = 1u;
    hint.column_zero_based = 0u;
    hint.label_utf8 = ": abi_v21";
    inlay_id = host->buf->add_inlay_hint(host->host_ctx, st->buf_id, &hint);

    (void)snprintf(line, sizeof(line),
                   "VTABLE|buf|ok=1|open_rc=%d|set_rc=%d|cnt_rc=%d|lines=%u|find_rc=%d|ns_rc=%d|ext_rc=%d|inlay_id=%llu",
                   (int)rc_open, (int)rc_set, (int)rc_cnt, (unsigned)lcount,
                   (int)rc_find, (int)rc_ns, (int)rc_ext, (unsigned long long)inlay_id);
    probe_log_line(line);

    (void)snprintf(line, sizeof(line),
                   "F023_MISMATCH|buf_line_zero_rc=%d|buf_line_one_rc=%d|focus_tab_ignored=%d",
                   (int)rc_cur0, (int)rc_cur1,
                   (rc_act == GRIDLOCK_OK && active_id == st->buf_id) ? 1 : 0);
    probe_log_line(line);
  }}

  /* 3. keymap vtable */
  {{
    gridlock_command_desc_t cmd;
    gridlock_keymap_desc_t km;
    int32_t ed_mode = 0;
    bool vim_on = false;
    GridLockStatus rc_reg, rc_inv, rc_km, rc_grp, rc_mode, rc_vim;

    (void)memset(&cmd, 0, sizeof(cmd));
    cmd.struct_size = (uint32_t)sizeof(cmd);
    cmd.command_id_utf8 = "e2e.c99.probe_cmd";
    cmd.title_utf8 = "E2E C99 Probe Command";
    cmd.description_utf8 = "Exercises C99 ABI v2.1 keymap command invocation.";
    cmd.callback = &probe_cmd_handler;
    cmd.plugin_ctx = st;
    rc_reg = host->keymap->register_command(host->host_ctx, &cmd);
    rc_inv = host->keymap->invoke_command(host->host_ctx, "e2e.c99.probe_cmd", "ping");

    (void)memset(&km, 0, sizeof(km));
    km.struct_size = (uint32_t)sizeof(km);
    km.mode = GRIDLOCK_KEYMAP_MODE_NORMAL;
    km.lhs_utf8 = "<leader>ep";
    km.command_id_utf8 = "e2e.c99.probe_cmd";
    km.args_utf8 = "keymap";
    km.desc_utf8 = "E2E C99 Probe Keymap";
    rc_km = host->keymap->set_keymap(host->host_ctx, &km);
    rc_grp = host->keymap->register_chord_group(host->host_ctx, GRIDLOCK_KEYMAP_MODE_NORMAL, "<leader>e", "+E2E");
    rc_mode = host->keymap->get_editor_mode(host->host_ctx, &ed_mode);
    rc_vim = host->keymap->get_vim_mode(host->host_ctx, &vim_on);
    (void)snprintf(line, sizeof(line),
                   "VTABLE|keymap|ok=1|reg_rc=%d|inv_rc=%d|km_rc=%d|grp_rc=%d|mode_rc=%d|vim_rc=%d",
                   (int)rc_reg, (int)rc_inv, (int)rc_km, (int)rc_grp, (int)rc_mode, (int)rc_vim);
    probe_log_line(line);
  }}

  /* 4. autocmd vtable */
  {{
    gridlock_autocmd_desc_t ac;
    GridLockStatus rc_sub1, rc_sub2;

    (void)memset(&ac, 0, sizeof(ac));
    ac.struct_size = (uint32_t)sizeof(ac);
    ac.event_kind = GRIDLOCK_AUTOCMD_THEME_CHANGED;
    ac.pattern_utf8 = "*";
    ac.group_utf8 = "e2e_c99_probe";
    ac.callback = &probe_autocmd_cb;
    ac.plugin_ctx = st;
    ac.priority = 10;
    rc_sub1 = host->autocmd->subscribe(host->host_ctx, &ac, &st->ac_theme_id);

    ac.event_kind = GRIDLOCK_AUTOCMD_RANK_STOPPED;
    ac.priority = 20;
    rc_sub2 = host->autocmd->subscribe(host->host_ctx, &ac, &st->ac_stop_id);
    (void)snprintf(line, sizeof(line),
                   "VTABLE|autocmd|ok=1|sub_theme_rc=%d|sub_stop_rc=%d",
                   (int)rc_sub1, (int)rc_sub2);
    probe_log_line(line);
  }}

  /* 5. dbg vtable (+ F-019 5 nullptr slot audit + ABI v2.1 register_launch_hook) */
  {{
    int n_read = (host->dbg->read_memory == NULL) ? 1 : 0;
    int n_write = (host->dbg->write_memory == NULL) ? 1 : 0;
    int n_type = (host->dbg->query_type_info == NULL) ? 1 : 0;
    int n_range = (host->dbg->resolve_contiguous_range == NULL) ? 1 : 0;
    int n_varact = (host->dbg->register_variable_action == NULL) ? 1 : 0;
    int null_total = n_read + n_write + n_type + n_range + n_varact;
    int32_t act_rank = -1;
    int32_t rcount = -1;
    size_t qcount = 0u;
    GridLockStatus rc_ar, rc_rc, rc_coll, rc_mq, rc_ep, rc_tp, rc_vis1, rc_vis2, rc_lh;
    gridlock_type_visualizer_desc_t vis;
    gridlock_launch_hook_desc_t lh;

    (void)snprintf(line, sizeof(line),
                   "DBG_NULL_SLOTS|read_memory=%d|write_memory=%d|query_type_info=%d|resolve_contiguous_range=%d|register_variable_action=%d|null_count=%d",
                   n_read, n_write, n_type, n_range, n_varact, null_total);
    probe_log_line(line);

    rc_ar = host->dbg->active_rank(host->host_ctx, &act_rank);
    rc_rc = host->dbg->rank_count(host->host_ctx, &rcount);
    rc_coll = host->dbg->query_mpi_collectives(host->host_ctx, NULL, 0u, &qcount);
    rc_mq = host->dbg->query_mpi_queues(host->host_ctx, -1, NULL, 0u, &qcount);
    rc_ep = host->dbg->query_event_points(host->host_ctx, NULL, 0u, &qcount);
    rc_tp = host->dbg->query_timepoints(host->host_ctx, NULL, 0u, &qcount);

    (void)memset(&vis, 0, sizeof(vis));
    vis.struct_size = (uint32_t)sizeof(vis);
    vis.visualizer_id_utf8 = "e2e.c99.vis_low";
    vis.type_regex_utf8 = "E2eProbeMatrix";
    vis.priority = 10;
    vis.format_fn = &probe_vis_format;
    vis.plugin_ctx = st;
    rc_vis1 = host->dbg->register_type_visualizer(host->host_ctx, &vis);
    vis.visualizer_id_utf8 = "e2e.c99.vis_high";
    vis.priority = 50;
    rc_vis2 = host->dbg->register_type_visualizer(host->host_ctx, &vis);

    rc_lh = GRIDLOCK_ERR_UNSUPPORTED;
    if (host->dbg->register_launch_hook != NULL) {{
      (void)memset(&lh, 0, sizeof(lh));
      lh.struct_size = (uint32_t)sizeof(lh);
      lh.priority = 10;
      lh.hook_id_utf8 = "e2e.c99.launch_hook";
      lh.on_prepare_launch = &probe_launch_hook;
      lh.plugin_ctx = st;
      rc_lh = host->dbg->register_launch_hook(host->host_ctx, &lh);
    }}

    (void)snprintf(line, sizeof(line),
                   "VTABLE|dbg|ok=1|ar_rc=%d|rc_rc=%d|coll_rc=%d|mq_rc=%d|ep_rc=%d|tp_rc=%d|vis1_rc=%d|vis2_rc=%d|lhook_rc=%d",
                   (int)rc_ar, (int)rc_rc, (int)rc_coll, (int)rc_mq, (int)rc_ep, (int)rc_tp,
                   (int)rc_vis1, (int)rc_vis2, (int)rc_lh);
    probe_log_line(line);
  }}

  /* 6. ui vtable (table panel, canvas + draw + blit, status segment, toast, theme, ABI v2.1 profile) */
  {{
    const char* cols[2] = {{"Key", "Value"}};
    const char* cells[2] = {{"abi_version", "0x00020001"}};
    gridlock_panel_desc_t pdesc;
    gridlock_panel_row_t prow;
    gridlock_draw_cmd_t cmds[2];
    float grid_vals[4] = {{0.0f, 0.33f, 0.66f, 1.0f}};
    gridlock_status_segment_desc_t sseg;
    GridLockThemeInfo tinfo;
    gridlock_profile_span_t pspan;
    gridlock_profile_dataset_desc_t pds;
    gridlock_profile_artifact_desc_t part;
    GridLockStatus rc_tp, rc_tr, rc_cp, rc_cd, rc_cb, rc_st, rc_toast, rc_th, rc_ev, rc_pds, rc_part;

    (void)memset(&pdesc, 0, sizeof(pdesc));
    pdesc.struct_size = (uint32_t)sizeof(pdesc);
    pdesc.panel_key_utf8 = "e2e.c99.table";
    pdesc.title_utf8 = "C99 ABI Probe Table";
    pdesc.kind = GRIDLOCK_PANEL_TABLE;
    pdesc.dock_area = GRIDLOCK_PANEL_DOCK_BOTTOM;
    pdesc.column_headers_utf8 = cols;
    pdesc.column_count = 2u;
    rc_tp = host->ui->create_panel(host->host_ctx, &pdesc, &st->table_panel_id);

    (void)memset(&prow, 0, sizeof(prow));
    prow.struct_size = (uint32_t)sizeof(prow);
    prow.row_id_utf8 = "r0";
    prow.cells_utf8 = cells;
    prow.cell_count = 2u;
    prow.color_token_utf8 = "info";
    rc_tr = host->ui->update_panel_rows(host->host_ctx, st->table_panel_id, &prow, 1u);

    (void)memset(&pdesc, 0, sizeof(pdesc));
    pdesc.struct_size = (uint32_t)sizeof(pdesc);
    pdesc.panel_key_utf8 = "e2e.c99.canvas";
    pdesc.title_utf8 = "C99 ABI Probe Canvas";
    pdesc.kind = GRIDLOCK_PANEL_CANVAS;
    pdesc.dock_area = GRIDLOCK_PANEL_DOCK_BOTTOM;
    rc_cp = host->ui->create_panel(host->host_ctx, &pdesc, &st->canvas_panel_id);

    (void)memset(cmds, 0, sizeof(cmds));
    cmds[0].struct_size = (uint32_t)sizeof(gridlock_draw_cmd_t);
    cmds[0].op = GRIDLOCK_DRAW_CLEAR;
    cmds[0].rgba_fill = 0x101820FFu;
    cmds[1].struct_size = (uint32_t)sizeof(gridlock_draw_cmd_t);
    cmds[1].op = GRIDLOCK_DRAW_RECT;
    cmds[1].x = 4.0f;
    cmds[1].y = 4.0f;
    cmds[1].w = 32.0f;
    cmds[1].h = 16.0f;
    cmds[1].rgba_fill = 0x22AA88FFu;
    rc_cd = host->ui->canvas_submit_commands(host->host_ctx, st->canvas_panel_id, cmds, 2u);
    rc_cb = host->ui->canvas_blit_scalar_grid(
        host->host_ctx, st->canvas_panel_id, grid_vals, 2u, 2u, 0.0f, 1.0f, GRIDLOCK_CMAP_VIRIDIS);

    (void)memset(&sseg, 0, sizeof(sseg));
    sseg.struct_size = (uint32_t)sizeof(sseg);
    sseg.priority = 10;
    sseg.segment_id_utf8 = "e2e.c99.status";
    sseg.text_utf8 = "C99-ABI-2.1";
    sseg.tooltip_utf8 = "C99 ABI v2.1 probe active";
    sseg.color_token_utf8 = "accent";
    rc_st = host->ui->set_status_segment(host->host_ctx, &sseg);

    rc_toast = host->ui->show_toast(host->host_ctx, GRIDLOCK_DIALOG_INFO, "C99 ABI v2.1", "Probe active", 2000);
    (void)memset(&tinfo, 0, sizeof(tinfo));
    tinfo.struct_size = (uint32_t)sizeof(tinfo);
    rc_th = host->ui->get_theme_info(host->host_ctx, &tinfo);
    rc_ev = host->ui->emit_structured_event(host->host_ctx, "e2e.c99.probe", "{{\\"abi\\":\\"2.1\\"}}");

    rc_pds = GRIDLOCK_ERR_UNSUPPORTED;
    if (host->ui->publish_profile_dataset != NULL) {{
      (void)memset(&pspan, 0, sizeof(pspan));
      pspan.struct_size = (uint32_t)sizeof(pspan);
      pspan.depth = 0;
      pspan.rank = 0;
      pspan.line = 1;
      pspan.path_utf8 = "main/c99_probe_region";
      pspan.name_utf8 = "c99_probe_region";
      pspan.inclusive_ms = 12.5;
      pspan.exclusive_ms = 12.5;
      pspan.call_count = 1u;

      (void)memset(&pds, 0, sizeof(pds));
      pds.struct_size = (uint32_t)sizeof(pds);
      pds.provider_id_utf8 = "e2e_c99_probe";
      pds.label_utf8 = "C99 ABI v2.1 Synthetic Profile";
      pds.metric_unit_utf8 = "ms";
      pds.total_duration_ms = 12.5;
      pds.spans = &pspan;
      pds.span_count = 1u;
      rc_pds = host->ui->publish_profile_dataset(host->host_ctx, &pds);
    }}

    rc_part = GRIDLOCK_ERR_UNSUPPORTED;
    if (host->ui->publish_profile_artifact != NULL) {{
      (void)memset(&part, 0, sizeof(part));
      part.struct_size = (uint32_t)sizeof(part);
      part.provider_id_utf8 = "e2e_c99_probe";
      part.format_utf8 = "json";
      part.artifact_path_utf8 = PROBE_LOG_PATH;
      part.label_utf8 = "C99 Probe Log";
      rc_part = host->ui->publish_profile_artifact(host->host_ctx, &part);
    }}

    (void)snprintf(line, sizeof(line),
                   "VTABLE|ui|ok=1|table_rc=%d|rows_rc=%d|canvas_rc=%d|draw_rc=%d|blit_rc=%d|status_rc=%d|toast_rc=%d|theme_rc=%d|ev_rc=%d|prof_ds_rc=%d|prof_art_rc=%d",
                   (int)rc_tp, (int)rc_tr, (int)rc_cp, (int)rc_cd, (int)rc_cb,
                   (int)rc_st, (int)rc_toast, (int)rc_th, (int)rc_ev, (int)rc_pds, (int)rc_part);
    probe_log_line(line);
  }}

  /* 7. marks_regs vtable */
  {{
    gridlock_mark_info_t mi;
    char reg_buf[128];
    size_t reg_len = 0u;
    GridLockStatus rc_sm, rc_gm, rc_dm, rc_sr, rc_gr;

    rc_sm = host->marks_regs->set_mark(host->host_ctx, 'A', st->buf_id, 1u, 0u);
    (void)memset(&mi, 0, sizeof(mi));
    mi.struct_size = (uint32_t)sizeof(mi);
    rc_gm = host->marks_regs->get_mark(host->host_ctx, 'A', &mi);
    rc_dm = host->marks_regs->del_mark(host->host_ctx, 'A');

    rc_sr = host->marks_regs->set_register(host->host_ctx, 'a', "e2e_c99_reg_value");
    (void)memset(reg_buf, 0, sizeof(reg_buf));
    rc_gr = host->marks_regs->get_register(host->host_ctx, 'a', reg_buf, sizeof(reg_buf), &reg_len);
    (void)snprintf(line, sizeof(line),
                   "VTABLE|marks_regs|ok=1|set_m_rc=%d|get_m_rc=%d|del_m_rc=%d|set_r_rc=%d|get_r_rc=%d|reg_val=%s",
                   (int)rc_sm, (int)rc_gm, (int)rc_dm, (int)rc_sr, (int)rc_gr, reg_buf);
    probe_log_line(line);
  }}

  /* 8. diag vtable (+ ABI v2.1 set_file_diagnostics) */
  {{
    gridlock_diagnostic_item_t ditem;
    gridlock_file_diagnostic_item_t fitem;
    GridLockStatus rc_bd, rc_fd;

    (void)memset(&ditem, 0, sizeof(ditem));
    ditem.struct_size = (uint32_t)sizeof(ditem);
    ditem.line = 0u;
    ditem.col = 0u;
    ditem.end_col = 4u;
    ditem.severity = GRIDLOCK_DIAG_WARNING;
    ditem.code_utf8 = "E2E-BUF";
    ditem.message_utf8 = "C99 ABI v2.1 buffer diagnostic";
    rc_bd = host->diag->set_diagnostics(host->host_ctx, st->buf_id, st->ns_id, &ditem, 1u);

    rc_fd = GRIDLOCK_ERR_UNSUPPORTED;
    if (host->diag->set_file_diagnostics != NULL) {{
      (void)memset(&fitem, 0, sizeof(fitem));
      fitem.struct_size = (uint32_t)sizeof(fitem);
      fitem.line = 1u;
      fitem.col = 1u;
      fitem.end_col = 5u;
      fitem.severity = GRIDLOCK_DIAG_INFO;
      fitem.rank = -1;
      fitem.file_utf8 = PROBE_DIAG_FILE;
      fitem.code_utf8 = "E2E-V21";
      fitem.message_utf8 = "C99 ABI v2.1 file diagnostic";
      rc_fd = host->diag->set_file_diagnostics(host->host_ctx, "e2e_c99_probe", &fitem, 1u);
    }}
    (void)snprintf(line, sizeof(line), "VTABLE|diag|ok=1|buf_diag_rc=%d|file_diag_rc=%d",
                   (int)rc_bd, (int)rc_fd);
    probe_log_line(line);
  }}

  /* 9. mcp vtable */
  {{
    gridlock_mcp_tool_spec_t tspec;
    gridlock_mcp_resource_spec_t rspec;
    int32_t mcp_on = host->mcp->is_enabled();
    int32_t mcp_rw = host->mcp->is_read_write_enabled();
    GridLockStatus rc_tool, rc_res;

    (void)memset(&tspec, 0, sizeof(tspec));
    tspec.struct_size = (uint32_t)sizeof(tspec);
    tspec.read_only = 1;
    tspec.name = "c99_probe_ping";
    tspec.description = "E2E C99 ABI v2.1 MCP tool probe";
    rc_tool = host->mcp->register_tool(&tspec, &probe_mcp_tool, st);

    (void)memset(&rspec, 0, sizeof(rspec));
    rspec.struct_size = (uint32_t)sizeof(rspec);
    rspec.uri_suffix = "c99_probe_info";
    rspec.name = "C99 Probe Info";
    rspec.description = "E2E C99 ABI v2.1 MCP resource probe";
    rspec.mime_type = "application/json";
    rc_res = host->mcp->register_resource(&rspec, &probe_mcp_resource, st);

    (void)snprintf(line, sizeof(line), "VTABLE|mcp|ok=1|enabled=%d|rw=%d|tool_rc=%d|res_rc=%d",
                   (int)mcp_on, (int)mcp_rw, (int)rc_tool, (int)rc_res);
    probe_log_line(line);
  }}

  out_desc->api_version =
      (GRIDLOCK_PLUGIN_API_VERSION >= 0x00020001u) ? 0x00020001u : GRIDLOCK_PLUGIN_API_VERSION;
  out_desc->struct_size = (uint32_t)sizeof(gridlock_plugin_descriptor_t);
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = "org.gridlock.e2e_c99_abi_v21_probe";
  out_desc->plugin_name_utf8 = "E2E Pure-C99 ABI v2.1 Probe";
  out_desc->plugin_version_utf8 = "2.1.0";
  out_desc->description_utf8 = "Pure-C99 ABI v2.1 probe exercising all 5 lifecycle hooks and 9 host vtables.";
  out_desc->plugin_ctx = st;
  out_desc->shutdown = &probe_shutdown;
  out_desc->on_session_start = &probe_on_session_start;
  out_desc->on_rank_stopped = &probe_on_rank_stopped;
  out_desc->on_session_end = &probe_on_session_end;
  out_desc->on_theme_changed = &probe_on_theme_changed;
  return GRIDLOCK_OK;
}}
"""
    src_path = out_dir / "e2e_c99_abi_v21_probe.c"
    return atomic_write_text(src_path, src)


def write_single_file_cpp_plugin_source(tmp_dir: str | Path, sentinel_path: str | Path) -> Path:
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
    """Parse structured pipe-delimited records emitted by the pure-C99 ABI v2.1 probe plugin."""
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
    """Render a compact summary table for C99 ABI v2.1 probe, sparse_matrix_viz, and PluginInstaller checks."""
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


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiC99PluginAbiV21Live(unittest.TestCase):
    """Live pyatspi E2E tests for pure-C99 ABI v2.1 host vtables, libsparse_matrix_viz.so, and C++23 PluginInstaller."""

    gridlock_bin: str = ""
    gridlock_root: Path = REPO_ROOT.parent / "Gridlock"
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
        cls.gridlock_root = _resolve_gridlock_root_from_bin(cls.gridlock_bin)
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(f"\n[c99_abi_v21] Coverage Summary:\n{format_c99_abi_report(cls._rows)}\n", flush=True)

    def test_01_c99_abi_v21_probe_all_callbacks_vtables_and_f023_tracking(self) -> None:
        """Compile strict pure-C99 ABI v2.1 probe, verify all 5 lifecycle hooks, 9 host vtables, and F-023 audit."""
        cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("No C compiler (cc/gcc/clang) found for pure-C99 ABI v2.1 probe compilation")
        inc_dir = _find_gridlock_include_dir(self.gridlock_root)
        if inc_dir is None:
            self.skipTest(f"GridLock include/gridlock/plugin_api.h not found under {self.gridlock_root}")

        with tempfile.TemporaryDirectory(prefix="gl_c99_abi_v21_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            plugins_dir = cfg_dir / "plugins"
            ws_dir = root / "ws"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            target_bin = _prepare_c17_target(ws_dir)

            probe_log = root / "probe_events.log"
            src_path = write_c99_abi_v21_probe_source(root / "src", probe_log)
            so_path = plugins_dir / "libe2e_c99_abi_v21_probe.so"

            comp = subprocess.run(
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
                    f"-I{inc_dir}",
                    str(src_path),
                    "-o",
                    str(so_path),
                ],
                capture_output=True,
                text=True,
                shell=False,
                timeout=20,
                check=False,
            )
            self.assertEqual(
                comp.returncode,
                0,
                f"Pure-C99 (-std=c99 -Wall -Wextra -Werror) compilation failed:\n{comp.stderr}\n{comp.stdout}",
            )
            so_path.chmod(0o755)

            # Verify --verify-plugin CLI passes ABI v2.1 sandbox before GUI launch.
            verify_cfg = root / "cfg_verify"
            verify_cfg.mkdir(parents=True, exist_ok=True)
            vcli = run_verify_plugin_cli(self.gridlock_bin, so_path, config_dir=verify_cfg)
            self.assertTrue(vcli["passed"], f"Expected --verify-plugin [PASS] for C99 ABI v2.1 probe: {vcli}")
            self.assertEqual(vcli["abi"], "2.1")
            probe_log.unlink(missing_ok=True)

            # Seed initial schema v1 config.toml with gridlock_slate theme.
            atomic_write_text(
                cfg_dir / "config.toml",
                'schema_version = 1\n\n[appearance]\ntheme = "gridlock_slate"\n',
            )

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir), str(target_bin)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _assert_frame_responsive(sess.frame)

                # 1. Wait for INIT + deferred core->defer_fn callback in probe log.
                wait_for(
                    lambda: probe_log.is_file()
                    and "VTABLE|core_defer|fired=1" in probe_log.read_text(encoding="utf-8"),
                    timeout=6.0,
                    interval=0.1,
                    description="C99 probe INIT and core->defer_fn log markers",
                )

                # 2. Verify observable UI side effect: status bar segment "C99-ABI-2.1" from ui->set_status_segment.
                wait_for(
                    lambda: any("C99-ABI-2.1" in t for t in _read_status_bar_texts(sess.frame)),
                    timeout=5.0,
                    interval=0.1,
                    description="plugin status segment 'C99-ABI-2.1' in status bar",
                )

                # 3. Trigger live theme change via config.toml hot-reload -> fires on_theme_changed!
                atomic_write_text(
                    cfg_dir / "config.toml",
                    'schema_version = 1\n\n[appearance]\ntheme = "solarized_light"\n',
                )
                wait_for(
                    lambda: "LIFECYCLE|on_theme_changed|" in probe_log.read_text(encoding="utf-8"),
                    timeout=6.0,
                    interval=0.15,
                    description="LIFECYCLE|on_theme_changed callback after theme hot-reload",
                )

                # 4. Run target debug session -> fires launch_hook, on_session_start, on_rank_stopped, focus_rank, on_session_end!
                _add_function_breakpoint(sess.frame, "main")
                tb = find_first(sess.frame, role="tool bar", name="Main Toolbar", max_depth=3) or sess.frame
                run_btn = find_first(tb, role="button", name="Run", max_depth=4) or find_first(
                    tb, role="push button", name="Run", max_depth=4
                )
                self.assertIsNotNone(run_btn, "Toolbar 'Run' button not found")
                invoke_action(run_btn)
                wait_for(
                    lambda: "LIFECYCLE|on_rank_stopped|" in probe_log.read_text(encoding="utf-8"),
                    timeout=14.0,
                    interval=0.15,
                    description="LIFECYCLE|on_rank_stopped callback after launching c17_demo",
                )
                _stop_session_if_active(sess.frame)
                wait_for(
                    lambda: "LIFECYCLE|on_session_end" in probe_log.read_text(encoding="utf-8"),
                    timeout=8.0,
                    interval=0.15,
                    description="LIFECYCLE|on_session_end callback",
                )

                # 5. Trigger Reload / Recompile -> exercises live plugin unload -> fires LIFECYCLE|shutdown cleanly!
                dialog, helper = _select_preferences_plugins_page(sess)
                try:
                    reloaded = _click_dialog_button(dialog, r"Reload\s*/\s*Recompile")
                    self.assertTrue(reloaded, "Expected enabled 'Reload / Recompile' button")
                    wait_for(
                        lambda: "LIFECYCLE|shutdown" in probe_log.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.15,
                        description="LIFECYCLE|shutdown callback on plugin unload/reload",
                    )
                finally:
                    _dismiss_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(sess.frame)

            raw_log = probe_log.read_text(encoding="utf-8")
            parsed = parse_probe_log(raw_log)
            self.assertIn(
                parsed["api_version"],
                ("0x00020001", "0x00020002"),
                f"Unexpected host ABI version reported to C99 probe: {parsed['api_version']}",
            )
            self.assertEqual(
                parsed["missing_lifecycle"],
                [],
                f"Missing C99 lifecycle callbacks: {parsed['missing_lifecycle']}\nLOG:\n{raw_log}",
            )
            self.assertEqual(
                parsed["missing_vtables"],
                [],
                f"Missing host vtable probes: {parsed['missing_vtables']}\nLOG:\n{raw_log}",
            )
            self.assertTrue(parsed["cmd_invoked"], f"keymap->invoke_command did not fire callback:\n{raw_log}")
            self.assertTrue(parsed["defer_fired"], f"core->defer_fn did not fire callback:\n{raw_log}")
            self.assertTrue(parsed["launch_hook_fired"], f"dbg->register_launch_hook did not fire:\n{raw_log}")
            self.assertIsNotNone(parsed["focus_rank_rc"], f"dbg->focus_rank was not invoked:\n{raw_log}")

            # Verify representative return codes across key ABI v2.1 additions.
            self.assertEqual(parsed["vtables"]["marks_regs"].get("reg_val"), "e2e_c99_reg_value")
            self.assertEqual(parsed["vtables"]["diag"].get("file_diag_rc"), "0")
            self.assertEqual(parsed["vtables"]["ui"].get("status_rc"), "0")
            self.assertEqual(parsed["vtables"]["ui"].get("prof_ds_rc"), "0")
            self.assertEqual(parsed["vtables"]["ui"].get("prof_art_rc"), "0")
            self.assertEqual(parsed["vtables"]["mcp"].get("tool_rc"), "0")
            self.assertEqual(parsed["vtables"]["mcp"].get("res_rc"), "0")

            # F-019 / F-023 explicit upstream tracking (recorded honestly, never crashing or faking passes).
            null_cnt = parsed["dbg_null_slots"].get("null_count", "?")
            f023_summary = (
                f"null_dbg_slots={null_cnt}/5; "
                f"buf_line0_rc={parsed['f023'].get('buf_line_zero_rc', '?')}, "
                f"buf_line1_rc={parsed['f023'].get('buf_line_one_rc', '?')}, "
                f"focus_tab_ignored={parsed['f023'].get('focus_tab_ignored', '?')}"
            )
            self._rows.extend(
                [
                    {
                        "check": "c99_abi_v21_compile_and_verify",
                        "details": "-std=c99 -Wall -Wextra -Werror + --verify-plugin [PASS] abi=2.1",
                        "status": "PASS",
                    },
                    {
                        "check": "c99_5_lifecycle_callbacks",
                        "details": "session_start, rank_stopped, session_end, theme_changed, shutdown",
                        "status": "PASS",
                    },
                    {
                        "check": "c99_9_host_vtables_and_v21",
                        "details": "core/buf/keymap/autocmd/dbg(lhook+focus)/ui(panel+canvas+status+prof)/marks/diag(file)/mcp",
                        "status": "PASS",
                    },
                    {
                        "check": "f019_f023_upstream_tracking",
                        "details": f023_summary,
                        "status": "TRACKED",
                    },
                ]
            )

    def test_02_sparse_matrix_viz_plugin_loads_and_opens_virtual_buffer(self) -> None:
        """Load built libsparse_matrix_viz.so, invoke its registered command, and verify virtual buffer opens."""
        sparse_so = find_sparse_matrix_viz_so(self.gridlock_root)
        if sparse_so is None:
            self.skipTest(f"libsparse_matrix_viz.so not built under {self.gridlock_root}")

        with tempfile.TemporaryDirectory(prefix="gl_sparse_viz_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            plugins_dir = cfg_dir / "plugins"
            ws_dir = root / "ws"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            shutil.copy2(sparse_so, plugins_dir / sparse_so.name)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _assert_frame_responsive(sess.frame)

                # 1. Confirm Loaded in Preferences -> Plugins.
                dialog, helper = _select_preferences_plugins_page(sess)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    joined = " | ".join(texts)
                    self.assertIn("Loaded", [t.strip() for t in texts], f"Expected Loaded status: {texts[:30]}")
                    self.assertTrue(
                        re.search(r"Sparse\s+Matrix", joined, re.IGNORECASE),
                        f"Expected Sparse Matrix plugin entry in table: {texts[:30]}",
                    )
                finally:
                    _dismiss_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)

                # 2. Invoke 'Matrix Viz: Open Sparse Matrix Summary' via Tools -> Plugins submenu or Search Everywhere.
                invoked_cmd = False
                mb = find_first(sess.frame, role="menu bar", max_depth=3)
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2) if mb else None
                plugins_sub = (
                    find_first(tools_menu, role="menu", name="Plugins", max_depth=3)
                    or find_first(tools_menu, role="menu item", name="Plugins", max_depth=3)
                    if tools_menu
                    else None
                )
                if plugins_sub is not None:
                    viz_act = find_first(
                        plugins_sub,
                        role="menu item",
                        name_regex=r"Open Sparse Matrix Summary|Sparse Matrix Summary|Matrix Viz",
                        max_depth=5,
                    )
                    if viz_act is not None and is_enabled(viz_act):
                        invoke_action(viz_act)
                        invoked_cmd = True

                if not invoked_cmd:
                    wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                    dlg, search_edit, _plist, _esc = _open_toolbar_search_everywhere(sess, wid)
                    search_edit.queryEditableText().setTextContents(">Matrix Viz: Open Sparse Matrix Summary")
                    time.sleep(0.35)
                    xdotool = shutil.which("xdotool")
                    if xdotool:
                        subprocess.run([xdotool, "key", "Return"], shell=False, check=False, timeout=4.0)
                    else:
                        item = find_first(dlg, role="list item", name_regex=r"Matrix Viz", max_depth=8)
                        self.assertIsNotNone(item, "Search Everywhere missing 'Matrix Viz: Open Sparse Matrix Summary'")
                        invoke_action(item)
                    time.sleep(0.35)

                # 3. Verify virtual buffer tab & content rendered in editor.
                wait_for(
                    lambda: (
                        find_first(sess.frame, role="page tab", name_regex=r"Sparse Matrix Summary", max_depth=10)
                        is not None
                    ),
                    timeout=6.0,
                    interval=0.15,
                    description="'Sparse Matrix Summary' virtual buffer tab opened by libsparse_matrix_viz.so",
                )
                wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                if wid:
                    editor_text = _read_active_editor_buffer(sess, wid, "Sparse Matrix Summary")
                else:
                    editor_text = _read_all_editor_texts(sess.frame)
                self.assertIn(
                    "GridLock Sparse Matrix Visualizer Summary",
                    editor_text,
                    f"Expected Sparse Matrix virtual buffer body text, got: {editor_text[:300]}",
                )
                _assert_frame_responsive(sess.frame)

        self._rows.append(
            {
                "check": "libsparse_matrix_viz_virtual_buf",
                "details": f"loaded {sparse_so.name}, ran command -> opened Sparse Matrix Summary buffer",
                "status": "PASS",
            }
        )

    def test_03_single_file_cpp23_plugin_compile_via_plugin_installer(self) -> None:
        """Compile and install a disposable single-file .cpp ABI v2.1 plugin via PluginInstaller (file:// repo)."""
        cxx = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
        if not cxx:
            self.skipTest("No C++ compiler (c++/g++/clang++) found for single-file .cpp PluginInstaller test")
        inc_dir = _find_gridlock_include_dir(self.gridlock_root)
        if inc_dir is None:
            self.skipTest(f"GridLock include/gridlock/plugin_api.h not found under {self.gridlock_root}")

        prev_inc = os.environ.get("GRIDLOCK_INCLUDE_DIR")
        os.environ["GRIDLOCK_INCLUDE_DIR"] = str(inc_dir)
        try:
            with tempfile.TemporaryDirectory(prefix="gl_cpp23_inst_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws"
                repo_dir = root / "e2e_cpp_plug"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

                sentinel = root / "cpp23_single_loaded.sentinel"
                _init_disposable_git_repo(repo_dir)
                write_single_file_cpp_plugin_source(repo_dir, sentinel)
                git_env = dict(os.environ)
                git_env["GIT_PAGER"] = "cat"
                for cmd in (
                    ["git", "add", "e2e_cpp23_single.cpp"],
                    ["git", "commit", "-q", "-m", "add single-file cpp23 plugin"],
                    ["git", "branch", "-M", "main"],
                ):
                    subprocess.run(cmd, cwd=str(repo_dir), env=git_env, check=True, shell=False, timeout=15)

                repo_url = f"file://{repo_dir.resolve()}"
                atomic_write_text(
                    cfg_dir / "plugins.toml",
                    "# E2E single-file C++23 plugin manifest\n\n"
                    "[[plugins]]\n"
                    f'repo = "{repo_url}"\n'
                    'ref = "main"\n'
                    'build = "auto"\n'
                    "enabled = true\n",
                )

                # Phase A: Open Preferences -> Plugins -> Install from Git -> Sync plugins.toml to compile & install .so.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _assert_frame_responsive(sess.frame)
                    dialog, helper = _select_preferences_plugins_page(sess)
                    try:
                        install_tab = find_first(dialog, role="page tab", name="Install from Git", max_depth=14)
                        self.assertIsNotNone(install_tab, "Missing 'Install from Git' tab in Plugins page")
                        invoke_action(install_tab)
                        time.sleep(0.25)

                        synced = _click_dialog_button(dialog, r"^Sync\s+plugins\.toml$")
                        self.assertTrue(synced, "Missing/disabled 'Sync plugins.toml' button")

                        installed_so = cfg_dir / "plugins" / "libe2e_cpp_plug.so"
                        wait_for(
                            lambda: installed_so.is_file() and (cfg_dir / "plugins-lock.toml").is_file(),
                            timeout=25.0,
                            interval=0.25,
                            description="PluginInstaller single-file C++23 compile & install of libe2e_cpp_plug.so",
                        )
                    finally:
                        _dismiss_dialogs(sess.app, sess.frame)
                        _finish_helper(helper)

                # Phase B: Relaunch to verify the freshly compiled C++23 .so loads cleanly and writes sentinel.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    wait_for(
                        lambda: sentinel.is_file(),
                        timeout=6.0,
                        interval=0.1,
                        description="PluginInstaller-compiled C++23 plugin loaded and wrote sentinel",
                    )
                    self.assertIn("cpp23_single_file_loaded", sentinel.read_text(encoding="utf-8"))
                    dialog, helper = _select_preferences_plugins_page(sess)
                    try:
                        texts = _collect_plugins_table_texts(dialog)
                        self.assertIn("Loaded", [t.strip() for t in texts])
                        self.assertTrue(
                            any("E2E C++23 Single-File Plugin" in t for t in texts),
                            f"Expected E2E C++23 Single-File Plugin row, got: {texts[:30]}",
                        )
                    finally:
                        _dismiss_dialogs(sess.app, sess.frame)
                        _finish_helper(helper)
                    _assert_frame_responsive(sess.frame)

            self._rows.append(
                {
                    "check": "plugin_installer_single_cpp23",
                    "details": "file:// repo compiled -std=c++23 -> verified, locked & Loaded",
                    "status": "PASS",
                }
            )
        finally:
            if prev_inc is None:
                os.environ.pop("GRIDLOCK_INCLUDE_DIR", None)
            else:
                os.environ["GRIDLOCK_INCLUDE_DIR"] = prev_inc


if __name__ == "__main__":
    unittest.main()
