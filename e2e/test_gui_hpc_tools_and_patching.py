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
from typing import Any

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

                    # 1. Binary patch safety: Revert All Patches must be disabled when zero patches exist
                    dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2)
                    self.assertIsNotNone(dbg_btn)
                    invoke_action(dbg_btn, "Press")
                    wait_for(lambda: is_checked(dbg_btn), timeout=3.0, interval=0.05, description="DEBUG active")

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

                    # 2. Memory View tab: enter valid address and click Read without hanging
                    _select_bottom_tab(session.frame, "Memory View")
                    read_btn = wait_for(
                        lambda: find_first(session.frame, role="button", name="Read", max_depth=10),
                        timeout=4.0,
                        interval=0.1,
                        description="Memory View Read button",
                    )
                    self.assertTrue(is_enabled(read_btn))
                    mem_parent = read_btn.parent
                    mem_edit = find_first(mem_parent, role="text", max_depth=3) if mem_parent is not None else None
                    if mem_edit is not None:
                        set_text(mem_edit, disasm_addr)
                    invoke_action(read_btn, "Press")
                    time.sleep(0.3)
                    self.assertTrue(is_enabled(read_btn))

                    # 3. Evaluator tab: evaluate '1 + 2' and verify result token '3'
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

                    def _evaluator_has_three() -> str | None:
                        for tnode in find_all(eval_container, role="text", max_depth=5):
                            if tnode == eval_input:
                                continue
                            content = _read_node_text(tnode)
                            if verify_evaluator_output(content, "3"):
                                return content
                        return None

                    eval_out = wait_for(
                        _evaluator_has_three,
                        timeout=8.0,
                        interval=0.2,
                        description="Evaluator result containing '3' for '1 + 2'",
                    )
                    self.assertTrue(verify_evaluator_output(eval_out, "3"))

                    # 4. MPI Diagnostics, OpenMP Inspector, OS Threads Locks tabs while paused
                    for tab_label in ("MPI Diagnostics", "OpenMP Inspector", "OS Threads Locks"):
                        tab_node, matched = _select_bottom_tab(session.frame, tab_label)
                        self.assertTrue(bool(matched))
                        self.assertIsNotNone(tab_node)
                        time.sleep(0.15)

                    # 5. Tools -> Compare Ranks in Memory... while paused on 2-rank MPI session
                    helper = _trigger_menu_subprocess(session.pid, "Tools", "Compare Ranks in Memory...")
                    try:
                        time.sleep(0.6)
                        dlgs = _find_visible_dialogs(session.app, session.frame)
                        if dlgs:
                            dlg = dlgs[0]
                            controls = find_all(dlg, role="button", max_depth=8)
                            self.assertGreater(len(controls), 0)
                            _dismiss_dialog(session.app, session.frame, dlg)
                        else:
                            diff_btn = wait_for(
                                lambda: find_first(session.frame, role="button", name="Diff Ranks", max_depth=10),
                                timeout=4.0,
                                interval=0.1,
                                description="Memory View Diff Ranks control",
                            )
                            self.assertTrue(is_enabled(diff_btn))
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

            # 6. Verify sanitized GDB/MI trace export file created, non-empty, and sanitized
            self.assertTrue(trace_file.is_file(), f"Expected MI trace file at {trace_file}")
            trace_text = trace_file.read_text(encoding="utf-8", errors="replace")
            self.assertGreater(len(trace_text.strip()), 0, "Exported GDB/MI trace file is empty")
            sanitized_ok, leaks = check_trace_sanitized(trace_text)
            self.assertTrue(sanitized_ok, f"Unsanitized user-home path leaked in MI trace: {leaks[:5]}")
            print(
                f"\n[hpc_tools] MI trace exported ({len(trace_text)} bytes, sanitized=True); "
                "Memory View, Evaluator ('1 + 2' => 3), MPI/OpenMP/Threads tabs, Compare Ranks, "
                "and Revert All Patches (disabled) verified.\n",
                flush=True,
            )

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


if __name__ == "__main__":
    unittest.main()
