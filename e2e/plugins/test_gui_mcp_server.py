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
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


MCP_PROTOCOL_VERSION: str = "2025-03-26"
MCP_PERMISSION_DENIED_CODE: int = -32003
MCP_LOOPBACK_HOST: str = "127.0.0.1"
MCP_DEFAULT_PORT: int = 7331

EXPECTED_MCP_TOOLS: tuple[str, ...] = (
    "get_session_status",
    "list_ranks",
    "get_call_stack",
    "evaluate_expression",
    "list_variables",
    "set_breakpoint",
    "remove_breakpoint",
    "step_execution",
    "get_mpi_diagnostics",
    "get_openmp_state",
    "list_loaded_plugins",
)

EXPECTED_MCP_RESOURCES: tuple[str, ...] = (
    "gridlock://session/summary",
    "gridlock://mpi/queues",
    "gridlock://openmp/teams",
    "gridlock://diagnostics/report",
)


def build_jsonrpc_request(
    req_id: int | str | None,
    method: str,
    params: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 request (or notification when req_id is None)."""
    msg: dict[str, Any] = {"jsonrpc": "2.0", "method": str(method)}
    if req_id is not None:
        msg["id"] = req_id
    if params is not None:
        msg["params"] = dict(params)
    return msg


def encode_jsonrpc_line(payload: Mapping[str, Any]) -> bytes:
    """Encode a JSON-RPC 2.0 object as compact newline-delimited UTF-8 bytes."""
    return (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")


def encode_jsonrpc_content_length(payload: Mapping[str, Any]) -> bytes:
    """Encode a JSON-RPC 2.0 object using LSP/MCP Content-Length header framing."""
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    return header + body


def parse_jsonrpc_response(raw: bytes | str) -> dict[str, Any]:
    """Parse a JSON-RPC 2.0 message from either newline-delimited JSON or
    Content-Length framing.
    """
    data = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
    stripped = data.lstrip()
    if stripped.lower().startswith(b"content-length:"):
        sep_idx = stripped.find(b"\r\n\r\n")
        if sep_idx < 0:
            raise ValueError("Incomplete Content-Length header frame")
        header_block = stripped[:sep_idx].decode("ascii", errors="replace")
        length: int | None = None
        for line in header_block.splitlines():
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1].strip())
        if length is None or length < 0:
            raise ValueError(f"Invalid Content-Length header: {header_block!r}")
        body = stripped[sep_idx + 4 : sep_idx + 4 + length]
        if len(body) < length:
            raise ValueError(f"Truncated Content-Length body: expected {length}, got {len(body)}")
        text = body.decode("utf-8")
    else:
        text = stripped.decode("utf-8").strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON-RPC payload: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON-RPC object, got {type(parsed).__name__}")
    return parsed


def verify_mcp_tool_inventory(
    tools: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Assert all 11 built-in GridLock MCP tools are exposed in tools/list or
    /discover.
    """
    names = [str(t.get("name", "")).strip() for t in tools if isinstance(t, Mapping)]
    name_set = set(names)
    missing = [expected for expected in EXPECTED_MCP_TOOLS if expected not in name_set]
    return {
        "ok": not missing,
        "count": len(names),
        "missing": missing,
        "present": sorted(name_set),
    }


def verify_mcp_resources(
    resources: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Assert all 4 built-in gridlock:// resources are exposed in resources/list
    or /discover.
    """
    uris = [str(r.get("uri", "")).strip() for r in resources if isinstance(r, Mapping)]
    uri_set = set(uris)
    missing = [expected for expected in EXPECTED_MCP_RESOURCES if expected not in uri_set]
    return {
        "ok": not missing,
        "count": len(uris),
        "missing": missing,
        "present": sorted(uri_set),
    }


def verify_readonly_rejection(response: Mapping[str, Any]) -> dict[str, Any]:
    """Verify a JSON-RPC 2.0 response rejected a mutating tool with MCP
    permission-denied (-32003).
    """
    err = response.get("error")
    if not isinstance(err, Mapping):
        return {"rejected": False, "code": None, "message": "", "reason": "missing error object"}
    code = err.get("code")
    message = str(err.get("message", ""))
    msg_low = message.lower()
    has_ro_msg = any(tok in msg_low for tok in ("read-only", "read-write", "permission", "side effect"))
    rejected = (code == MCP_PERMISSION_DENIED_CODE) and has_ro_msg
    return {
        "rejected": rejected,
        "code": code,
        "message": message,
        "reason": "" if rejected else f"unexpected code={code!r} message={message!r}",
    }


def parse_raw_http_response(raw_bytes: bytes) -> dict[str, Any]:
    """Parse raw HTTP/1.1 response bytes into status code, headers dict, and
    decoded body text.
    """
    sep = raw_bytes.find(b"\r\n\r\n")
    if sep < 0:
        raise ValueError(f"Malformed HTTP response (missing CRLFCRLF): {raw_bytes[:120]!r}")
    head = raw_bytes[:sep].decode("latin-1")
    body_bytes = raw_bytes[sep + 4 :]
    lines = head.split("\r\n")
    m = re.match(r"^HTTP/\d+\.\d+\s+(\d{3})\b", lines[0].strip())
    if not m:
        raise ValueError(f"Malformed HTTP status line: {lines[0]!r}")
    status = int(m.group(1))
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return {
        "status": status,
        "headers": headers,
        "body": body_bytes.decode("utf-8", errors="replace"),
    }


def format_mcp_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for MCP stdio and loopback SSE security
    checks.
    """
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _snapshot_pids(names: Sequence[str] = ("gridlock", "gdb")) -> set[int]:
    """Return current PIDs matching any process comm in names via /proc."""
    wanted = {n.lower() for n in names}
    found: set[int] = set()
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return found
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip().lower()
        except OSError:
            continue
        if comm in wanted:
            found.add(int(entry.name))
    return found


def _raw_loopback_http_request(
    port: int,
    method: str,
    path: str,
    *,
    headers: Mapping[str, str] | None = None,
    body: bytes = b"",
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Send an explicit HTTP/1.1 request strictly to 127.0.0.1:<port> without
    external DNS lookups.
    """
    hdrs = dict(headers or {})
    if "Host" not in hdrs and "host" not in {k.lower() for k in hdrs}:
        hdrs["Host"] = f"{MCP_LOOPBACK_HOST}:{port}"
    if body and "content-length" not in {k.lower() for k in hdrs}:
        hdrs["Content-Length"] = str(len(body))
    if "connection" not in {k.lower() for k in hdrs}:
        hdrs["Connection"] = "close"

    req_lines = [f"{method.upper()} {path} HTTP/1.1"]
    for k, v in hdrs.items():
        req_lines.append(f"{k}: {v}")
    raw_req = ("\r\n".join(req_lines) + "\r\n\r\n").encode("latin-1") + body

    with socket.create_connection((MCP_LOOPBACK_HOST, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(raw_req)
        chunks: list[bytes] = []
        while True:
            try:
                part = sock.recv(8192)
            except socket.timeout:
                break
            if not part:
                break
            chunks.append(part)
    return parse_raw_http_response(b"".join(chunks))


def _is_loopback_port_open(port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((MCP_LOOPBACK_HOST, port), timeout=timeout):
            return True
    except OSError:
        return False


class _McpStdioClient:
    """Non-blocking context-managed client for headless `gridlock --mcp-stdio`
    subprocesses.
    """

    def __init__(
        self,
        gridlock_bin: str | Path,
        config_dir: Path,
        *,
        allow_write: bool = False,
        target_bin: Path | None = None,
        cwd: Path | None = None,
    ) -> None:
        self.gridlock_bin = str(gridlock_bin)
        self.config_dir = config_dir
        self.allow_write = allow_write
        self.target_bin = target_bin
        self.cwd = cwd or REPO_ROOT
        self.proc: subprocess.Popen[bytes] | None = None
        self._buf = bytearray()

    def __enter__(self) -> "_McpStdioClient":
        cmd = [self.gridlock_bin, "--config-dir", str(self.config_dir), "--mcp-stdio"]
        if self.allow_write:
            cmd.append("--mcp-allow-write")
        if self.target_bin is not None:
            cmd.append(str(self.target_bin))

        env = dict(os.environ)
        env["CI"] = "true"
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["QT_LOGGING_RULES"] = "*.debug=false;qt.qpa.*=false"

        self.proc = subprocess.Popen(
            cmd,
            cwd=str(self.cwd),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
        return self

    def send_raw(self, raw_bytes: bytes) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        self.proc.stdin.write(raw_bytes)
        self.proc.stdin.flush()

    def _read_more(self, deadline: float) -> bool:
        assert self.proc is not None and self.proc.stdout is not None
        remaining = max(0.0, deadline - time.monotonic())
        if remaining <= 0.0:
            return False
        fd = self.proc.stdout.fileno()
        ready, _, _ = select.select([fd], [], [], min(remaining, 0.25))
        if not ready:
            return True
        chunk = os.read(fd, 8192)
        if not chunk:
            return False
        self._buf.extend(chunk)
        return True

    def recv_jsonrpc(self, timeout: float = 10.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            # Strip leading whitespace between frames.
            ws = 0
            while ws < len(self._buf) and self._buf[ws] in (9, 10, 13, 32):
                ws += 1
            if ws:
                del self._buf[:ws]

            if self._buf:
                low_prefix = bytes(self._buf[:16]).lower()
                if low_prefix.startswith(b"content-length:"):
                    sep = self._buf.find(b"\r\n\r\n")
                    if sep >= 0:
                        header_text = bytes(self._buf[:sep]).decode("ascii", errors="replace")
                        clen = None
                        for ln in header_text.splitlines():
                            if ln.lower().startswith("content-length:"):
                                clen = int(ln.split(":", 1)[1].strip())
                        if clen is not None and len(self._buf) >= sep + 4 + clen:
                            frame = bytes(self._buf[: sep + 4 + clen])
                            del self._buf[: sep + 4 + clen]
                            return parse_jsonrpc_response(frame)
                else:
                    nl = self._buf.find(b"\n")
                    if nl >= 0:
                        line = bytes(self._buf[:nl])
                        del self._buf[: nl + 1]
                        if line.strip():
                            return parse_jsonrpc_response(line)

            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out after {timeout}s waiting for JSON-RPC response (buffered={bytes(self._buf[:200])!r})"
                )
            if not self._read_more(deadline):
                if bytes(self._buf).strip():
                    rem = bytes(self._buf)
                    self._buf.clear()
                    return parse_jsonrpc_response(rem)
                raise EOFError("MCP stdio server closed stdout before returning a response")

    def request(
        self,
        req_id: int,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        content_length: bool = False,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        payload = build_jsonrpc_request(req_id, method, params)
        raw = encode_jsonrpc_content_length(payload) if content_length else encode_jsonrpc_line(payload)
        self.send_raw(raw)
        resp = self.recv_jsonrpc(timeout=timeout)
        if resp.get("id") != req_id:
            raise AssertionError(f"Mismatched JSON-RPC id: expected {req_id}, got {resp}")
        return resp

    def notify(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
    ) -> None:
        self.send_raw(encode_jsonrpc_line(build_jsonrpc_request(None, method, params)))

    def close(self, timeout: float = 6.0) -> int:
        if self.proc is None:
            return 0
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                self.proc.stdin.close()
        except OSError:
            # Best-effort filesystem cleanup; ignore missing/closed handle.
            pass
        try:
            rc = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                rc = self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                rc = self.proc.wait(timeout=3.0)
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                if stream and not stream.closed:
                    stream.close()
            except OSError:
                # Best-effort filesystem cleanup; ignore missing/closed handle.
                pass
        self.proc = None
        return rc

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


def _prepare_target_binary(ws_dir: Path) -> Path:
    """Copy build/bin/c17_demo into ws_dir (or compile a tiny debug helper if
    missing).
    """
    src_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
    if src_bin.is_file() and os.access(src_bin, os.X_OK):
        dst = ws_dir / "c17_demo"
        shutil.copy2(src_bin, dst)
        dst.chmod(0o755)
        return dst
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        raise unittest.SkipTest("Neither build/bin/c17_demo nor a C compiler is available")
    c_src = ws_dir / "mcp_target.c"
    c_src.write_text(
        "int main(int argc, char **argv) {\n"
        "    volatile int x = argc + 1;\n"
        "    (void)argv;\n"
        "    return (x > 0) ? 0 : 1;\n"
        "}\n",
        encoding="utf-8",
    )
    dst = ws_dir / "mcp_target"
    subprocess.run([cc, "-O0", "-g", str(c_src), "-o", str(dst)], check=True, shell=False, timeout=15)
    return dst


def _find_mcp_menu_item(frame: Any) -> Any:
    """Locate Tools -> Enable Localhost MCP Server (127.0.0.1 SSE) in the main
    menu bar.
    """
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        return None
    tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2)
    if tools_menu is None:
        return None
    item = find_first(
        tools_menu,
        role="check menu item",
        name_regex=r"Enable Localhost MCP Server",
        max_depth=4,
    )
    if item is None:
        item = find_first(
            tools_menu,
            role="menu item",
            name_regex=r"Enable Localhost MCP Server",
            max_depth=4,
        )
    return item


def _live_prereqs() -> tuple[bool, str]:
    if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
        return False, "Live tests skipped under GRIDLOCK_E2E_OFFLINE=1"
    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""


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
