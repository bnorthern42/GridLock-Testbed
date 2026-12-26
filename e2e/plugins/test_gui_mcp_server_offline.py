#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_mcp_server.py (no display, network, or
GridLock binary required).
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.plugins.test_gui_mcp_server import (  # noqa: E402
    build_jsonrpc_request,
    encode_jsonrpc_content_length,
    encode_jsonrpc_line,
    EXPECTED_MCP_RESOURCES,
    EXPECTED_MCP_TOOLS,
    MCP_PERMISSION_DENIED_CODE,
    MCP_PROTOCOL_VERSION,
    parse_jsonrpc_response,
    parse_raw_http_response,
    verify_mcp_resources,
    verify_mcp_tool_inventory,
    verify_readonly_rejection,
)


class TestGuiMcpServerOffline(unittest.TestCase):
    """Verify JSON-RPC 2.0 framing, 11-tool inventory, 4-resource inventory, and
    ReadOnly rejection checks.
    """

    def test_jsonrpc_request_and_response_framing_helpers(self) -> None:
        req = build_jsonrpc_request(1, "initialize", {"protocolVersion": MCP_PROTOCOL_VERSION})
        self.assertEqual(req["jsonrpc"], "2.0")
        self.assertEqual(req["id"], 1)
        self.assertEqual(req["method"], "initialize")
        self.assertEqual(req["params"]["protocolVersion"], "2025-03-26")

        line_bytes = encode_jsonrpc_line(req)
        self.assertTrue(line_bytes.endswith(b"\n"))
        parsed_line = parse_jsonrpc_response(line_bytes)
        self.assertEqual(parsed_line["id"], 1)
        self.assertEqual(parsed_line["method"], "initialize")

        framed_bytes = encode_jsonrpc_content_length(req)
        self.assertTrue(framed_bytes.startswith(b"Content-Length: "))
        self.assertIn(b"\r\n\r\n", framed_bytes)
        parsed_framed = parse_jsonrpc_response(framed_bytes)
        self.assertEqual(parsed_framed["id"], 1)

        with self.assertRaises(ValueError):
            parse_jsonrpc_response(b"not-valid-json")

    def test_verify_mcp_tool_inventory_requires_all_11_builtin_tools(self) -> None:
        self.assertEqual(len(EXPECTED_MCP_TOOLS), 11)
        full_tools = [{"name": name, "inputSchema": {"type": "object"}} for name in EXPECTED_MCP_TOOLS]
        res = verify_mcp_tool_inventory(full_tools)
        self.assertTrue(res["ok"], f"Expected full 11-tool inventory to pass: {res}")
        self.assertEqual(res["missing"], [])
        self.assertEqual(res["count"], 11)

        # Extra plugin tools are allowed alongside the 11 built-ins.
        extra_res = verify_mcp_tool_inventory(full_tools + [{"name": "plugin.custom_tool"}])
        self.assertTrue(extra_res["ok"])
        self.assertEqual(extra_res["count"], 12)

        # Missing even one built-in tool must fail cleanly.
        incomplete = [t for t in full_tools if t["name"] != "set_breakpoint"]
        bad_res = verify_mcp_tool_inventory(incomplete)
        self.assertFalse(bad_res["ok"])
        self.assertEqual(bad_res["missing"], ["set_breakpoint"])

    def test_verify_mcp_resources_requires_all_4_gridlock_uris(self) -> None:
        self.assertEqual(len(EXPECTED_MCP_RESOURCES), 4)
        for uri in EXPECTED_MCP_RESOURCES:
            self.assertTrue(uri.startswith("gridlock://"))

        full_resources = [{"uri": uri, "mimeType": "application/json"} for uri in EXPECTED_MCP_RESOURCES]
        res = verify_mcp_resources(full_resources)
        self.assertTrue(res["ok"], f"Expected all 4 gridlock:// resources to pass: {res}")
        self.assertEqual(res["missing"], [])
        self.assertEqual(res["count"], 4)

        incomplete = [r for r in full_resources if r["uri"] != "gridlock://mpi/queues"]
        bad_res = verify_mcp_resources(incomplete)
        self.assertFalse(bad_res["ok"])
        self.assertEqual(bad_res["missing"], ["gridlock://mpi/queues"])

    def test_verify_readonly_rejection_checks_permission_denied_code_and_message(self) -> None:
        self.assertEqual(MCP_PERMISSION_DENIED_CODE, -32003)
        denied_resp = {
            "jsonrpc": "2.0",
            "id": 7,
            "error": {
                "code": -32003,
                "message": "Tool 'set_breakpoint' requires explicit read-write opt-in (server is in read-only mode).",
            },
        }
        ok = verify_readonly_rejection(denied_resp)
        self.assertTrue(ok["rejected"], f"Expected -32003 response to validate as rejected: {ok}")
        self.assertEqual(ok["code"], -32003)

        # Non-error result must NOT pass readonly rejection check.
        allowed_resp = {"jsonrpc": "2.0", "id": 7, "result": {"isError": False}}
        not_rejected = verify_readonly_rejection(allowed_resp)
        self.assertFalse(not_rejected["rejected"])

        # Wrong error code (e.g. -32601 method not found) must NOT count as
        # readonly rejection.
        wrong_code = {
            "jsonrpc": "2.0",
            "id": 7,
            "error": {"code": -32601, "message": "Unknown method"},
        }
        self.assertFalse(verify_readonly_rejection(wrong_code)["rejected"])

    def test_parse_raw_http_response_parses_200_and_403_payloads(self) -> None:
        raw_200 = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: 15\r\n"
            b"Connection: close\r\n\r\n"
            b'{"status":"ok"}'
        )
        r200 = parse_raw_http_response(raw_200)
        self.assertEqual(r200["status"], 200)
        self.assertEqual(json.loads(r200["body"]), {"status": "ok"})

        raw_403 = (
            b"HTTP/1.1 403 Forbidden\r\n"
            b"Content-Type: application/json\r\n"
            b"Connection: close\r\n\r\n"
            b'{"error":"Non-loopback Host or Origin rejected"}'
        )
        r403 = parse_raw_http_response(raw_403)
        self.assertEqual(r403["status"], 403)
        self.assertIn("Non-loopback", r403["body"])


if __name__ == "__main__":
    unittest.main()
