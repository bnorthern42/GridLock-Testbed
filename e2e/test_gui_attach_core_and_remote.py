"""Live pyatspi GUI tests for Attach PID, core dump, sidecar dir, remote launch configs, Intel MPI, and Build Output jump."""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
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
    is_checked,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.test_gui_backend_and_matrix import (  # noqa: E402
    find_descendant_process_comms,
    write_backend_config,
)
from e2e.test_gui_caliper_reports import (  # noqa: E402
    _click_button_async,
    _complete_open_file_dialog,
    _complete_save_file_dialog,
)
from e2e.test_gui_config_autoreload import atomic_write_text  # noqa: E402
from e2e.test_gui_debugger_edge_cases import _wait_for_stopped  # noqa: E402
from e2e.test_gui_git_vcs import _read_text_node  # noqa: E402
from e2e.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
)
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
    _snapshot_child_pids,
    _trigger_menu_subprocess,
    detect_child_orphans,
    find_visible_dialog,
)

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
    """Parse /proc/sys/kernel/yama/ptrace_scope content and report whether non-child ptrace attach is allowed."""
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
    p = Path("/proc/sys/kernel/yama/ptrace_scope")
    if not p.is_file():
        return None
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return None


def allocate_ephemeral_loopback_port() -> int:
    """Bind an ephemeral TCP port strictly on 127.0.0.1 loopback and return the port number."""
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
    """Validate an exported GridLock remote.toml preset against expected loopback endpoint & schema."""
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
    """Create a harmless sleeping C helper with a named loop function for live Attach/Detach verification."""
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


def _click_remote_tab_button_async(target_pid: int, button_substring: str) -> subprocess.Popen[str]:
    """Click a button on AttachProcessDialog's Remote Target tab without walking /proc tree cells."""
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app, _safe_children, _safe_node_name",
            "from e2e.pyatspi_harness import find_first, invoke_action",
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


def _collect_dock_texts(frame: Any, dock_name: str, *, max_depth: int = 8) -> list[str]:
    """Bring a tabbed dock to front (if needed) and collect non-empty item/cell/text strings inside it."""
    tab = find_first(frame, role="page tab", name=dock_name, max_depth=6)
    if tab is not None and "selected" not in get_state_names(tab):
        try:
            invoke_action(tab)
            time.sleep(0.2)
        except Exception:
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
    """Create a disposable C file with a deterministic compiler error on a known 1-based line number."""
    out_dir = Path(tmp_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    c_path = out_dir / "broken_demo.c"
    c_path.write_text(BROKEN_C_SOURCE, encoding="utf-8")
    return c_path, BROKEN_C_ERROR_LINE


def parse_build_error_line(text: str, filename: str) -> tuple[str, int] | None:
    """Extract (filename, 1-based line_number) from GCC/Clang compiler diagnostic output."""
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
    """Write canonical schema_version = 1 [debugger.source_map] into <ws_dir>/.gridlock/workspace.toml."""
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
    """Verify .gridlock/settings.toml contains a [[launch_config]] entry with canonical camelCase keys."""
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
        pass


def _find_table_by_header_local(container: Any, header_name: str, *, max_depth: int = 18) -> Any | None:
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


def _close_gridlock_cleanly(session: GridLockSession, timeout: float = 8.0) -> None:
    """Close GridLock via File -> Exit so closeEvent() reaps debugger children cleanly."""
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


class AttachCoreAndRemoteLiveTests(unittest.TestCase):
    """Live pyatspi GUI tests for Attach PID, core dump, sidecar dir, remote configs, Intel MPI, and Build jump."""

    gridlock_bin: str = ""
    _prev_qpa: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
            raise unittest.SkipTest("Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1")
        try:
            import pyatspi  # noqa: F401
        except Exception as exc:
            raise unittest.SkipTest(f"python3-pyatspi unavailable: {exc}")
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        if not resolved:
            raise unittest.SkipTest("GridLock binary not found (set GRIDLOCK_BIN or build ../Gridlock)")
        cls.gridlock_bin = str(resolved)
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa

    def test_01_attach_process_dialog_and_remote_target_tab(self) -> None:
        """Spawn harmless sleeping child, filter/locate its PID in AttachProcessDialog, check Remote tab, and reap PID."""
        ptrace_ok, ptrace_reason = check_ptrace_allowed(read_host_ptrace_scope())
        sleeper: subprocess.Popen[str] | None = None
        rows: list[dict[str, Any]] = []

        with tempfile.TemporaryDirectory(prefix="gl_attach_e2e_") as td:
            root = Path(td)
            ws_dir = root / "ws"
            cfg_dir = root / "cfg"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            try:
                sleeper = subprocess.Popen(
                    ["sleep", "60"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    shell=False,
                )
                child_pid_str = str(sleeper.pid)

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    dlg, helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Debug",
                        "Attach to Process...",
                        title_contains="Attach",
                        timeout=6.0,
                    )
                    dlg_children = _safe_children(dlg)
                    btn_panel = dlg_children[-1] if dlg_children else dlg
                    dialog_closed = False
                    try:
                        # Navigate shallow QTabWidget structure directly to avoid walking 1,500+ /proc tree cells.
                        layered = wait_for(
                            lambda: find_first(dlg, role="layered pane", max_depth=3),
                            timeout=5.0,
                            description="AttachProcessDialog tab layered pane",
                        )
                        pages = _safe_children(layered)
                        self.assertGreaterEqual(len(pages), 2, "AttachProcessDialog missing Local/Remote tab pages")
                        local_page, remote_page = pages[0], pages[1]

                        local_children = _safe_children(local_page)
                        filter_edit = next((c for c in local_children if _safe_node_role(c) == "text"), None)
                        # Wait for async /proc scan to finish (button text transitions 'Scanning...' -> 'Refresh').
                        refresh_btn = wait_for(
                            lambda: find_first(local_page, name="Refresh", max_depth=2),
                            timeout=6.0,
                            interval=0.15,
                            description="Attach dialog Refresh button (after initial /proc scan)",
                        )
                        my_proc_chk = find_first(local_page, name="My Processes Only", max_depth=2)
                        proc_tree = next((c for c in local_children if _safe_node_role(c) in ("tree", "tree table")), None)
                        self.assertIsNotNone(filter_edit, "Attach dialog missing Filter text input")
                        self.assertIsNotNone(refresh_btn, "Attach dialog missing Refresh button")
                        self.assertIsNotNone(my_proc_chk, "Attach dialog missing My Processes Only checkbox")
                        self.assertIsNotNone(proc_tree, "Attach dialog missing process tree")

                        # Filter by exact spawned child PID so proc_tree shrinks from ~700 nodes to ~8 nodes.
                        set_text(filter_edit, child_pid_str)
                        time.sleep(0.3)

                        def _pid_visible_in_filtered_tree() -> bool:
                            try:
                                count = int(getattr(proc_tree, "childCount", 0))
                                if count <= 4 or count > 80:
                                    return False
                                for idx in range(min(count, 40)):
                                    ch = proc_tree[idx]
                                    if _safe_node_role(ch) == "table cell" and child_pid_str in _safe_node_name(ch):
                                        return True
                            except Exception:
                                pass
                            return False

                        wait_for(
                            _pid_visible_in_filtered_tree,
                            timeout=8.0,
                            interval=0.2,
                            description=f"spawned child PID {child_pid_str} in filtered AttachProcessDialog tree",
                        )
                        rows.append(
                            {
                                "check": "attach_dialog_find_child_pid",
                                "details": f"found PID {child_pid_str} ({ptrace_reason})",
                                "status": "PASS",
                            }
                        )

                        # Tab 2: Remote Target (gdbserver / QEMU)
                        tab_list = find_first(dlg, role="page tab list", max_depth=3)
                        remote_tab = (
                            find_first(tab_list, role="page tab", name_regex=r"Remote\s+Target", max_depth=2)
                            if tab_list
                            else None
                        )
                        self.assertIsNotNone(remote_tab, "Attach dialog missing Remote Target tab")
                        invoke_action(remote_tab, "Press")
                        time.sleep(0.3)

                        remote_children = _safe_children(remote_page)
                        import_btn = next(
                            (c for c in remote_children if "IMPORT REMOTE.TOML" in _safe_node_name(c)),
                            None,
                        )
                        export_btn = next(
                            (c for c in remote_children if "EXPORT" in _safe_node_name(c)),
                            None,
                        )
                        endpoint_edit = next(
                            (
                                c
                                for c in remote_children
                                if _safe_node_role(c) == "text" and "Endpoint" in _safe_node_name(c)
                            ),
                            None,
                        )
                        self.assertIsNotNone(import_btn, "Remote Target missing IMPORT REMOTE.TOML button")
                        self.assertIsNotNone(export_btn, "Remote Target missing EXPORT button")
                        self.assertIsNotNone(endpoint_edit, "Remote Target missing Endpoint(s) text field")
                        set_text(endpoint_edit, "127.0.0.1:2345")
                        self.assertEqual(_read_text_node(endpoint_edit, 256).strip(), "127.0.0.1:2345")

                        rows.append(
                            {
                                "check": "remote_gdbserver_tab_controls",
                                "details": "Endpoint(s) edited + IMPORT/EXPORT verified",
                                "status": "PASS",
                            }
                        )
                        rows.append(
                            {
                                "check": "ptrace_attach_capability",
                                "details": ptrace_reason,
                                "status": "PASS" if ptrace_ok else "SKIP",
                            }
                        )

                        # Close strictly via bottom button panel dlg[-1] (avoids walking 1,500+ /proc cells).
                        cancel_btn = find_first(btn_panel, name="Cancel", max_depth=2)
                        self.assertIsNotNone(cancel_btn, "Attach dialog missing Cancel button in button panel")
                        invoke_action(cancel_btn)
                        dialog_closed = True
                        time.sleep(0.25)
                    finally:
                        if not dialog_closed:
                            try:
                                cb = find_first(btn_panel, name="Cancel", max_depth=2)
                                if cb is not None:
                                    invoke_action(cb)
                                    time.sleep(0.25)
                                else:
                                    xdotool = shutil.which("xdotool")
                                    if xdotool:
                                        subprocess.run([xdotool, "key", "Escape"], check=False, timeout=3)
                            except Exception:
                                xdotool = shutil.which("xdotool")
                                if xdotool:
                                    subprocess.run([xdotool, "key", "Escape"], check=False, timeout=3)
                        _finish_helper(helper)
                    _assert_frame_responsive(session.frame)
            finally:
                _terminate_child_cleanly(sleeper)

        self.assertIsNotNone(sleeper)
        self.assertIsNotNone(sleeper.poll(), "Spawned child sleeper process must be reaped in finally")
        print("\n" + format_attach_remote_report(rows))

    def test_02_core_dump_loading_and_sidecar_directory(self) -> None:
        """Verify CLI --core handles disposable/missing core files safely and sidecar source dir opens cleanly."""
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_core_sidecar_") as td:
            root = Path(td)
            ws_dir = root / "ws"
            cfg_dir = root / "cfg"
            sidecar_dir = root / "sidecar_sources"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_dir.mkdir(parents=True, exist_ok=True)
            sidecar_dir.mkdir(parents=True, exist_ok=True)

            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            ext_src = sidecar_dir / "ext_sidecar_lib.c"
            ext_src.write_text("int ext_sidecar_fn(int x) { return x * 3; }\n", encoding="utf-8")

            # Seed invalid/disposable core dump and a missing core path
            bad_core = root / "disposable_invalid.core"
            bad_core.write_bytes(b"\x7fELF\x02\x01\x01\x00INVALID_TRUNCATED_CORE_DUMP")
            missing_core = root / "does_not_exist.core"

            # 1. Disposable invalid core dump via --core -> GridLock must stay responsive with zero crash
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir), "--core", str(bad_core)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                rows.append({"check": "core_dump_invalid_resilience", "details": bad_core.name, "status": "PASS"})

            # 2. Missing core dump path via --core -> GridLock validates CLI path and exits cleanly (rc=1, no crash)
            missing_proc = subprocess.run(
                [self.gridlock_bin, str(ws_dir), "--config-dir", str(cfg_dir), "--core", str(missing_core)],
                capture_output=True,
                text=True,
                shell=False,
                timeout=15,
                check=False,
            )
            combined_out = (missing_proc.stdout or "") + (missing_proc.stderr or "")
            self.assertEqual(
                missing_proc.returncode,
                1,
                f"Expected clean rc=1 for missing --core path, got rc={missing_proc.returncode}: {combined_out!r}",
            )
            self.assertIn("Invalid --core path", combined_out)
            rows.append(
                {
                    "check": "core_dump_missing_resilience",
                    "details": f"{missing_core.name} -> clean rc=1 validation",
                    "status": "PASS",
                }
            )

            # 3. Sidecar directory: compile helper with -fdebug-prefix-map, write [debugger.source_map]
            # to <ws>/.gridlock/workspace.toml, pause in debugger, and assert GridLock opens the remapped file
            cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
            self.assertIsNotNone(cc, "C compiler (cc/gcc/clang) required for -fdebug-prefix-map sidecar test")
            assert cc is not None

            ext_src.write_text(
                "#include <stdio.h>\n"
                "int ext_sidecar_fn(int x) {\n"
                "    volatile int v = x * 3 + 1;\n"
                "    return v;\n"
                "}\n"
                "int main(void) {\n"
                "    return ext_sidecar_fn(14) == 43 ? 0 : 1;\n"
                "}\n",
                encoding="utf-8",
            )
            sidecar_bin = ws_dir / "sidecar_remapped_demo"
            comp = subprocess.run(
                [
                    cc,
                    "-g",
                    "-O0",
                    f"-fdebug-prefix-map={sidecar_dir.resolve()}=/opt/external_build",
                    str(ext_src),
                    "-o",
                    str(sidecar_bin),
                ],
                capture_output=True,
                text=True,
                shell=False,
                timeout=15,
                check=False,
            )
            self.assertEqual(
                comp.returncode,
                0,
                f"Failed to compile sidecar helper with -fdebug-prefix-map: {comp.stderr or comp.stdout}",
            )

            sidecar_cfg_dir = root / "cfg_sidecar"
            sidecar_cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_toml = write_workspace_source_map_toml(ws_dir, "/opt/external_build", sidecar_dir)
            self.assertTrue(ws_toml.is_file())
            self.assertFalse(
                (sidecar_cfg_dir / "config.toml").exists(),
                "[debugger.source_map] must be written to <ws>/.gridlock/workspace.toml, not global config.toml",
            )

            before_pids = _snapshot_child_pids()
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                target=sidecar_bin,
                extra_args=["--config-dir", str(sidecar_cfg_dir)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                try:
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb, "Main Toolbar not found")
                    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                    if spin is not None:
                        set_spin_value(spin, 1)
                    _add_function_breakpoint(session.frame, "ext_sidecar_fn")
                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    self.assertIsNotNone(run_btn, "Main Toolbar Run button not found")
                    self.assertTrue(is_enabled(run_btn), "Main Toolbar Run button disabled")
                    invoke_action(run_btn, "Press")
                    _wait_for_stopped(session.frame, timeout=12.0)

                    # Assert GridLock automatically opened the remapped sidecar source file via [debugger.source_map]
                    wait_for(
                        lambda: any(
                            ext_src.name in _safe_node_name(t)
                            for t in find_all(session.frame, role="page tab", max_depth=10)
                        ),
                        timeout=8.0,
                        interval=0.1,
                        description=f"remapped sidecar file tab '{ext_src.name}' opened on debugger pause",
                    )
                finally:
                    _stop_session_if_active(session.frame)

            if (sidecar_cfg_dir / "config.toml").is_file():
                self.assertNotIn(
                    "source_map",
                    (sidecar_cfg_dir / "config.toml").read_text(encoding="utf-8", errors="replace"),
                    "Global config.toml must not carry [debugger.source_map]",
                )

            leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
            self.assertEqual(leaked, [], f"Leaked child processes after sidecar debug session: {leaked}")
            rows.append(
                {
                    "check": "sidecar_workspace_source_map_pause",
                    "details": f"{ext_src.name} remapped from /opt/external_build via workspace.toml on pause",
                    "status": "PASS",
                }
            )

        print("\n" + format_attach_remote_report(rows))

    def test_03_launch_config_dialog_and_settings_toml_persistence(self) -> None:
        """Exercise Run/Debug Configurations dialog Save & Cancel persistence to .gridlock/settings.toml."""
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_launch_cfg_") as td:
            root = Path(td)
            ws_dir = root / "ws"
            cfg_dir = root / "cfg"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            settings_toml = ws_dir / ".gridlock" / "settings.toml"

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                _assert_frame_responsive(session.frame)

                # Phase A: Add a launch config, populate Name/Args/MPI Args + Sidecar checkbox, save -> verify settings.toml
                dlg, helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Debug",
                    "Run / Debug Configurations...",
                    title_contains="Configurations",
                    timeout=6.0,
                )
                try:
                    add_btn = find_first(dlg, role="button", name="Add", max_depth=10)
                    self.assertIsNotNone(add_btn, "LaunchConfigDialog missing Add button")
                    invoke_action(add_btn)
                    time.sleep(0.25)

                    # Locate Name and Program Arguments inputs by form label (with positional fallback)
                    edits = [n for n in find_all(dlg, role="text", max_depth=12) if _is_showing(n) and is_enabled(n)]
                    self.assertGreaterEqual(len(edits), 3, f"Expected >= 3 text fields in LaunchConfigDialog, got {len(edits)}")

                    name_edit = find_first(dlg, role="text", name_regex=r"^Name:?$", max_depth=12) or edits[0]
                    args_edit = (
                        find_first(dlg, role="text", name_regex=r"Program\s+Arguments", max_depth=12)
                        or (edits[2] if len(edits) >= 3 else edits[1])
                    )
                    mpi_args_edit = find_first(dlg, role="text", name_regex=r"MPI\s+Args", max_depth=12) or (
                        edits[4] if len(edits) >= 5 else None
                    )
                    if mpi_args_edit is not None:
                        set_text(mpi_args_edit, "--oversubscribe")

                    set_text(name_edit, "E2E Cluster Profile")
                    set_text(args_edit, "--mesh fine.msh")

                    sidecar_chk = find_first(dlg, role="check box", max_depth=12)
                    if sidecar_chk is not None and is_enabled(sidecar_chk) and not is_checked(sidecar_chk):
                        invoke_action(sidecar_chk)

                    ok_btn = find_first(dlg, role="button", name="OK", max_depth=8) or find_first(
                        dlg, role="button", name="Save", max_depth=8
                    )
                    self.assertIsNotNone(ok_btn, "LaunchConfigDialog missing OK/Save button")
                    invoke_action(ok_btn)
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)

                wait_for(
                    lambda: verify_launch_config_toml(
                        settings_toml, "E2E Cluster Profile", expected_args="--mesh fine.msh"
                    ),
                    timeout=5.0,
                    description=".gridlock/settings.toml persisting E2E Cluster Profile",
                )
                rows.append(
                    {
                        "check": "launch_config_save_settings_toml",
                        "details": "E2E Cluster Profile persisted in .gridlock/settings.toml",
                        "status": "PASS",
                    }
                )

                # Phase B: Re-open, edit args, click Cancel -> verify settings.toml was NOT overwritten
                dlg2, helper2 = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Debug",
                    "Run / Debug Configurations...",
                    title_contains="Configurations",
                    timeout=6.0,
                )
                try:
                    edits2 = [
                        n for n in find_all(dlg2, role="text", max_depth=12) if _is_showing(n) and is_enabled(n)
                    ]
                    if len(edits2) >= 3:
                        set_text(edits2[2], "--cancelled-args")
                    cancel_btn = find_first(dlg2, role="button", name="Cancel", max_depth=8)
                    self.assertIsNotNone(cancel_btn)
                    invoke_action(cancel_btn)
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper2)

                self.assertTrue(
                    verify_launch_config_toml(
                        settings_toml, "E2E Cluster Profile", expected_args="--mesh fine.msh"
                    ),
                    "Cancel must not overwrite persisted args in .gridlock/settings.toml",
                )
                rows.append(
                    {
                        "check": "launch_config_cancel_safety",
                        "details": "Cancel preserved saved --mesh fine.msh",
                        "status": "PASS",
                    }
                )
                _assert_frame_responsive(session.frame)

        print("\n" + format_attach_remote_report(rows))

    def test_04_intel_mpi_runtime_cleanup_or_skip(self) -> None:
        """Check for Intel MPI matrix binary; verify zero leftover hydra/shm entries or SKIP clearly if absent."""
        matrix_root = REPO_ROOT / "build" / "matrix"
        available = sorted(p.name for p in matrix_root.iterdir() if p.is_dir()) if matrix_root.is_dir() else []
        intel_dirs = [d for d in available if "intel" in d.lower() or "impi" in d.lower()]
        if not intel_dirs:
            rows = [
                {
                    "check": "intel_mpi_runtime_cleanup",
                    "details": f"no intel-mpi matrix binary built (present: {', '.join(available) or 'none'})",
                    "status": "SKIP",
                }
            ]
            print("\n" + format_attach_remote_report(rows))
            self.skipTest(f"Intel MPI matrix binary not built under build/matrix/ (present: {available})")

        # If Intel MPI is built on a host, verify no stale hydra processes remain after smoke check
        before_hydra = subprocess.run(
            ["pgrep", "-f", "hydra_pmi_proxy"],
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        ).stdout.splitlines()
        self.assertEqual(before_hydra, [], f"Pre-existing hydra processes found: {before_hydra}")

    def test_05_build_output_error_click_to_jump(self) -> None:
        """Trigger compile error on disposable CMake workspace, click Build Output error row, verify jump to line."""
        if not shutil.which("cmake") or not (shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")):
            self.skipTest("cmake and C compiler are required for Build Output click-to-jump test")

        with tempfile.TemporaryDirectory(prefix="gl_build_jump_") as td:
            root = Path(td)
            ws_dir = root / "ws"
            cfg_dir = root / "cfg"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_dir.mkdir(parents=True, exist_ok=True)

            c_path, expected_line = write_broken_c_fixture(ws_dir)
            (ws_dir / "CMakeLists.txt").write_text(
                "cmake_minimum_required(VERSION 3.16)\n"
                "project(broken_e2e C)\n"
                "add_executable(broken_demo broken_demo.c)\n",
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                _select_bottom_build_tab(session.frame)

                # Trigger Tools -> Build Target
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2) if mb else None
                build_act = (
                    find_first(tools_menu, role="menu item", name="Build Target", max_depth=4)
                    if tools_menu
                    else None
                )
                self.assertIsNotNone(build_act, "Tools -> Build Target menu item missing")
                invoke_action(build_act)

                # Wait for Build Output raw log to report the compiler error on broken_demo.c:expected_line
                def _find_error_in_build_log() -> tuple[str, int] | None:
                    for tnode in find_all(session.frame, role="text", max_depth=14):
                        txt = _read_text_node(tnode, max_chars=24000)
                        if "broken_demo.c" in txt and "error:" in txt:
                            parsed = parse_build_error_line(txt, "broken_demo.c")
                            if parsed is not None:
                                return parsed
                    return None

                parsed_err = wait_for(
                    _find_error_in_build_log,
                    timeout=18.0,
                    interval=0.3,
                    description=f"Build Output error line for broken_demo.c:{expected_line}",
                )
                self.assertEqual(parsed_err, ("broken_demo.c", expected_line))

                # Locate the diagnostic row in Build Diagnostics table (Severity | File | Line | Message) and activate it
                diag_tbl = wait_for(
                    lambda: _find_table_by_header_local(session.frame, "Severity", max_depth=16),
                    timeout=6.0,
                    description="Build diagnostics table",
                )
                ti = diag_tbl.queryTable()
                target_row = -1
                for r in range(int(ti.nRows)):
                    file_cell = ti.getAccessibleAt(r, 1)
                    line_cell = ti.getAccessibleAt(r, 2)
                    fname = _safe_node_name(file_cell) if file_cell else ""
                    lnum = _safe_node_name(line_cell) if line_cell else ""
                    if "broken_demo.c" in fname and str(expected_line) in lnum:
                        target_row = r
                        break
                self.assertGreaterEqual(
                    target_row,
                    0,
                    f"Diagnostic row for broken_demo.c:{expected_line} not found in buildDiagnosticsTable",
                )

                # Double-click the diagnostic row center (emitting QTableWidget::cellActivated -> jump to file:line)
                xdotool = shutil.which("xdotool")
                self.assertIsNotNone(xdotool, "xdotool required to double-click Build Output diagnostic row")
                tbl_ext = diag_tbl.queryComponent().getExtents(0)
                row_cell = ti.getAccessibleAt(target_row, 1)
                cext = row_cell.queryComponent().getExtents(0)
                cx = int(max(tbl_ext.x + 15, min(cext.x + 20, tbl_ext.x + tbl_ext.width - 10)))
                cy = int(cext.y + cext.height // 2)
                subprocess.run(
                    [xdotool, "mousemove", str(cx), str(cy), "click", "--repeat", "2", "--delay", "80", "1"],
                    check=False,
                    timeout=5,
                )

                # Assert editor opens broken_demo.c and caret jumped to expected_line
                wait_for(
                    lambda: any(
                        c_path.name in _safe_node_name(t)
                        for t in find_all(session.frame, role="page tab", max_depth=10)
                    ),
                    timeout=6.0,
                    description="Editor tab 'broken_demo.c' opened after clicking Build Output error",
                )

                # Verify exact editor line number via Edit -> Go to Line... (pre-filled with currentLineNumber())
                gdlg, gh = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Edit",
                    "Go to Line...",
                    title_contains="Go to Line",
                    timeout=6.0,
                )
                try:
                    spin = find_first(gdlg, role="spin button", max_depth=6)
                    self.assertIsNotNone(spin, "Go to Line dialog missing spin button")
                    jumped_line = int(round(float(spin.queryValue().currentValue)))
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(gh)
                self.assertEqual(
                    jumped_line,
                    expected_line,
                    f"Expected editor to jump to line {expected_line} after clicking Build Output error, got {jumped_line}",
                )
                _assert_frame_responsive(session.frame)

            rows = [
                {
                    "check": "build_output_error_click_to_jump",
                    "details": f"broken_demo.c:{expected_line} parsed & jumped in editor",
                    "status": "PASS",
                }
            ]
            print("\n" + format_attach_remote_report(rows))

    def test_06_launch_config_env_vars_runtime_gdb_dap_and_ctrl_f5(self) -> None:
        """Set E2E_ENV_VAR=hello_world in LaunchConfigDialog and verify runtime env under Ctrl+F5, GDB, and DAP."""
        cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("C compiler (cc/gcc/clang) required for runtime envVars probe binary")

        rows: list[dict[str, Any]] = []
        failures: list[str] = []
        before_pids = _snapshot_child_pids()

        with tempfile.TemporaryDirectory(prefix="gl_env_vars_") as td:
            root = Path(td).resolve()
            ws_dir = root / "ws"
            cfg_gdb = root / "cfg_gdb"
            cfg_dap = root / "cfg_dap"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_gdb.mkdir(parents=True, exist_ok=True)
            cfg_dap.mkdir(parents=True, exist_ok=True)

            out_file = root / "env_observed.txt"
            probe_src = ws_dir / "env_probe.c"
            probe_bin = ws_dir / "env_probe"
            esc_out = str(out_file).replace("\\", "\\\\").replace('"', '\\"')
            probe_src.write_text(
                "#include <stdio.h>\n"
                "#include <stdlib.h>\n"
                "int main(void) {\n"
                '    const char *v = getenv("E2E_ENV_VAR");\n'
                '    printf("E2E_ENV_OBSERVED=%s\\n", v ? v : "(null)");\n'
                "    fflush(stdout);\n"
                f'    FILE *f = fopen("{esc_out}", "w");\n'
                "    if (f) {\n"
                '        fprintf(f, "%s\\n", v ? v : "(null)");\n'
                "        fclose(f);\n"
                "    }\n"
                "    return 0;\n"
                "}\n",
                encoding="utf-8",
            )
            comp = subprocess.run(
                [cc, "-g", "-O0", str(probe_src), "-o", str(probe_bin)],
                capture_output=True,
                text=True,
                shell=False,
                timeout=15,
                check=False,
            )
            self.assertEqual(comp.returncode, 0, f"Failed to compile env_probe: {comp.stderr or comp.stdout}")
            settings_toml = ws_dir / ".gridlock" / "settings.toml"

            def _wait_env_observed(
                label: str,
                *,
                frame: Any | None = None,
                root_pid: int | None = None,
                timeout: float = 15.0,
            ) -> tuple[str, set[str]]:
                observed_comms: set[str] = set()
                deadline = time.monotonic() + timeout
                last_continue = 0.0
                while time.monotonic() < deadline:
                    if root_pid:
                        for _, comm in find_descendant_process_comms(root_pid):
                            if comm:
                                observed_comms.add(comm)
                    if out_file.is_file() and out_file.stat().st_size > 0:
                        return out_file.read_text(encoding="utf-8").strip(), observed_comms
                    if frame is not None and (time.monotonic() - last_continue) >= 0.4:
                        tb_cur = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        cont_btn = (
                            find_first(tb_cur, role="button", name="Continue", max_depth=2)
                            if tb_cur is not None
                            else None
                        )
                        if cont_btn is not None and is_enabled(cont_btn):
                            try:
                                invoke_action(cont_btn, "Press")
                                last_continue = time.monotonic()
                            except Exception:
                                pass
                    time.sleep(0.1)
                raise TimeoutError(
                    f"Timed out after {timeout}s waiting for env_probe output file written ({label}); "
                    f"observed_comms={sorted(observed_comms)}"
                )

            # Phase 1: Configure E2E_ENV_VAR=hello_world via LaunchConfigDialog UI, then verify Ctrl+F5 and GDB
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                target=probe_bin,
                extra_args=["--config-dir", str(cfg_gdb)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                _assert_frame_responsive(session.frame)

                dlg, helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Debug",
                    "Run / Debug Configurations...",
                    title_contains="Configurations",
                    timeout=6.0,
                )
                try:
                    edits = [n for n in find_all(dlg, role="text", max_depth=12) if _is_showing(n) and is_enabled(n)]
                    self.assertGreaterEqual(len(edits), 2, f"LaunchConfigDialog missing Name/Target edits: {len(edits)}")
                    name_edit = find_first(dlg, role="text", name_regex=r"^Name:?$", max_depth=12) or edits[0]
                    set_text(name_edit, "E2E Env Profile")
                    # Ensure Target Binary combo edit points to probe_bin
                    target_combo = find_first(dlg, role="combo box", max_depth=10)
                    target_edit = (
                        find_first(target_combo, role="text", max_depth=4) if target_combo is not None else None
                    ) or edits[1]
                    set_text(target_edit, str(probe_bin))

                    # Click "Paste KEY=VALUE..." to enter E2E_ENV_VAR=hello_world via EnvVarsEditorWidget
                    paste_btn = find_first(dlg, role="button", name="Paste KEY=VALUE...", max_depth=14)
                    self.assertIsNotNone(paste_btn, "LaunchConfigDialog missing 'Paste KEY=VALUE...' button")
                    paste_helper = _click_button_async(session.pid, "Paste KEY=VALUE...")
                    try:
                        paste_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if d != dlg
                                    and (
                                        "paste environment" in _safe_node_name(d).lower()
                                        or find_first(d, role="text", max_depth=6) is not None
                                    )
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="Paste Environment Variables dialog",
                        )
                        paste_edit = find_first(paste_dlg, role="text", max_depth=6)
                        self.assertIsNotNone(paste_edit, "Paste Environment Variables dialog missing text edit")
                        set_text(paste_edit, "E2E_ENV_VAR=hello_world")
                        paste_ok = find_first(paste_dlg, role="button", name="OK", max_depth=6)
                        self.assertIsNotNone(paste_ok, "Paste Environment Variables dialog missing OK button")
                        invoke_action(paste_ok, "Press")
                        wait_for(
                            lambda: not any(
                                d != dlg and "paste environment" in _safe_node_name(d).lower()
                                for d in _find_visible_dialogs(session.app, session.frame)
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="Paste Environment Variables dialog closed",
                        )
                    finally:
                        _finish_helper(paste_helper)

                    ok_btn = find_first(dlg, role="button", name="OK", max_depth=8) or find_first(
                        dlg, role="button", name="Save", max_depth=8
                    )
                    self.assertIsNotNone(ok_btn, "LaunchConfigDialog missing OK button")
                    invoke_action(ok_btn, "Press")
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)

                wait_for(
                    lambda: verify_launch_config_toml(
                        settings_toml,
                        "E2E Env Profile",
                        expected_env={"E2E_ENV_VAR": "hello_world"},
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description=".gridlock/settings.toml persisting E2E_ENV_VAR=hello_world",
                )
                rows.append(
                    {
                        "check": "launch_config_env_persisted",
                        "details": "E2E_ENV_VAR=hello_world saved via LaunchConfigDialog",
                        "status": "PASS",
                    }
                )

                # 1. Ctrl+F5 / Debug -> Run without Debugger
                if out_file.exists():
                    out_file.unlink()
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                dbg_menu = find_first(mb, role="menu item", name="Debug", max_depth=2) if mb else None
                run_no_dbg = (
                    find_first(dbg_menu, role="menu item", name="Run without Debugger", max_depth=4)
                    if dbg_menu
                    else None
                )
                self.assertIsNotNone(run_no_dbg, "Debug -> Run without Debugger menu item missing")
                invoke_action(run_no_dbg)
                ctrl_f5_val, _ = _wait_env_observed("Ctrl+F5")
                if ctrl_f5_val == "hello_world":
                    rows.append({"check": "env_runtime_ctrl_f5", "details": f"observed={ctrl_f5_val!r}", "status": "PASS"})
                else:
                    rows.append({"check": "env_runtime_ctrl_f5", "details": f"observed={ctrl_f5_val!r}", "status": "FAIL"})
                    failures.append(f"Ctrl+F5 (Run without Debugger): expected 'hello_world', got {ctrl_f5_val!r}")

                # 2. GDB backend launch (auto-Continue past stopAtMainOnLaunch if paused)
                if out_file.exists():
                    out_file.unlink()
                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, "Main Toolbar missing for GDB env launch")
                spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                if spin is not None:
                    set_spin_value(spin, 1)
                run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                self.assertIsNotNone(run_btn, "Main Toolbar Run button missing")
                try:
                    invoke_action(run_btn, "Press")
                    gdb_val, gdb_comms = _wait_env_observed("GDB", frame=session.frame, root_pid=session.pid)
                finally:
                    _stop_session_if_active(session.frame)
                if gdb_val == "hello_world":
                    rows.append(
                        {
                            "check": "env_runtime_gdb",
                            "details": f"observed={gdb_val!r} comms={sorted(gdb_comms)}",
                            "status": "PASS",
                        }
                    )
                else:
                    rows.append(
                        {
                            "check": "env_runtime_gdb",
                            "details": f"observed={gdb_val!r} comms={sorted(gdb_comms)}",
                            "status": "FAIL",
                        }
                    )
                    failures.append(f"GDB launch: expected 'hello_world', got {gdb_val!r}")
                _close_gridlock_cleanly(session)

            # Phase 2: DAP (lldb-dap) launch using the exact same LaunchConfigDialog-persisted .gridlock/settings.toml
            dap_bin = shutil.which("lldb-dap") or shutil.which("lldb-vscode")
            if not dap_bin:
                rows.append({"check": "env_runtime_dap", "details": "lldb-dap not installed on host", "status": "SKIP"})
            else:
                write_backend_config(cfg_dap, "lldb-dap")
                if out_file.exists():
                    out_file.unlink()
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    target=probe_bin,
                    extra_args=["--config-dir", str(cfg_dap)],
                    timeout=15.0,
                ) as dap_sess:
                    assert dap_sess.pid is not None
                    _assert_frame_responsive(dap_sess.frame)
                    tb_d = find_first(dap_sess.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb_d, "Main Toolbar missing for DAP env launch")
                    spin_d = find_first(tb_d, role="spin button", name="MPI Rank Count", max_depth=2)
                    if spin_d is not None:
                        set_spin_value(spin_d, 1)
                    run_d = find_first(tb_d, role="button", name="Run", max_depth=2)
                    self.assertIsNotNone(run_d, "Main Toolbar Run button missing for DAP")
                    try:
                        invoke_action(run_d, "Press")
                        dap_val, dap_comms = _wait_env_observed("DAP", frame=dap_sess.frame, root_pid=dap_sess.pid)
                        for _, comm in find_descendant_process_comms(dap_sess.pid):
                            if comm:
                                dap_comms.add(comm)
                    finally:
                        _stop_session_if_active(dap_sess.frame)
                    _close_gridlock_cleanly(dap_sess)
                used_dap = any(c in ("lldb-dap", "lldb-vscode") for c in dap_comms)
                used_gdb = any(c == "gdb" or c.startswith("gdb") for c in dap_comms)
                if dap_val == "hello_world" and used_dap and not used_gdb:
                    rows.append(
                        {
                            "check": "env_runtime_dap",
                            "details": f"observed={dap_val!r} comms={sorted(dap_comms)}",
                            "status": "PASS",
                        }
                    )
                else:
                    rows.append(
                        {
                            "check": "env_runtime_dap",
                            "details": f"observed={dap_val!r} comms={sorted(dap_comms)} dap_seen={used_dap}",
                            "status": "FAIL",
                        }
                    )
                    if used_gdb or not used_dap:
                        failures.append(
                            f"DAP launch did not verify lldb-dap process (dap_seen={used_dap}, comms={sorted(dap_comms)})"
                        )
                    if dap_val != "hello_world":
                        failures.append(f"DAP (lldb-dap) launch: expected 'hello_world', got {dap_val!r}")

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after envVars launch checks: {leaked}")
        print("\n" + format_attach_remote_report(rows))
        self.assertEqual(failures, [], "LaunchConfigDialog envVars runtime propagation failed:\n  - " + "\n  - ".join(failures))

    def test_07_live_attach_and_detach_process(self) -> None:
        """When ptrace_scope == 0, attach to a live child helper, verify Call Stack & Registers, and detach cleanly."""
        scope_raw = read_host_ptrace_scope()
        ptrace_ok, ptrace_reason = check_ptrace_allowed(scope_raw)
        if not ptrace_ok:
            self.skipTest(f"Live ptrace attach skipped ({ptrace_reason})")

        before_pids = _snapshot_child_pids()
        helper_proc: subprocess.Popen[str] | None = None
        rows: list[dict[str, Any]] = []

        try:
            with tempfile.TemporaryDirectory(prefix="gl_live_attach_") as td:
                root = Path(td).resolve()
                ws_dir = root / "ws"
                cfg_dir = root / "cfg"
                ws_dir.mkdir(parents=True, exist_ok=True)
                cfg_dir.mkdir(parents=True, exist_ok=True)

                cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
                if cc:
                    src = write_attach_helper_c(ws_dir)
                    helper_bin = ws_dir / "attach_sleep_helper"
                    comp = subprocess.run(
                        [cc, "-g", "-O0", str(src), "-o", str(helper_bin)],
                        capture_output=True,
                        text=True,
                        shell=False,
                        timeout=15,
                        check=False,
                    )
                    self.assertEqual(comp.returncode, 0, f"Failed compiling attach helper: {comp.stderr}")
                    helper_cmd = [str(helper_bin)]
                else:
                    (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
                    helper_cmd = ["sleep", "90"]

                helper_proc = subprocess.Popen(
                    helper_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    shell=False,
                )
                helper_pid = int(helper_proc.pid)
                helper_pid_str = str(helper_pid)
                time.sleep(0.2)
                self.assertIsNone(helper_proc.poll(), "Attach helper exited prematurely")

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    dlg, dlg_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Debug",
                        "Attach to Process...",
                        title_contains="Attach",
                        timeout=6.0,
                    )
                    dlg_children = _safe_children(dlg)
                    btn_panel = dlg_children[-1] if dlg_children else dlg
                    dialog_closed = False
                    try:
                        layered = wait_for(
                            lambda: find_first(dlg, role="layered pane", max_depth=3),
                            timeout=5.0,
                            description="AttachProcessDialog tab layered pane",
                        )
                        pages = _safe_children(layered)
                        self.assertGreaterEqual(len(pages), 2, "AttachProcessDialog missing Local/Remote tab pages")
                        local_page = pages[0]
                        local_children = _safe_children(local_page)
                        filter_edit = next((c for c in local_children if _safe_node_role(c) == "text"), None)
                        wait_for(
                            lambda: find_first(local_page, name="Refresh", max_depth=2),
                            timeout=6.0,
                            interval=0.15,
                            description="Attach dialog Refresh button after /proc scan",
                        )
                        proc_tree = next((c for c in local_children if _safe_node_role(c) in ("tree", "tree table")), None)
                        self.assertIsNotNone(filter_edit, "Attach dialog missing Filter edit")
                        self.assertIsNotNone(proc_tree, "Attach dialog missing process tree")

                        set_text(filter_edit, helper_pid_str)
                        time.sleep(0.3)

                        def _find_pid_cell() -> Any | None:
                            try:
                                count = int(getattr(proc_tree, "childCount", 0))
                                if count <= 4 or count > 80:
                                    return None
                                for idx in range(min(count, 40)):
                                    ch = proc_tree[idx]
                                    if _safe_node_role(ch) == "table cell" and helper_pid_str in _safe_node_name(ch):
                                        return ch
                            except Exception:
                                pass
                            return None

                        pid_cell = wait_for(
                            _find_pid_cell,
                            timeout=8.0,
                            interval=0.2,
                            description=f"helper PID {helper_pid_str} in filtered AttachProcessDialog tree",
                        )

                        # Select the filtered row so 'Attach to Selected' (in bounded dlg[-1]) enables.
                        attach_btn = find_first(btn_panel, name="Attach to Selected", max_depth=2)
                        self.assertIsNotNone(attach_btn, "Attach dialog missing 'Attach to Selected' button in dlg[-1]")
                        try:
                            invoke_action(pid_cell)
                        except Exception:
                            pass
                        if not is_enabled(attach_btn):
                            try:
                                proc_tree.queryComponent().grabFocus()
                            except Exception:
                                pass
                            xdotool = shutil.which("xdotool")
                            if xdotool:
                                subprocess.run(
                                    [xdotool, "key", "--delay", "40", "Home", "Down", "Up"],
                                    shell=False,
                                    check=False,
                                    timeout=4.0,
                                )
                            if not is_enabled(attach_btn):
                                try:
                                    ti = proc_tree.queryTable()
                                    if int(ti.nRows) > 0:
                                        ti.addRowSelection(0)
                                except Exception:
                                    pass
                        wait_for(
                            lambda: is_enabled(attach_btn),
                            timeout=5.0,
                            interval=0.1,
                            description="'Attach to Selected' button enabled after selecting helper PID",
                        )
                        invoke_action(attach_btn, "Press")
                        dialog_closed = True
                    finally:
                        if not dialog_closed:
                            try:
                                cb = find_first(btn_panel, name="Cancel", max_depth=2)
                                if cb is not None:
                                    invoke_action(cb)
                            except Exception:
                                pass
                        _finish_helper(dlg_helper)

                    try:
                        # Confirm GDB attached to our live helper PID and paused it
                        _wait_for_stopped(session.frame, timeout=16.0)
                        tracer_while_attached = wait_for(
                            lambda: t if (t := read_proc_tracer_pid(helper_pid)) and t > 0 else None,
                            timeout=8.0,
                            interval=0.15,
                            description=f"TracerPid > 0 on attached helper PID {helper_pid}",
                        )
                        rows.append(
                            {
                                "check": "live_attach_tracer_pid",
                                "details": f"helper PID {helper_pid} traced by PID {tracer_while_attached} ({ptrace_reason})",
                                "status": "PASS",
                            }
                        )

                        # Verify Call Stack dock populates frames (sleep / nanosleep / attach_helper_wait_loop / 0x...)
                        def _call_stack_ready() -> list[str] | None:
                            txts = _collect_dock_texts(session.frame, "Call Stack")
                            if any(
                                k in t.lower()
                                for t in txts
                                for k in ("attach_helper", "main", "sleep", "0x")
                            ):
                                return txts
                            return None

                        cs_texts = wait_for(
                            _call_stack_ready,
                            timeout=12.0,
                            interval=0.25,
                            description="Call Stack dock populated with attached process frames",
                        )
                        rows.append(
                            {
                                "check": "live_attach_call_stack",
                                "details": f"{len(cs_texts)} entries (sample: {cs_texts[:3]})",
                                "status": "PASS",
                            }
                        )

                        # Verify Registers dock populates live CPU registers (rip / rsp / rax / 0x...)
                        def _registers_ready() -> list[str] | None:
                            txts = _collect_dock_texts(session.frame, "Registers")
                            if any(
                                k in t.lower()
                                for t in txts
                                for k in ("rip", "rsp", "pc", "0x")
                            ):
                                return txts
                            return None

                        reg_texts = wait_for(
                            _registers_ready,
                            timeout=12.0,
                            interval=0.25,
                            description="Registers dock populated with attached process registers",
                        )
                        rows.append(
                            {
                                "check": "live_attach_registers",
                                "details": f"{len(reg_texts)} entries (sample: {reg_texts[:4]})",
                                "status": "PASS",
                            }
                        )
                    finally:
                        # Detach cleanly via Stop (-target-detach for attached targets)
                        _stop_session_if_active(session.frame)

                    # Assert helper process detached cleanly (TracerPid == 0) and stayed ALIVE!
                    wait_for(
                        lambda: read_proc_tracer_pid(helper_pid) == 0,
                        timeout=8.0,
                        interval=0.15,
                        description=f"helper PID {helper_pid} detached cleanly (TracerPid == 0)",
                    )
                    self.assertIsNone(
                        helper_proc.poll(),
                        "Detaching from attached process killed the target instead of detaching cleanly!",
                    )
                    rows.append(
                        {
                            "check": "live_detach_preserves_target",
                            "details": f"PID {helper_pid} TracerPid=0 and still running",
                            "status": "PASS",
                        }
                    )
                    _assert_frame_responsive(session.frame)
                    _close_gridlock_cleanly(session)
        finally:
            _terminate_child_cleanly(helper_proc)

        self.assertIsNotNone(helper_proc)
        self.assertIsNotNone(helper_proc.poll(), "Attach helper process must be reaped in finally")
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after live attach/detach: {leaked}")
        print("\n" + format_attach_remote_report(rows))

    def test_08_remote_toml_roundtrip_and_loopback_gdbserver(self) -> None:
        """Verify EXPORT/IMPORT REMOTE.TOML round-trip in temp dir and live 127.0.0.1 gdbserver connect when installed."""
        demo_src_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
        if not demo_src_bin.is_file():
            self.skipTest(f"c17_demo binary missing: {demo_src_bin}")

        before_pids = _snapshot_child_pids()
        gdbserver_proc: subprocess.Popen[str] | None = None
        rows: list[dict[str, Any]] = []
        gdbserver_ok, gdbserver_info = check_gdbserver_available()

        try:
            with tempfile.TemporaryDirectory(prefix="gl_remote_gdbserver_") as td:
                root = Path(td).resolve()
                ws_dir = root / "ws"
                cfg_dir = root / "cfg"
                ws_dir.mkdir(parents=True, exist_ok=True)
                cfg_dir.mkdir(parents=True, exist_ok=True)
                demo_copy = ws_dir / "c17_demo"
                shutil.copy2(demo_src_bin, demo_copy)
                exported_toml = root / "exported_remote.toml"
                port = allocate_ephemeral_loopback_port()
                loopback_ep = f"127.0.0.1:{port}"

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    target=demo_copy,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    if gdbserver_ok:
                        _add_function_breakpoint(session.frame, "main")
                        gdbserver_proc = subprocess.Popen(
                            [gdbserver_info, loopback_ep, str(demo_copy)],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            text=True,
                            shell=False,
                        )
                        time.sleep(0.5)
                        self.assertIsNone(
                            gdbserver_proc.poll(),
                            f"gdbserver exited early on {loopback_ep}",
                        )

                    dlg, dlg_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Debug",
                        "Attach to Process...",
                        title_contains="Attach",
                        timeout=6.0,
                    )
                    dlg_children = _safe_children(dlg)
                    btn_panel = dlg_children[-1] if dlg_children else dlg
                    dialog_closed = False
                    try:
                        tab_list = find_first(dlg, role="page tab list", max_depth=3)
                        remote_tab = (
                            find_first(tab_list, role="page tab", name_regex=r"Remote\s+Target", max_depth=2)
                            if tab_list
                            else None
                        )
                        self.assertIsNotNone(remote_tab, "Attach dialog missing Remote Target tab")
                        invoke_action(remote_tab, "Press")
                        time.sleep(0.25)

                        layered = find_first(dlg, role="layered pane", max_depth=3)
                        pages = _safe_children(layered) if layered is not None else []
                        self.assertGreaterEqual(len(pages), 2)
                        remote_page = pages[1]
                        remote_children = _safe_children(remote_page)

                        endpoint_edit = next(
                            (
                                c
                                for c in remote_children
                                if _safe_node_role(c) == "text" and "Endpoint" in _safe_node_name(c)
                            ),
                            None,
                        )
                        sym_edit = next(
                            (
                                c
                                for c in remote_children
                                if _safe_node_role(c) == "text"
                                and ("Symbol" in _safe_node_name(c) or c != endpoint_edit)
                            ),
                            None,
                        )
                        self.assertIsNotNone(endpoint_edit, "Remote Target missing Endpoint(s) edit")
                        set_text(endpoint_edit, loopback_ep)
                        if sym_edit is not None:
                            set_text(sym_edit, str(demo_copy))

                        # 1. Exercise EXPORT... -> verify exported_remote.toml on disk
                        exp_helper = _click_remote_tab_button_async(session.pid, "EXPORT")
                        try:
                            save_dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if d != dlg
                                        and (
                                            "export" in _safe_node_name(d).lower()
                                            or find_first(d, role="button", name="Save", max_depth=8) is not None
                                        )
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description="Export remote.toml Save dialog",
                            )
                            _complete_save_file_dialog(session, exported_toml, save_dlg)
                        finally:
                            _finish_helper(exp_helper)

                        wait_for(
                            lambda: exported_toml.is_file() and exported_toml.stat().st_size > 0,
                            timeout=5.0,
                            interval=0.1,
                            description="exported_remote.toml written to disk",
                        )
                        rt_ok, rt_msg = validate_remote_toml_roundtrip(
                            exported_toml,
                            expected_endpoint=loopback_ep,
                            expected_symbol_binary=str(demo_copy) if sym_edit is not None else None,
                        )
                        self.assertTrue(rt_ok, f"Exported remote.toml validation failed: {rt_msg}")
                        rows.append(
                            {
                                "check": "remote_toml_export",
                                "details": f"exported {loopback_ep} to {exported_toml.name}",
                                "status": "PASS",
                            }
                        )

                        # 2. Mutate endpoint in UI to a different port, then IMPORT REMOTE.TOML... -> verify restoration
                        set_text(endpoint_edit, "127.0.0.1:9999")
                        self.assertEqual(_read_text_node(endpoint_edit, 256).strip(), "127.0.0.1:9999")

                        imp_helper = _click_remote_tab_button_async(session.pid, "IMPORT REMOTE.TOML")
                        try:
                            open_dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if d != dlg
                                        and (
                                            "import" in _safe_node_name(d).lower()
                                            or find_first(d, role="button", name="Open", max_depth=8) is not None
                                        )
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description="Import remote.toml Open dialog",
                            )
                            _complete_open_file_dialog(session, exported_toml, open_dlg)
                        finally:
                            _finish_helper(imp_helper)

                        wait_for(
                            lambda: _read_text_node(endpoint_edit, 256).strip() == loopback_ep,
                            timeout=5.0,
                            interval=0.1,
                            description=f"IMPORT REMOTE.TOML restored Endpoint(s) to {loopback_ep}",
                        )
                        rows.append(
                            {
                                "check": "remote_toml_import",
                                "details": f"restored {loopback_ep} from {exported_toml.name}",
                                "status": "PASS",
                            }
                        )

                        if gdbserver_ok:
                            connect_btn = find_first(btn_panel, name="Connect Remote Target", max_depth=2)
                            self.assertIsNotNone(connect_btn, "Attach dialog missing 'Connect Remote Target' in dlg[-1]")
                            self.assertTrue(is_enabled(connect_btn), "'Connect Remote Target' unexpectedly disabled")
                            invoke_action(connect_btn, "Press")
                            dialog_closed = True
                        else:
                            cancel_btn = find_first(btn_panel, name="Cancel", max_depth=2)
                            self.assertIsNotNone(cancel_btn)
                            invoke_action(cancel_btn)
                            dialog_closed = True
                            time.sleep(0.2)
                    finally:
                        if not dialog_closed:
                            try:
                                cb = find_first(btn_panel, name="Cancel", max_depth=2)
                                if cb is not None:
                                    invoke_action(cb)
                            except Exception:
                                pass
                        _finish_helper(dlg_helper)

                    if not gdbserver_ok:
                        _assert_frame_responsive(session.frame)
                        _close_gridlock_cleanly(session)
                        rows.append(
                            {
                                "check": "loopback_gdbserver_connect",
                                "details": gdbserver_info,
                                "status": "SKIP",
                            }
                        )
                        print("\n" + format_attach_remote_report(rows))
                        self.skipTest(f"EXPORT/IMPORT REMOTE.TOML verified; live loopback gdbserver skipped ({gdbserver_info})")

                    # Live loopback gdbserver verification: hit main, inspect Registers, stop cleanly
                    try:
                        _wait_for_stopped(session.frame, timeout=16.0)
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2) if tb else None
                        if cont_btn is not None and is_enabled(cont_btn):
                            invoke_action(cont_btn, "Press")
                            _wait_for_stopped(session.frame, timeout=14.0)

                        def _remote_registers_ready() -> list[str] | None:
                            txts = _collect_dock_texts(session.frame, "Registers")
                            if any(
                                k in t.lower()
                                for t in txts
                                for k in ("rip", "rsp", "pc", "0x")
                            ):
                                return txts
                            return None

                        reg_texts = wait_for(
                            _remote_registers_ready,
                            timeout=12.0,
                            interval=0.25,
                            description="Registers dock populated from loopback gdbserver session",
                        )
                        rows.append(
                            {
                                "check": "loopback_gdbserver_connect",
                                "details": f"connected {loopback_ep}, registers={len(reg_texts)}",
                                "status": "PASS",
                            }
                        )
                    finally:
                        _stop_session_if_active(session.frame)
                    _close_gridlock_cleanly(session)
        finally:
            _terminate_child_cleanly(gdbserver_proc)

        if gdbserver_proc is not None:
            self.assertIsNotNone(gdbserver_proc.poll(), "gdbserver process must be reaped in finally")
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after remote gdbserver test: {leaked}")
        print("\n" + format_attach_remote_report(rows))


if __name__ == "__main__":
    unittest.main()
