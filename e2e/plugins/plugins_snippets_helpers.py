"""Helper utilities for e2e/plugins/test_gui_plugins_and_snippets.py."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import find_first, is_enabled  # noqa: E402
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


VALID_INIT_LUA = """-- GridLock E2E isolated init.lua fixture
local gridlock_e2e_ok = true
if gridlock_e2e_ok then
  local _version_tag = "e2e-valid"
end
"""


MALFORMED_INIT_LUA = "this is not valid lua {{{\n"


SAMPLE_SNIPPETS_TOML = """[[snippets]]
trigger = "gle2e"
name = "GridLock E2E Sample Snippet"
language = "c"
body = "printf(\\"e2e=%d\\\\n\\", ${1:0});"
"""


SAMPLE_SOURCE_C = """#include <stdio.h>

int main(void) {
    printf("gridlock snippet e2e\\n");
    return 0;
}
"""


def create_temp_lua_workspace(
    tmp_dir: str | Path,
    *,
    valid: bool = True,
) -> dict[str, Path]:
    """Create an isolated config_dir (with init.lua) and workspace_dir (with
    snippets.toml + sample.c).
    """
    root = Path(tmp_dir).resolve()
    config_dir = root / "config"
    workspace_dir = root / "workspace"
    gl_dir = workspace_dir / ".gridlock"
    config_dir.mkdir(parents=True, exist_ok=True)
    gl_dir.mkdir(parents=True, exist_ok=True)

    init_lua = config_dir / "init.lua"
    init_lua.write_text(VALID_INIT_LUA if valid else MALFORMED_INIT_LUA, encoding="utf-8")

    snippets_toml = gl_dir / "snippets.toml"
    if not snippets_toml.exists():
        snippets_toml.write_text(SAMPLE_SNIPPETS_TOML, encoding="utf-8")

    source_file = workspace_dir / "sample.c"
    if not source_file.exists():
        source_file.write_text(SAMPLE_SOURCE_C, encoding="utf-8")

    return {
        "root": root,
        "config_dir": config_dir,
        "workspace_dir": workspace_dir,
        "init_lua": init_lua,
        "snippets_toml": snippets_toml,
        "source_file": source_file,
    }


def verify_plugins_menu_accessible(plugins_menu: Any) -> dict[str, Any]:
    """Verify the Tools -> Plugins submenu exposes its enabled
    Manage / Install Plugins... action.
    """
    if plugins_menu is None:
        raise AssertionError("Tools -> Plugins submenu is None")

    manage_item = find_first(
        plugins_menu, role="menu item", name="Manage / Install Plugins...", max_depth=4
    )
    if manage_item is None:
        raise AssertionError(
            "Tools -> Plugins submenu missing 'Manage / Install Plugins...' menu item"
        )
    if not is_enabled(manage_item):
        raise AssertionError(
            "Tools -> Plugins -> 'Manage / Install Plugins...' menu item must be enabled"
        )

    return {"manage_plugins": manage_item}


def detect_hot_reload_banner(status_bar: Any) -> Any | None:
    """Return the Hot-Reload Now button in status_bar if present, never touching
    Restart GridLock Now.
    """
    if status_bar is None:
        return None
    return find_first(status_bar, role="button", name="Hot-Reload Now", max_depth=5)


def verify_snippet_in_toml(toml_text: str, trigger: str) -> bool:
    """Return True when trigger appears as a persisted snippet entry in
    snippets.toml text.
    """
    trig = str(trigger or "").strip()
    if not trig:
        return False
    return f'"{trig}"' in str(toml_text or "") or f"'{trig}'" in str(toml_text or "")


def verify_snippet_expansion_result(
    file_text: str,
    expected_snippet_body: str,
) -> bool:
    """Return True when expected_snippet_body appears in the expanded editor/file
    text.
    """
    needle = str(expected_snippet_body or "").strip()
    return bool(needle) and needle in str(file_text or "")


def verify_declarative_surface_markers(
    observed_names: Sequence[str],
    required_titles: Sequence[str],
) -> list[str]:
    """Return any required declarative plugin UI surface titles missing from
    observed AT-SPI2 names.
    """
    corpus = [str(n or "") for n in observed_names]
    missing: list[str] = []
    for title in required_titles:
        if not any(title in item for item in corpus):
            missing.append(title)
    return missing


def write_declarative_ui_surfaces_c99_source(
    tmp_dir: str | Path,
    event_log_path: str | Path,
) -> Path:
    """Generate a strict pure-C99 ABI v2.1+ plugin exercising Bottom/Right/Popup
    panels, 2D canvas, status segment, and Tools->Plugins command.
    """
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    esc_log = str(Path(event_log_path).resolve()).replace("\\", "\\\\").replace('"', '\\"')
    src = f"""/* Pure-C99 ABI v2.1+ plugin probing live declarative UI surfaces and Tools->Plugins command execution. */
#include "gridlock/plugin_api.h"

#include <stdio.h>
#include <string.h>

typedef struct SurfaceProbeState {{
  const gridlock_host_api_t* host;
}} SurfaceProbeState;

static void surf_log(const char* line) {{
  FILE* f = fopen("{esc_log}", "a");
  if (f != NULL) {{
    (void)fputs(line, f);
    (void)fputc('\\n', f);
    (void)fflush(f);
    (void)fclose(f);
  }}
}}

static GridLockStatus GRIDLOCK_CALL on_surface_menu_cmd(
    void* plugin_ctx,
    const char* command_id_utf8,
    const char* args_utf8) {{
  SurfaceProbeState* st = (SurfaceProbeState*)plugin_ctx;
  (void)command_id_utf8;
  (void)args_utf8;
  surf_log("MENU_CMD_CLICKED|ok=1");
  if (st != NULL && st->host != NULL && st->host->ui != NULL && st->host->ui->set_status_segment != NULL) {{
    gridlock_status_segment_desc_t seg;
    (void)memset(&seg, 0, sizeof(seg));
    seg.struct_size = (uint32_t)sizeof(seg);
    seg.priority = 20;
    seg.segment_id_utf8 = "e2e.surf.status";
    seg.text_utf8 = "E2E-SURF-RAN";
    seg.tooltip_utf8 = "E2E Surface Action executed";
    seg.color_token_utf8 = "info";
    (void)st->host->ui->set_status_segment(st->host->host_ctx, &seg);
  }}
  return GRIDLOCK_OK;
}}

static void GRIDLOCK_CALL on_surface_shutdown(void* plugin_ctx, const gridlock_host_api_t* host) {{
  SurfaceProbeState* st = (SurfaceProbeState*)plugin_ctx;
  surf_log("SHUTDOWN|ok=1");
  if (st != NULL && host != NULL && host->core != NULL && host->core->free_bytes != NULL) {{
    host->core->free_bytes(host->host_ctx, st);
  }}
}}

GRIDLOCK_PLUGIN_EXPORT GridLockStatus GRIDLOCK_CALL gridlock_plugin_init(
    const gridlock_host_api_t* host,
    gridlock_plugin_descriptor_t* out_desc) {{
  SurfaceProbeState* st = NULL;
  const char* cols[2] = {{"Key", "Value"}};
  const char* bottom_cells[2] = {{"bottom_key", "bottom_val_ok"}};
  const char* right_cells[2] = {{"right_key", "right_val_ok"}};
  const char* popup_cells[2] = {{"popup_key", "popup_val_ok"}};
  gridlock_panel_desc_t pdesc;
  gridlock_panel_row_t prow;
  gridlock_panel_id_t bottom_id = 0u, right_id = 0u, popup_id = 0u, canvas_id = 0u;
  gridlock_draw_cmd_t cmds[2];
  float grid_vals[4] = {{0.0f, 0.35f, 0.7f, 1.0f}};
  gridlock_status_segment_desc_t sseg;
  gridlock_command_desc_t cmd;

  if (host == NULL || out_desc == NULL) return GRIDLOCK_ERR_INVALID_ARG;
  if (GRIDLOCK_API_VERSION_MAJOR(host->api_version) != 2u ||
      host->struct_size < (uint32_t)sizeof(gridlock_host_api_t) ||
      host->core == NULL || host->ui == NULL || host->keymap == NULL) {{
    return GRIDLOCK_ERR_ABI_MISMATCH;
  }}

  st = (SurfaceProbeState*)host->core->alloc_bytes(host->host_ctx, sizeof(SurfaceProbeState));
  if (st == NULL) return GRIDLOCK_ERR_MEMORY_READ_FAILED;
  st->host = host;

  /* 1. Bottom table panel */
  (void)memset(&pdesc, 0, sizeof(pdesc));
  pdesc.struct_size = (uint32_t)sizeof(pdesc);
  pdesc.panel_key_utf8 = "e2e.surf.bottom";
  pdesc.title_utf8 = "E2E Bottom Panel";
  pdesc.kind = GRIDLOCK_PANEL_TABLE;
  pdesc.dock_area = GRIDLOCK_PANEL_DOCK_BOTTOM;
  pdesc.column_headers_utf8 = cols;
  pdesc.column_count = 2u;
  if (host->ui->create_panel(host->host_ctx, &pdesc, &bottom_id) == GRIDLOCK_OK) {{
    (void)memset(&prow, 0, sizeof(prow));
    prow.struct_size = (uint32_t)sizeof(prow);
    prow.row_id_utf8 = "b0";
    prow.cells_utf8 = bottom_cells;
    prow.cell_count = 2u;
    prow.color_token_utf8 = "info";
    (void)host->ui->update_panel_rows(host->host_ctx, bottom_id, &prow, 1u);
  }}

  /* 2. Right-rail table panel */
  (void)memset(&pdesc, 0, sizeof(pdesc));
  pdesc.struct_size = (uint32_t)sizeof(pdesc);
  pdesc.panel_key_utf8 = "e2e.surf.right";
  pdesc.title_utf8 = "E2E Right Panel";
  pdesc.kind = GRIDLOCK_PANEL_TABLE;
  pdesc.dock_area = GRIDLOCK_PANEL_DOCK_RIGHT;
  pdesc.column_headers_utf8 = cols;
  pdesc.column_count = 2u;
  if (host->ui->create_panel(host->host_ctx, &pdesc, &right_id) == GRIDLOCK_OK) {{
    (void)memset(&prow, 0, sizeof(prow));
    prow.struct_size = (uint32_t)sizeof(prow);
    prow.row_id_utf8 = "r0";
    prow.cells_utf8 = right_cells;
    prow.cell_count = 2u;
    prow.color_token_utf8 = "accent";
    (void)host->ui->update_panel_rows(host->host_ctx, right_id, &prow, 1u);
  }}

  /* 3. Floating Popup panel */
  (void)memset(&pdesc, 0, sizeof(pdesc));
  pdesc.struct_size = (uint32_t)sizeof(pdesc);
  pdesc.panel_key_utf8 = "e2e.surf.popup";
  pdesc.title_utf8 = "E2E Popup Panel";
  pdesc.kind = GRIDLOCK_PANEL_TABLE;
  pdesc.dock_area = GRIDLOCK_PANEL_DOCK_POPUP;
  pdesc.column_headers_utf8 = cols;
  pdesc.column_count = 2u;
  if (host->ui->create_panel(host->host_ctx, &pdesc, &popup_id) == GRIDLOCK_OK) {{
    (void)memset(&prow, 0, sizeof(prow));
    prow.struct_size = (uint32_t)sizeof(prow);
    prow.row_id_utf8 = "p0";
    prow.cells_utf8 = popup_cells;
    prow.cell_count = 2u;
    prow.color_token_utf8 = "warning";
    (void)host->ui->update_panel_rows(host->host_ctx, popup_id, &prow, 1u);
  }}

  /* 4. 2D Canvas panel */
  (void)memset(&pdesc, 0, sizeof(pdesc));
  pdesc.struct_size = (uint32_t)sizeof(pdesc);
  pdesc.panel_key_utf8 = "e2e.surf.canvas";
  pdesc.title_utf8 = "E2E 2D Canvas";
  pdesc.kind = GRIDLOCK_PANEL_CANVAS;
  pdesc.dock_area = GRIDLOCK_PANEL_DOCK_BOTTOM;
  if (host->ui->create_panel(host->host_ctx, &pdesc, &canvas_id) == GRIDLOCK_OK) {{
    (void)memset(cmds, 0, sizeof(cmds));
    cmds[0].struct_size = (uint32_t)sizeof(gridlock_draw_cmd_t);
    cmds[0].op = GRIDLOCK_DRAW_CLEAR;
    cmds[0].rgba_fill = 0x101820FFu;
    cmds[1].struct_size = (uint32_t)sizeof(gridlock_draw_cmd_t);
    cmds[1].op = GRIDLOCK_DRAW_RECT;
    cmds[1].x = 4.0f;
    cmds[1].y = 4.0f;
    cmds[1].w = 40.0f;
    cmds[1].h = 20.0f;
    cmds[1].rgba_fill = 0x22AA88FFu;
    (void)host->ui->canvas_submit_commands(host->host_ctx, canvas_id, cmds, 2u);
    (void)host->ui->canvas_blit_scalar_grid(
        host->host_ctx, canvas_id, grid_vals, 2u, 2u, 0.0f, 1.0f, GRIDLOCK_CMAP_VIRIDIS);
  }}

  /* 5. Status bar segment */
  (void)memset(&sseg, 0, sizeof(sseg));
  sseg.struct_size = (uint32_t)sizeof(sseg);
  sseg.priority = 20;
  sseg.segment_id_utf8 = "e2e.surf.status";
  sseg.text_utf8 = "E2E-SURF-SEG";
  sseg.tooltip_utf8 = "E2E declarative surface segment";
  sseg.color_token_utf8 = "accent";
  (void)host->ui->set_status_segment(host->host_ctx, &sseg);

  /* 6. Tools -> Plugins -> E2E Surface Action command */
  (void)memset(&cmd, 0, sizeof(cmd));
  cmd.struct_size = (uint32_t)sizeof(cmd);
  cmd.command_id_utf8 = "e2e.surf.action";
  cmd.title_utf8 = "E2E Surface Action";
  cmd.description_utf8 = "Verifies live Tools -> Plugins command execution and status segment update.";
  cmd.callback = &on_surface_menu_cmd;
  cmd.plugin_ctx = st;
  (void)host->keymap->register_command(host->host_ctx, &cmd);

  surf_log("INIT|ok=1");
  out_desc->api_version =
      (host->api_version < GRIDLOCK_PLUGIN_API_VERSION) ? host->api_version : GRIDLOCK_PLUGIN_API_VERSION;
  out_desc->struct_size = (uint32_t)sizeof(gridlock_plugin_descriptor_t);
  out_desc->reserved_flags = 0u;
  out_desc->plugin_id_utf8 = "org.gridlock.e2e_ui_surfaces";
  out_desc->plugin_name_utf8 = "E2E Declarative UI Surfaces Probe";
  out_desc->plugin_version_utf8 = "1.0.0";
  out_desc->description_utf8 = "Exercises Bottom/Right/Popup panels, 2D canvas, status segment, and Tools->Plugins command.";
  out_desc->plugin_ctx = st;
  out_desc->shutdown = &on_surface_shutdown;
  return GRIDLOCK_OK;
}}
"""
    src_path = out_dir / "e2e_ui_surfaces_probe.c"
    src_path.write_text(src, encoding="utf-8")
    return src_path


def _trigger_modal_menu_subprocess(
    target_pid: int,
    menu_name: str,
    item_name: str,
) -> subprocess.Popen[str]:
    snippet = (
        "import sys, pyatspi; "
        "from e2e.pyatspi_smoke import _poll_gridlock_app; "
        "from e2e.common.pyatspi_harness import find_first, invoke_action; "
        "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1])); "
        "mb = find_first(app[0], role='menu bar', max_depth=3); "
        "m = find_first(mb, role='menu item', name=sys.argv[2], max_depth=2); "
        "it = find_first(m, role='menu item', name=sys.argv[3], max_depth=4); "
        "invoke_action(it)"
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), menu_name, item_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""
