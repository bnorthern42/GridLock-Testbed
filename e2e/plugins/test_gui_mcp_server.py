#!/usr/bin/env python3
"""Live E2E tests for GridLock MCP server (--mcp-stdio JSON-RPC 2.0 and
127.0.0.1:7331 SSE).
"""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
)
from e2e.plugins.mcp_server_helpers import (  # noqa: E402, F401
    _find_mcp_menu_item,
    _is_loopback_port_open,
    _live_prereqs,
    _McpStdioClient,
    _prepare_target_binary,
    _raw_loopback_http_request,
    _snapshot_pids,
    build_jsonrpc_request,
    encode_jsonrpc_content_length,
    encode_jsonrpc_line,
    EXPECTED_MCP_RESOURCES,
    EXPECTED_MCP_TOOLS,
    format_mcp_report,
    MCP_DEFAULT_PORT,
    MCP_LOOPBACK_HOST,
    MCP_PERMISSION_DENIED_CODE,
    MCP_PROTOCOL_VERSION,
    parse_jsonrpc_response,
    parse_raw_http_response,
    verify_mcp_resources,
    verify_mcp_tool_inventory,
    verify_readonly_rejection,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiMcpServerLive(unittest.TestCase):
    """Live tests for GridLock headless --mcp-stdio (ReadOnly & ReadWrite) and GUI
    127.0.0.1:7331 SSE.
    """

    gridlock_bin: str = ""
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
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
            print(f"\n[mcp_server] Coverage Summary:\n{format_mcp_report(cls._rows)}\n", flush=True)

    def test_01_mcp_stdio_readonly_protocol_tools_resources_and_guards(self) -> None:
        """Verify --mcp-stdio initialize, 11 tools, 4 gridlock:// resources, and
        ReadOnly write rejections.
        """
        pre_pids = _snapshot_pids()
        with tempfile.TemporaryDirectory(prefix="gridlock-mcp-ro-") as td:
            cfg_dir = Path(td) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            rc = -1
            with _McpStdioClient(self.gridlock_bin, cfg_dir, allow_write=False) as mcp:
                # 1. Initialize handshake (protocol 2025-03-26)
                init_resp = mcp.request(
                    1,
                    "initialize",
                    {"protocolVersion": MCP_PROTOCOL_VERSION, "clientInfo": {"name": "gridlock-e2e", "version": "1.0"}},
                )
                init_res = init_resp.get("result", {})
                self.assertEqual(init_res.get("protocolVersion"), MCP_PROTOCOL_VERSION)
                self.assertEqual(init_res.get("serverInfo", {}).get("name"), "gridlock-mcp")
                self.assertIn("tools", init_res.get("capabilities", {}))
                self.assertIn("resources", init_res.get("capabilities", {}))
                self.assertIn("read_only", str(init_res.get("instructions", "")).lower())

                # Notification (no id) must not emit a response; subsequent
                # ping verifies sync.
                mcp.notify("notifications/initialized")
                ping_resp = mcp.request(2, "ping")
                self.assertEqual(ping_resp.get("result"), {})

                # 2. tools/list -> all 11 built-in tools
                tools_resp = mcp.request(3, "tools/list")
                inv = verify_mcp_tool_inventory(tools_resp.get("result", {}).get("tools", []))
                self.assertTrue(inv["ok"], f"Missing built-in MCP tools: {inv}")
                self.assertGreaterEqual(inv["count"], 11)

                # 3. resources/list + resources/read for all 4 gridlock:// URIs
                res_list_resp = mcp.request(4, "resources/list")
                res_inv = verify_mcp_resources(res_list_resp.get("result", {}).get("resources", []))
                self.assertTrue(res_inv["ok"], f"Missing built-in gridlock:// resources: {res_inv}")

                req_id = 10
                for uri in EXPECTED_MCP_RESOURCES:
                    read_resp = mcp.request(req_id, "resources/read", {"uri": uri})
                    req_id += 1
                    contents = read_resp.get("result", {}).get("contents", [])
                    self.assertTrue(contents, f"Empty contents reading MCP resource {uri}: {read_resp}")
                    self.assertEqual(contents[0].get("uri"), uri)
                    self.assertEqual(contents[0].get("mimeType"), "application/json")
                    parsed_doc = json.loads(contents[0].get("text", ""))
                    self.assertIsInstance(parsed_doc, dict)

                # 4. ReadOnly mode blocks set_breakpoint, remove_breakpoint,
                # step_execution, and mutating evals
                blocked_calls = [
                    ("set_breakpoint", {"symbol": "main"}),
                    ("remove_breakpoint", {"symbol": "main"}),
                    ("step_execution", {"action": "step_over", "rank": 0}),
                    ("evaluate_expression", {"expression": "x = 1", "rank": 0}),
                    ("evaluate_expression", {"expression": "1 + 2", "rank": 0, "allow_side_effects": True}),
                ]
                for tool_name, tool_args in blocked_calls:
                    resp = mcp.request(
                        req_id,
                        "tools/call",
                        {"name": tool_name, "arguments": tool_args},
                    )
                    req_id += 1
                    verdict = verify_readonly_rejection(resp)
                    self.assertTrue(
                        verdict["rejected"],
                        f"ReadOnly mode failed to reject {tool_name}({tool_args}): {resp} ({verdict})",
                    )

                # 5. Content-Length framing round-trip check
                cl_ping = mcp.request(req_id, "ping", content_length=True)
                self.assertEqual(cl_ping.get("result"), {})

                rc = mcp.close()
            self.assertEqual(rc, 0, f"Expected clean exit rc=0 from --mcp-stdio, got {rc}")

        time.sleep(0.25)
        leaked = _snapshot_pids() - pre_pids
        self.assertEqual(leaked, set(), f"Orphan gridlock/gdb PIDs leaked after --mcp-stdio ReadOnly: {leaked}")
        self._rows.extend(
            [
                {
                    "check": "stdio_initialize_tools_resources",
                    "details": f"proto={MCP_PROTOCOL_VERSION}; 11 tools + 4 gridlock:// resources OK",
                    "status": "PASS",
                },
                {
                    "check": "stdio_readonly_write_guards",
                    "details": "set/remove_bp, step_execution & mutating eval rejected (-32003)",
                    "status": "PASS",
                },
            ]
        )

    def test_02_mcp_stdio_allow_write_executes_write_tools(self) -> None:
        """Verify --mcp-stdio --mcp-allow-write permits breakpoint, step, and
        mutating eval tools on target.
        """
        pre_pids = _snapshot_pids()
        with tempfile.TemporaryDirectory(prefix="gridlock-mcp-rw-") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            target_bin = _prepare_target_binary(ws_dir)

            rc = -1
            with _McpStdioClient(
                self.gridlock_bin,
                cfg_dir,
                allow_write=True,
                target_bin=target_bin,
                cwd=ws_dir,
            ) as mcp:
                init_resp = mcp.request(1, "initialize", {"protocolVersion": MCP_PROTOCOL_VERSION})
                self.assertIn("read_write", str(init_resp.get("result", {}).get("instructions", "")).lower())

                status_resp = mcp.request(2, "tools/call", {"name": "get_session_status", "arguments": {}})
                sc = status_resp.get("result", {}).get("structuredContent", {})
                self.assertEqual(sc.get("access_mode"), "read_write")
                self.assertTrue(sc.get("connected"), f"Expected connected debugger coordinator: {sc}")

                # Allow coordinator briefly to attach target binary before
                # dispatching write tools.
                time.sleep(0.5)

                bp_set = mcp.request(3, "tools/call", {"name": "set_breakpoint", "arguments": {"symbol": "main"}})
                self.assertNotIn("error", bp_set, f"set_breakpoint failed in ReadWrite mode: {bp_set}")
                bp_set_sc = bp_set.get("result", {}).get("structuredContent", {})
                self.assertFalse(bp_set.get("result", {}).get("isError", True))
                self.assertEqual(bp_set_sc.get("status"), "installed")
                self.assertEqual(bp_set_sc.get("symbol"), "main")

                bp_rem = mcp.request(4, "tools/call", {"name": "remove_breakpoint", "arguments": {"symbol": "main"}})
                self.assertNotIn("error", bp_rem, f"remove_breakpoint failed in ReadWrite mode: {bp_rem}")
                bp_rem_sc = bp_rem.get("result", {}).get("structuredContent", {})
                self.assertFalse(bp_rem.get("result", {}).get("isError", True))
                self.assertEqual(bp_rem_sc.get("status"), "removed")
                self.assertEqual(bp_rem_sc.get("symbol"), "main")

                step_resp = mcp.request(
                    5,
                    "tools/call",
                    {"name": "step_execution", "arguments": {"action": "pause", "rank": 0}},
                )
                self.assertNotIn("error", step_resp, f"step_execution failed in ReadWrite mode: {step_resp}")
                step_sc = step_resp.get("result", {}).get("structuredContent", {})
                self.assertFalse(step_resp.get("result", {}).get("isError", True))
                self.assertEqual(step_sc.get("status"), "dispatched")
                self.assertEqual(step_sc.get("action"), "pause")

                # Mutating eval MUST NOT be rejected with -32003 in ReadWrite
                # mode.
                mut_eval = mcp.request(
                    6,
                    "tools/call",
                    {"name": "evaluate_expression", "arguments": {"expression": "x = 1", "rank": 0, "allow_side_effects": True}},
                )
                self.assertNotEqual(
                    mut_eval.get("error", {}).get("code") if isinstance(mut_eval.get("error"), dict) else None,
                    MCP_PERMISSION_DENIED_CODE,
                    f"Mutating evaluate_expression must not return -32003 in ReadWrite mode: {mut_eval}",
                )

                rc = mcp.close()
            self.assertEqual(rc, 0, f"Expected clean exit rc=0 from --mcp-stdio --mcp-allow-write, got {rc}")

        time.sleep(0.35)
        leaked = _snapshot_pids() - pre_pids
        self.assertEqual(leaked, set(), f"Orphan gridlock/gdb PIDs leaked after --mcp-stdio ReadWrite: {leaked}")
        self._rows.append(
            {
                "check": "stdio_allow_write_tools",
                "details": "set_bp, remove_bp, step_execution & mutating eval permitted; 0 orphans",
                "status": "PASS",
            }
        )

    def test_03_gui_loopback_sse_and_anti_dns_rebinding(self) -> None:
        """Toggle GUI 127.0.0.1:7331 SSE server, verify /health & /discover 200,
        spoofed Host/Origin 403, and clean shutdown.
        """
        try:
            import pyatspi  # type: ignore[import-not-found]  # noqa: F401
        except ImportError as exc:
            self.skipTest(f"python3-pyatspi unavailable for GUI SSE toggle test: {exc}")

        if _is_loopback_port_open(MCP_DEFAULT_PORT):
            self.fail(f"Port {MCP_LOOPBACK_HOST}:{MCP_DEFAULT_PORT} is already in use before GUI MCP SSE test")

        pre_pids = _snapshot_pids()
        with tempfile.TemporaryDirectory(prefix="gridlock-mcp-sse-") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _assert_frame_responsive(sess.frame)
                mcp_item = _find_mcp_menu_item(sess.frame)
                self.assertIsNotNone(
                    mcp_item,
                    "Tools -> Enable Localhost MCP Server (127.0.0.1 SSE) menu item not found",
                )
                self.assertTrue(is_enabled(mcp_item), "MCP SSE toggle menu item is disabled")

                # 1. Toggle ON and wait for 127.0.0.1:7331 to listen.
                invoke_action(mcp_item)
                wait_for(
                    lambda: _is_loopback_port_open(MCP_DEFAULT_PORT),
                    timeout=6.0,
                    interval=0.1,
                    description=f"MCP SSE server listening on {MCP_LOOPBACK_HOST}:{MCP_DEFAULT_PORT}",
                )

                # 2. Verify GET /health -> HTTP 200
                health_resp = _raw_loopback_http_request(MCP_DEFAULT_PORT, "GET", "/health")
                self.assertEqual(health_resp["status"], 200, f"Expected 200 from /health: {health_resp}")
                health_json = json.loads(health_resp["body"])
                self.assertEqual(health_json.get("status"), "ok")
                self.assertEqual(health_json.get("bind"), MCP_LOOPBACK_HOST)
                self.assertEqual(health_json.get("port"), MCP_DEFAULT_PORT)
                self.assertEqual(health_json.get("accessMode"), "read_only")

                # 3. Verify GET /discover -> HTTP 200 with 11 tools + 4
                # resources
                disc_resp = _raw_loopback_http_request(MCP_DEFAULT_PORT, "GET", "/discover")
                self.assertEqual(disc_resp["status"], 200, f"Expected 200 from /discover: {disc_resp}")
                disc_json = json.loads(disc_resp["body"])
                self.assertEqual(disc_json.get("protocolVersion"), MCP_PROTOCOL_VERSION)
                self.assertTrue(verify_mcp_tool_inventory(disc_json.get("tools", []))["ok"])
                self.assertTrue(verify_mcp_resources(disc_json.get("resources", []))["ok"])

                # 4. Verify POST /message JSON-RPC ping -> HTTP 200
                ping_body = encode_jsonrpc_line(build_jsonrpc_request(100, "ping")).strip()
                msg_resp = _raw_loopback_http_request(
                    MCP_DEFAULT_PORT,
                    "POST",
                    "/message",
                    headers={"Content-Type": "application/json"},
                    body=ping_body,
                )
                self.assertEqual(msg_resp["status"], 200, f"Expected 200 from POST /message: {msg_resp}")
                self.assertEqual(json.loads(msg_resp["body"]).get("id"), 100)

                # 5. Anti-DNS-rebinding: spoofed Host and Origin headers MUST
                # return HTTP 403
                bad_host = _raw_loopback_http_request(
                    MCP_DEFAULT_PORT,
                    "GET",
                    "/health",
                    headers={"Host": "evil.example"},
                )
                self.assertEqual(
                    bad_host["status"],
                    403,
                    f"SECURITY VIOLATION: spoofed Host: evil.example was not rejected with 403: {bad_host}",
                )

                bad_origin = _raw_loopback_http_request(
                    MCP_DEFAULT_PORT,
                    "GET",
                    "/discover",
                    headers={"Host": f"{MCP_LOOPBACK_HOST}:{MCP_DEFAULT_PORT}", "Origin": "http://evil.example"},
                )
                self.assertEqual(
                    bad_origin["status"],
                    403,
                    f"SECURITY VIOLATION: spoofed Origin: http://evil.example was not rejected with 403: {bad_origin}",
                )

                bad_post = _raw_loopback_http_request(
                    MCP_DEFAULT_PORT,
                    "POST",
                    "/message",
                    headers={
                        "Host": "evil.example:7331",
                        "Origin": "https://evil.example",
                        "Content-Type": "application/json",
                    },
                    body=ping_body,
                )
                self.assertEqual(
                    bad_post["status"],
                    403,
                    f"SECURITY VIOLATION: spoofed POST /message Host+Origin not rejected with 403: {bad_post}",
                )

                # 6. Toggle OFF via menu item and verify port 7331 closes
                # cleanly.
                mcp_item_off = _find_mcp_menu_item(sess.frame)
                self.assertIsNotNone(mcp_item_off)
                invoke_action(mcp_item_off)
                wait_for(
                    lambda: not _is_loopback_port_open(MCP_DEFAULT_PORT),
                    timeout=6.0,
                    interval=0.1,
                    description=f"MCP SSE server port {MCP_DEFAULT_PORT} closed after toggle off",
                )
                _assert_frame_responsive(sess.frame)

        time.sleep(0.35)
        self.assertFalse(_is_loopback_port_open(MCP_DEFAULT_PORT), "Port 7331 remained open after GUI shutdown")
        leaked = _snapshot_pids() - pre_pids
        self.assertEqual(leaked, set(), f"Orphan gridlock/gdb PIDs leaked after GUI SSE test: {leaked}")
        self._rows.extend(
            [
                {
                    "check": "gui_sse_health_discover_message",
                    "details": "127.0.0.1:7331 /health, /discover (11t/4r), /message -> HTTP 200",
                    "status": "PASS",
                },
                {
                    "check": "gui_sse_anti_dns_rebinding",
                    "details": "spoofed Host/Origin evil.example -> HTTP 403; port closed & 0 orphans",
                    "status": "PASS",
                },
            ]
        )


if __name__ == "__main__":
    unittest.main()
