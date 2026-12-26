"""Helper utilities for e2e/plugins/test_gui_lua_gl_api.py."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.editor.test_gui_search_everywhere import (  # noqa: E402
    _open_toolbar_search_everywhere,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


# Canonical 14 gl.* namespaces (103 total bound APIs) from
# plugins/gridlock_lua/LuaBindings*.cpp.
LUA_GL_NAMESPACES: dict[str, tuple[str, ...]] = {
    "api": (
        "abi_version",
        "log",
        "config_dir",
        "data_dir",
        "workspace_root",
        "is_workspace_trusted",
        "defer",
        "defer_fn",
    ),
    "keymap": (
        "register_command",
        "add_menu_separator",
        "set",
        "del",
        "register_group",
        "bind_snippet",
    ),
    "autocmd": (
        "create",
        "on",
        "delete",
    ),
    "buf": (
        "open_buffer",
        "open_virtual",
        "close_buffer",
        "active",
        "line_count",
        "get_lines",
        "set_lines",
        "get_cursor",
        "set_cursor",
        "create_namespace",
        "set_extmark",
        "clear_namespace",
        "set_fold",
        "toggle_fold",
        "add_inlay_hint",
        "clear_inlay_hints",
        "insert_snippet",
        "format",
    ),
    "regs": (
        "get",
        "set",
    ),
    "diag": (
        "set",
        "clear",
    ),
    "marks": (
        "set",
        "get",
        "del",
        "clear",
    ),
    "editor": (
        "vim_mode",
    ),
    "dbg": (
        "active_rank",
        "rank_count",
        "rank_state",
        "send_mi_async",
        "read_register",
        "read_memory",
        "register_type_visualizer",
        "set_rank_badge",
        "clear_rank_badge",
        "eval",
        "add_breakpoint",
        "event_points",
        "add_event_point",
        "timepoints",
        "collectives",
        "queues",
    ),
    "ui": (
        "create_panel",
        "update_panel_rows",
        "close_panel",
        "open_popup",
        "close_popup",
        "set_status_segment",
        "remove_status_segment",
        "prompt_input",
        "get_active_pane",
        "split_pane",
        "focus_pane",
        "close_pane",
        "add_menu_item",
        "add_menu_separator",
        "create_canvas",
        "canvas_draw",
        "canvas_heatmap",
        "canvas_blit",
        "canvas_on_click",
        "canvas_on_key",
    ),
    "mcp": (
        "status",
        "register_tool",
        "unregister_tool",
        "register_resource",
        "unregister_resource",
    ),
    "git": (
        "send_email_available",
        "format_patch",
        "apply_patch",
        "am",
        "send_email",
    ),
    "colors": (
        "is_enabled",
        "get",
        "set",
        "clear",
        "reset_all",
        "list",
        "on_changed",
        "off_changed",
    ),
    "layout": (
        "list_panes",
        "get_pane_location",
        "move_pane",
        "pop_out",
        "redock",
    ),
}


def _lua_escape(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace('"', '\\"')


def find_mpi_workflow_example(
    gridlock_root: str | Path | None = None,
) -> Path | None:
    """Locate plugins/examples/mpi_workflow_lua/init.lua under sibling Gridlock."""
    candidates: list[Path] = []
    if gridlock_root is not None:
        candidates.append(Path(gridlock_root).resolve() / "plugins" / "examples" / "mpi_workflow_lua" / "init.lua")
    else:
        candidates.append((REPO_ROOT.parent / "Gridlock").resolve() / "plugins" / "examples" / "mpi_workflow_lua" / "init.lua")
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def generate_gl_probe_script(
    tmp_dir: str | Path,
    report_path: str | Path,
    *,
    defer_sentinel_path: str | Path | None = None,
    filename: str = "init.lua",
) -> Path:
    """Write a self-verifying Lua script that probes all 14 gl.* namespaces safely
    with pcall.
    """
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    esc_report = _lua_escape(str(Path(report_path).resolve()))
    esc_defer = _lua_escape(str(Path(defer_sentinel_path).resolve())) if defer_sentinel_path else ""

    ns_table_lines: list[str] = []
    for ns, apis in LUA_GL_NAMESPACES.items():
        api_list = ", ".join(f'"{a}"' for a in apis)
        ns_table_lines.append(f'  ["{ns}"] = {{ {api_list} }},')
    ns_spec_lua = "\n".join(ns_table_lines)

    src = f"""-- Self-verifying E2E Lua probe exercising all 14 gl.* namespaces safely with pcall.
local REPORT_PATH = "{esc_report}"
local DEFER_SENTINEL = "{esc_defer}"

local EXPECTED_SPECS = {{
{ns_spec_lua}
}}

local function json_escape(s)
  s = tostring(s or "")
  s = s:gsub("\\\\", "\\\\\\\\"):gsub('"', '\\\\"'):gsub("\\n", "\\\\n"):gsub("\\r", "\\\\r"):gsub("\\t", "\\\\t")
  return '"' .. s .. '"'
end

local function json_str_array(arr)
  local parts = {{}}
  for i = 1, #arr do
    parts[i] = json_escape(arr[i])
  end
  return "[" .. table.concat(parts, ",") .. "]"
end

local results = {{}}
local probe_buf_id = nil
local probe_ns_id = nil

local function check_namespace_api(ns_name)
  local expected = EXPECTED_SPECS[ns_name] or {{}}
  local tbl = (type(gl) == "table") and gl[ns_name] or nil
  local present = 0
  local missing = {{}}
  for _, api_name in ipairs(expected) do
    local ok_type = false
    if type(tbl) == "table" then
      local v = tbl[api_name]
      if api_name == "abi_version" then
        ok_type = (type(v) == "string" and #v > 0) or (type(v) == "number")
      else
        ok_type = (type(v) == "function")
      end
    end
    if ok_type then
      present = present + 1
    else
      missing[#missing + 1] = api_name
    end
  end
  return {{
    present = present,
    expected = #expected,
    missing = missing,
    call_ok = false,
    error = "",
  }}
end

local function run_ns(ns_name, fn)
  local entry = check_namespace_api(ns_name)
  local ok, err = pcall(fn)
  entry.call_ok = ok and true or false
  if not ok then
    entry.error = tostring(err)
  end
  results[ns_name] = entry
end

-- 1. gl.api / gl.core
run_ns("api", function()
  local av = gl.api.abi_version
  assert((type(av) == "string" and #av > 0) or (type(av) == "number" and av > 0), "abi_version invalid: " .. tostring(av))
  gl.api.log("info", "e2e_lua_gl_probe:start")
  assert(type(gl.api.config_dir()) == "string" and #gl.api.config_dir() > 0, "config_dir empty")
  assert(type(gl.api.data_dir()) == "string", "data_dir not string")
  assert(type(gl.api.workspace_root()) == "string", "workspace_root not string")
  assert(type(gl.api.is_workspace_trusted()) == "boolean", "is_workspace_trusted not boolean")
  gl.api.defer(40, function()
    if DEFER_SENTINEL ~= "" then
      local df = io.open(DEFER_SENTINEL, "w")
      if df then
        df:write("defer_fired=1\\n")
        df:close()
      end
    end
  end)
end)

-- 2. gl.keymap
run_ns("keymap", function()
  gl.keymap.register_command("e2e.lua.probe_cmd", "E2E Lua Probe Command", function()
    gl.api.log("info", "e2e_lua_probe_cmd_invoked")
  end, "Exercises gl.keymap.register_command")
  gl.keymap.set("normal", "<leader>lp", "e2e.lua.probe_cmd", {{ desc = "Lua probe keymap" }})
  gl.keymap.del("normal", "<leader>lp")
  gl.keymap.register_group("normal", "<leader>l", "+LuaProbe")
  gl.keymap.add_menu_separator("Tools/E2E Lua Probe")
end)

-- 3. gl.autocmd
run_ns("autocmd", function()
  local h1 = gl.autocmd.create("ThemeChanged", {{
    pattern = "*",
    priority = 10,
    group = "e2e_lua_probe",
    callback = function() end,
  }})
  local h2 = gl.autocmd.on("RankStopped", {{
    pattern = "*",
    priority = 15,
    group = "e2e_lua_probe",
    callback = function() end,
  }})
  assert(h1 ~= nil, "autocmd.create returned nil")
  gl.autocmd.delete(h1)
  if h2 ~= nil then
    gl.autocmd.delete(h2)
  end
end)

-- 4. gl.buf
run_ns("buf", function()
  probe_buf_id = gl.buf.open_virtual("gridlock://e2e-lua-gl-probe", "Lua 14-NS Probe", {{ scratch = true }})
  assert(probe_buf_id ~= nil and probe_buf_id > 0, "open_virtual failed")
  gl.buf.set_lines(probe_buf_id, 0, -1, {{ "lua_line_1", "lua_line_2", "lua_line_3" }})
  local cnt = gl.buf.line_count(probe_buf_id)
  assert(cnt == 3, "expected 3 lines, got " .. tostring(cnt))
  local got = gl.buf.get_lines(probe_buf_id, 0, 2)
  assert(type(got) == "table" and #got >= 2, "get_lines failed")
  gl.buf.set_cursor(probe_buf_id, 1, 0)
  local _c1, _c2 = gl.buf.get_cursor(probe_buf_id)
  probe_ns_id = gl.buf.create_namespace("e2e.lua.gl.probe")
  assert(probe_ns_id ~= nil and probe_ns_id > 0, "create_namespace failed")
  gl.buf.set_extmark(probe_buf_id, probe_ns_id, {{
    line = 1,
    col = 0,
    sign_text = "LU",
    sign_hl = "accent",
    virt_text = "[Lua14]",
    virt_text_hl = "info",
  }})
  gl.buf.add_inlay_hint(probe_buf_id, {{ line = 1, col = 0, label = ": lua14", kind = "type" }})
  gl.buf.clear_inlay_hints(probe_buf_id)
  gl.buf.clear_namespace(probe_buf_id, probe_ns_id)
  local _act = gl.buf.active()
end)

-- 5. gl.regs
run_ns("regs", function()
  assert(gl.regs.set("q", "lua_reg_probe_ok"), "regs.set returned false")
  local val = gl.regs.get("q")
  assert(val == "lua_reg_probe_ok", "regs.get mismatch: " .. tostring(val))
end)

-- 6. gl.diag
run_ns("diag", function()
  assert(probe_buf_id ~= nil and probe_ns_id ~= nil, "probe buffer/ns missing")
  gl.diag.set(probe_buf_id, probe_ns_id, {{
    {{ line = 1, col = 0, end_col = 4, severity = "warning", code = "LUA-E2E", message = "Lua diag probe" }},
  }})
  gl.diag.clear(probe_buf_id, probe_ns_id)
end)

-- 7. gl.marks
run_ns("marks", function()
  assert(probe_buf_id ~= nil, "probe buffer missing")
  assert(gl.marks.set("M", probe_buf_id, 1, 0), "marks.set failed")
  local info = gl.marks.get("M")
  assert(type(info) == "table", "marks.get did not return table")
  gl.marks.del("M")
end)

-- 8. gl.editor
run_ns("editor", function()
  local vm = gl.editor.vim_mode()
  assert(type(vm) == "boolean", "editor.vim_mode did not return boolean")
end)

-- 9. gl.dbg / gl.mpi
run_ns("dbg", function()
  local _ar = gl.dbg.active_rank()
  local _rc = gl.dbg.rank_count()
  local _rs = gl.dbg.rank_state(0)
  assert(type(gl.dbg.event_points()) == "table", "event_points not table")
  assert(type(gl.dbg.timepoints()) == "table", "timepoints not table")
  assert(type(gl.dbg.collectives()) == "table", "collectives not table")
  assert(type(gl.dbg.queues()) == "table", "queues not table")
  gl.dbg.set_rank_badge(0, "LUA")
  gl.dbg.clear_rank_badge(0)
  gl.dbg.register_type_visualizer({{
    id = "e2e.lua.vis",
    type_regex = "E2eLuaProbeMatrix",
    priority = 10,
    format = function() return "lua_vis_ok" end,
  }})
end)

-- 10. gl.ui (panels, canvas, status, panes, menu)
run_ns("ui", function()
  local tp = gl.ui.create_panel({{
    key = "e2e.lua.table",
    title = "Lua Probe Table",
    kind = "table",
    dock = "bottom",
    columns = {{ "Namespace", "Status" }},
  }})
  assert(tp ~= nil and tp > 0, "create_panel failed")
  gl.ui.update_panel_rows(tp, {{
    {{ id = "r1", cells = {{ "gl.ui", "OK" }}, color = "info" }},
  }})
  local cp = gl.ui.create_canvas({{
    key = "e2e.lua.canvas",
    title = "Lua Probe Canvas",
    dock = "bottom",
  }})
  assert(cp ~= nil and cp > 0, "create_canvas failed")
  gl.ui.canvas_draw(cp, {{
    {{ op = "clear", fill = "#101820ff" }},
    {{ op = "rect", x = 2, y = 2, w = 24, h = 12, fill = "#22aa88ff" }},
  }})
  gl.ui.canvas_heatmap(cp, {{ {{ 0.0, 0.5 }}, {{ 0.5, 1.0 }} }})
  gl.ui.set_status_segment("e2e.lua.status", "LUA-GL-14", {{
    color = "accent",
    tooltip = "14 gl.* namespaces verified",
  }})
  local _pane = gl.ui.get_active_pane()
  gl.ui.add_menu_item("Tools/E2E Lua Probe", "E2E Lua Probe Item", function() end, {{
    id = "e2e.lua.menu_probe_item",
  }})
  gl.ui.add_menu_separator("Tools/E2E Lua Probe")
end)

-- 11. gl.mcp
run_ns("mcp", function()
  local st = gl.mcp.status()
  assert(type(st) == "table" and st.available == true, "mcp.status unavailable")
  local ok_t = gl.mcp.register_tool({{
    name = "e2e_lua_probe_tool",
    description = "E2E Lua MCP tool probe",
    read_only = true,
  }}, function()
    return {{ ok = true }}
  end)
  assert(ok_t == true, "mcp.register_tool failed")
  assert(gl.mcp.unregister_tool("e2e_lua_probe_tool") == true, "mcp.unregister_tool failed")
  local ok_r = gl.mcp.register_resource({{
    uri_suffix = "e2e_lua_probe_res",
    name = "E2E Lua Probe Res",
    mime_type = "application/json",
  }}, function()
    return '{{"ok":true}}'
  end)
  assert(ok_r == true, "mcp.register_resource failed")
  assert(gl.mcp.unregister_resource("e2e_lua_probe_res") == true, "mcp.unregister_resource failed")
end)

-- 12. gl.git
run_ns("git", function()
  local avail = gl.git.send_email_available()
  assert(type(avail) == "boolean", "git.send_email_available did not return boolean")
end)

-- 13. gl.colors
run_ns("colors", function()
  local en = gl.colors.is_enabled()
  assert(type(en) == "boolean", "colors.is_enabled did not return boolean")
  local lst, lst_err = gl.colors.list()
  assert(
    type(lst) == "table" or (lst == nil and type(lst_err) == "string" and #lst_err > 0),
    "colors.list unexpected return: " .. tostring(lst) .. " / " .. tostring(lst_err)
  )
  local tok = gl.colors.on_changed(function() end)
  if tok ~= nil then
    gl.colors.off_changed(tok)
  end
  if type(lst) == "table" then
    local set_ok = gl.colors.set("main.c", "#33AA88")
    if set_ok then
      local got = gl.colors.get("main.c")
      assert(type(got) == "string" and #got > 0, "colors.get failed after set")
      gl.colors.clear("main.c")
    end
  end
end)

-- 14. gl.layout / gl.ui.panes
run_ns("layout", function()
  local panes = gl.layout.list_panes()
  assert(type(panes) == "table", "layout.list_panes did not return table")
  if #panes > 0 then
    local loc = gl.layout.get_pane_location(panes[1])
    assert(type(loc) == "string" and #loc > 0, "layout.get_pane_location failed")
  end
end)

local alias_core = (type(gl.core) == "table" and type(gl.core.log) == "function")
local alias_mpi = (type(gl.mpi) == "table" and type(gl.mpi.active_rank) == "function")
local alias_ui_panes = (type(gl.ui) == "table" and type(gl.ui.panes) == "table" and type(gl.ui.panes.list_panes) == "function")

local ns_json_parts = {{}}
for ns_name, _ in pairs(EXPECTED_SPECS) do
  local e = results[ns_name] or {{ present = 0, expected = 0, missing = {{}}, call_ok = false, error = "not run" }}
  ns_json_parts[#ns_json_parts + 1] = string.format(
    '%s:{{"present":%d,"expected":%d,"missing":%s,"call_ok":%s,"error":%s}}',
    json_escape(ns_name),
    e.present,
    e.expected,
    json_str_array(e.missing),
    e.call_ok and "true" or "false",
    json_escape(e.error)
  )
end

local payload = string.format(
  '{{"abi_version":%s,"aliases":{{"core":%s,"mpi":%s,"ui_panes":%s}},"namespaces":{{%s}}}}',
  json_escape((type(gl.api) == "table" and gl.api.abi_version) or ""),
  alias_core and "true" or "false",
  alias_mpi and "true" or "false",
  alias_ui_panes and "true" or "false",
  table.concat(ns_json_parts, ",")
)

local rf = assert(io.open(REPORT_PATH, "w"))
rf:write(payload)
rf:close()
gl.api.log("info", "e2e_lua_gl_probe:done")
"""
    return atomic_write_text(out_dir / filename, src)


def parse_gl_probe_report(path_or_text: str | Path) -> dict[str, Any]:
    """Parse JSON report produced by the 14-namespace Lua probe script."""
    if isinstance(path_or_text, Path) or (
        isinstance(path_or_text, str) and not path_or_text.lstrip().startswith("{")
    ):
        raw = Path(path_or_text).read_text(encoding="utf-8")
    else:
        raw = str(path_or_text)
    data = json.loads(raw)
    ns_map = data.get("namespaces", {})
    aliases_raw = data.get("aliases", {})
    aliases = {
        "core": bool(aliases_raw.get("core")),
        "mpi": bool(aliases_raw.get("mpi")),
        "ui_panes": bool(aliases_raw.get("ui_panes")),
    }

    namespaces: dict[str, dict[str, Any]] = {}
    passing: list[str] = []
    failing: list[str] = []
    missing_ns: list[str] = []
    missing_apis: list[str] = []

    for ns in LUA_GL_NAMESPACES:
        if ns not in ns_map:
            missing_ns.append(ns)
            namespaces[ns] = {
                "ok": False,
                "present": 0,
                "expected": len(LUA_GL_NAMESPACES[ns]),
                "missing": list(LUA_GL_NAMESPACES[ns]),
                "call_ok": False,
                "error": "namespace missing from report",
            }
            missing_apis.extend(f"gl.{ns}.{a}" for a in LUA_GL_NAMESPACES[ns])
            continue
        entry = ns_map[ns]
        miss = list(entry.get("missing") or [])
        call_ok = bool(entry.get("call_ok"))
        err = str(entry.get("error") or "")
        ok = (len(miss) == 0) and call_ok
        namespaces[ns] = {
            "ok": ok,
            "present": int(entry.get("present", 0)),
            "expected": int(entry.get("expected", len(LUA_GL_NAMESPACES[ns]))),
            "missing": miss,
            "call_ok": call_ok,
            "error": err,
        }
        if ok:
            passing.append(ns)
        else:
            failing.append(ns)
        missing_apis.extend(f"gl.{ns}.{a}" for a in miss)

    all_passed = (
        not missing_ns
        and not failing
        and not missing_apis
        and all(aliases.values())
    )
    return {
        "abi_version": data.get("abi_version", 0),
        "aliases": aliases,
        "namespaces": namespaces,
        "passing_namespaces": passing,
        "failing_namespaces": failing,
        "missing_namespaces": missing_ns,
        "missing_apis": missing_apis,
        "all_passed": all_passed,
    }


def format_lua_gl_report(parsed: Mapping[str, Any]) -> str:
    """Format a compact per-namespace summary table for the 14 gl.* namespaces."""
    ns_map = parsed.get("namespaces", {})
    missing_set = set(parsed.get("missing_namespaces", []))
    rows: list[tuple[str, str, str, str]] = []
    for ns in LUA_GL_NAMESPACES:
        info = ns_map.get(ns, {})
        coverage = f"{info.get('present', 0)}/{info.get('expected', len(LUA_GL_NAMESPACES[ns]))}"
        if ns in missing_set:
            status = "MISSING"
            detail = "not in report"
        elif info.get("ok"):
            status = "PASS"
            detail = "all APIs bound & callable"
        else:
            status = "FAIL"
            miss = info.get("missing") or []
            err = info.get("error") or ""
            detail = f"missing={miss} err={err}".strip()
        rows.append((f"gl.{ns}", coverage, status, detail))

    headers = ("namespace", "apis", "status", "details")
    widths = [max(len(headers[i]), *(len(r[i]) for r in rows)) for i in range(4)]
    lines = [
        " | ".join(f"{headers[i]:<{widths[i]}}" for i in range(4)),
        "-+-".join("-" * widths[i] for i in range(4)),
    ]
    for r in rows:
        lines.append(" | ".join(f"{r[i]:<{widths[i]}}" for i in range(4)))
    return "\n".join(lines)


def _count_menu_items_matching(frame: Any, exact_name: str) -> int:
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        return 0
    return sum(
        1
        for node in find_all(mb, role="menu item", max_depth=7)
        if _safe_node_name(node).strip() == exact_name
    )


def _invoke_reload_lua_configuration(sess: GridLockSession) -> str:
    """Invoke lua.reload_init ('Reload Lua Configuration') via Tools -> Plugins or
    Search Everywhere.
    """
    mb = find_first(sess.frame, role="menu bar", max_depth=3)
    if mb is not None:
        reload_item = find_first(mb, role="menu item", name="Reload Lua Configuration", max_depth=6)
        if reload_item is not None and is_enabled(reload_item):
            invoke_action(reload_item)
            return "menu"

    wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
    dlg, search_edit, _plist, _esc = _open_toolbar_search_everywhere(sess, wid)
    search_edit.queryEditableText().setTextContents(">Reload Lua Configuration")
    time.sleep(0.35)
    xdotool = shutil.which("xdotool")
    if xdotool:
        subprocess.run([xdotool, "key", "Return"], shell=False, check=False, timeout=4.0)
    else:
        item = find_first(dlg, role="list item", name_regex=r"Reload Lua Configuration", max_depth=8)
        if item is None:
            raise AssertionError("Search Everywhere did not expose 'Reload Lua Configuration'")
        invoke_action(item)
    return "search_everywhere"


def _count_search_everywhere_command_hits(
    sess: GridLockSession,
    query: str,
    needle: str,
) -> int:
    """Open Search Everywhere, query a command, count matching rows, and dismiss
    via Escape.
    """
    wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
    dlg, search_edit, _plist, esc_btn = _open_toolbar_search_everywhere(sess, wid)
    try:
        search_edit.queryEditableText().setTextContents(query)
        time.sleep(0.35)
        items = find_all(dlg, role="list item", max_depth=8)
        return sum(1 for it in items if needle in _safe_node_name(it))
    finally:
        xdotool = shutil.which("xdotool")
        if xdotool:
            subprocess.run([xdotool, "key", "Escape"], shell=False, check=False, timeout=4.0)
        elif esc_btn is not None:
            invoke_action(esc_btn)
        time.sleep(0.2)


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
