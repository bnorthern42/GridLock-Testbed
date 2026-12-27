"""Helper utilities for e2e/debugger/test_gui_attach_core_and_remote.py."""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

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
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _finish_helper,
    _trigger_menu_subprocess,
    find_visible_dialog,
)
from e2e.pyatspi_smoke import _safe_node_name, _safe_node_role  # noqa: E402
from e2e.vcs.test_gui_git_vcs import _read_text_node  # noqa: E402


BROKEN_C_SOURCE = (
    "#include <stdio.h>\n"
    "\n"
    "int compute_value(int x) {\n"
    "    return x + 1;\n"
    "}\n"
    "\n"
    "int main(void) {\n"
    "    return undeclared_gridlock_symbol;\n"
    "}\n"
)

BROKEN_C_ERROR_LINE = 8


def check_ptrace_allowed(scope_text: str | None) -> tuple[bool, str]:
    """Parse /proc/sys/kernel/yama/ptrace_scope content and report whether
    non-child ptrace attach is allowed.
    """
    if scope_text is None:
        return True, "yama ptrace_scope absent (classic ptrace rules)"
    cleaned = str(scope_text).strip()
    if not cleaned:
        return True, "yama ptrace_scope absent or empty"
    try:
        scope = int(cleaned)
    except ValueError:
        return False, f"unrecognized ptrace_scope value: {cleaned!r}"
    if scope == 0:
        return True, "ptrace_scope=0 (classic ptrace permitted)"
    return False, f"ptrace_scope={scope} restricts attaching to non-child processes"


def read_host_ptrace_scope() -> str | None:
    """Read the host Yama ptrace_scope sysctl value if present.

    Returns:
        Raw contents of ``/proc/sys/kernel/yama/ptrace_scope``, or ``None`` if
        unavailable or unreadable.
    """
    p = Path("/proc/sys/kernel/yama/ptrace_scope")
    if not p.is_file():
        return None
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return None


def allocate_ephemeral_loopback_port() -> int:
    """Bind an ephemeral TCP port strictly on 127.0.0.1 loopback and return the
    port number.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def check_gdbserver_available(
    which_fn: Any = shutil.which,
) -> tuple[bool, str]:
    """Check whether gdbserver is available on PATH."""
    found = which_fn("gdbserver")
    if found:
        return True, str(found)
    return False, "gdbserver not found on PATH"


def parse_proc_tracer_pid(status_text: str | None) -> int | None:
    """Extract numeric TracerPid from Linux /proc/<pid>/status content."""
    if not status_text:
        return None
    m = re.search(r"^TracerPid:\s*(\d+)\b", status_text, re.MULTILINE)
    return int(m.group(1)) if m else None


def read_proc_tracer_pid(pid: int) -> int | None:
    """Read the ``TracerPid`` field from ``/proc/<pid>/status``.

    Args:
        pid: Target Linux process ID.

    Returns:
        Numeric tracer PID, or ``None`` if the process status is unavailable.
    """
    p = Path(f"/proc/{int(pid)}/status")
    if not p.is_file():
        return None
    try:
        return parse_proc_tracer_pid(p.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None


def validate_remote_toml_roundtrip(
    toml_path: str | Path,
    *,
    expected_endpoint: str,
    expected_symbol_binary: str | None = None,
    expected_protocol_mode: str = "remote",
) -> tuple[bool, str]:
    """Validate an exported GridLock remote.toml preset against expected loopback
    endpoint & schema.
    """
    p = Path(toml_path)
    if not p.is_file():
        return False, f"remote.toml not found: {p}"
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return False, f"remote.toml parse error: {exc}"
    if data.get("version") != 1:
        return False, f"expected version = 1, got {data.get('version')!r}"
    target = data.get("target")
    if not isinstance(target, dict):
        return False, "missing [target] table"
    ep = str(target.get("endpoints", "")).strip()
    if ep != expected_endpoint.strip():
        return False, f"expected endpoints={expected_endpoint!r}, got {ep!r}"
    proto = str(target.get("protocol_mode", "")).strip()
    if proto != expected_protocol_mode:
        return False, f"expected protocol_mode={expected_protocol_mode!r}, got {proto!r}"
    if expected_symbol_binary is not None:
        sym = str(target.get("symbol_binary", "")).strip()
        if sym != expected_symbol_binary.strip():
            return False, f"expected symbol_binary={expected_symbol_binary!r}, got {sym!r}"
    return True, "ok"


def write_attach_helper_c(tmp_dir: str | Path) -> Path:
    """Create a harmless sleeping C helper with a named loop function for live
    Attach/Detach verification.
    """
    out_dir = Path(tmp_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    src = (
        "#include <unistd.h>\n\n"
        "static volatile int g_attach_ticks = 0;\n\n"
        "__attribute__((noinline)) static void attach_helper_wait_loop(void) {\n"
        "    for (int i = 0; i < 120; ++i) {\n"
        "        g_attach_ticks = i + 1;\n"
        "        sleep(1);\n"
        "    }\n"
        "}\n\n"
        "int main(void) {\n"
        "    attach_helper_wait_loop();\n"
        "    return 0;\n"
        "}\n"
    )
    return atomic_write_text(out_dir / "attach_sleep_helper.c", src)


def _click_remote_tab_button_async(
    target_pid: int,
    button_substring: str,
) -> subprocess.Popen[str]:
    """Click a button on AttachProcessDialog's Remote Target tab without walking
    /proc tree cells.
    """
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app, _safe_children, _safe_node_name",
            "from e2e.common.pyatspi_harness import find_first, invoke_action",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "needle = sys.argv[2]",
            "btn = None",
            "for i in range(app.childCount):",
            "    w = app.getChildAtIndex(i)",
            "    if 'attach' not in _safe_node_name(w).lower():",
            "        continue",
            "    layered = find_first(w, role='layered pane', max_depth=3)",
            "    pages = _safe_children(layered) if layered is not None else []",
            "    if len(pages) >= 2:",
            "        for ch in _safe_children(pages[1]):",
            "            if needle in _safe_node_name(ch):",
            "                btn = ch",
            "                break",
            "    if btn is not None:",
            "        break",
            "if btn is None:",
            "    sys.exit(3)",
            "invoke_action(btn, 'Press')",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), button_substring],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
    )


def _collect_dock_texts(
    frame: Any,
    dock_name: str,
    *,
    max_depth: int = 8,
) -> list[str]:
    """Bring a tabbed dock to front (if needed) and collect non-empty
    item/cell/text strings inside it.
    """
    tab = find_first(frame, role="page tab", name=dock_name, max_depth=6)
    if tab is not None and "selected" not in get_state_names(tab):
        try:
            invoke_action(tab)
            time.sleep(0.2)
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    panel = find_first(frame, role="panel", name=dock_name, max_depth=4)
    if panel is None:
        return []
    out: list[str] = []
    for node in find_all(panel, max_depth=max_depth):
        role = _safe_node_role(node).lower()
        if role not in ("table cell", "tree item", "list item", "label", "text"):
            continue
        name = _safe_node_name(node).strip()
        if name:
            out.append(name)
        elif role == "text":
            txt = _read_text_node(node, max_chars=2048).strip()
            if txt:
                out.append(txt)
    return out


def write_broken_c_fixture(tmp_dir: str | Path) -> tuple[Path, int]:
    """Create a disposable C file with a deterministic compiler error on a known
    1-based line number.
    """
    out_dir = Path(tmp_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    c_path = out_dir / "broken_demo.c"
    c_path.write_text(BROKEN_C_SOURCE, encoding="utf-8")
    return c_path, BROKEN_C_ERROR_LINE


def parse_build_error_line(text: str, filename: str) -> tuple[str, int] | None:
    """Extract (filename, 1-based line_number) from GCC/Clang compiler diagnostic
    output.
    """
    if not text or not filename:
        return None
    escaped = re.escape(Path(filename).name)
    pattern = re.compile(rf"(?:^|[/\\\s\"'])({escaped}):(\d+)(?::\d+)?:\s*(?:fatal\s+)?error:", re.MULTILINE)
    m = pattern.search(text)
    if not m:
        return None
    return m.group(1), int(m.group(2))


def write_workspace_source_map_toml(
    ws_dir: str | Path,
    remote_prefix: str,
    local_dir: str | Path,
) -> Path:
    """Write canonical schema_version = 1 [debugger.source_map] into
    <ws_dir>/.gridlock/workspace.toml.
    """
    ws_root = Path(ws_dir).resolve()
    gl_dir = ws_root / ".gridlock"
    gl_dir.mkdir(parents=True, exist_ok=True)
    esc_remote = str(remote_prefix).replace("\\", "\\\\").replace('"', '\\"')
    esc_local = str(Path(local_dir).resolve()).replace("\\", "\\\\").replace('"', '\\"')
    toml_text = (
        "schema_version = 1\n\n"
        "[debugger.source_map]\n"
        f'"{esc_remote}" = "{esc_local}"\n'
    )
    return atomic_write_text(gl_dir / "workspace.toml", toml_text)


def verify_launch_config_toml(
    settings_path: str | Path,
    expected_name: str,
    *,
    expected_args: str | None = None,
    expected_mpi_ranks: int | None = None,
    expected_env: Mapping[str, str] | None = None,
) -> bool:
    """Verify .gridlock/settings.toml contains a [[launch_config]] entry with
    canonical camelCase keys.
    """
    p = Path(settings_path)
    if not p.is_file():
        return False
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False

    entries = data.get("launch_config")
    if not isinstance(entries, list):
        return False
    for item in entries:
        if not isinstance(item, dict):
            continue
        if str(item.get("name", "")).strip() != expected_name:
            continue
        if expected_args is not None:
            if "programArgs" not in item:
                return False
            if str(item.get("programArgs", "")).strip() != expected_args.strip():
                return False
        if expected_mpi_ranks is not None:
            if "mpiRanks" not in item:
                return False
            try:
                if int(item["mpiRanks"]) != int(expected_mpi_ranks):
                    return False
            except (TypeError, ValueError):
                return False
        if expected_env is not None:
            env_tbl = item.get("env")
            if not isinstance(env_tbl, dict):
                return False
            for k, v in expected_env.items():
                if str(env_tbl.get(k, "")) != str(v):
                    return False
        return True
    return False


def format_attach_remote_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for Prompt 48 checks."""
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _is_showing(node: Any) -> bool:
    st = get_state_names(node)
    return "visible" in st and "showing" in st


def _terminate_child_cleanly(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
    except OSError:
        # Best-effort process cleanup; ignore exit/timeout race.
        pass


def _find_table_by_header_local(
    container: Any,
    header_name: str,
    *,
    max_depth: int = 18,
) -> Any | None:
    for role in ("table", "tree table", "tree"):
        for tbl in find_all(container, role=role, max_depth=max_depth):
            for hrole in ("table column header", "column header"):
                if find_first(tbl, role=hrole, name=header_name, max_depth=3) is not None:
                    return tbl
    return None


def _select_bottom_build_tab(frame: Any) -> None:
    for tl in find_all(frame, role="page tab list", max_depth=10):
        tab = find_first(tl, role="page tab", name="Build", max_depth=2)
        if tab is not None:
            try:
                invoke_action(tab, "Press")
            except Exception:
                invoke_action(tab)
            time.sleep(0.25)
            return


def _close_gridlock_cleanly(
    session: GridLockSession,
    timeout: float = 8.0,
) -> None:
    """Close GridLock via File -> Exit so closeEvent() reaps debugger children
    cleanly.
    """
    if session.pid is None or session.proc is None or session.proc.poll() is not None:
        return
    helper = _trigger_menu_subprocess(session.pid, "File", "Exit")
    try:
        deadline = time.monotonic() + float(timeout)
        confirmed = False
        while time.monotonic() < deadline:
            if session.proc.poll() is not None:
                break
            if not confirmed:
                quit_dlg = find_visible_dialog(session.app, session.frame, title_contains="Quit")
                if quit_dlg is not None:
                    yes_btn = (
                        find_first(quit_dlg, role="button", name="Yes", max_depth=8)
                        or find_first(quit_dlg, role="button", name="OK", max_depth=8)
                        or find_first(quit_dlg, role="button", name="Exit", max_depth=8)
                    )
                    if yes_btn is not None and is_enabled(yes_btn):
                        try:
                            invoke_action(yes_btn, "Press")
                        except Exception as exc:
                            msg = str(exc).lower()
                            if (
                                "did not receive a reply" not in msg
                                and "disconnected" not in msg
                                and session.proc.poll() is None
                            ):
                                raise
                        confirmed = True
            time.sleep(0.1)
    finally:
        _finish_helper(helper)
    wait_for(
        lambda: session.proc is not None and session.proc.poll() is not None,
        timeout=timeout,
        interval=0.1,
        description="clean GridLock exit via File -> Exit",
    )


def discover_intel_mpi_target(
    repo_root: str | Path,
    *,
    env: Mapping[str, str] | None = None,
    which_fn: Callable[[str], str | None] | None = None,
) -> tuple[Path | None, str | None, str]:
    """Locate an Intel MPI matrix binary and Intel MPI Hydra launcher.

    Args:
        repo_root: Repository root containing ``build/matrix/``.
        env: Optional environment mapping (defaults to ``os.environ``).
        which_fn: Optional ``shutil.which`` override for offline testing.

    Returns:
        Tuple ``(binary_path, launcher_path, skip_reason)``. When both binary
        and launcher are present, ``skip_reason`` is empty.
    """
    root = Path(repo_root).resolve()
    matrix_root = root / "build" / "matrix"
    available = (
        sorted(p.name for p in matrix_root.iterdir() if p.is_dir())
        if matrix_root.is_dir()
        else []
    )
    intel_bin: Path | None = None
    for dname in available:
        if "intel" not in dname.lower() and "impi" not in dname.lower():
            continue
        dpath = matrix_root / dname
        for entry in sorted(dpath.iterdir()):
            if entry.is_file() and os.access(entry, os.X_OK) and entry.suffix == "":
                intel_bin = entry.resolve()
                break
        if intel_bin is not None:
            break

    if intel_bin is None:
        return (
            None,
            None,
            f"Intel MPI matrix binary not built under build/matrix/intel-mpi (present: {available})",
        )

    environ = env if env is not None else os.environ
    resolver = which_fn if which_fn is not None else shutil.which
    launcher: str | None = None
    env_launcher = environ.get("INTEL_MPIRUN", "").strip()
    if env_launcher and Path(env_launcher).is_file() and os.access(env_launcher, os.X_OK):
        launcher = str(Path(env_launcher).resolve())
    else:
        for cand in ("mpiexec.hydra", "mpiicx", "mpiicc"):
            hit = resolver(cand)
            if hit:
                launcher = hit
                break
    if launcher is None:
        oneapi_hydra = Path("/opt/intel/oneapi/mpi/latest/bin/mpiexec.hydra")
        if which_fn is None and oneapi_hydra.is_file() and os.access(oneapi_hydra, os.X_OK):
            launcher = str(oneapi_hydra)

    if launcher is None:
        return (
            intel_bin,
            None,
            "Intel MPI toolchain (mpiexec.hydra / mpiicx / mpiicc) not installed",
        )
    return intel_bin, launcher, ""


def find_hydra_pmi_proxy_pids(proc_root: Path = Path("/proc")) -> set[int]:
    """Return live non-zombie PIDs for ``hydra_pmi_proxy`` from ``proc_root``."""
    found: set[int] = set()
    if not proc_root.is_dir():
        return found
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat_txt = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lparen = stat_txt.find("(")
        rparen = stat_txt.rfind(")")
        if lparen < 0 or rparen <= lparen:
            continue
        comm = stat_txt[lparen + 1 : rparen]
        rest = stat_txt[rparen + 2 :].split()
        state = rest[0] if rest else ""
        if comm == "hydra_pmi_proxy" and state != "Z":
            found.add(int(entry.name))
    return found


def find_stale_psm3_shm_entries(shm_dir: Path = Path("/dev/shm")) -> set[str]:
    """Return all ``psm3_shm.*`` entry names currently present under ``shm_dir``."""
    if not shm_dir.is_dir():
        return set()
    return {
        entry.name
        for entry in shm_dir.iterdir()
        if entry.name.startswith("psm3_shm.")
    }
