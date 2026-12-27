"""Live pyatspi GUI tests for GridLock clangd LSP diagnostics, editor actions, and
formatting.
"""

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
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.editor.explorer_safety_engine_cases import (  # noqa: E402
    write_trusted_workspace_config,
)
from e2e.editor.lsp_editor_engine_cases import (  # noqa: E402, F401
    LspEditorEngineCasesMixin,
    parse_inline_find_match_count,
    write_folding_and_inline_vars_c_fixture,
)
from e2e.editor.lsp_editor_overlay_cases import (  # noqa: E402, F401
    compute_image_diff_ratio,
    LspEditorOverlayCasesMixin,
    write_deep_sticky_scope_c_fixture,
    write_trojan_bidi_c_fixtures,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


STATUS_DIAG_RE = re.compile(r"(\d+)\s+Errors\s+(\d+)\s+Warnings", re.IGNORECASE)
TAB_COUNT_RE = re.compile(r"^Code Diagnostics\s*\((\d+)\)$", re.IGNORECASE)


def parse_status_bar_diagnostics(text: str) -> tuple[int, int]:
    """Parse 'N Errors  M Warnings' from the status bar diagnostics button."""
    m = STATUS_DIAG_RE.search(text or "")
    if not m:
        raise ValueError(f"Malformed status bar diagnostics string: {text!r}")
    return int(m.group(1)), int(m.group(2))


def verify_diagnostics_populated(
    container: Any,
    *,
    require_rows: bool = False,
) -> dict[str, int]:
    """Verify diagnostics rows (strictly when require_rows=True) or non-zero
    counts exist under container.
    """
    if container is None:
        raise AssertionError("Diagnostics container is None")

    rows = [
        _safe_node_name(c).strip()
        for c in find_all(container, role="table cell", max_depth=8)
        if _safe_node_name(c).strip()
    ]

    if require_rows and len(rows) <= 0:
        raise AssertionError("Expected non-zero Code Diagnostics table rows, found 0")

    errors = 0
    warnings = 0
    for btn in find_all(container, role="button", max_depth=6):
        nm = _safe_node_name(btn)
        if STATUS_DIAG_RE.search(nm):
            e, w = parse_status_bar_diagnostics(nm)
            errors = max(errors, e)
            warnings = max(warnings, w)

    tab_total = 0
    for node in [container, *find_all(container, max_depth=6)]:
        m = TAB_COUNT_RE.match(_safe_node_name(node).strip())
        if m:
            tab_total = max(tab_total, int(m.group(1)))

    total = len(rows) if require_rows else max(len(rows), errors + warnings, tab_total)
    if total <= 0:
        raise AssertionError("Expected non-zero diagnostics rows or warning/error counts, found 0")

    return {
        "rows": len(rows),
        "errors": errors,
        "warnings": warnings,
        "total": total,
    }


DIAG_LOC_RE = re.compile(r":\d+:\d+$")
DIAG_SEVERITIES = frozenset({"error", "warning", "info", "hint"})


def _find_code_diagnostics_tree(frame: Any) -> Any | None:
    """Locate the showing Code Diagnostics tree table by its Severity/Message
    column headers.
    """
    candidates: list[Any] = []
    for node in find_all(frame, max_depth=12):
        role = _safe_node_role(node).lower()
        if role not in ("tree table", "tree", "table"):
            continue
        if "showing" not in get_state_names(node):
            continue
        header_names = {
            _safe_node_name(ch).strip().lower()
            for ch in find_all(node, max_depth=3)
            if _safe_node_role(ch).lower() in ("table column header", "column header")
        }
        if "severity" in header_names and "message" in header_names:
            return node
        candidates.append(node)
    for node in candidates:
        cells = [_safe_node_name(c).strip() for c in find_all(node, role="table cell", max_depth=4)]
        if any(c.lower() in DIAG_SEVERITIES for c in cells) and any(DIAG_LOC_RE.search(c) for c in cells):
            return node
    return None


def _count_code_diagnostics_table_rows(tree: Any) -> tuple[int, list[str]]:
    """Count real diagnostic rows (Severity/Location cells) inside the Code
    Diagnostics tree.
    """
    if tree is None:
        return 0, []
    cells = [
        _safe_node_name(c).strip()
        for c in find_all(tree, role="table cell", max_depth=6)
        if _safe_node_name(c).strip()
    ]
    sev_hits = sum(1 for c in cells if c.lower() in DIAG_SEVERITIES)
    loc_hits = sum(1 for c in cells if DIAG_LOC_RE.search(c))
    row_count = max(sev_hits, loc_hits)
    return row_count, cells


def prepare_temp_source_copy(src_path: str | Path, tmp_dir: str | Path) -> Path:
    """Copy src_path into tmp_dir so editor mutations never touch tracked
    fixtures.
    """
    src = Path(src_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Source fixture not found: {src}")
    dest_dir = Path(tmp_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    shutil.copy2(src, dest)
    return dest


def _read_status_bar_diag(frame: Any) -> tuple[int, int] | None:
    sb = find_first(frame, role="status bar", max_depth=3)
    if sb is None:
        return None
    for btn in find_all(sb, role="button", max_depth=3):
        nm = _safe_node_name(btn)
        if STATUS_DIAG_RE.search(nm):
            return parse_status_bar_diagnostics(nm)
    return None


def _select_code_diagnostics_tab(frame: Any) -> Any:
    def _find_diag_tab() -> Any | None:
        for tab in find_all(frame, role="page tab", max_depth=10):
            if re.match(r"^Code Diagnostics\b", _safe_node_name(tab).strip(), re.IGNORECASE):
                if "showing" in get_state_names(tab):
                    return tab
        return None

    diag_tab = _find_diag_tab()
    if diag_tab is None:
        build_btn = find_first(frame, role="push button", name="Build", max_depth=8)
        if build_btn is None:
            build_btn = find_first(frame, role="button", name="Build", max_depth=8)
        if build_btn is None:
            build_btn = find_first(frame, role="toggle button", name="Build", max_depth=8)
        if build_btn is not None:
            invoke_action(build_btn)
            time.sleep(0.2)
        diag_tab = _find_diag_tab()
    if diag_tab is None:
        tab_lists = [
            tl
            for tl in find_all(frame, role="page tab list", max_depth=8)
            if find_all(tl, role="page tab", max_depth=2)
        ]
        tab_lists.sort(key=lambda tl: len(find_all(tl, role="page tab", max_depth=2)), reverse=True)
        if not tab_lists:
            raise AssertionError("Bottom page tab list not found")
        diag_tab = find_first(tab_lists[0], role="page tab", name_regex=r"^Code Diagnostics", max_depth=2)
    if diag_tab is None:
        raise AssertionError("Code Diagnostics tab not found")
    invoke_action(diag_tab, "Press")
    return diag_tab


def _trigger_modal_menu_subprocess(
    target_pid: int,
    menu_name: str,
    item_name: str,
) -> subprocess.Popen[str]:
    """Trigger a modal QAction from a separate process so our main AT-SPI2 D-Bus
    connection stays unblocked.
    """
    snippet = (
        "import sys, pyatspi; "
        "from e2e.pyatspi_smoke import _poll_gridlock_app; "
        "from e2e.common.pyatspi_harness import find_first, invoke_action; "
        "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1])); "
        "mb = find_first(app[0], role='menu bar', max_depth=3); "
        "m = find_first(mb, role='menu item', name=sys.argv[2], max_depth=2); "
        "it = find_first(m, role='menu item', name=sys.argv[3], max_depth=4); "
        "invoke_action(it)"
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), menu_name, item_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _exercise_go_to_line(session: GridLockSession, line_number: int) -> None:
    assert session.pid is not None
    helper = _trigger_modal_menu_subprocess(session.pid, "Edit", "Go to Line...")
    try:
        dlg = wait_for(
            lambda: next(
                (
                    w
                    for w in _safe_children(session.app)
                    if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Go to Line"
                ),
                None,
            ),
            timeout=5.0,
            interval=0.1,
            description="Go to Line dialog",
        )
        spin = find_first(dlg, role="spin button", max_depth=6)
        ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
        if spin is None or ok_btn is None:
            raise AssertionError("Go to Line dialog missing spin button or OK button")

        set_spin_value(spin, line_number)
        invoke_action(ok_btn)
        wait_for(
            lambda: all(
                _safe_node_name(w) != "Go to Line"
                for w in _safe_children(session.app)
                if _safe_node_role(w).lower() == "dialog"
            ),
            timeout=4.0,
            interval=0.1,
            description="Go to Line dialog dismissed",
        )
    finally:
        try:
            helper.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            helper.kill()
            helper.wait(timeout=2.0)


def _read_current_line_via_go_to_line(session: GridLockSession) -> int:
    """Read the editor's active 1-based cursor line from Edit -> Go to Line...
    without moving the caret.
    """
    assert session.pid is not None
    helper = _trigger_modal_menu_subprocess(session.pid, "Edit", "Go to Line...")
    try:
        dlg = wait_for(
            lambda: next(
                (
                    w
                    for w in _safe_children(session.app)
                    if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Go to Line"
                ),
                None,
            ),
            timeout=5.0,
            interval=0.1,
            description="Go to Line dialog (cursor line readback)",
        )
        spin = find_first(dlg, role="spin button", max_depth=6)
        cancel_btn = find_first(dlg, role="button", name="Cancel", max_depth=6)
        if spin is None or cancel_btn is None:
            raise AssertionError("Go to Line dialog missing spin button or Cancel button")
        cur_line = -1
        try:
            cur_line = int(round(float(spin.queryValue().currentValue)))
        except Exception:
            try:
                cur_line = int(spin.queryText().getText(0, -1).strip())
            except Exception as exc:
                raise AssertionError(f"Unable to read cursor line from Go to Line spinbox: {exc}") from exc
        invoke_action(cancel_btn)
        wait_for(
            lambda: all(
                _safe_node_name(w) != "Go to Line"
                for w in _safe_children(session.app)
                if _safe_node_role(w).lower() == "dialog"
            ),
            timeout=4.0,
            interval=0.1,
            description="Go to Line dialog cancelled",
        )
        return cur_line
    finally:
        try:
            helper.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            helper.kill()
            helper.wait(timeout=2.0)


def _is_editor_tab_selected(frame: Any, filename: str) -> bool:
    needle = filename.lower()
    for tab in find_all(frame, role="page tab", max_depth=10):
        if needle in _safe_node_name(tab).lower():
            states = get_state_names(tab)
            if "selected" in states:
                return True
    return False


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    for rel in ("c/c17/diagnostics_demo.c", "refactor/warnings_sample.cpp"):
        if not (REPO_ROOT / rel).is_file():
            return False, f"Fixture missing: {rel}"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


def _cleanup_gridlock_side_effects(
    fixture_path: Path,
    existed_before: dict[Path, bool],
) -> None:
    """Remove untracked .gridlock/ or auto-built binary created beside fixture
    during live run.
    """
    for path, existed in existed_before.items():
        if existed or not path.exists():
            continue
        try:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            # Best-effort filesystem cleanup; ignore missing/closed handle.
            pass


def _snapshot_side_effects(fixture_path: Path) -> dict[Path, bool]:
    candidates = [
        fixture_path.parent / ".gridlock",
        fixture_path.with_suffix(""),
    ]
    return {p: p.exists() for p in candidates}


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiLspAndEditorLive(LspEditorOverlayCasesMixin, LspEditorEngineCasesMixin, unittest.TestCase):
    """Live AT-SPI2 tests for clangd diagnostics, editor navigation, formatting,
    and View/LSP toggles.
    """

    def test_01_clangd_diagnostics_on_c_and_cpp_fixtures(self) -> None:
        for rel_fixture in ("c/c17/diagnostics_demo.c", "refactor/warnings_sample.cpp"):
            fixture_path = REPO_ROOT / rel_fixture
            before = _snapshot_side_effects(fixture_path)
            try:
                with tempfile.TemporaryDirectory(prefix="gridlock-lsp-diag-cfg-") as cfg_dir:
                    write_trusted_workspace_config(Path(cfg_dir), REPO_ROOT)
                    with GridLockSession(
                        gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                        workspace=REPO_ROOT,
                        target=rel_fixture,
                        extra_args=["--config-dir", cfg_dir],
                        timeout=15.0,
                        artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                    ) as session:
                        counts = wait_for(
                            lambda: (
                                res
                                if (res := _read_status_bar_diag(session.frame)) is not None and (res[0] + res[1]) > 0
                                else None
                            ),
                            timeout=10.0,
                            interval=0.2,
                            description=f"clangd diagnostics for {rel_fixture}",
                        )
                        self.assertGreater(counts[0] + counts[1], 0)
                        _select_code_diagnostics_tab(session.frame)
                        diag_tree, diag_rows, diag_cells = wait_for(
                            lambda: (
                                (t, rc, cells)
                                if (t := _find_code_diagnostics_tree(session.frame)) is not None
                                and (rc_cells := _count_code_diagnostics_table_rows(t))[0] > 0
                                and (rc := rc_cells[0]) > 0
                                and (cells := rc_cells[1])
                                else None
                            ),
                            timeout=8.0,
                            interval=0.15,
                            description=f"Code Diagnostics table rows > 0 for {rel_fixture}",
                        )
                        summary = verify_diagnostics_populated(diag_tree, require_rows=True)
                        self.assertGreater(
                            diag_rows,
                            0,
                            f"Expected Code Diagnostics table row count > 0 for {rel_fixture}, got cells={diag_cells!r}",
                        )
                        self.assertGreater(summary["rows"], 0)
                        self.assertTrue(
                            any(fixture_path.name in c for c in diag_cells),
                            f"Expected {fixture_path.name} location in Code Diagnostics table cells: {diag_cells!r}",
                        )
            finally:
                _cleanup_gridlock_side_effects(fixture_path, before)

    def test_02_editor_navigation_go_to_line_find_and_view_toggles(self) -> None:
        fixture_path = REPO_ROOT / "refactor" / "warnings_sample.cpp"
        before = _snapshot_side_effects(fixture_path)
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-lsp-nav-cfg-") as cfg_dir:
                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=REPO_ROOT,
                    target="refactor/warnings_sample.cpp",
                    extra_args=["--config-dir", cfg_dir],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    # Wait for editor tab to mount so active SourceCodeView is
                    # ready
                    wait_for(
                        lambda: find_first(
                            session.frame, role="page tab", name="warnings_sample.cpp", max_depth=8
                        ),
                        timeout=8.0,
                        interval=0.1,
                        description="warnings_sample.cpp editor tab mounted",
                    )
                    time.sleep(0.25)

                    # 1. Go to Line (valid line 5 and out-of-range line 99999)
                    _exercise_go_to_line(session, 5)
                    _exercise_go_to_line(session, 99999)

                    mb = find_first(session.frame, role="menu bar", max_depth=3)
                    self.assertIsNotNone(mb)
                    edit_m = find_first(mb, role="menu item", name="Edit", max_depth=2)
                    file_m = find_first(mb, role="menu item", name="File", max_depth=2)
                    view_m = find_first(mb, role="menu item", name="View", max_depth=2)
                    self.assertIsNotNone(edit_m)
                    self.assertIsNotNone(file_m)
                    self.assertIsNotNone(view_m)

                    # 2. Find in View...
                    invoke_action(find_first(edit_m, role="menu item", name="Find in View...", max_depth=4))
                    time.sleep(0.2)

                    # 3. Toggle View / LSP options and restore original states
                    for toggle_name in (
                        "Show LSP Inlay Hints",
                        "Sticky Scope Headers",
                        "Inline Rank Value Lenses",
                    ):
                        item = find_first(view_m, role="menu item", name=toggle_name, max_depth=4)
                        self.assertIsNotNone(item, f"View menu missing '{toggle_name}'")
                        before_chk = is_checked(item)
                        invoke_action(item)
                        wait_for(
                            lambda it=item, b=before_chk: is_checked(it) != b,
                            timeout=3.0,
                            interval=0.05,
                            description=f"View toggle '{toggle_name}' changed",
                        )
                        invoke_action(item)
                        wait_for(
                            lambda it=item, b=before_chk: is_checked(it) == b,
                            timeout=3.0,
                            interval=0.05,
                            description=f"View toggle '{toggle_name}' restored",
                        )

                    # Confirm main toolbar remains responsive
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb)
                    self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))
        finally:
            _cleanup_gridlock_side_effects(fixture_path, before)

    def test_03_editing_and_formatting_on_disposable_temp_copy(self) -> None:
        orig_fixture = REPO_ROOT / "refactor" / "warnings_sample.cpp"
        orig_bytes = orig_fixture.read_bytes()

        with tempfile.TemporaryDirectory(prefix="gridlock-editor-e2e-") as tmp:
            temp_copy = prepare_temp_source_copy(orig_fixture, tmp)
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=REPO_ROOT,
                target=str(temp_copy),
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb)
                edit_m = find_first(mb, role="menu item", name="Edit", max_depth=2)
                self.assertIsNotNone(edit_m)

                for action_name in (
                    "Select All",
                    "Toggle Comment",
                    "Format Selection",
                    "Format Document",
                    "Undo",
                    "Redo",
                ):
                    act = find_first(edit_m, role="menu item", name=action_name, max_depth=4)
                    self.assertIsNotNone(act, f"Edit menu missing '{action_name}'")
                    invoke_action(act)
                    time.sleep(0.15)

                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

        # Original repository fixture must remain byte-for-byte unchanged
        self.assertEqual(orig_fixture.read_bytes(), orig_bytes)

    def test_04_go_to_definition_and_switch_header_source(self) -> None:
        """Verify Edit -> Go to Definition jumps to exact definition line and File
        -> Switch Header / Source swaps .cpp <-> .hpp.
        """
        if not shutil.which("clangd"):
            self.skipTest("clangd binary not installed on host")

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-nav-pair-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)

            hdr = ws_dir / "nav_pair.hpp"
            src = ws_dir / "nav_pair.cpp"
            hdr.write_text(
                "#pragma once\n\n"
                "int nav_pair_target(int x);\n",
                encoding="utf-8",
            )
            # Place call to nav_pair_target at column 0 on line 9 so Go to Line
            # -> Go to Definition lands directly on token.
            src.write_text(
                '#include "nav_pair.hpp"\n\n'
                "int nav_pair_target(int x) {\n"
                "    return x * 3;\n"
                "}\n\n"
                "int main() {\n"
                "    int acc = 0;\n"
                "nav_pair_target(7);\n"
                "    return acc;\n"
                "}\n",
                encoding="utf-8",
            )
            cxx = shutil.which("g++") or shutil.which("clang++") or shutil.which("c++") or "/usr/bin/c++"
            (ws_dir / "compile_commands.json").write_text(
                f'[{{"directory": "{ws_dir}", "command": "{cxx} -std=c++20 -c nav_pair.cpp", "file": "{src}"}}]\n',
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=ws_dir,
                target=str(src),
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                wait_for(
                    lambda: _is_editor_tab_selected(session.frame, src.name),
                    timeout=8.0,
                    interval=0.1,
                    description="nav_pair.cpp tab selected",
                )
                time.sleep(1.0)  # Allow clangd to index nav_pair.cpp

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb)
                file_m = find_first(mb, role="menu item", name="File", max_depth=2)
                edit_m = find_first(mb, role="menu item", name="Edit", max_depth=2)
                self.assertIsNotNone(file_m)
                self.assertIsNotNone(edit_m)

                # 1. File -> Switch Header / Source (.cpp -> .hpp -> .cpp)
                switch_act = find_first(file_m, role="menu item", name="Switch Header / Source", max_depth=4)
                self.assertIsNotNone(switch_act, "File menu missing 'Switch Header / Source'")
                invoke_action(switch_act)
                wait_for(
                    lambda: _is_editor_tab_selected(session.frame, hdr.name),
                    timeout=5.0,
                    interval=0.1,
                    description="Switch Header / Source activated nav_pair.hpp",
                )
                self.assertTrue(_is_editor_tab_selected(session.frame, hdr.name))

                invoke_action(switch_act)
                wait_for(
                    lambda: _is_editor_tab_selected(session.frame, src.name),
                    timeout=5.0,
                    interval=0.1,
                    description="Switch Header / Source returned to nav_pair.cpp",
                )
                self.assertTrue(_is_editor_tab_selected(session.frame, src.name))

                # 2. Edit -> Go to Definition from call on line 9 -> definition
                # on line 3
                _exercise_go_to_line(session, 9)
                self.assertEqual(_read_current_line_via_go_to_line(session), 9)
                goto_def_act = find_first(edit_m, role="menu item", name="Go to Definition", max_depth=4)
                self.assertIsNotNone(goto_def_act, "Edit menu missing 'Go to Definition'")
                invoke_action(goto_def_act)
                jumped_line = wait_for(
                    lambda: (ln if (ln := _read_current_line_via_go_to_line(session)) == 3 else None),
                    timeout=6.0,
                    interval=0.25,
                    description="Go to Definition jumped from line 9 to nav_pair_target definition (line 3)",
                )
                self.assertEqual(jumped_line, 3)


if __name__ == "__main__":
    unittest.main()
