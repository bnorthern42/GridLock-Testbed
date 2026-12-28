"""Binary/DISASM/CFG/decompiler helpers and extra E2E cases for T-051."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from e2e.common.pyatspi_harness import (
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_spin_value,
    wait_for,
)
from e2e.pyatspi_smoke import _safe_node_name

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent

DECOMPILER_ACCESSIBLE_NAME = "Heuristic Pseudo-C Decompiler"
LOC_LABEL_RE = re.compile(r"\bloc_0x[0-9a-fA-F]+:")
DISASM_INSN_LINE_RE = re.compile(r"^\s*0x([0-9a-fA-F]{4,16})\b", re.MULTILINE)
ZOOM_PERCENT_RE = re.compile(r"\b(\d{2,4})%")
DISASM_BADGE_ADDR_RE = re.compile(r"@\s*0x([0-9a-fA-F]+)")


def validate_heuristic_pseudo_c(
    text: str, *, expected_symbol: str | None = None
) -> tuple[bool, list[str]]:
    """Verify real disassembly/CFG-derived heuristic pseudo-C output (a9a1eb38).

    Args:
        text: Text read strictly from the decompiler pane.
        expected_symbol: Optional function name expected in ``// Symbol:``.

    Returns:
        Tuple ``(ok, errors)`` describing any missing heuristic pseudo-C markers.
    """
    errors: list[str] = []
    txt = str(text or "")
    if len(txt.strip()) < 40:
        return False, [f"Decompiler output too short ({len(txt.strip())} chars)"]

    has_header = (
        "Heuristic Pseudo-C" in txt or "Heuristic Pseudocode" in txt
    )
    if not has_header:
        errors.append(
            "Missing heuristic pseudo-C header ('Heuristic Pseudo-C' / "
            "'Heuristic Pseudocode')"
        )

    if "// Symbol:" not in txt:
        errors.append("Missing '// Symbol:' header line in decompiler output")
    elif expected_symbol and expected_symbol not in txt:
        errors.append(
            f"Expected symbol {expected_symbol!r} in heuristic pseudo-C output"
        )

    if not LOC_LABEL_RE.search(txt):
        errors.append("Missing CFG basic-block label ('loc_0x...:') in output")

    has_lifted_body = any(
        tok in txt
        for tok in ("goto loc_0x", "return", "var_", "call ", "(...);")
    )
    if not has_lifted_body:
        errors.append(
            "Missing lifted control-flow/body statement (goto/return/var_/call)"
        )

    return (len(errors) == 0, errors)


def parse_disasm_instruction_rows(disasm_text: str) -> list[tuple[int, int, str]]:
    """Extract clickable ``(row_idx, address, line)`` tuples from linear DISASM.

    Args:
        disasm_text: Plain text from ``DisassemblyTextEdit``.

    Returns:
        List of ``(0-based row index, integer address, stripped line)`` tuples,
        excluding non-instruction headers, labels, and blank lines.
    """
    rows: list[tuple[int, int, str]] = []
    for idx, raw_line in enumerate((disasm_text or "").splitlines()):
        m = DISASM_INSN_LINE_RE.match(raw_line)
        if not m:
            continue
        rows.append((idx, int(m.group(1), 16), raw_line.strip()))
    return rows


def parse_zoom_percent(text: str) -> int | None:
    """Parse an integer zoom percentage like ``'100%'`` or ``'Zoom: 125%'``."""
    m = ZOOM_PERCENT_RE.search(text or "")
    return int(m.group(1)) if m else None


def verify_disasm_contains_address(
    disasm_text: str,
    header_badge_text: str,
    expected_addr: int,
    *,
    require_listing_match: bool = True,
) -> tuple[bool, str]:
    """Verify DISASM listing and/or header badge reflects ``expected_addr``.

    Args:
        disasm_text: Plain text from linear ``DisassemblyTextEdit``.
        header_badge_text: Text from ``#cutterDisasmHeader`` badge label.
        expected_addr: Expected target virtual address.
        require_listing_match: When True (static ELF sections with bytes like
            ``.plt``, ``.text``, ``.rodata``, ``.data``), require the linear
            disassembly listing itself to contain ``expected_addr``.

    Returns:
        Tuple ``(ok, detail)``.
    """
    hex_short = f"{expected_addr:x}".lower()
    hex_pad8 = f"{expected_addr:08x}".lower()
    listing_low = (disasm_text or "").lower()
    badge_low = (header_badge_text or "").lower()

    in_listing = (hex_pad8 in listing_low) or (f"0x{hex_short}" in listing_low)
    in_badge = (hex_pad8 in badge_low) or (hex_short in badge_low)

    if require_listing_match and not in_listing:
        return (
            False,
            f"DISASM listing did not contain 0x{hex_short} "
            f"(listing_len={len(disasm_text or '')}, badge={header_badge_text!r})",
        )
    if not require_listing_match and not (in_listing or in_badge):
        return (
            False,
            f"Neither DISASM listing nor header badge contained 0x{hex_short} "
            f"(badge={header_badge_text!r})",
        )
    return True, f"matched 0x{hex_short} (listing={in_listing}, badge={in_badge})"


def _read_text_node(node: Any) -> str:
    """Safely extract full text from an AT-SPI2 text node."""
    try:
        qt = node.queryText()
        return str(qt.getText(0, qt.characterCount) or "")
    except Exception:
        # AT-SPI2 node may not implement Text interface or went stale.
        return ""


def find_disassembly_view_root(frame: Any) -> Any:
    """Locate the DisassemblyView container inside MainVerticalSplitter."""
    split_root = find_first(frame, role="split pane", max_depth=1) or frame
    disasm_lbl = find_first(
        split_root, role="label", name_regex=r"^(DISASM|CFG|DECOMP)$", max_depth=8
    )
    if disasm_lbl is None:
        return split_root
    # Walk up from mode badge -> cutterDisasmHeader -> DisassemblyView.
    hdr = getattr(disasm_lbl, "parent", None)
    view = getattr(hdr, "parent", None) if hdr is not None else None
    return view if view is not None else split_root


def find_decompiler_text_strict(frame: Any) -> str:
    """Read pseudo-C strictly from the decompiler pane (never a C source tab).

    Args:
        frame: Top-level GridLock AT-SPI2 frame node.

    Returns:
        Decompiler pane text when showing and read-only, else empty string.
    """
    split_root = find_first(frame, role="split pane", max_depth=1) or frame
    named = find_first(
        split_root,
        role="text",
        name=DECOMPILER_ACCESSIBLE_NAME,
        max_depth=9,
    )
    if named is not None:
        states = get_state_names(named)
        if "showing" in states and "editable" not in states:
            txt = _read_text_node(named)
            if txt.strip():
                return txt
        return ""

    # Fallback for mocks/older builds without accessibleName: strictly require
    # read-only, non-editable showing text inside DisassemblyView with explicit
    # decompiler header markers (never generic '{' / 'int ' from C source tabs).
    disasm_root = find_disassembly_view_root(frame)
    best = ""
    for node in find_all(disasm_root, role="text", max_depth=9):
        states = get_state_names(node)
        if (
            "showing" not in states
            or "read-only" not in states
            or "editable" in states
        ):
            continue
        txt = _read_text_node(node)
        if not txt:
            continue
        if (
            "Heuristic Pseudo-C" in txt
            or "Heuristic Pseudocode" in txt
            or "DECOMPILED" in txt
        ) and len(txt) > len(best):
            best = txt
    return best


def find_linear_disasm_node(
    frame: Any, *, require_showing: bool = True
) -> tuple[Any | None, str]:
    """Locate linear ``DisassemblyTextEdit`` inside DisassemblyView.

    Args:
        frame: Top-level GridLock AT-SPI2 frame node.
        require_showing: Require ``'showing'`` AT-SPI2 state on the widget.

    Returns:
        Tuple ``(node, text)`` or ``(None, "")`` if not found.
    """
    disasm_root = find_disassembly_view_root(frame)
    best_node = None
    best_text = ""
    for node in find_all(disasm_root, role="text", max_depth=9):
        if _safe_node_name(node) == DECOMPILER_ACCESSIBLE_NAME:
            continue
        states = get_state_names(node)
        if "editable" in states:
            continue
        if require_showing and "showing" not in states:
            continue
        txt = _read_text_node(node)
        if DISASM_INSN_LINE_RE.search(txt) and len(txt) > len(best_text):
            best_node = node
            best_text = txt
    return best_node, best_text


def read_disasm_header_badge(frame: Any) -> str:
    """Read the ``<sym> @ 0x...`` badge label from ``#cutterDisasmHeader``."""
    disasm_root = find_disassembly_view_root(frame)
    for lbl in find_all(disasm_root, role="label", max_depth=5):
        txt = _safe_node_name(lbl).strip()
        if DISASM_BADGE_ADDR_RE.search(txt):
            return txt
    return ""


def verify_cfg_zoom_controls(disasm_root: Any) -> tuple[str, str]:
    """Exercise CFG Zoom In/Out/Reset inside ``disasm_root`` and verify delta.

    Args:
        disasm_root: AT-SPI2 container node for ``DisassemblyView``.

    Returns:
        Tuple ``(status, detail)`` where ``status`` is ``"ok"`` or ``"missing"``.

    Raises:
        AssertionError: When zoom buttons are exposed but clicking them fails
            to update the zoom indicator or CFG scroll range.
    """
    zin = find_first(disasm_root, role="button", name="Zoom In", max_depth=8)
    zout = find_first(disasm_root, role="button", name="Zoom Out", max_depth=8)
    zrst = find_first(disasm_root, role="button", name="Reset Zoom", max_depth=8)
    if zin is None or zout is None or zrst is None:
        return (
            "missing",
            "DisassemblyView CFG does not expose Zoom In / Zoom Out / "
            "Reset Zoom controls in this GridLock build",
        )

    def _read_zoom_indicator() -> int | None:
        for role in ("label", "button"):
            for node in find_all(disasm_root, role=role, max_depth=8):
                val = parse_zoom_percent(_safe_node_name(node))
                if val is not None:
                    return val
        return None

    base = _read_zoom_indicator()
    if base is None:
        raise AssertionError(
            "CFG zoom buttons are present but no zoom percentage indicator was found"
        )

    invoke_action(zin, "Press")
    after_in = wait_for(
        lambda: (v if (v := _read_zoom_indicator()) is not None and v > base else None),
        timeout=3.0,
        interval=0.05,
        description="CFG Zoom In increases zoom percentage",
    )
    invoke_action(zout, "Press")
    invoke_action(zout, "Press")
    after_out = wait_for(
        lambda: (v if (v := _read_zoom_indicator()) is not None and v < after_in else None),
        timeout=3.0,
        interval=0.05,
        description="CFG Zoom Out decreases zoom percentage",
    )
    invoke_action(zrst, "Press")
    after_reset = wait_for(
        lambda: (v if (v := _read_zoom_indicator()) == base else None),
        timeout=3.0,
        interval=0.05,
        description="CFG Reset Zoom restores baseline zoom percentage",
    )
    return "ok", f"base={base}% -> in={after_in}% -> out={after_out}% -> reset={after_reset}%"


def _find_x11_window_id(pid: int) -> str | None:
    if not shutil.which("xdotool"):
        return None
    proc = subprocess.run(
        ["xdotool", "search", "--pid", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    return lines[-1] if lines else None


class TabsViewsBinaryExtraCasesMixin:
    """Extra T-051 live checks for CFG zoom and disassembly gutter breakpoints."""

    def test_07_cfg_zoom_controls_change_zoom_indicator(self) -> None:
        """Verify CFG Zoom In/Out/Reset change zoom indicator (or skip if unexposed)."""
        c17_src = (REPO_ROOT / "build" / "bin" / "c17_demo").resolve()
        if not c17_src.is_file():
            self.skipTest("build/bin/c17_demo not built")

        with tempfile.TemporaryDirectory(prefix="gl_views_zoom_") as td:
            root = Path(td).resolve()
            ws, cfg = root / "ws", root / "cfg"
            ws.mkdir()
            cfg.mkdir()
            target_bin = ws / "c17_demo"
            shutil.copy2(c17_src, target_bin)

            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=ws,
                target=target_bin,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as s:
                tb = find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, "Main Toolbar missing")
                bin_chk = find_first(tb, role="check box", name="BINARY", max_depth=2)
                self.assertIsNotNone(bin_chk, "BINARY toggle missing")
                invoke_action(bin_chk, "Press")
                wait_for(
                    lambda: is_checked(bin_chk),
                    timeout=3.0,
                    interval=0.05,
                    description="BINARY perspective active",
                )
                disasm_root = find_disassembly_view_root(s.frame)
                status, detail = verify_cfg_zoom_controls(disasm_root)
                if status == "missing":
                    self.skipTest(detail)
                self.assertEqual(status, "ok", detail)

    def test_08_disasm_gutter_click_toggles_address_breakpoint(self) -> None:
        """Click linear Disassembly gutter and assert address BP registers and toggles off."""
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to click DisassemblyView BranchFlowGutter")
        if not shutil.which("gdb"):
            self.skipTest("gdb is required for live disassembly gutter breakpoint test")
        c17_src = (REPO_ROOT / "build" / "bin" / "c17_demo").resolve()
        if not c17_src.is_file():
            self.skipTest("build/bin/c17_demo not built")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.config.sessions_resilience_helpers import (
            _snapshot_child_pids,
            detect_child_orphans,
        )
        from e2e.debugger.execution_center_helpers import _gdb_console_cmd_delta
        from e2e.debugger.test_gui_debugger_edge_cases import _wait_for_stopped
        from e2e.debugger.test_gui_hpc_execution import (
            _add_function_breakpoint,
            _stop_session_if_active,
        )

        before_pids = _snapshot_child_pids()
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_views_gutter_bp_") as td:
                root = Path(td).resolve()
                ws, cfg = root / "ws", root / "cfg"
                ws.mkdir()
                cfg.mkdir()
                target_bin = ws / "c17_demo"
                shutil.copy2(c17_src, target_bin)

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws,
                    target=target_bin,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    tb = find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb, "Main Toolbar missing")
                    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                    if spin is not None:
                        set_spin_value(spin, 1)

                    try:
                        _add_function_breakpoint(s.frame, "main")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        self.assertIsNotNone(run_btn, "Run button missing")
                        invoke_action(run_btn, "Press")
                        _wait_for_stopped(s.frame, timeout=12.0)

                        # Switch to BINARY perspective (lazy DisassemblyView path) and
                        # ensure Linear DISASM view (not CFG / Decompile) is showing.
                        bin_chk = find_first(tb, role="check box", name="BINARY", max_depth=2)
                        self.assertIsNotNone(bin_chk, "BINARY toggle missing")
                        if not is_checked(bin_chk):
                            invoke_action(bin_chk, "Press")
                            wait_for(
                                lambda: is_checked(bin_chk),
                                timeout=3.0,
                                interval=0.05,
                                description="BINARY perspective active",
                            )
                        # Switch from CFG / Split / Decompile to Linear DISASM mode.
                        # When m_graphMode is true, the mode button is named "Linear (Space)".
                        lin_btn = find_first(
                            s.frame, role="check box", name="Linear (Space)", max_depth=8
                        )
                        if lin_btn is not None and is_enabled(lin_btn):
                            invoke_action(lin_btn, "Press")
                        else:
                            for chk_name in ("Split", "Decompile"):
                                chk = find_first(
                                    s.frame, role="check box", name=chk_name, max_depth=8
                                )
                                if chk is not None and is_enabled(chk) and is_checked(chk):
                                    invoke_action(chk, "Press")
                        wait_for(
                            lambda: find_first(
                                find_disassembly_view_root(s.frame),
                                role="label",
                                name="DISASM",
                                max_depth=5,
                            )
                            is not None,
                            timeout=4.0,
                            interval=0.05,
                            description="DisassemblyView switched to Linear DISASM mode",
                        )

                        linear_node, disasm_txt = wait_for(
                            lambda: (
                                res
                                if (res := find_linear_disasm_node(s.frame))[0] is not None
                                else None
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="linear DisassemblyTextEdit showing",
                        )
                        rows = parse_disasm_instruction_rows(disasm_txt)
                        self.assertGreaterEqual(
                            len(rows), 4, f"Expected >= 4 DISASM rows, got {len(rows)}"
                        )

                        wid = _find_x11_window_id(s.pid or 0)
                        if wid:
                            subprocess.run(
                                ["xdotool", "windowactivate", "--sync", wid], check=False
                            )
                            time.sleep(0.15)

                        # Compute click coordinate inside BranchFlowGutter (left ~52px)
                        # aligned to an instruction row near the top of the viewport.
                        bb = linear_node.queryComponent().getExtents(
                            pyatspi.DESKTOP_COORDS
                        )
                        self.assertGreater(bb.width, 100)
                        self.assertGreater(bb.height, 60)

                        lines = disasm_txt.splitlines()
                        target_row_idx, target_addr, _ = rows[min(3, len(rows) - 1)]
                        char_offset = sum(len(ln) + 1 for ln in lines[:target_row_idx])
                        click_y: int | None = None
                        try:
                            qt = linear_node.queryText()
                            _, cy, _, ch = qt.getCharacterExtents(
                                char_offset, pyatspi.DESKTOP_COORDS
                            )
                            if ch > 0 and bb.y <= cy < (bb.y + bb.height):
                                click_y = int(cy + ch // 2)
                        except Exception:
                            # Fallback to approximate row height if getCharacterExtents unavailable.
                            click_y = None
                        if click_y is None:
                            click_y = int(bb.y + 10 + target_row_idx * 17)
                        click_x = int(bb.x + 14)

                        before_info = _gdb_console_cmd_delta(
                            s.frame, "info breakpoints", wait_s=0.4
                        )
                        hex_re = re.compile(r"0x0*([0-9a-fA-F]+)")
                        before_addrs = {
                            int(m.group(1), 16) for m in hex_re.finditer(before_info)
                        }

                        # Left-click BranchFlowGutter to add address breakpoint.
                        subprocess.run(
                            ["xdotool", "mousemove", str(click_x), str(click_y), "click", "1"],
                            check=False,
                        )
                        valid_addrs = {addr for _, addr, _ in rows}
                        added_addr = wait_for(
                            lambda: next(
                                (
                                    a
                                    for a in {
                                        int(m.group(1), 16)
                                        for m in hex_re.finditer(
                                            _gdb_console_cmd_delta(
                                                s.frame, "info breakpoints", wait_s=0.4
                                            )
                                        )
                                    }
                                    - before_addrs
                                    if a in valid_addrs
                                ),
                                None,
                            ),
                            timeout=8.0,
                            interval=0.25,
                            description=(
                                f"disassembly gutter click registers BP "
                                f"(near {hex(target_addr)})"
                            ),
                        )
                        self.assertIn(added_addr, valid_addrs)

                        # Left-click the exact same gutter coordinate to toggle BP off.
                        subprocess.run(
                            ["xdotool", "mousemove", str(click_x), str(click_y), "click", "1"],
                            check=False,
                        )
                        wait_for(
                            lambda: added_addr
                            not in {
                                int(m.group(1), 16)
                                for m in hex_re.finditer(
                                    _gdb_console_cmd_delta(
                                        s.frame, "info breakpoints", wait_s=0.4
                                    )
                                )
                            },
                            timeout=8.0,
                            interval=0.25,
                            description=f"second gutter click removes BP {hex(added_addr)}",
                        )
                    finally:
                        _stop_session_if_active(s.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        time.sleep(0.3)
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes: {leaked}")
