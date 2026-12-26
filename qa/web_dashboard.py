#!/usr/bin/env python3
"""GridLock Local QA Web Dashboard (qa/web_dashboard.py).

Zero-dependency Python 3 stdlib HTTP server (ThreadingHTTPServer) serving a
responsive dark-mode dashboard, SQLite run metrics, real-time SSE log streaming
(GET /api/run/stream), Stop Run cancellation, and a full stdout/stderr + visual
artifact inspector. Zero pip packages, zero CDN links."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.db import open_qa_db  # noqa: E402
from qa.qa_runner import (  # noqa: E402
    ALLOWED_SUITES,
    MATRIX_PROFILES,
    PROFILE_PATTERN,
    detect_sibling_gridlock_bin,
    resolve_workspace_root,
)
from qa.report_gen import (  # noqa: E402
    build_run_metrics,
    generate_csv_report,
    generate_gnuplot_script,
    generate_html_report,
    generate_json_report,
    generate_junit_xml,
    generate_markdown_report,
    render_gnuplot_png_bytes,
    render_svg_donut,
    render_svg_duration_bars,
    render_svg_trend_line,
)
from qa.web_dashboard_assets import DASHBOARD_HTML  # noqa: E402, F401


MAX_OUTPUT_BYTES = 512 * 1024


MIME_OVERRIDES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webm": "video/webm",
    ".mp4": "video/mp4",
    ".log": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


def _truncate_output(text: str) -> str:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= MAX_OUTPUT_BYTES:
        return text
    return raw[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace") + "\n[truncated output exceeding 512 KB]"


def _validate_suite_and_profile(suite: str, profile: str) -> str | None:
    if suite not in ALLOWED_SUITES:
        return f"Invalid suite '{suite}'. Allowed suites: {', '.join(ALLOWED_SUITES)}"
    if profile and (not PROFILE_PATTERN.match(profile) or ".." in profile):
        return "Invalid profile: must match ^[a-zA-Z0-9._-]+$ without '..'"
    return None


def _resolve_confined_artifact(
    artifacts_root: Path,
    raw_path: str,
) -> tuple[int, Path | None]:
    prefix = "/artifacts/"
    if not raw_path.startswith(prefix):
        return 404, None
    remainder = raw_path[len(prefix) :]
    if not remainder:
        return 400, None

    decoded = unquote(remainder)
    if "\x00" in decoded or "\\" in decoded:
        return 403, None
    if ".." in decoded.split("/"):
        return 403, None

    root_resolved = artifacts_root.resolve()
    candidate = (root_resolved / decoded.lstrip("/")).resolve()
    if not candidate.is_relative_to(root_resolved):
        return 403, None
    if not candidate.exists():
        return 404, None
    if not candidate.is_file():
        return 403, None
    return 200, candidate


class _DashboardServer(ThreadingHTTPServer):
    """Threaded local HTTP server backing the offline QA dashboard."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        *,
        db_path: Path,
        artifacts_dir: Path,
        workspace_root: Path,
        runner_path: Path,
    ) -> None:
        self.db_path = db_path
        self.artifacts_dir = artifacts_dir
        self.workspace_root = workspace_root
        self.runner_path = runner_path
        super().__init__(server_address, handler_cls)


class _DashboardHandler(BaseHTTPRequestHandler):
    """HTTP request handler serving dashboard assets, JSON APIs, and SSE."""

    server: _DashboardServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress default stderr HTTP access logs during automated runs."""
        return

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_sse(self, event_name: str, payload: dict[str, Any]) -> bool:
        frame = f"event: {event_name}\ndata: {json.dumps(payload)}\n\n".encode("utf-8")
        try:
            self.wfile.write(frame)
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    def do_GET(self) -> None:
        """Serve the dashboard HTML, JSON query endpoints, and artifacts."""
        raw_url = self.path or "/"
        raw_path = raw_url.split("?", 1)[0]

        if raw_path == "/artifacts" or raw_path.startswith("/artifacts/"):
            status, target = _resolve_confined_artifact(self.server.artifacts_dir, raw_path)
            if status != 200 or target is None:
                self._send_json(status, {"error": "Artifact access denied or not found"})
                return
            ext = target.suffix.lower()
            ctype = MIME_OVERRIDES.get(ext) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
            return

        if raw_path == "/":
            body = DASHBOARD_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if raw_path == "/api/config":
            detected = (
                os.environ.get("GRIDLOCK_BIN", "").strip()
                or detect_sibling_gridlock_bin(self.server.workspace_root)
            )
            self._send_json(
                200,
                {
                    "workspace_root": str(self.server.workspace_root),
                    "detected_gridlock_bin": detected,
                    "suites": list(ALLOWED_SUITES),
                    "profiles": list(MATRIX_PROFILES),
                },
            )
            return

        if raw_path == "/api/runs":
            with open_qa_db(self.server.db_path) as db:
                self._send_json(
                    200,
                    {
                        "runs": db.list_runs(50),
                        "metrics": db.get_metrics(),
                    },
                )
            return

        run_match = re.match(r"^/api/runs/([0-9]+)$", raw_path)
        if run_match:
            run_id = int(run_match.group(1))
            with open_qa_db(self.server.db_path) as db:
                detail = db.get_run_details(run_id)
            if detail is None:
                self._send_json(404, {"error": f"Run {run_id} not found"})
                return
            self._send_json(200, detail)
            return

        if raw_path == "/api/metrics":
            self._handle_metrics(raw_url)
            return

        report_match = re.match(r"^/api/report/([0-9]+)$", raw_path)
        if report_match:
            self._handle_report(int(report_match.group(1)), raw_url)
            return

        if raw_path == "/api/run/stream":
            self._handle_sse_stream(raw_url)
            return

        self._send_json(404, {"error": "Not found"})

    def _handle_metrics(self, raw_url: str) -> None:
        qs = parse_qs(urlparse(raw_url).query, keep_blank_values=True)
        suite = (qs.get("suite", [""])[0] or "").strip() or None
        limit_raw = (qs.get("limit", ["20"])[0] or "20").strip()
        run_id_raw = (qs.get("run_id", [""])[0] or "").strip()

        try:
            limit = max(1, min(200, int(limit_raw)))
        except ValueError:
            self._send_json(400, {"error": "Invalid limit parameter"})
            return

        run_id: int | None = None
        if run_id_raw:
            try:
                run_id = int(run_id_raw)
            except ValueError:
                self._send_json(400, {"error": "Invalid run_id parameter"})
                return

        with open_qa_db(self.server.db_path) as db:
            try:
                metrics = build_run_metrics(db.conn, run_id, suite=suite, trend_limit=limit)
            except LookupError as exc:
                self._send_json(404, {"error": str(exc)})
                return

        svgs = {
            "donut": render_svg_donut(
                metrics["pass_count"], metrics["fail_count"], metrics["skip_count"]
            ),
            "duration_bars": render_svg_duration_bars(metrics["test_cases"]),
            "trend_line": render_svg_trend_line(
                metrics["trend"],
                excluded_dry_runs=int(metrics.get("excluded_dry_runs", 0) or 0),
            ),
        }
        self._send_json(
            200,
            {
                "metrics": metrics,
                "svgs": svgs,
                "gnuplot_available": bool(shutil.which("gnuplot")),
            },
        )

    def _handle_report(self, run_id: int, raw_url: str) -> None:
        qs = parse_qs(urlparse(raw_url).query, keep_blank_values=True)
        fmt = (qs.get("format", ["html"])[0] or "html").strip().lower()
        download_raw = (qs.get("download", [""])[0] or "").strip().lower()
        disposition = "attachment" if download_raw in ("1", "true") else "inline"

        if fmt not in ("html", "json", "csv", "md", "junit", "gnuplot", "gnuplot_png"):
            self._send_json(
                400,
                {
                    "error": (
                        f"Invalid format '{fmt}'. Expected html, json, csv, md, junit, "
                        "gnuplot, or gnuplot_png"
                    )
                },
            )
            return

        with open_qa_db(self.server.db_path) as db:
            try:
                metrics = build_run_metrics(db.conn, run_id)
            except LookupError as exc:
                self._send_json(404, {"error": str(exc)})
                return

        if fmt == "html":
            body = generate_html_report(metrics).encode("utf-8")
            ctype = "text/html; charset=utf-8"
            fname = f"report_run_{run_id}.html"
        elif fmt == "json":
            body = generate_json_report(metrics).encode("utf-8")
            ctype = "application/json; charset=utf-8"
            fname = f"report_run_{run_id}.json"
        elif fmt == "csv":
            body = generate_csv_report(metrics).encode("utf-8")
            ctype = "text/csv; charset=utf-8"
            fname = f"report_run_{run_id}.csv"
        elif fmt == "md":
            body = generate_markdown_report(metrics).encode("utf-8")
            ctype = "text/markdown; charset=utf-8"
            fname = f"report_run_{run_id}.md"
        elif fmt == "junit":
            body = generate_junit_xml(metrics).encode("utf-8")
            ctype = "application/xml; charset=utf-8"
            fname = f"report_run_{run_id}.xml"
        elif fmt == "gnuplot":
            body = generate_gnuplot_script(metrics, output_prefix=f"report_run_{run_id}").encode(
                "utf-8"
            )
            ctype = "text/plain; charset=utf-8"
            fname = f"report_run_{run_id}.gp"
        else:
            png_data = render_gnuplot_png_bytes(metrics)
            if png_data is None:
                self._send_json(503, {"error": "gnuplot is not installed or failed to render PNG"})
                return
            body = png_data
            ctype = "image/png"
            fname = f"report_run_{run_id}_gnuplot.png"

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition", f'{disposition}; filename="{fname}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        """Handle ``POST /api/run`` requests and stream live SSE progress."""
        raw_path = (self.path or "/").split("?", 1)[0]
        if raw_path != "/api/run":
            self._send_json(404, {"error": "Not found"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 32768:
                self._send_json(413, {"error": "Request body too large"})
                return
            raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            body = json.loads(raw_body or "{}")
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
        except Exception:
            self._send_json(400, {"error": "Invalid JSON request body"})
            return

        suite = str(body.get("suite") or "").strip()
        profile = str(body.get("profile") or "").strip()
        err = _validate_suite_and_profile(suite, profile)
        if err:
            self._send_json(400, {"error": err})
            return

        dry_run = bool(body.get("dry_run", body.get("dryRun", False)))
        gl_provided = "gridlock_bin" in body or "gridlockBin" in body
        gridlock_bin = str(body.get("gridlock_bin", body.get("gridlockBin", "")) or "").strip()

        cmd = [
            sys.executable,
            str(self.server.runner_path),
            "--suite",
            suite,
            "--db",
            str(self.server.db_path),
            "--artifacts-dir",
            str(self.server.artifacts_dir),
        ]
        if profile:
            cmd.extend(["--profile", profile])
        if gridlock_bin:
            cmd.extend(["--gridlock", gridlock_bin])
        if dry_run:
            cmd.append("--dry-run")

        env = {
            **os.environ,
            "CI": "true",
            "GIT_PAGER": "cat",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if gl_provided:
            env["GRIDLOCK_BIN"] = gridlock_bin

        proc = subprocess.run(
            cmd,
            cwd=str(self.server.workspace_root),
            env=env,
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        )

        with open_qa_db(self.server.db_path) as db:
            latest = db.list_runs(1)
        run_id = latest[0]["id"] if latest else None

        self._send_json(
            200,
            {
                "ok": proc.returncode == 0,
                "exit_code": proc.returncode,
                "run_id": run_id,
                "stdout": _truncate_output(proc.stdout or ""),
                "stderr": _truncate_output(proc.stderr or ""),
            },
        )

    def _handle_sse_stream(self, raw_url: str) -> None:
        parsed = urlparse(raw_url)
        qs = parse_qs(parsed.query, keep_blank_values=True)
        suite = (qs.get("suite", [""])[0] or "").strip()
        profile = (qs.get("profile", [""])[0] or "").strip()
        err = _validate_suite_and_profile(suite, profile)
        if err:
            self._send_json(400, {"error": err})
            return

        gridlock_bin = (qs.get("gridlock_bin", [""])[0] or "").strip()
        dry_run_raw = (qs.get("dry_run", [""])[0] or "").strip().lower()
        dry_run = dry_run_raw in ("1", "true")

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        if not self._send_sse(
            "start",
            {
                "suite": suite,
                "profile": profile,
                "dry_run": dry_run,
                "gridlock_bin": gridlock_bin,
            },
        ):
            return

        cmd = [
            sys.executable,
            "-u",
            str(self.server.runner_path),
            "--suite",
            suite,
            "--db",
            str(self.server.db_path),
            "--artifacts-dir",
            str(self.server.artifacts_dir),
        ]
        if profile:
            cmd.extend(["--profile", profile])
        if gridlock_bin:
            cmd.extend(["--gridlock", gridlock_bin])
        if dry_run:
            cmd.append("--dry-run")

        env = {
            **os.environ,
            "CI": "true",
            "GIT_PAGER": "cat",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if "gridlock_bin" in qs:
            env["GRIDLOCK_BIN"] = gridlock_bin

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.server.workspace_root),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                shell=False,
            )
        except OSError as exc:
            self._send_sse("error", {"message": str(exc)})
            return

        q: queue.Queue[tuple[str, str | None]] = queue.Queue()

        def _reader(stream_name: str, pipe: Any) -> None:
            try:
                for line in iter(pipe.readline, ""):
                    q.put((stream_name, line))
            finally:
                pipe.close()
                q.put((stream_name, None))

        t_out = threading.Thread(target=_reader, args=("stdout", proc.stdout), daemon=True)
        t_err = threading.Thread(target=_reader, args=("stderr", proc.stderr), daemon=True)
        t_out.start()
        t_err.start()

        stdout_acc: list[str] = []
        eof_count = 0
        disconnected = False

        while eof_count < 2:
            try:
                stream_name, chunk = q.get(timeout=0.5)
            except queue.Empty:
                if proc.poll() is not None and not t_out.is_alive() and not t_err.is_alive():
                    break
                continue

            if chunk is None:
                eof_count += 1
                continue

            if stream_name == "stdout":
                stdout_acc.append(chunk)
            if not self._send_sse("log", {"stream": stream_name, "chunk": chunk}):
                disconnected = True
                break

        if disconnected:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            return

        rc = proc.wait()
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)

        run_id: int | None = None
        m = re.search(r"Run ID:\s*([0-9]+)", "".join(stdout_acc))
        if m:
            run_id = int(m.group(1))

        self._send_sse(
            "done",
            {
                "ok": rc == 0,
                "exit_code": rc,
                "run_id": run_id,
            },
        )


def create_dashboard_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    db_path: str | Path | None = None,
    artifacts_dir: str | Path | None = None,
    workspace_root: str | Path | None = None,
) -> _DashboardServer:
    """Create a configured local QA dashboard server bound to ``host:port``.

    Args:
        host: Bind address (defaults to ``127.0.0.1`` loopback).
        port: TCP port (``0`` allocates an ephemeral port).
        db_path: Optional SQLite results database path.
        artifacts_dir: Optional QA artifacts root directory.
        workspace_root: Optional repository root directory.

    Returns:
        Bound ``_DashboardServer`` instance ready to call ``serve_forever()``.
    """
    root = Path(workspace_root).resolve() if workspace_root else resolve_workspace_root()
    resolved_db = (root / db_path).resolve() if db_path is not None else (root / "qa_results" / "results.db")
    resolved_art = (
        (root / artifacts_dir).resolve()
        if artifacts_dir is not None
        else (root / "qa_results" / "artifacts")
    )
    resolved_art.mkdir(parents=True, exist_ok=True)
    runner_path = QA_DIR / "qa_runner.py"
    return _DashboardServer(
        (host, int(port)),
        _DashboardHandler,
        db_path=resolved_db,
        artifacts_dir=resolved_art,
        workspace_root=root,
        runner_path=runner_path,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint launching the local GridLock QA web dashboard.

    Args:
        argv: Optional CLI argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Exit code ``0`` after clean server shutdown.
    """
    parser = argparse.ArgumentParser(description="GridLock Local QA Web Dashboard (Python 3 stdlib)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", default=None, help="SQLite DB path (default: qa_results/results.db)")
    parser.add_argument(
        "--artifacts-dir", default=None, help="Artifacts root (default: qa_results/artifacts)"
    )
    args = parser.parse_args(argv)

    server = create_dashboard_server(
        host=args.host,
        port=args.port,
        db_path=args.db,
        artifacts_dir=args.artifacts_dir,
    )
    actual_host, actual_port = server.server_address
    print(f"[web_dashboard] Listening on http://{actual_host}:{actual_port}", flush=True)
    print(f"[web_dashboard] SQLite DB    : {server.db_path}", flush=True)
    print(f"[web_dashboard] Artifacts Dir: {server.artifacts_dir}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        # Graceful Ctrl+C shutdown.
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
