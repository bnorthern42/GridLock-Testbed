"""Helper utilities for e2e/debugger/test_gui_hpc_tools_and_patching.py."""

from __future__ import annotations

import os
import re
import subprocess
import sys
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
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


HEX_ADDR_RE = re.compile(r"0x[0-9a-fA-F]+")

# Build the user-home path regex dynamically to avoid literal path tokens in
# source
USER_HOME_PATH_RE = re.compile(
    "/".join(["", "home", r"[a-zA-Z0-9._-]+(?:/[^\s\"'<>]*)?"])
)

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
        # Best-effort AT-SPI2/UI probe; continue on transient error.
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
    """Return (True, []) when text has no unsanitized user-home paths; otherwise
    (False, matches).
    """
    matches = USER_HOME_PATH_RE.findall(str(text or ""))
    return (len(matches) == 0, matches)


def check_trace_secrets_redacted(
    text: str,
    forbidden_secrets: Sequence[str],
) -> tuple[bool, list[str]]:
    """Return (True, []) when none of forbidden_secrets appear verbatim in
    exported trace text.
    """
    body = str(text or "")
    leaked = [s for s in forbidden_secrets if s and s in body]
    return (len(leaked) == 0, leaked)


GDB_HEX_BYTE_RE = re.compile(r"\b0x[0-9a-fA-F]{2}\b")


def parse_gdb_hex_bytes(gdb_output: str) -> list[str]:
    """Extract lowercase hex byte strings ('0x55', '0x90', ...) from GDB 'x/Nxb'
    output.
    """
    out: list[str] = []
    for line in str(gdb_output or "").splitlines():
        if ":" not in line:
            continue
        rhs = line.split(":", 1)[1]
        out.extend(m.lower() for m in GDB_HEX_BYTE_RE.findall(rhs))
    return out


def parse_gdb_x16_bytes_at(
    gdb_output: str,
    target_addr: int,
    rank_tag: str = "Rank 0",
) -> list[str]:
    """Extract 16 sequential hex bytes at target_addr (and target_addr+8) from GDB
    'x/16xb' output.
    """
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


def parse_memview_hex_bytes(
    dump_text: str,
    target_addr: int,
    count: int = 16,
) -> list[str]:
    """Extract sequential lowercase '0x..' bytes starting at target_addr from
    MemView hex dump text.
    """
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
    """Parse ArrayPlotDialog footer stats ('Min: ... | Max: ... | Mean: ... | L2:
    ...').
    """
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
    """Return True when expected appears as a standalone token inside evaluator
    output text.
    """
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
            # Best-effort AT-SPI2/UI probe; continue on transient error.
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


def _trigger_menu_subprocess(
    target_pid: int,
    menu_name: str,
    item_name: str,
) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.common.pyatspi_harness import find_first, invoke_action",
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
    """Click a button in the same toolbar/container as anchor_btn_name
    asynchronously (for modal QFileDialog).
    """
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.common.pyatspi_harness import find_first, invoke_action",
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
    """Click a button inside a top-level dialog matching dialog_title_substr
    asynchronously.
    """
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app, _safe_node_name",
            "from e2e.common.pyatspi_harness import find_first, invoke_action",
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
    """Fill out_path into a Qt QFileDialog Save dialog, click Save, and wait for
    it to close.
    """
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


def check_decluttered_register_columns(headers: Sequence[str]) -> None:
    """Assert `RegisterViewSimdTree` displays the decluttered 2-column header layout.

    Args:
        headers: Column header labels read from `RegisterViewSimdTree`.

    Raises:
        AssertionError: If the header count is not 2 or expected register/value
            columns are missing.
    """
    cleaned = [h.strip() for h in headers if h and h.strip()]
    if len(cleaned) != 2:
        raise AssertionError(
            f"Expected decluttered 2-column RegisterViewSimdTree header, got {len(cleaned)}: {cleaned!r}"
        )
    if "REGISTER" not in cleaned[0].upper() or "VALUE" not in cleaned[1].upper():
        raise AssertionError(
            f"Unexpected RegisterViewSimdTree column headers: {cleaned!r}"
        )


def check_widget_bounds_no_clip_or_overlap(
    parent_rect: tuple[int, int, int, int],
    child_rects: Sequence[tuple[str, tuple[int, int, int, int]]],
    *,
    tolerance: int = 3,
) -> list[str]:
    """Verify visible child widget bounds are non-empty, unclipped, and non-overlapping.

    Args:
        parent_rect: Container bounding box `(x, y, w, h)`.
        child_rects: Sequence of `(label, (x, y, w, h))` for visible sibling controls.
        tolerance: Pixel border allowance for Qt frame margins.

    Returns:
        List of violation descriptions (empty when layout is clean).
    """
    px, py, pw, ph = parent_rect
    p_right = px + pw
    p_bottom = py + ph
    issues: list[str] = []

    valid: list[tuple[str, tuple[int, int, int, int]]] = []
    for label, (x, y, w, h) in child_rects:
        if w <= 0 or h <= 0:
            issues.append(f"collapsed child '{label}' ({w}x{h})")
            continue
        if x < px - tolerance or (x + w) > p_right + tolerance:
            issues.append(
                f"horizontal clip on '{label}': [{x}..{x + w}] outside [{px}..{p_right}]"
            )
        if y < py - tolerance or (y + h) > p_bottom + tolerance:
            issues.append(
                f"vertical clip on '{label}': [{y}..{y + h}] outside [{py}..{p_bottom}]"
            )
        valid.append((label, (x, y, w, h)))

    for i in range(len(valid)):
        lbl_a, (ax, ay, aw, ah) = valid[i]
        for j in range(i + 1, len(valid)):
            lbl_b, (bx, by, bw, bh) = valid[j]
            ix = min(ax + aw, bx + bw) - max(ax, bx)
            iy = min(ay + ah, by + bh) - max(ay, by)
            if ix > tolerance and iy > tolerance:
                issues.append(
                    f"overlap between '{lbl_a}' ({ax},{ay},{aw}x{ah}) "
                    f"and '{lbl_b}' ({bx},{by},{bw}x{bh}) by {ix}x{iy}px"
                )
    return issues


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
