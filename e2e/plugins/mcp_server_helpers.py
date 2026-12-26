"""Helper utilities for e2e/plugins/test_gui_mcp_server.py."""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import find_first  # noqa: E402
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
