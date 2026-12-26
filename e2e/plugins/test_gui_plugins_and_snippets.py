"""Live pyatspi GUI tests for GridLock Lua init.lua reload, plugins, and snippets
UI.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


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
    """Verify the Tools -> Plugins submenu exposes its enabled Manage Plugins...
    action.
    """
    if plugins_menu is None:
        raise AssertionError("Tools -> Plugins submenu is None")

    manage_item = find_first(plugins_menu, role="menu item", name="Manage Plugins...", max_depth=4)
    if manage_item is None:
        raise AssertionError("Tools -> Plugins submenu missing 'Manage Plugins...' menu item")
    if not is_enabled(manage_item):
        raise AssertionError("Tools -> Plugins -> 'Manage Plugins...' menu item must be enabled")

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


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiPluginsAndSnippetsLive(unittest.TestCase):
    """Live AT-SPI2 tests for isolated Lua init.lua reload, plugins dock, and
    snippets UI.
    """

    def test_01_lua_init_reload_plugins_dock_and_malformed_resilience(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-lua-e2e-") as tmp:
            ws = create_temp_lua_workspace(tmp, valid=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws["workspace_dir"],
                extra_args=["--config-dir", str(ws["config_dir"])],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb)
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2)
                self.assertIsNotNone(tools_menu)

                reload_lua = find_first(tools_menu, role="menu item", name="Reload init.lua", max_depth=4)
                plugins_sub = find_first(tools_menu, role="menu item", name="Plugins", max_depth=4)
                self.assertIsNotNone(reload_lua, "Tools -> Reload init.lua not found")
                self.assertIsNotNone(plugins_sub, "Tools -> Plugins submenu not found")

                # 1. Reload valid init.lua
                invoke_action(reload_lua)
                time.sleep(0.25)

                # 2. Verify Tools -> Plugins submenu exposes Manage Plugins...
                # cleanly
                verify_plugins_menu_accessible(plugins_sub)

                # 3. Check optional Hot-Reload Now banner (never click Restart
                # GridLock Now)
                sb = find_first(session.frame, role="status bar", max_depth=3)
                hot_btn = detect_hot_reload_banner(sb)
                if hot_btn is not None and "showing" in get_state_names(hot_btn) and is_enabled(hot_btn):
                    invoke_action(hot_btn)
                    time.sleep(0.25)

                # 4. Write malformed Lua, reload, and verify GridLock does not
                # crash or freeze
                create_temp_lua_workspace(tmp, valid=False)
                invoke_action(reload_lua)
                time.sleep(0.35)
                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, "Main Toolbar missing after malformed init.lua reload")
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

                # 5. Restore valid Lua and reload again
                create_temp_lua_workspace(tmp, valid=True)
                invoke_action(reload_lua)
                time.sleep(0.25)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

    def test_02_preferences_snippets_ui_accessible_and_dismissable(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-snip-e2e-") as tmp:
            ws = create_temp_lua_workspace(tmp, valid=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws["workspace_dir"],
                extra_args=["--config-dir", str(ws["config_dir"])],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                assert session.pid is not None
                helper = _trigger_modal_menu_subprocess(session.pid, "Edit", "Preferences...")
                try:
                    dlg = wait_for(
                        lambda: next(
                            (
                                w
                                for w in _safe_children(session.app)
                                if _safe_node_role(w).lower() == "dialog"
                                and "Preferences" in _safe_node_name(w)
                            ),
                            None,
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="Preferences dialog",
                    )
                    cat_tree = find_first(dlg, role="tree", name="Preferences categories", max_depth=6)
                    self.assertIsNotNone(cat_tree, "Preferences categories tree not found")
                    cat_cells = [
                        _safe_node_name(c) for c in find_all(cat_tree, role="table cell", max_depth=4)
                    ]
                    self.assertTrue(
                        any("Snippets" in c for c in cat_cells),
                        f"Expected 'Snippets' category in Preferences (seen: {cat_cells[:15]})",
                    )

                    # Dismiss Preferences cleanly via Cancel button
                    cancel_btn = find_first(dlg, role="button", name="Cancel", max_depth=8)
                    self.assertIsNotNone(cancel_btn, "Preferences Cancel button not found")
                    invoke_action(cancel_btn)
                    wait_for(
                        lambda: all(
                            "Preferences" not in _safe_node_name(w)
                            for w in _safe_children(session.app)
                            if _safe_node_role(w).lower() == "dialog"
                        ),
                        timeout=4.0,
                        interval=0.1,
                        description="Preferences dialog dismissed",
                    )
                finally:
                    try:
                        helper.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        helper.kill()
                        helper.wait(timeout=2.0)

                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

    def test_03_create_save_expand_and_delete_snippet_end_to_end(self) -> None:
        """Create a snippet in Preferences -> Snippets, save it, expand it in a
        temp editor file, then delete it.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to select Preferences -> Snippets and type/expand trigger in editor")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.chrome.test_gui_chrome_and_menus import _find_x11_window_id
        from e2e.editor.test_gui_treesitter_polyglot import _open_file_in_editor

        trigger = "gle2ex"
        snippet_body = "int e2e_expanded_var = 4242;"
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-snip-e2e-full-") as tmp:
                ws = create_temp_lua_workspace(tmp, valid=True)
                gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

                def _open_snippets_prefs(
                    session: GridLockSession,
                ) -> tuple[Any, subprocess.Popen[str]]:
                    assert session.pid is not None
                    helper = _trigger_modal_menu_subprocess(session.pid, "Edit", "Preferences...")
                    dlg = wait_for(
                        lambda: next(
                            (
                                w
                                for w in _safe_children(session.app)
                                if _safe_node_role(w).lower() == "dialog" and "Preferences" in _safe_node_name(w)
                            ),
                            None,
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="Preferences dialog",
                    )
                    cat_tree = find_first(dlg, role="tree", name="Preferences categories", max_depth=6)
                    self.assertIsNotNone(cat_tree, "Preferences categories tree missing")
                    snip_cell = next(
                        (c for c in find_all(cat_tree, role="table cell", max_depth=4) if "Snippets" in _safe_node_name(c)),
                        None,
                    )
                    self.assertIsNotNone(snip_cell, "Snippets category item missing")
                    cbb = snip_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    tbb = cat_tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    cx = int(cbb.x + min(40, max(10, cbb.width // 2)))
                    cy = int(max(tbb.y + 8, cbb.y + cbb.height // 2))
                    subprocess.run(["xdotool", "mousemove", str(cx), str(cy), "click", "1"], check=False)
                    wait_for(
                        lambda: (
                            b
                            if (b := find_first(dlg, role="button", name="+ New Snippet", max_depth=12)) is not None
                            and "showing" in get_state_names(b)
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Snippets page (+ New Snippet button) showing",
                    )
                    return dlg, helper

                def _close_prefs(
                    session: GridLockSession,
                    dlg: Any,
                    helper: subprocess.Popen[str],
                    btn_name: str = "OK",
                ) -> None:
                    try:
                        btn = find_first(dlg, role="button", name=btn_name, max_depth=8) or find_first(
                            dlg, role="button", name="Cancel", max_depth=8
                        )
                        if btn is not None and is_enabled(btn):
                            invoke_action(btn, "Press")
                        wait_for(
                            lambda: all(
                                "Preferences" not in _safe_node_name(w)
                                for w in _safe_children(session.app)
                                if _safe_node_role(w).lower() == "dialog"
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="Preferences closed",
                        )
                    finally:
                        try:
                            helper.wait(timeout=3.0)
                        except subprocess.TimeoutExpired:
                            helper.kill()
                            helper.wait(timeout=2.0)

                def _read_all_snippets_toml() -> str:
                    parts: list[str] = []
                    for candidate in (ws["config_dir"] / "snippets.toml", ws["snippets_toml"]):
                        if candidate.is_file():
                            parts.append(candidate.read_text(encoding="utf-8", errors="replace"))
                    return "\n".join(parts)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws["workspace_dir"],
                    extra_args=["--config-dir", str(ws["config_dir"])],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    # 1. Create and save custom snippet in Preferences ->
                    # Snippets
                    dlg, helper = _open_snippets_prefs(session)
                    try:
                        new_btn = find_first(dlg, role="button", name="+ New Snippet", max_depth=12)
                        save_btn = find_first(dlg, role="button", name="Save Trigger & Snippet", max_depth=12)
                        self.assertIsNotNone(new_btn)
                        self.assertIsNotNone(save_btn)
                        invoke_action(new_btn, "Press")
                        time.sleep(0.15)

                        # Showing editable text inputs on the right pane:
                        # [0] search filter (left), [1] Name, [2] Trigger
                        # Prefix, [3] Version, [4] Description, [5] Body
                        # (multi-line)
                        showing_edits = [
                            e
                            for e in find_all(dlg, role="text", max_depth=12)
                            if "showing" in get_state_names(e)
                            and "editable" in get_state_names(e)
                            and "read-only" not in get_state_names(e)
                        ]
                        single_edits = [e for e in showing_edits if "multi-line" not in get_state_names(e)]
                        multi_edits = [e for e in showing_edits if "multi-line" in get_state_names(e)]
                        self.assertGreaterEqual(len(single_edits), 3, f"Expected >= 3 single-line snippet edits, got {len(single_edits)}")
                        self.assertGreaterEqual(len(multi_edits), 1, "Expected editable multi-line snippet body input")

                        set_text(single_edits[1], "E2E Custom Macro")
                        set_text(single_edits[2], trigger)
                        set_text(multi_edits[0], snippet_body)
                        invoke_action(save_btn, "Press")
                        time.sleep(0.3)
                    finally:
                        _close_prefs(session, dlg, helper, btn_name="OK")

                    # Confirm snippet persisted to snippets.toml
                    wait_for(
                        lambda: verify_snippet_in_toml(_read_all_snippets_toml(), trigger),
                        timeout=4.0,
                        interval=0.1,
                        description=f"Snippet trigger '{trigger}' persisted to snippets.toml",
                    )

                    # 2. Open sample.c, type trigger, expand snippet via
                    # Ctrl+Space -> Return, save, and verify on disk!
                    _open_file_in_editor(session, ws["source_file"], timeout=8.0)
                    wid = _find_x11_window_id(session.pid or 0)
                    if wid:
                        subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
                        time.sleep(0.15)

                    # Click inside the central editor viewport (center of main
                    # window) and insert on a fresh line inside main
                    fbb = session.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    ex = int(fbb.x + fbb.width // 2)
                    ey = int(fbb.y + fbb.height // 3)
                    subprocess.run(["xdotool", "mousemove", str(ex), str(ey), "click", "1"], check=False)
                    time.sleep(0.15)
                    # Navigate to line 4 (inside main) -> end of line -> new
                    # line -> type trigger -> Ctrl+Space -> Return
                    subprocess.run(["xdotool", "key", "ctrl+Home"], check=False)
                    time.sleep(0.08)
                    subprocess.run(["xdotool", "key", "Down", "Down", "Down", "End", "Return"], check=False)
                    time.sleep(0.1)
                    subprocess.run(["xdotool", "type", "--delay", "25", trigger], check=False)
                    time.sleep(0.2)
                    subprocess.run(["xdotool", "key", "ctrl+space"], check=False)
                    time.sleep(0.35)
                    subprocess.run(["xdotool", "key", "Return"], check=False)
                    time.sleep(0.25)

                    # Save file via File -> Save (or Ctrl+S) and assert
                    # expanded snippet body is on disk!
                    subprocess.run(["xdotool", "key", "ctrl+s"], check=False)
                    wait_for(
                        lambda: verify_snippet_expansion_result(
                            ws["source_file"].read_text(encoding="utf-8", errors="replace"),
                            snippet_body,
                        ),
                        timeout=6.0,
                        interval=0.15,
                        description=f"Expanded snippet body '{snippet_body}' saved into sample.c",
                    )

                    # 3. Re-open Preferences -> Snippets, filter for trigger,
                    # click Delete, and verify removal
                    dlg2, helper2 = _open_snippets_prefs(session)
                    try:
                        search_edits = [
                            e
                            for e in find_all(dlg2, role="text", max_depth=12)
                            if "showing" in get_state_names(e)
                            and "editable" in get_state_names(e)
                            and "multi-line" not in get_state_names(e)
                        ]
                        self.assertGreater(len(search_edits), 0)
                        set_text(search_edits[0], trigger)
                        time.sleep(0.25)
                        del_btn = find_first(dlg2, role="button", name="Delete", max_depth=12)
                        self.assertIsNotNone(del_btn, "Delete snippet button missing")
                        wait_for(lambda: is_enabled(del_btn), timeout=3.0, interval=0.05, description="Delete button enabled")
                        invoke_action(del_btn, "Press")
                        time.sleep(0.3)
                    finally:
                        _close_prefs(session, dlg2, helper2, btn_name="OK")

                    wait_for(
                        lambda: not verify_snippet_in_toml(_read_all_snippets_toml(), trigger),
                        timeout=4.0,
                        interval=0.1,
                        description=f"Snippet trigger '{trigger}' removed from snippets.toml after Delete",
                    )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_04_declarative_plugin_ui_surfaces_and_command_execution(self) -> None:
        """Verify declarative Bottom/Right/Popup panels, 2D canvas, status
        segment, and Tools->Plugins command render and execute.
        """
        cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("No C compiler (cc/gcc/clang) available for declarative UI surface probe")
        inc_dir = (REPO_ROOT.parent / "Gridlock" / "include").resolve()
        if not (inc_dir / "gridlock" / "plugin_api.h").is_file():
            self.skipTest(f"GridLock include/gridlock/plugin_api.h not found under {inc_dir}")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.config.test_gui_config_autoreload import _read_status_bar_texts
        from e2e.config.test_gui_sessions_and_resilience import _assert_frame_responsive, _dismiss_dialogs

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        with tempfile.TemporaryDirectory(prefix="gridlock-ui-surfaces-") as tmp:
            root = Path(tmp)
            cfg_dir = root / "cfg"
            plugins_dir = cfg_dir / "plugins"
            ws_dir = root / "ws"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            event_log = root / "surface_events.log"
            src_c = write_declarative_ui_surfaces_c99_source(root / "src", event_log)
            so_path = plugins_dir / "libe2e_ui_surfaces_probe.so"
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
                    str(src_c),
                    "-o",
                    str(so_path),
                ],
                capture_output=True,
                text=True,
                shell=False,
                timeout=20,
                check=False,
            )
            self.assertEqual(comp.returncode, 0, f"Surface probe C99 compile failed:\n{comp.stderr}\n{comp.stdout}")
            so_path.chmod(0o755)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                wait_for(
                    lambda: event_log.is_file() and "INIT|ok=1" in event_log.read_text(encoding="utf-8"),
                    timeout=6.0,
                    interval=0.1,
                    description="declarative UI surface probe plugin initialized",
                )

                # 1. Floating Popup panel dialog visible with rendered table
                # content, then dismiss cleanly.
                popup_win = wait_for(
                    lambda: next(
                        (
                            w
                            for w in _safe_children(session.app)
                            if "E2E Popup Panel" in _safe_node_name(w)
                        ),
                        None,
                    ),
                    timeout=6.0,
                    interval=0.1,
                    description="declarative Popup panel 'E2E Popup Panel' top-level dialog",
                )
                popup_cells = [
                    _safe_node_name(n)
                    for n in find_all(popup_win, role="table cell", max_depth=8)
                ]
                self.assertTrue(
                    any("popup_val_ok" in c for c in popup_cells),
                    f"Expected 'popup_val_ok' inside Popup panel table, got: {popup_cells[:20]}",
                )
                _dismiss_dialogs(session.app, session.frame)

                # 2. Verify Bottom panel, Right panel, and 2D Canvas page tabs
                # exist.
                wait_for(
                    lambda: verify_declarative_surface_markers(
                        [_safe_node_name(t) for t in find_all(session.frame, role="page tab", max_depth=12)],
                        ("E2E Bottom Panel", "E2E Right Panel", "E2E 2D Canvas"),
                    )
                    == [],
                    timeout=6.0,
                    interval=0.15,
                    description="declarative Bottom, Right, and 2D Canvas page tabs rendered",
                )

                # 3. Select Bottom panel tab and verify rendered table cell.
                bottom_tab = find_first(session.frame, role="page tab", name="E2E Bottom Panel", max_depth=12)
                self.assertIsNotNone(bottom_tab)
                invoke_action(bottom_tab)
                wait_for(
                    lambda: any(
                        "bottom_val_ok" in _safe_node_name(c)
                        for c in find_all(session.frame, role="table cell", max_depth=12)
                    ),
                    timeout=5.0,
                    interval=0.15,
                    description="'bottom_val_ok' row rendered in E2E Bottom Panel",
                )

                # 4. Verify Right-rail panel ('Plugin Panels' dock -> 'E2E
                # Right Panel') rendered table cell.
                right_tab = find_first(session.frame, role="page tab", name="E2E Right Panel", max_depth=12)
                self.assertIsNotNone(right_tab)
                invoke_action(right_tab)
                wait_for(
                    lambda: any(
                        "right_val_ok" in _safe_node_name(c)
                        for c in find_all(session.frame, role="table cell", max_depth=12)
                    ),
                    timeout=5.0,
                    interval=0.15,
                    description="'right_val_ok' row rendered in E2E Right Panel",
                )

                # 5. Select 2D Canvas tab and verify non-zero rendered widget
                # geometry.
                canvas_tab = find_first(session.frame, role="page tab", name="E2E 2D Canvas", max_depth=12)
                self.assertIsNotNone(canvas_tab)
                invoke_action(canvas_tab)
                time.sleep(0.25)
                cext = canvas_tab.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                self.assertGreater(int(cext.width), 0, "E2E 2D Canvas tab has zero width")
                self.assertGreater(int(cext.height), 0, "E2E 2D Canvas tab has zero height")

                # 6. Verify status bar segment 'E2E-SURF-SEG' rendered.
                wait_for(
                    lambda: any("E2E-SURF-SEG" in t for t in _read_status_bar_texts(session.frame)),
                    timeout=5.0,
                    interval=0.1,
                    description="plugin status bar segment 'E2E-SURF-SEG' rendered",
                )

                # 7. Execute Tools -> Plugins -> 'E2E Surface Action' and
                # assert live log + status segment update!
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb)
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2)
                self.assertIsNotNone(tools_menu)
                plugins_sub = find_first(tools_menu, role="menu item", name="Plugins", max_depth=4)
                self.assertIsNotNone(plugins_sub)
                surf_act = find_first(plugins_sub, role="menu item", name="E2E Surface Action", max_depth=5)
                self.assertIsNotNone(surf_act, "Tools -> Plugins missing 'E2E Surface Action' command")
                self.assertTrue(is_enabled(surf_act), "'E2E Surface Action' command must be enabled")
                invoke_action(surf_act)

                wait_for(
                    lambda: "MENU_CMD_CLICKED|ok=1" in event_log.read_text(encoding="utf-8"),
                    timeout=5.0,
                    interval=0.1,
                    description="Tools -> Plugins -> E2E Surface Action callback executed",
                )
                wait_for(
                    lambda: any("E2E-SURF-RAN" in t for t in _read_status_bar_texts(session.frame)),
                    timeout=5.0,
                    interval=0.1,
                    description="status bar segment updated to 'E2E-SURF-RAN' after command execution",
                )
                _assert_frame_responsive(session.frame)


if __name__ == "__main__":
    unittest.main()
