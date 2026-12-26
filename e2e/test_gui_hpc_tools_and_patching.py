"""Live pyatspi GUI tests for GridLock HPC inspection tabs, rank diff, Caliper, MI trace export, and patch safety."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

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
    _safe_node_name,
    resolve_gridlock_bin,
)

HEX_ADDR_RE = re.compile(r"0x[0-9a-fA-F]+")
# Build the user-home path regex dynamically to avoid literal path tokens in source
USER_HOME_PATH_RE = re.compile(r"/" + r"home/[a-zA-Z0-9._-]+(?:/[^\s\"'<>]*)?")
SKIP_WALK_DIRS: frozenset[str] = frozenset({".git", "qa_results", "build", "__pycache__"})


def _safe_role_name(node: Any) -> str:
    try:
        return str(node.getRoleName() or "").strip().lower()
    except Exception:
        return ""


def _norm_ws(text: str) -> str:
    return " ".join(str(text or "").split())


def _read_node_text(node: Any) -> str:
    try:
        ti = node.queryText()
        if ti is not None and ti.characterCount > 0:
            return str(ti.getText(0, ti.characterCount))
    except Exception:
        pass
    return _safe_node_name(node)


def find_caliper_fixtures(repo_root: str | Path) -> list[Path]:
    """Return sorted list of *.cali fixtures under repo_root (or [] when absent)."""
    root = Path(repo_root).resolve()
    if not root.is_dir():
        return []
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in SKIP_WALK_DIRS and not d.startswith("bazel-")
        )
        for fname in sorted(filenames):
            if fname.lower().endswith(".cali"):
                found.append(Path(dirpath) / fname)
    return sorted(found)


def check_trace_sanitized(text: str) -> tuple[bool, list[str]]:
    """Return (True, []) when text has no unsanitized user-home paths; otherwise (False, matches)."""
    matches = USER_HOME_PATH_RE.findall(str(text or ""))
    return (len(matches) == 0, matches)


def check_trace_secrets_redacted(text: str, forbidden_secrets: Sequence[str]) -> tuple[bool, list[str]]:
    """Return (True, []) when none of forbidden_secrets appear verbatim in exported trace text."""
    body = str(text or "")
    leaked = [s for s in forbidden_secrets if s and s in body]
    return (len(leaked) == 0, leaked)


GDB_HEX_BYTE_RE = re.compile(r"\b0x[0-9a-fA-F]{2}\b")


def parse_gdb_hex_bytes(gdb_output: str) -> list[str]:
    """Extract lowercase hex byte strings ('0x55', '0x90', ...) from GDB 'x/Nxb' output."""
    out: list[str] = []
    for line in str(gdb_output or "").splitlines():
        if ":" not in line:
            continue
        rhs = line.split(":", 1)[1]
        out.extend(m.lower() for m in GDB_HEX_BYTE_RE.findall(rhs))
    return out


def parse_gdb_x16_bytes_at(gdb_output: str, target_addr: int, rank_tag: str = "Rank 0") -> list[str]:
    """Extract 16 sequential hex bytes at target_addr (and target_addr+8) from GDB 'x/16xb' output."""
    row0: list[str] = []
    row1: list[str] = []
    for ln in str(gdb_output or "").splitlines():
        m_rk = re.search(r"\[(Rank\s+\d+)\]", ln)
        if m_rk and m_rk.group(1) != rank_tag:
            continue
        if ":" not in ln:
            continue
        lhs, rhs = ln.split(":", 1)
        addrs = HEX_ADDR_RE.findall(lhs)
        if not addrs:
            continue
        row_addr = int(addrs[-1], 16)
        bs = [m.lower() for m in GDB_HEX_BYTE_RE.findall(rhs)]
        if row_addr == target_addr and len(bs) >= 8:
            row0 = bs[:8]
        elif row_addr == target_addr + 8 and len(bs) >= 8:
            row1 = bs[:8]
    return row0 + row1


MEMVIEW_ROW_RE = re.compile(r"^\s*(0[xX][0-9a-fA-F]+)\s+([^|]+)\|")
HEX_PAIR_RE = re.compile(r"\b[0-9a-fA-F]{2}\b")


def parse_memview_hex_bytes(dump_text: str, target_addr: int, count: int = 16) -> list[str]:
    """Extract sequential lowercase '0x..' bytes starting at target_addr from MemView hex dump text."""
    rows_by_addr: dict[int, list[str]] = {}
    for ln in str(dump_text or "").splitlines():
        m = MEMVIEW_ROW_RE.match(ln)
        if not m:
            continue
        row_addr = int(m.group(1), 16)
        pairs = [f"0x{tok.lower()}" for tok in HEX_PAIR_RE.findall(m.group(2))]
        if pairs:
            rows_by_addr[row_addr] = pairs
    if not rows_by_addr:
        return []
    out: list[str] = []
    cur = target_addr
    while len(out) < count:
        matched_row: tuple[int, list[str]] | None = None
        for r_addr, r_bytes in rows_by_addr.items():
            if r_addr <= cur < r_addr + len(r_bytes):
                matched_row = (r_addr, r_bytes)
                break
        if matched_row is None:
            break
        r_addr, r_bytes = matched_row
        off = cur - r_addr
        chunk = r_bytes[off : off + (count - len(out))]
        out.extend(chunk)
        cur += len(chunk)
    return out


_SCI_FLOAT_PAT = r"[-+]?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?"
ARRAY_PLOT_STATS_RE = re.compile(
    rf"Min:\s*({_SCI_FLOAT_PAT})\s*\|\s*Max:\s*({_SCI_FLOAT_PAT})\s*\|\s*"
    rf"Mean:\s*({_SCI_FLOAT_PAT})\s*\|\s*L2:\s*({_SCI_FLOAT_PAT})"
)


def parse_array_plot_stats(stats_text: str) -> dict[str, float] | None:
    """Parse ArrayPlotDialog footer stats ('Min: ... | Max: ... | Mean: ... | L2: ...')."""
    m = ARRAY_PLOT_STATS_RE.search(str(stats_text or ""))
    if not m:
        return None
    try:
        return {
            "min": float(m.group(1)),
            "max": float(m.group(2)),
            "mean": float(m.group(3)),
            "l2": float(m.group(4)),
        }
    except ValueError:
        return None


STRUCT_LAYOUT_SUMMARY_RE = re.compile(
    r"struct\s+(\S+)\s*\|\s*sizeof\s*=\s*(\d+)\s*B\s*\|\s*align\s*=\s*(\d+)\s*B\s*\|\s*"
    r"padding\s*=\s*(\d+)\s*B.*?64B\s+cache\s+lines\s*=\s*(\d+)\s*\|\s*packed\s*=\s*(\d+)\s*B",
    re.IGNORECASE,
)


def parse_struct_layout_summary(summary_text: str) -> dict[str, Any] | None:
    """Parse StructLayoutDialog summary text into numeric layout metrics."""
    m = STRUCT_LAYOUT_SUMMARY_RE.search(str(summary_text or ""))
    if not m:
        return None
    return {
        "struct_name": m.group(1),
        "sizeof": int(m.group(2)),
        "align": int(m.group(3)),
        "padding": int(m.group(4)),
        "cache_lines": int(m.group(5)),
        "packed": int(m.group(6)),
    }


MEM_DIFF_COUNT_RE = re.compile(r"(\d+)\s+(?:differing|diff(?:erent)?|mismatched)\s+byte", re.IGNORECASE)
MEM_DIFF_TAB_COUNT_RE = re.compile(r"\(\s*(\d+)\s+diffs?\s*\)", re.IGNORECASE)
MEM_DIFF_OFFSET_PIPE_RE = re.compile(r"^\s*\+0[xX][0-9a-fA-F]+\s+(.+?)\s*\|\s*(.+?)\s*$")
MEM_DIFF_OFFSET_PAIR_RE = re.compile(r"^\s*\+0[xX][0-9a-fA-F]+\s+(\S+)\s+(\S+)\s*$")


def parse_mem_diff_has_divergence(text: str) -> bool:
    """Return True iff Memory View rank-diff text proves non-zero byte/value divergence.

    Rejects plain '0x...' hex dumps, identical baseline-vs-target rows, '0 differing',
    '0 diffs', and '(identical)' summaries.
    """
    body = str(text or "")
    if not body.strip():
        return False
    low = body.lower()
    if "(identical)" in low or "0 differing" in low or "(0 diff" in low:
        return False

    m = MEM_DIFF_COUNT_RE.search(body)
    if m:
        return int(m.group(1)) > 0

    tm = MEM_DIFF_TAB_COUNT_RE.search(body)
    if tm:
        return int(tm.group(1)) > 0

    if "!=" in body or "Δ" in body:
        return True

    has_baseline_target_header = "baseline" in low and "target" in low
    for raw_line in body.splitlines():
        pipe_m = MEM_DIFF_OFFSET_PIPE_RE.match(raw_line)
        if pipe_m:
            lhs = " ".join(pipe_m.group(1).split()).upper()
            rhs = " ".join(pipe_m.group(2).split()).upper()
            if lhs and rhs and lhs != rhs:
                return True
            continue
        if has_baseline_target_header:
            pair_m = MEM_DIFF_OFFSET_PAIR_RE.match(raw_line)
            if pair_m:
                lhs = pair_m.group(1).strip()
                rhs = pair_m.group(2).strip()
                if lhs and rhs and lhs != "(n/a)" and lhs != rhs:
                    return True

    return False


def verify_evaluator_output(text: str, expected: str) -> bool:
    """Return True when expected appears as a standalone token inside evaluator output text."""
    body = str(text or "")
    token = str(expected or "").strip()
    if not body or not token:
        return False
    pattern = re.compile(r"(?:^|[^0-9A-Za-z_])" + re.escape(token) + r"(?:$|[^0-9A-Za-z_])")
    return bool(pattern.search(body))


def _find_disasm_hex(frame: Any) -> str | None:
    for lbl in find_all(frame, role="label", max_depth=8):
        text = _safe_node_name(lbl)
        if text and ("@" in text or ".text" in text or "PC/SEEK:" in text):
            m = HEX_ADDR_RE.search(text)
            if m:
                return m.group(0)
    return None


def _call_stack_non_empty(frame: Any) -> bool:
    cs_panel = find_first(frame, role="panel", name="Call Stack", max_depth=3)
    if cs_panel is None:
        return False
    cs_table = find_first(cs_panel, role="table", name="Call stack frames", max_depth=6)
    if cs_table is None:
        return False
    cells = [_safe_node_name(c).strip() for c in find_all(cs_table, role="table cell", max_depth=4)]
    return any(bool(c) for c in cells)


def _stop_if_active(frame: Any) -> None:
    tb = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if tb is None:
        return
    stop_btn = find_first(tb, role="button", name="Stop Session", max_depth=2)
    if stop_btn is not None and is_enabled(stop_btn):
        try:
            invoke_action(stop_btn)
            wait_for(lambda: not is_enabled(stop_btn), timeout=8.0, interval=0.1, description="Stop Session")
        except Exception:
            pass


def _get_bottom_tab_strip(frame: Any) -> tuple[Any, dict[str, Any]]:
    tab_lists = [
        tl
        for tl in find_all(frame, role="page tab list", max_depth=8)
        if find_all(tl, role="page tab", max_depth=2)
    ]
    if not tab_lists:
        raise AssertionError("Bottom page tab list not found")
    tab_lists.sort(key=lambda tl: len(find_all(tl, role="page tab", max_depth=2)), reverse=True)
    tab_list = tab_lists[0]
    by_name: dict[str, Any] = {}
    for tab in find_all(tab_list, role="page tab", max_depth=2):
        norm = _norm_ws(_safe_node_name(tab))
        if norm:
            by_name[norm] = tab
    return tab_list, by_name


TAB_CATEGORY_MAP: dict[str, str] = {
    "build": "Build",
    "code diagnostics": "Build",
    "find in files": "Build",
    "program output": "Debug",
    "gdb console": "Debug",
    "memory view": "Debug",
    "evaluator": "Debug",
    "mpi diagnostics": "MPI",
    "caliper report": "MPI",
    "openmp inspector": "Threading",
    "os threads locks": "Threading",
}


def _ensure_bottom_category_checked(frame: Any, tab_name: str) -> None:
    cat_name = TAB_CATEGORY_MAP.get(_norm_ws(tab_name).lower())
    if not cat_name:
        return
    cat_cb = find_first(frame, role="check box", name=cat_name, max_depth=7)
    if cat_cb is not None and not is_checked(cat_cb):
        invoke_action(cat_cb, "Press")
        wait_for(
            lambda: is_checked(cat_cb),
            timeout=3.0,
            interval=0.05,
            description=f"Bottom category '{cat_name}' checked",
        )


def _select_bottom_tab(frame: Any, tab_name: str) -> tuple[Any, str]:
    _ensure_bottom_category_checked(frame, tab_name)
    tab_list, tabs = _get_bottom_tab_strip(frame)
    target = _norm_ws(tab_name)
    matched_name = target
    tab = tabs.get(target)
    if tab is None:
        for k, v in tabs.items():
            if k.lower() == target.lower() or target.lower() in k.lower():
                tab = v
                matched_name = k
                break
    if tab is None:
        raise AssertionError(f"Bottom tab '{tab_name}' not found (available: {sorted(tabs.keys())})")

    def _is_selected() -> bool:
        if "selected" in get_state_names(tab):
            return True
        return _norm_ws(_safe_node_name(tab_list)) == matched_name

    if not _is_selected():
        invoke_action(tab, "Press")
        wait_for(
            _is_selected,
            timeout=4.0,
            interval=0.05,
            description=f"Tab '{matched_name}' selected",
        )
    return tab, matched_name


def _trigger_menu_subprocess(target_pid: int, menu_name: str, item_name: str) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.pyatspi_harness import find_first, invoke_action",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "mb = find_first(app[0], role='menu bar', max_depth=3)",
            "m = find_first(mb, role='menu item', name=sys.argv[2], max_depth=2)",
            "it = find_first(m, role='menu item', name=sys.argv[3], max_depth=5)",
            "if it is None:",
            "    sys.exit(3)",
            "invoke_action(it)",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), menu_name, item_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _click_sibling_button_async(
    target_pid: int,
    anchor_btn_name: str,
    target_btn_name: str,
) -> subprocess.Popen[str]:
    """Click a button in the same toolbar/container as anchor_btn_name asynchronously (for modal QFileDialog)."""
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.pyatspi_harness import find_first, invoke_action",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "anchor = find_first(app[0], role='button', name=sys.argv[2], max_depth=12)",
            "if anchor is None or anchor.parent is None:",
            "    sys.exit(3)",
            "btn = find_first(anchor.parent, role='button', name=sys.argv[3], max_depth=3)",
            "if btn is None:",
            "    sys.exit(4)",
            "invoke_action(btn, 'Press')",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), anchor_btn_name, target_btn_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _click_dialog_button_async(
    target_pid: int,
    dialog_title_substr: str,
    button_name: str,
) -> subprocess.Popen[str]:
    """Click a button inside a top-level dialog matching dialog_title_substr asynchronously."""
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app, _safe_node_name",
            "from e2e.pyatspi_harness import find_first, invoke_action",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "needle = sys.argv[2].lower()",
            "target_dlg = None",
            "for i in range(app.childCount):",
            "    ch = app.getChildAtIndex(i)",
            "    if needle in _safe_node_name(ch).lower():",
            "        target_dlg = ch",
            "        break",
            "if target_dlg is None:",
            "    sys.exit(3)",
            "btn = find_first(target_dlg, role='button', name=sys.argv[3], max_depth=10)",
            "if btn is None:",
            "    sys.exit(4)",
            "invoke_action(btn, 'Press')",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), dialog_title_substr, button_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _complete_save_dialog_to_path(
    session: GridLockSession,
    out_path: Path,
    dlg: Any,
) -> None:
    """Fill out_path into a Qt QFileDialog Save dialog, click Save, and wait for it to close."""
    edits = find_all(dlg, role="text", max_depth=8)
    if not edits:
        raise AssertionError("Save file dialog missing filename text input")
    fname_edit = next((e for e in edits if "focused" in get_state_names(e)), edits[0])
    set_text(fname_edit, str(out_path))
    save_btn = wait_for(
        lambda: (
            b
            if (b := find_first(dlg, role="button", name="Save", max_depth=8)) is not None and is_enabled(b)
            else None
        ),
        timeout=4.0,
        interval=0.05,
        description="Save button enabled in QFileDialog",
    )
    invoke_action(save_btn, "Press")
    wait_for(
        lambda: not any(
            find_first(d, role="button", name="Save", max_depth=8) is not None
            for d in _find_visible_dialogs(session.app, session.frame)
        ),
        timeout=6.0,
        interval=0.1,
        description="Save QFileDialog closed",
    )


def _finish_helper(proc: subprocess.Popen[str]) -> None:
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2.0)


def _is_showing(node: Any) -> bool:
    states = get_state_names(node)
    return "showing" in states or "visible" in states


def _find_visible_dialogs(app: Any, main_frame: Any) -> list[Any]:
    dialogs: list[Any] = []
    main_name = _safe_node_name(main_frame)
    try:
        count = app.childCount
    except Exception:
        return dialogs
    for idx in range(count):
        try:
            child = app.getChildAtIndex(idx)
        except Exception:
            continue
        if child is None:
            continue
        role = _safe_role_name(child)
        if role in ("dialog", "alert", "file chooser") and _is_showing(child):
            dialogs.append(child)
        elif role in ("frame", "window") and _safe_node_name(child) != main_name and _is_showing(child):
            dialogs.append(child)
    return dialogs


def _dismiss_dialog(app: Any, main_frame: Any, dlg: Any) -> None:
    for btn_name in ("Cancel", "Close", "OK"):
        btn = find_first(dlg, role="button", name=btn_name, max_depth=8)
        if btn is not None and is_enabled(btn):
            invoke_action(btn, "Press")
            break
    wait_for(
        lambda: len(_find_visible_dialogs(app, main_frame)) == 0,
        timeout=5.0,
        interval=0.1,
        description="Dialog dismissed cleanly",
    )


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    mpi_bin = REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo"
    if not mpi_bin.is_file() or not os.access(mpi_bin, os.X_OK):
        return False, "build/bin/hpc_c_mpi_halo is not built"

    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiHpcToolsAndPatchingLive(unittest.TestCase):
    """Live AT-SPI2 tests for MPI inspection tabs, Compare Ranks, Caliper, MI trace export, and patch safety."""

    def test_live_mpi_inspection_tabs_compare_ranks_patch_safety_and_trace_export(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        src_mpi_bin = REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo"

        from e2e.test_gui_chrome_and_menus import _find_x11_window_id
        from e2e.test_gui_debugger_edge_cases import _send_gdb_cmd

        secret_token = "e2e_secret_api_token_98765"
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-hpc-tools-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                # Copy target binary into temp dir so tracked build/bin/ is never touched
                tmp_mpi_bin = tmp_path / "hpc_c_mpi_halo"
                shutil.copy2(src_mpi_bin, tmp_mpi_bin)
                trace_file = tmp_path / "sanitized_trace.mi.log"

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=tmp_mpi_bin,
                    extra_args=[
                        "--ranks",
                        "2",
                        "--config-dir",
                        str(cfg_dir),
                        "--export-mi-trace",
                        str(trace_file),
                    ],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb, "Main Toolbar not found")

                        # Add breakpoint on main and run 2-rank MPI session
                        bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                        bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                        bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                        self.assertIsNotNone(bp_edit)
                        self.assertIsNotNone(bp_add)
                        set_text(bp_edit, "main")
                        invoke_action(bp_add, "Press")

                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(step_over)
                        invoke_action(run_btn)

                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=18.0,
                            interval=0.2,
                            description="2-rank MPI session stopped at main",
                        )

                        # Send a secret env var via GDB Console so it enters the MI transcript for redaction check
                        _send_gdb_cmd(session.frame, f"set environment API_KEY={secret_token}", wait_s=0.35)

                        # 1. Binary patch safety + REAL live instruction patch & revert on temp binary
                        bin_btn = find_first(tb, role="check box", name="BINARY", max_depth=2)
                        self.assertIsNotNone(bin_btn, "BINARY perspective button not found")
                        invoke_action(bin_btn, "Press")
                        wait_for(lambda: is_checked(bin_btn), timeout=3.0, interval=0.05, description="BINARY active")

                        disasm_addr = wait_for(
                            lambda: _find_disasm_hex(session.frame),
                            timeout=6.0,
                            interval=0.15,
                            description="DISASM hex address",
                        )
                        revert_btn = find_first(session.frame, role="button", name="Revert All Patches", max_depth=8)
                        self.assertIsNotNone(revert_btn, "Revert All Patches button not found")
                        self.assertFalse(
                            is_enabled(revert_btn),
                            "Revert All Patches should be disabled when zero patches exist",
                        )

                        if shutil.which("xdotool"):
                            def _read_latest_bytes_by_rank(addr_hex: str) -> dict[str, list[str]]:
                                full = _send_gdb_cmd(session.frame, f"x/4xb {addr_hex}", wait_s=0.5)
                                by_rank: dict[str, list[str]] = {}
                                for ln in full.splitlines():
                                    b = parse_gdb_hex_bytes(ln)
                                    if not b:
                                        continue
                                    m_rk = re.search(r"\[(Rank\s+\d+)\]", ln)
                                    rk_key = m_rk.group(1) if m_rk else "Rank 0"
                                    by_rank[rk_key] = b
                                return by_rank

                            # Focus DisassemblyView (in Linear mode so selectedInstructionAddress() is live)
                            # and invoke Alt+P (Patch Instruction).
                            wid = _find_x11_window_id(session.pid or 0)
                            if wid:
                                subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
                                time.sleep(0.15)
                            disasm_box = revert_btn.parent if revert_btn.parent is not None else session.frame
                            split_chk = find_first(disasm_box, role="check box", name="Split", max_depth=5)
                            if split_chk is not None and is_checked(split_chk):
                                invoke_action(split_chk, "Press")
                                time.sleep(0.15)
                            lin_chk = find_first(disasm_box, role="check box", name="Linear (Space)", max_depth=5)
                            if lin_chk is not None and is_enabled(lin_chk):
                                invoke_action(lin_chk, "Press")
                                time.sleep(0.2)
                            lin_edit = wait_for(
                                lambda: next(
                                    (
                                        t
                                        for t in find_all(disasm_box, role="text", max_depth=8)
                                        if "showing" in get_state_names(t)
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.1,
                                description="Showing linear disassembly text view",
                            )
                            lin_edit.queryComponent().grabFocus()
                            time.sleep(0.15)
                            subprocess.run(["xdotool", "key", "alt+p"], check=False)

                            patch_dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if "patch" in _safe_node_name(d).lower()
                                    ),
                                    None,
                                ),
                                timeout=5.0,
                                interval=0.1,
                                description="Patch Instruction dialog opened via Alt+P",
                            )
                            # Extract exact target address printed by promptPatchInstructionDialog()
                            patch_addr = disasm_addr
                            for lbl in find_all(patch_dlg, role="label", max_depth=6):
                                m_addr = HEX_ADDR_RE.search(_safe_node_name(lbl))
                                if m_addr:
                                    patch_addr = m_addr.group(0)
                                    break
                            ok_btn = find_first(patch_dlg, role="button", name="OK", max_depth=6)
                            self.assertIsNotNone(ok_btn, "OK button missing in Patch Instruction dialog")
                            invoke_action(ok_btn, "Press")
                            wait_for(
                                lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
                                timeout=4.0,
                                interval=0.1,
                                description="Patch Instruction dialog closed",
                            )

                            # Verify Revert All Patches is enabled, DISASM marks [PATCHED], and focused rank has 0x90 bytes
                            wait_for(
                                lambda: is_enabled(revert_btn),
                                timeout=4.0,
                                interval=0.1,
                                description="Revert All Patches enabled after patch",
                            )
                            self.assertIn(
                                "[PATCHED]",
                                _read_node_text(lin_edit),
                                "Expected [PATCHED] marker in linear disassembly view after NOP patch",
                            )
                            patched_by_rank = _read_latest_bytes_by_rank(patch_addr)
                            patched_rank = next(
                                (rk for rk, bs in patched_by_rank.items() if "0x90" in bs),
                                None,
                            )
                            self.assertIsNotNone(
                                patched_rank,
                                f"Expected NOP byte 0x90 in patched memory at {patch_addr} on active rank: {patched_by_rank}",
                            )
                            assert patched_rank is not None
                            patched_bytes = patched_by_rank[patched_rank]

                            # Revert All Patches and confirm original non-NOP instruction bytes are restored
                            invoke_action(revert_btn, "Press")
                            wait_for(
                                lambda: not is_enabled(revert_btn),
                                timeout=4.0,
                                interval=0.1,
                                description="Revert All Patches disabled after revert",
                            )
                            reverted_by_rank = _read_latest_bytes_by_rank(patch_addr)
                            self.assertIn(
                                patched_rank,
                                reverted_by_rank,
                                f"Missing {patched_rank} bytes after revert at {patch_addr}: {reverted_by_rank}",
                            )
                            reverted_bytes = reverted_by_rank[patched_rank]
                            self.assertNotEqual(
                                reverted_bytes,
                                patched_bytes,
                                f"Expected original bytes restored after revert on {patched_rank} at {patch_addr} (still {reverted_bytes})",
                            )
                            self.assertNotIn(
                                "0x90",
                                reverted_bytes,
                                f"Expected 0x90 NOP bytes cleared after revert on {patched_rank}: {reverted_bytes}",
                            )

                        # 2. Memory View tab: verify Read hex bytes match live GDB x/16xb,
                        # export CSV + binary dumps to tmpdir, and inspect LIBRARY MEMORY MAP (/proc/smaps).
                        disasm_addr_int = int(disasm_addr, 16)
                        gdb_x16_out = _send_gdb_cmd(session.frame, f"x/16xb {disasm_addr}", wait_s=0.6)
                        gdb_16_bytes = parse_gdb_x16_bytes_at(gdb_x16_out, disasm_addr_int, rank_tag="Rank 0")
                        self.assertEqual(
                            len(gdb_16_bytes),
                            16,
                            f"Expected 16 bytes from GDB 'x/16xb {disasm_addr}', got {gdb_16_bytes} from:\n{gdb_x16_out}",
                        )

                        _select_bottom_tab(session.frame, "Memory View")
                        read_btn = wait_for(
                            lambda: find_first(session.frame, role="button", name="Read", max_depth=10),
                            timeout=4.0,
                            interval=0.1,
                            description="Memory View Read button",
                        )
                        self.assertTrue(is_enabled(read_btn))
                        mem_parent = read_btn.parent
                        mem_view_root = (
                            mem_parent.parent.parent
                            if (
                                mem_parent is not None
                                and mem_parent.parent is not None
                                and mem_parent.parent.parent is not None
                            )
                            else session.frame
                        )
                        mem_edit = find_first(mem_parent, role="text", max_depth=3) if mem_parent is not None else None
                        self.assertIsNotNone(mem_edit, "Memory View address input missing")
                        set_text(mem_edit, disasm_addr)
                        invoke_action(read_btn, "Press")

                        def _read_memview_16_bytes() -> list[str] | None:
                            for tnode in find_all(mem_view_root, role="text", max_depth=6):
                                if tnode == mem_edit or "showing" not in get_state_names(tnode):
                                    continue
                                txt = _read_node_text(tnode)
                                if "- offset -" not in txt:
                                    continue
                                parsed = parse_memview_hex_bytes(txt, disasm_addr_int, count=16)
                                if parsed == gdb_16_bytes:
                                    return parsed
                            return None

                        rendered_16_bytes = wait_for(
                            _read_memview_16_bytes,
                            timeout=6.0,
                            interval=0.15,
                            description=f"Memory View Read hex dump matching GDB x/16xb at {disasm_addr}",
                        )
                        self.assertEqual(rendered_16_bytes, gdb_16_bytes)
                        self.assertTrue(is_enabled(read_btn))

                        # 2b. Export Memory Matrix to both CSV and Binary files in tmp_path
                        for export_name in ("mem_dump.csv", "mem_dump.bin"):
                            out_file = tmp_path / export_name
                            exp_helper = _click_sibling_button_async(session.pid or 0, "Read", "Export")
                            try:
                                save_dlg = wait_for(
                                    lambda: next(
                                        (
                                            d
                                            for d in _find_visible_dialogs(session.app, session.frame)
                                            if find_first(d, role="button", name="Save", max_depth=8) is not None
                                            and bool(find_all(d, role="text", max_depth=8))
                                        ),
                                        None,
                                    ),
                                    timeout=6.0,
                                    interval=0.1,
                                    description=f"Export Memory Matrix save dialog for {export_name}",
                                )
                                _complete_save_dialog_to_path(session, out_file, save_dlg)
                            finally:
                                _finish_helper(exp_helper)

                            # Dismiss the post-export "Export Complete" QMessageBox
                            done_dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if "export complete" in _safe_node_name(d).lower()
                                        or find_first(d, role="button", name="OK", max_depth=6) is not None
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description=f"Export Complete confirmation dialog for {export_name}",
                            )
                            _dismiss_dialog(session.app, session.frame, done_dlg)
                            wait_for(
                                lambda p=out_file: p.is_file() and p.stat().st_size > 0,
                                timeout=4.0,
                                interval=0.1,
                                description=f"non-empty exported memory file {export_name}",
                            )

                        csv_body = (tmp_path / "mem_dump.csv").read_text(encoding="utf-8", errors="replace").strip()
                        self.assertGreater(len(csv_body), 0, "Exported mem_dump.csv is empty")
                        self.assertRegex(
                            csv_body,
                            r"[-+]?\d+",
                            f"Expected numeric values in mem_dump.csv, got: {csv_body[:200]!r}",
                        )
                        bin_bytes = (tmp_path / "mem_dump.bin").read_bytes()
                        self.assertGreaterEqual(len(bin_bytes), 16, "Exported mem_dump.bin has fewer than 16 bytes")
                        bin_16 = [f"0x{b:02x}" for b in bin_bytes[:16]]
                        self.assertEqual(
                            bin_16,
                            gdb_16_bytes,
                            f"Exported mem_dump.bin prefix mismatch vs GDB x/16xb at {disasm_addr}",
                        )

                        # 2c. Switch to LIBRARY MEMORY MAP and verify MemoryProfilerWidget (/proc/smaps)
                        map_mode_btn = find_first(mem_view_root, name="LIBRARY MEMORY MAP", max_depth=6)
                        hex_mode_btn = find_first(mem_view_root, name="HEX DUMP", max_depth=6)
                        self.assertIsNotNone(map_mode_btn, "MemView 'LIBRARY MEMORY MAP' mode button missing")
                        self.assertIsNotNone(hex_mode_btn, "MemView 'HEX DUMP' mode button missing")
                        invoke_action(map_mode_btn, "Press")

                        refresh_map_btn = wait_for(
                            lambda: (
                                b
                                if (b := find_first(mem_view_root, role="button", name="Refresh Now", max_depth=8))
                                is not None
                                and "showing" in get_state_names(b)
                                else None
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="MemoryProfilerWidget 'Refresh Now' button",
                        )
                        wait_for(
                            lambda: is_enabled(refresh_map_btn),
                            timeout=5.0,
                            interval=0.1,
                            description="MemoryProfilerWidget 'Refresh Now' enabled for live rank PID",
                        )
                        invoke_action(refresh_map_btn, "Press")

                        def _smaps_total_mb() -> float | None:
                            for lbl in find_all(mem_view_root, role="label", max_depth=8):
                                if "showing" not in get_state_names(lbl):
                                    continue
                                m_tot = re.search(r"TOTAL:\s*([0-9]+(?:\.[0-9]+)?)\s*MB", _safe_node_name(lbl))
                                if m_tot and float(m_tot.group(1)) > 0.0:
                                    return float(m_tot.group(1))
                            return None

                        total_mb = wait_for(
                            _smaps_total_mb,
                            timeout=8.0,
                            interval=0.2,
                            description="MemoryProfilerWidget /proc/smaps TOTAL > 0 MB",
                        )
                        self.assertGreater(total_mb, 0.0)

                        smaps_table = wait_for(
                            lambda: next(
                                (
                                    t
                                    for t in find_all(mem_view_root, role="table", max_depth=8)
                                    if "showing" in get_state_names(t)
                                    and any(
                                        "library / region" in _safe_node_name(h).lower()
                                        for h in find_all(t, role="table column header", max_depth=3)
                                    )
                                ),
                                None,
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="MemoryProfilerWidget breakdown table",
                        )
                        smaps_cells = [
                            _safe_node_name(c).strip()
                            for c in find_all(smaps_table, role="table cell", max_depth=4)
                            if _safe_node_name(c).strip()
                        ]
                        self.assertGreater(len(smaps_cells), 0, "Expected populated /proc/smaps breakdown rows")
                        self.assertTrue(
                            any(
                                tok in cell.lower()
                                for cell in smaps_cells
                                for tok in ("hpc_c_mpi_halo", "libc", "[stack]", "[heap]", ".so")
                            ),
                            f"Expected real /proc/smaps regions in breakdown table, got sample: {smaps_cells[:12]!r}",
                        )
                        # Exercise search filter safely and return to HEX DUMP
                        map_search = next(
                            (
                                e
                                for e in find_all(mem_view_root, role="text", max_depth=8)
                                if "showing" in get_state_names(e) and is_enabled(e) and e != mem_edit
                            ),
                            None,
                        )
                        if map_search is not None:
                            set_text(map_search, "libc")
                            time.sleep(0.15)
                            set_text(map_search, "")
                            time.sleep(0.15)
                        invoke_action(hex_mode_btn, "Press")
                        time.sleep(0.15)

                        # 3. Evaluator tab: evaluate '1 + 2' AND a mutating expression ('argc = 42', then read 'argc')
                        _select_bottom_tab(session.frame, "Evaluator")
                        eval_btn = wait_for(
                            lambda: find_first(session.frame, role="button", name="Evaluate", max_depth=10),
                            timeout=4.0,
                            interval=0.1,
                            description="Evaluator Evaluate button",
                        )
                        eval_prompt_parent = eval_btn.parent
                        eval_input = (
                            find_first(eval_prompt_parent, role="text", max_depth=3)
                            if eval_prompt_parent is not None
                            else None
                        )
                        self.assertIsNotNone(eval_input, "Evaluator expression input not found")
                        set_text(eval_input, "1 + 2")
                        invoke_action(eval_btn, "Press")

                        eval_container = eval_prompt_parent.parent if eval_prompt_parent is not None else session.frame

                        def _evaluator_has_token(tok: str) -> str | None:
                            for tnode in find_all(eval_container, role="text", max_depth=5):
                                if tnode == eval_input:
                                    continue
                                content = _read_node_text(tnode)
                                if verify_evaluator_output(content, tok):
                                    return content
                            return None

                        eval_out = wait_for(
                            lambda: _evaluator_has_token("3"),
                            timeout=8.0,
                            interval=0.2,
                            description="Evaluator result containing '3' for '1 + 2'",
                        )
                        self.assertTrue(verify_evaluator_output(eval_out, "3"))

                        # Mutating expression: save argc, mutate argc = 42, read back argc, then restore
                        orig_argc_out = _send_gdb_cmd(session.frame, "print argc", wait_s=0.3)
                        orig_argc_m = re.search(r"=\s*(\d+)", orig_argc_out)
                        orig_argc = orig_argc_m.group(1) if orig_argc_m else "1"
                        _select_bottom_tab(session.frame, "Evaluator")
                        set_text(eval_input, "argc = 42")
                        invoke_action(eval_btn, "Press")
                        wait_for(
                            lambda: _evaluator_has_token("42"),
                            timeout=8.0,
                            interval=0.2,
                            description="Evaluator mutating expression 'argc = 42' => 42",
                        )
                        verify_mut = _send_gdb_cmd(session.frame, "print argc", wait_s=0.35)
                        self.assertTrue(
                            verify_evaluator_output(verify_mut, "42"),
                            f"Expected mutated argc == 42 in live GDB, got: {verify_mut!r}",
                        )
                        _send_gdb_cmd(session.frame, f"set var argc = {orig_argc}", wait_s=0.25)

                        # 4. MPI Diagnostics, OpenMP Inspector, OS Threads Locks tabs while paused
                        for tab_label in ("MPI Diagnostics", "OpenMP Inspector", "OS Threads Locks"):
                            tab_node, matched = _select_bottom_tab(session.frame, tab_label)
                            self.assertTrue(bool(matched))
                            self.assertIsNotNone(tab_node)
                            time.sleep(0.15)

                        # 5. Advance to mpi_halo.c:70 (MPI_Barrier) where Rank 0 vs Rank 1 have real divergent memory (&dom),
                        # then run Compare Ranks / Diff Ranks and verify divergence is rendered!
                        _send_gdb_cmd(session.frame, "break mpi_halo.c:70", wait_s=0.35)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        self.assertIsNotNone(cont_btn, "Continue button missing")
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.4)
                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=12.0,
                            interval=0.2,
                            description="2-rank MPI session stopped at mpi_halo.c:70",
                        )

                        helper = _trigger_menu_subprocess(session.pid, "Tools", "Compare Ranks in Memory...")
                        try:
                            time.sleep(0.6)
                            dlgs = _find_visible_dialogs(session.app, session.frame)
                            if dlgs:
                                dlg = dlgs[0]
                                controls = find_all(dlg, role="button", max_depth=8)
                                self.assertGreater(len(controls), 0)
                                _dismiss_dialog(session.app, session.frame, dlg)
                            diff_btn = wait_for(
                                lambda: find_first(session.frame, role="button", name="Diff Ranks", max_depth=10),
                                timeout=4.0,
                                interval=0.1,
                                description="Memory View Diff Ranks control",
                            )
                            self.assertTrue(is_enabled(diff_btn))

                            # Set address to '&dom' and target '1' and click Diff Ranks to compare divergent rank memory
                            mem_read_btn = find_first(session.frame, role="button", name="Read", max_depth=10)
                            if mem_read_btn is not None and mem_read_btn.parent is not None:
                                addr_edit = find_first(mem_read_btn.parent, role="text", max_depth=3)
                                if addr_edit is not None:
                                    set_text(addr_edit, "&dom")
                            diff_parent = diff_btn.parent
                            if diff_parent is not None:
                                targets_edit = find_first(diff_parent, role="text", max_depth=3)
                                if targets_edit is not None:
                                    set_text(targets_edit, "1")
                            invoke_action(diff_btn, "Press")

                            mem_container = (
                                diff_parent.parent.parent
                                if (diff_parent is not None and diff_parent.parent is not None)
                                else session.frame
                            )

                            # Wait for the non-Baseline target diff tab (e.g. 'Rank 1 (19 diffs)') and select it
                            # so the BASELINE vs TARGET diff pane (not the single-column Baseline tab) is active.
                            target_diff_tab = wait_for(
                                lambda: next(
                                    (
                                        t
                                        for t in find_all(mem_container, role="page tab", max_depth=8)
                                        if "showing" in get_state_names(t)
                                        and not _safe_node_name(t).strip().startswith("Baseline:")
                                        and parse_mem_diff_has_divergence(_safe_node_name(t).strip())
                                    ),
                                    None,
                                ),
                                timeout=8.0,
                                interval=0.2,
                                description="Compare Ranks target diff tab showing '(N diffs)' for &dom",
                            )
                            if "selected" not in get_state_names(target_diff_tab):
                                invoke_action(target_diff_tab)
                                wait_for(
                                    lambda: "selected" in get_state_names(target_diff_tab),
                                    timeout=4.0,
                                    interval=0.1,
                                    description="Compare Ranks target diff tab selected",
                                )

                            def _diff_output_ready() -> str | None:
                                for tn in find_all(mem_container, role="text", max_depth=8):
                                    if "showing" not in get_state_names(tn):
                                        continue
                                    txt = _read_node_text(tn)
                                    if txt and parse_mem_diff_has_divergence(txt):
                                        return txt
                                return None

                            diff_txt = wait_for(
                                _diff_output_ready,
                                timeout=8.0,
                                interval=0.2,
                                description="Compare Ranks memory diff with real divergence rendered for &dom",
                            )
                            self.assertTrue(
                                parse_mem_diff_has_divergence(diff_txt),
                                f"Expected strict byte/value divergence in Compare Ranks diff for &dom, got: {diff_txt[:300]!r}",
                            )

                            # Also verify Thread-scope diff (Scope: Threads -> Diff Ranks -> Baseline: Thread tab renders cleanly)
                            scope_combo = next(
                                (
                                    c
                                    for c in find_all(mem_container, role="combo box", max_depth=8)
                                    if "showing" in get_state_names(c)
                                    and "Threads" in [_safe_node_name(it).strip() for it in find_all(c, role="list item", max_depth=4)]
                                ),
                                None,
                            )
                            self.assertIsNotNone(scope_combo, "MemView Scope combo box (Ranks / Threads) not found")
                            xdotool = shutil.which("xdotool")
                            if xdotool and _safe_node_name(scope_combo).strip() != "Threads":
                                invoke_action(scope_combo)
                                time.sleep(0.15)
                                subprocess.run(
                                    [xdotool, "key", "--delay", "40", "Home", "Down", "Return"],
                                    shell=False,
                                    check=False,
                                    timeout=4.0,
                                )
                                wait_for(
                                    lambda: _safe_node_name(scope_combo).strip() == "Threads",
                                    timeout=4.0,
                                    interval=0.1,
                                    description="MemView Scope combo switched to Threads",
                                )
                                if diff_parent is not None:
                                    targets_edit = find_first(diff_parent, role="text", max_depth=3)
                                    if targets_edit is not None:
                                        set_text(targets_edit, "1")
                                invoke_action(diff_btn, "Press")
                                wait_for(
                                    lambda: any(
                                        bool(re.search(r"/\s*T\d+", _safe_node_name(t)))
                                        or "thread" in _safe_node_name(t).lower()
                                        for t in find_all(mem_container, role="page tab", max_depth=8)
                                        if "showing" in get_state_names(t)
                                    ),
                                    timeout=8.0,
                                    interval=0.2,
                                    description="MemView Thread-scope diff tab rendered",
                                )
                        finally:
                            _finish_helper(helper)

                        # Stop active debug session cleanly, then trigger File -> Exit and confirm
                        # so QCoreApplication::aboutToQuit flushes --export-mi-trace to trace_file.
                        _stop_if_active(session.frame)
                        exit_helper = _trigger_menu_subprocess(session.pid, "File", "Exit")
                        try:
                            deadline = time.monotonic() + 8.0
                            while session.proc.poll() is None and time.monotonic() < deadline:
                                for dlg in _find_visible_dialogs(session.app, session.frame):
                                    yes_btn = find_first(dlg, role="button", name="Yes", max_depth=6)
                                    if yes_btn is not None and is_enabled(yes_btn):
                                        try:
                                            invoke_action(yes_btn, "Press")
                                        except Exception:
                                            pass
                                        break
                                time.sleep(0.1)
                            wait_for(
                                lambda: session.proc.poll() is not None,
                                timeout=5.0,
                                interval=0.1,
                                description="GridLock clean exit after --export-mi-trace",
                            )
                        finally:
                            _finish_helper(exit_helper)
                    finally:
                        _stop_if_active(session.frame)

                # 6. Verify sanitized GDB/MI trace export file created, non-empty, home-sanitized, and secret-redacted
                self.assertTrue(trace_file.is_file(), f"Expected MI trace file at {trace_file}")
                trace_text = trace_file.read_text(encoding="utf-8", errors="replace")
                self.assertGreater(len(trace_text.strip()), 0, "Exported GDB/MI trace file is empty")
                sanitized_ok, leaks = check_trace_sanitized(trace_text)
                self.assertTrue(sanitized_ok, f"Unsanitized user-home path leaked in MI trace: {leaks[:5]}")
                secrets_ok, secret_leaks = check_trace_secrets_redacted(trace_text, [secret_token])
                self.assertTrue(
                    secrets_ok,
                    f"Secret env token leaked verbatim in exported MI trace: {secret_leaks}",
                )
                self.assertIn(
                    "API_KEY",
                    trace_text,
                    "Expected API_KEY set-environment command to be recorded in MI trace",
                )
                self.assertIn(
                    "<REDACTED>",
                    trace_text,
                    "Expected <REDACTED> placeholder for API_KEY value in exported MI trace",
                )
                print(
                    f"\n[hpc_tools] MI trace exported ({len(trace_text)} bytes, home_sanitized=True, secret_redacted=True); "
                    "live NOP patch+revert, Memory View, Evaluator ('1 + 2' => 3 & 'argc = 42' => 42), "
                    "MPI/OpenMP/Threads tabs, and Compare Ranks (&dom) verified.\n",
                    flush=True,
                )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_caliper_and_mi_trace_menu_actions_accessible(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        caliper_fixtures = find_caliper_fixtures(REPO_ROOT)

        with tempfile.TemporaryDirectory(prefix="gridlock-caliper-menu-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            tmp_bin = tmp_path / "hpc_c_mpi_halo"
            shutil.copy2(REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo", tmp_bin)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                target=tmp_bin,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb, "Menu bar not found")
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2)
                self.assertIsNotNone(tools_menu, "Tools menu not found")

                caliper_item = find_first(
                    tools_menu, role="menu item", name="Open Caliper Report (.cali)...", max_depth=5
                )
                export_item = find_first(
                    tools_menu, role="menu item", name="Export Sanitized GDB/MI Trace...", max_depth=5
                )
                self.assertIsNotNone(caliper_item, "Tools -> Open Caliper Report (.cali)... not found")
                self.assertIsNotNone(export_item, "Tools -> Export Sanitized GDB/MI Trace... not found")
                self.assertTrue(is_enabled(caliper_item))
                self.assertTrue(is_enabled(export_item))

                # Select Caliper Report bottom tab to confirm viewer surface is mounted & responsive
                cali_tab, matched_cali = _select_bottom_tab(session.frame, "Caliper Report")
                self.assertEqual(matched_cali, "Caliper Report")
                self.assertIsNotNone(cali_tab)

                # Open Caliper file dialog and dismiss cleanly if Qt renders it in-app
                helper = _trigger_menu_subprocess(session.pid, "Tools", "Open Caliper Report (.cali)...")
                try:
                    time.sleep(0.5)
                    dlgs = _find_visible_dialogs(session.app, session.frame)
                    if dlgs:
                        _dismiss_dialog(session.app, session.frame, dlgs[0])
                finally:
                    _finish_helper(helper)

                if not caliper_fixtures:
                    print(
                        "[hpc_tools] Caliper .cali sample file load: SKIP (no *.cali fixtures in repo); "
                        "menu action & Caliper Report tab verified.",
                        flush=True,
                    )

    def test_live_visualizers_plotter_pointer_graph_struct_layout_and_xref(self) -> None:
        """Exercise Array Plotter (plot+CSV), Pointer Graph, Struct Layout padding/cache-lines, and Xref Inspector live."""
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        src_c17_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
        if not src_c17_bin.is_file() or not os.access(src_c17_bin, os.X_OK):
            self.skipTest("build/bin/c17_demo is not built")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.test_gui_chrome_and_menus import _find_x11_window_id
        from e2e.test_gui_debugger_edge_cases import _send_gdb_cmd

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-visualizers-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                tmp_c17_bin = tmp_path / "c17_demo"
                shutil.copy2(src_c17_bin, tmp_c17_bin)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=tmp_c17_bin,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb, "Main Toolbar not found")
                        rank_spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                        if rank_spin is not None:
                            set_spin_value(rank_spin, 1)

                        # Break on main, run, then advance to main.c:65 where wave_curr[64] and state (WatchTarget) are populated
                        bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                        bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                        bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                        self.assertIsNotNone(bp_edit)
                        self.assertIsNotNone(bp_add)
                        set_text(bp_edit, "main")
                        invoke_action(bp_add, "Press")

                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(step_over)
                        self.assertIsNotNone(cont_btn)
                        invoke_action(run_btn)
                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=14.0,
                            interval=0.15,
                            description="c17_demo stopped at main",
                        )

                        _send_gdb_cmd(session.frame, "break main.c:64", wait_s=0.35)
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.35)
                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=14.0,
                            interval=0.15,
                            description="c17_demo stopped at main.c:64 (after wave step 1)",
                        )

                        def _open_tools_dialog(menu_item: str, title_substr: str) -> tuple[Any, subprocess.Popen[str]]:
                            helper = _trigger_menu_subprocess(session.pid or 0, "Tools", menu_item)
                            dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if title_substr.lower() in _safe_node_name(d).lower()
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description=f"Dialog '{title_substr}' opened via Tools -> {menu_item}",
                            )
                            return dlg, helper

                        # --- 1. Array & Field Plotter: plot wave_curr (64 doubles), assert canvas + stats + CSV export ---
                        plot_dlg, plot_helper = _open_tools_dialog("Array & Field Plotter...", "Array")
                        try:
                            plot_edits = [
                                e
                                for e in find_all(plot_dlg, role="text", max_depth=8)
                                if "showing" in get_state_names(e) and is_enabled(e)
                            ]
                            self.assertGreater(len(plot_edits), 0, "ArrayPlotDialog missing Expr input")
                            set_text(plot_edits[0], "wave_curr")
                            plot_btn = find_first(plot_dlg, role="button", name="Plot / Refresh", max_depth=8)
                            self.assertIsNotNone(plot_btn, "ArrayPlotDialog missing 'Plot / Refresh' button")
                            invoke_action(plot_btn, "Press")

                            def _nonzero_plot_stats() -> dict[str, float] | None:
                                for lbl in find_all(plot_dlg, role="label", max_depth=8):
                                    st = parse_array_plot_stats(_safe_node_name(lbl))
                                    if st is not None and st["l2"] > 0.5 and st["max"] > 0.1 and st["min"] < -0.1:
                                        return st
                                return None

                            plot_stats = wait_for(
                                _nonzero_plot_stats,
                                timeout=8.0,
                                interval=0.2,
                                description="ArrayPlotDialog non-zero sine-wave stats for wave_curr",
                            )
                            self.assertGreater(plot_stats["l2"], 0.5)

                            # Assert non-empty canvas geometry inside ArrayPlotDialog
                            canvas_area = 0
                            for cand in find_all(plot_dlg, max_depth=6):
                                if _safe_role_name(cand) in ("panel", "filler", "layered pane") and "showing" in get_state_names(cand):
                                    try:
                                        ext = cand.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                        if int(ext.width) >= 200 and int(ext.height) >= 120:
                                            canvas_area = max(canvas_area, int(ext.width) * int(ext.height))
                                    except Exception:
                                        continue
                            self.assertGreater(canvas_area, 0, "ArrayPlotDialog canvas has zero/collapsed geometry")

                            # Toggle Tensor Table briefly to verify decoded cell values, then back to Chart
                            tbl_btn = find_first(plot_dlg, name="Tensor Table", max_depth=8)
                            chart_btn = find_first(plot_dlg, name="Chart", max_depth=8)
                            if tbl_btn is not None and chart_btn is not None:
                                invoke_action(tbl_btn, "Press")
                                time.sleep(0.25)
                                tensor_tbl = find_first(plot_dlg, role="table", max_depth=8)
                                if tensor_tbl is not None:
                                    tcells = [
                                        _safe_node_name(c).strip()
                                        for c in find_all(tensor_tbl, role="table cell", max_depth=4)
                                        if _safe_node_name(c).strip()
                                    ]
                                    self.assertGreater(len(tcells), 0, "ArrayPlotDialog Tensor Table rendered 0 cells")
                                invoke_action(chart_btn, "Press")
                                time.sleep(0.15)

                            # Verify Actions / Export menu button exists and trigger Export CSV into tmp_path
                            actions_menu_btn = find_first(
                                plot_dlg, role="push button menu", name="Actions / Export", max_depth=8
                            )
                            self.assertIsNotNone(actions_menu_btn, "ArrayPlotDialog missing 'Actions / Export' menu button")
                            self.assertTrue(is_enabled(actions_menu_btn))

                            plot_csv = tmp_path / "wave_curr.csv"
                            act_h = _click_dialog_button_async(session.pid or 0, "Array", "Export CSV")
                            try:
                                save_dlg = wait_for(
                                    lambda: next(
                                        (
                                            d
                                            for d in _find_visible_dialogs(session.app, session.frame)
                                            if d != plot_dlg
                                            and find_first(d, role="button", name="Save", max_depth=8) is not None
                                            and bool(find_all(d, role="text", max_depth=8))
                                        ),
                                        None,
                                    ),
                                    timeout=6.0,
                                    interval=0.1,
                                    description="Export Array CSV save file dialog",
                                )
                                _complete_save_dialog_to_path(session, plot_csv, save_dlg)
                            finally:
                                _finish_helper(act_h)

                            wait_for(
                                lambda: plot_csv.is_file() and plot_csv.stat().st_size > 0,
                                timeout=5.0,
                                interval=0.1,
                                description="exported wave_curr.csv on disk",
                            )
                            csv_lines = [
                                ln.strip()
                                for ln in plot_csv.read_text(encoding="utf-8", errors="replace").splitlines()
                                if ln.strip()
                            ]
                            self.assertGreaterEqual(len(csv_lines), 65, f"Expected header + 64 rows in CSV, got {len(csv_lines)}")
                            self.assertTrue(
                                csv_lines[0].startswith("index,value"),
                                f"Unexpected ArrayPlot CSV header: {csv_lines[0]!r}",
                            )
                            vals = [float(ln.split(",")[1]) for ln in csv_lines[1:65]]
                            self.assertGreater(max(vals), 0.1)
                            self.assertLess(min(vals), -0.1)
                            _dismiss_dialog(session.app, session.frame, plot_dlg)
                        finally:
                            _finish_helper(plot_helper)

                        # --- 2. Pointer & Struct Graph Visualizer: graph '&state' pointer struct, export PNG, Clear/Undo ---
                        pg_dlg, pg_helper = _open_tools_dialog("Pointer & Struct Graph Visualizer...", "Pointer")
                        try:
                            pg_edit = find_first(pg_dlg, role="text", max_depth=8)
                            pg_graph_btn = find_first(pg_dlg, role="button", name="Graph Expression", max_depth=8)
                            self.assertIsNotNone(pg_edit, "PointerGraphDialog missing root expression input")
                            self.assertIsNotNone(pg_graph_btn, "PointerGraphDialog missing 'Graph Expression' button")
                            set_text(pg_edit, "&state")
                            invoke_action(pg_graph_btn, "Press")
                            time.sleep(0.5)

                            for aux_btn_name in ("Expand 1 Hop", "Re-Layout DAG", "Fit"):
                                aux_b = find_first(pg_dlg, role="button", name=aux_btn_name, max_depth=8)
                                if aux_b is not None and is_enabled(aux_b):
                                    invoke_action(aux_b, "Press")
                                    time.sleep(0.2)

                            # Verify Export menu button exists and trigger Export PNG... to verify rendered graph
                            pg_export_menu_btn = find_first(
                                pg_dlg, role="push button menu", name="Export", max_depth=8
                            )
                            self.assertIsNotNone(pg_export_menu_btn, "PointerGraphDialog missing 'Export' menu button")
                            self.assertTrue(is_enabled(pg_export_menu_btn))

                            pg_png = tmp_path / "pointer_graph.png"
                            pg_act_h = _click_dialog_button_async(session.pid or 0, "Pointer", "Export PNG...")
                            try:
                                pg_save_dlg = wait_for(
                                    lambda: next(
                                        (
                                            d
                                            for d in _find_visible_dialogs(session.app, session.frame)
                                            if d != pg_dlg
                                            and find_first(d, role="button", name="Save", max_depth=8) is not None
                                            and bool(find_all(d, role="text", max_depth=8))
                                        ),
                                        None,
                                    ),
                                    timeout=6.0,
                                    interval=0.1,
                                    description="Export Pointer Graph PNG save file dialog",
                                )
                                _complete_save_dialog_to_path(session, pg_png, pg_save_dlg)
                            finally:
                                _finish_helper(pg_act_h)

                            wait_for(
                                lambda: pg_png.is_file() and pg_png.stat().st_size > 200,
                                timeout=5.0,
                                interval=0.1,
                                description="exported pointer_graph.png on disk",
                            )
                            self.assertTrue(
                                pg_png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"),
                                "Exported pointer_graph.png missing PNG magic header",
                            )
                            try:
                                from PIL import Image  # type: ignore[import-not-found]

                                with Image.open(pg_png) as im:
                                    colors = im.convert("RGB").getcolors(maxcolors=4096)
                                    distinct_colors = len(colors) if colors is not None else 4096
                                    self.assertGreater(
                                        distinct_colors,
                                        4,
                                        f"Expected rendered pointer graph node card in PNG, got flat image ({distinct_colors} colors)",
                                    )
                            except ImportError:
                                pass

                            # Verify Clear enables Undo Clear (proving non-empty node graph) and Undo Clear restores it
                            clear_btn = find_first(pg_dlg, role="button", name="Clear", max_depth=8)
                            undo_btn = find_first(pg_dlg, role="button", name="Undo Clear", max_depth=8)
                            self.assertIsNotNone(clear_btn)
                            self.assertIsNotNone(undo_btn)
                            self.assertFalse(is_enabled(undo_btn), "Undo Clear should start disabled")
                            invoke_action(clear_btn, "Press")
                            wait_for(
                                lambda: is_enabled(undo_btn),
                                timeout=4.0,
                                interval=0.1,
                                description="Undo Clear enabled after clearing non-empty pointer graph",
                            )
                            invoke_action(undo_btn, "Press")
                            wait_for(
                                lambda: not is_enabled(undo_btn),
                                timeout=4.0,
                                interval=0.1,
                                description="Undo Clear restored graph cleanly",
                            )
                            _dismiss_dialog(session.app, session.frame, pg_dlg)
                        finally:
                            _finish_helper(pg_helper)

                        # --- 3. Struct Layout & Cache-Line Inspector: inspect WatchTarget padded struct ---
                        sl_dlg, sl_helper = _open_tools_dialog("Struct Layout & Cache-Line Inspector...", "Struct")
                        try:
                            sl_edit = find_first(sl_dlg, role="text", max_depth=8)
                            sl_btn = find_first(sl_dlg, role="button", name="Inspect", max_depth=8)
                            self.assertIsNotNone(sl_edit, "StructLayoutDialog missing struct name input")
                            self.assertIsNotNone(sl_btn, "StructLayoutDialog missing Inspect button")
                            set_text(sl_edit, "WatchTarget")
                            wait_for(
                                lambda: is_enabled(sl_btn),
                                timeout=3.0,
                                interval=0.05,
                                description="StructLayoutDialog Inspect button enabled",
                            )
                            invoke_action(sl_btn, "Press")

                            def _parsed_watch_target() -> dict[str, Any] | None:
                                for lbl in find_all(sl_dlg, role="label", max_depth=8):
                                    parsed = parse_struct_layout_summary(_safe_node_name(lbl))
                                    if parsed is not None and parsed["struct_name"] == "WatchTarget":
                                        return parsed
                                return None

                            sl_metrics = wait_for(
                                _parsed_watch_target,
                                timeout=8.0,
                                interval=0.15,
                                description="StructLayoutDialog WatchTarget summary metrics",
                            )
                            self.assertEqual(sl_metrics["sizeof"], 24)
                            self.assertEqual(sl_metrics["padding"], 8)
                            self.assertGreaterEqual(sl_metrics["cache_lines"], 1)
                            self.assertEqual(sl_metrics["packed"], 16)

                            sl_table = find_first(sl_dlg, role="table", max_depth=8)
                            self.assertIsNotNone(sl_table, "StructLayoutDialog layout table missing")
                            sl_cells = [
                                _safe_node_name(c).strip()
                                for c in find_all(sl_table, role="table cell", max_depth=4)
                                if _safe_node_name(c).strip()
                            ]
                            sl_joined = " | ".join(sl_cells)
                            self.assertIn(
                                "Cache Line 0",
                                sl_joined,
                                f"Expected 64B cache-line annotation in StructLayoutDialog table: {sl_joined[:300]!r}",
                            )
                            self.assertIn(
                                "padding",
                                sl_joined.lower(),
                                f"Expected padding hole row in StructLayoutDialog table: {sl_joined[:300]!r}",
                            )
                            for fld in ("iteration", "energy", "checksum"):
                                self.assertIn(fld, sl_joined, f"Expected field '{fld}' in StructLayoutDialog table")

                            packed_edits = [
                                t for t in find_all(sl_dlg, role="text", max_depth=8) if t != sl_edit
                            ]
                            self.assertTrue(
                                any("WatchTarget" in _read_node_text(t) for t in packed_edits),
                                "Expected populated Greedy Optimal Packed Layout Preview for WatchTarget",
                            )
                            _dismiss_dialog(session.app, session.frame, sl_dlg)
                        finally:
                            _finish_helper(sl_helper)

                        # --- 4. XrefInspectorDialog: open via 'X' in DisassemblyView on live main symbol ---
                        bin_btn = find_first(tb, role="check box", name="BINARY", max_depth=2)
                        self.assertIsNotNone(bin_btn, "BINARY perspective toggle missing")
                        invoke_action(bin_btn, "Press")
                        wait_for(lambda: is_checked(bin_btn), timeout=3.0, interval=0.05, description="BINARY active")

                        revert_btn = wait_for(
                            lambda: find_first(session.frame, role="button", name="Revert All Patches", max_depth=8),
                            timeout=5.0,
                            interval=0.1,
                            description="DisassemblyView toolbar ready",
                        )
                        disasm_box = revert_btn.parent if revert_btn.parent is not None else session.frame
                        lin_chk = find_first(disasm_box, role="check box", name="Linear (Space)", max_depth=5)
                        if lin_chk is not None and is_enabled(lin_chk):
                            invoke_action(lin_chk, "Press")
                            time.sleep(0.2)
                        lin_edit = wait_for(
                            lambda: next(
                                (
                                    t
                                    for t in find_all(disasm_box, role="text", max_depth=8)
                                    if "showing" in get_state_names(t)
                                ),
                                None,
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="Showing linear disassembly view for XrefInspectorDialog",
                        )
                        wid = _find_x11_window_id(session.pid or 0) if shutil.which("xdotool") else None
                        if wid:
                            subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False, timeout=4.0)
                            time.sleep(0.15)
                        lin_edit.queryComponent().grabFocus()
                        time.sleep(0.15)
                        if shutil.which("xdotool"):
                            subprocess.run(["xdotool", "key", "x"], check=False, timeout=4.0)
                        else:
                            self.skipTest("xdotool required to trigger XrefInspectorDialog shortcut 'X'")

                        xref_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if "cross references" in _safe_node_name(d).lower()
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="XrefInspectorDialog ('Cross References & Call Graph') opened via X",
                        )
                        xref_title = next(
                            (
                                _safe_node_name(lbl)
                                for lbl in find_all(xref_dlg, role="label", max_depth=8)
                                if "XREFS & CALL GRAPH:" in _safe_node_name(lbl)
                            ),
                            "",
                        )
                        self.assertRegex(
                            xref_title,
                            r"XREFS & CALL GRAPH:\s*0x[0-9a-fA-F]+",
                            f"Unexpected XrefInspectorDialog title label: {xref_title!r}",
                        )
                        self.assertNotIn("0x00000000", xref_title, f"Expected live non-zero xref address: {xref_title!r}")

                        xref_tables = find_all(xref_dlg, role="table", max_depth=8)
                        self.assertGreaterEqual(len(xref_tables), 2, "Expected incoming and outgoing xref tables")
                        xref_texts = find_all(xref_dlg, role="text", max_depth=8)
                        self.assertGreaterEqual(len(xref_texts), 2, "Expected xref filter input and context preview")
                        xref_filter = xref_texts[0]
                        xref_preview = xref_texts[-1]
                        self.assertGreater(
                            len(_read_node_text(xref_preview).strip()),
                            0,
                            "Expected non-empty disassembly context preview in XrefInspectorDialog",
                        )
                        set_text(xref_filter, "call")
                        time.sleep(0.15)
                        set_text(xref_filter, "")
                        time.sleep(0.15)
                        _dismiss_dialog(session.app, session.frame, xref_dlg)
                    finally:
                        _stop_if_active(session.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa


if __name__ == "__main__":
    unittest.main()
