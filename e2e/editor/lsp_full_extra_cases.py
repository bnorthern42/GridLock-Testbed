"""Additional live test case mixin for e2e/editor/test_gui_lsp_full.py."""

from __future__ import annotations

import os
import re
import signal
import sys
import tempfile
import time
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
)
from e2e.editor.lsp_full_helpers import (  # noqa: E402
    _close_command_palette,
    _find_child_pids_by_name,
    _find_editor_tab,
    _find_hover_tooltip_popup,
    _focus_editor_for_tab,
    _invoke_menu,
    _navigate_to_line_dialog,
    _open_command_palette,
    _open_file_in_editor,
    _read_code_diagnostics_rows,
    _select_code_diagnostics_panel,
    _write_compile_commands,
    _xdo,
    detect_lsp_servers,
    write_lsp_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


class LspFullExtraCasesMixin:
    """Additional live test cases mixed into TestGuiLspFullLive."""

    def test_03_optional_non_clangd_lsp_servers(self) -> None:
        """Verify clangd emits zero bogus C++ errors on .rs/.zig/.odin files and
        smoke-check optional LSP servers.
        """
        servers = detect_lsp_servers()
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        sample_specs = (
            ("rust-analyzer", "sample.rs", "fn main() {\n    let x: i32 = 1;\n    let _ = x;\n}\n"),
            ("zls", "sample.zig", "pub fn main() void {\n    const x: i32 = 1;\n    _ = x;\n}\n"),
            ("ols", "sample.odin", "package main\nmain :: proc() {\n    x := 1\n    _ = x\n}\n"),
        )

        # 1. Mixed-workspace clangd isolation: even with clangd running for a C
        # file,
        # opening .rs, .zig, and .odin must produce zero clangd / C++
        # diagnostics on them.
        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-noncpp-iso-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_lsp_config(cfg_dir, completion_preview_mode="always", min_chars=2, format_on_save=False)

            c_anchor = ws_dir / "c_anchor.c"
            c_anchor.write_text("int c_anchor_fn(int v) { return v + 1; }\nint main(void) { return c_anchor_fn(0); }\n", encoding="utf-8")
            _write_compile_commands(ws_dir, [c_anchor])

            non_cpp_files: list[tuple[str, Path]] = []
            for srv_name, fname, content in sample_specs:
                fpath = ws_dir / fname
                fpath.write_text(content, encoding="utf-8")
                non_cpp_files.append((srv_name, fpath))

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                if servers["clangd"]:
                    _open_file_in_editor(sess, c_anchor)
                    wait_for(
                        lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                        timeout=8.0,
                        interval=0.2,
                        description="clangd active on c_anchor.c before non-C++ isolation check",
                    )
                    time.sleep(0.5)

                for _srv_name, fpath in non_cpp_files:
                    _open_file_in_editor(sess, fpath)
                    time.sleep(0.6)

                diag_tree = _select_code_diagnostics_panel(sess.frame)
                _row_count, diag_cells = _read_code_diagnostics_rows(diag_tree)
                bogus_hits = [
                    cell
                    for cell in diag_cells
                    if any(fname in cell for _srv, fname, _src in sample_specs)
                    or "unknown type name 'fn'" in cell.lower()
                    or "unknown type name 'pub'" in cell.lower()
                    or "unknown type name 'package'" in cell.lower()
                ]
                self.assertEqual(
                    bogus_hits,
                    [],
                    f"clangd emitted bogus C++ diagnostics on non-C/C++ files: cells={diag_cells!r}",
                )
                _assert_frame_responsive(sess.frame)
            self._rows.append(
                {
                    "feature": "Non-C++ clangd Isolation",
                    "server": "clangd",
                    "details": "0 bogus C++ diagnostics across sample.rs, sample.zig, sample.odin",
                    "status": "PASS",
                }
            )

        # 2. Standalone per-language isolation + optional LSP server smoke check
        for srv_name, fname, content in sample_specs:
            bin_path = servers.get(srv_name)
            with tempfile.TemporaryDirectory(prefix=f"gridlock-lsp-{srv_name}-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                ws_dir.mkdir(parents=True, exist_ok=True)
                fpath = ws_dir / fname
                fpath.write_text(content, encoding="utf-8")
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _open_file_in_editor(sess, fpath)
                    time.sleep(0.7)
                    diag_tree = _select_code_diagnostics_panel(sess.frame)
                    row_count, diag_cells = _read_code_diagnostics_rows(diag_tree)
                    self.assertEqual(
                        row_count,
                        0,
                        f"Expected 0 bogus clangd/C++ diagnostics on valid {fname}, found rows={row_count} cells={diag_cells!r}",
                    )
                    _assert_frame_responsive(sess.frame)
            if not bin_path:
                self._rows.append(
                    {
                        "feature": "Optional LSP",
                        "server": srv_name,
                        "details": f"SKIP: binary '{srv_name}' not installed (clangd isolated on {fname})",
                        "status": "SKIP",
                    }
                )
            else:
                self._rows.append(
                    {
                        "feature": "Optional LSP",
                        "server": srv_name,
                        "details": f"opened {fname} cleanly, 0 clangd errors ({bin_path})",
                        "status": "PASS",
                    }
                )

    def test_04_clangd_crash_restart_and_missing_binary_fallback(self) -> None:
        """Kill child clangd mid-session to verify crash recovery, and launch with
        nonexistent clangd_path.
        """
        servers = detect_lsp_servers()
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-crash-") as tmp:
            tmp_path = Path(tmp)
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            src = ws_dir / "crash_probe.c"
            src.write_text("int probe_fn(int x) { return x + 2; }\nint main(void) { return probe_fn(1); }\n", encoding="utf-8")
            _write_compile_commands(ws_dir, [src])

            # 1. Mid-session SIGKILL of child clangd -> verify GridLock stays
            # responsive & restarts clangd
            if servers["clangd"]:
                cfg_ok = tmp_path / "cfg_ok"
                write_lsp_config(cfg_ok, completion_preview_mode="always", min_chars=2, format_on_save=False)
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_ok)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _open_file_in_editor(sess, src)
                    before_pids = wait_for(
                        lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                        timeout=8.0,
                        interval=0.2,
                        description="initial clangd PID before SIGKILL",
                    )
                    killed_pid = before_pids[0]
                    os.kill(killed_pid, signal.SIGKILL)
                    wait_for(
                        lambda: killed_pid not in _find_child_pids_by_name(sess.pid, "clangd"),
                        timeout=4.0,
                        interval=0.1,
                        description="killed clangd PID exited",
                    )
                    restarted_pids = wait_for(
                        lambda: (
                            pids
                            if (pids := [p for p in _find_child_pids_by_name(sess.pid, "clangd") if p != killed_pid])
                            else None
                        ),
                        timeout=10.0,
                        interval=0.2,
                        description="restarted child clangd PID after crash",
                    )
                    self.assertNotIn(killed_pid, restarted_pids)
                    _assert_frame_responsive(sess.frame)
                    self._rows.append(
                        {
                            "feature": "Crash/Restart",
                            "server": "clangd",
                            "details": f"SIGKILL PID {killed_pid} -> restarted PID {restarted_pids[0]}",
                            "status": "PASS",
                        }
                    )

            # 2. Nonexistent clangd binary path -> graceful fallback without
            # crash
            cfg_missing = tmp_path / "cfg_missing"
            write_lsp_config(
                cfg_missing,
                completion_preview_mode="always",
                min_chars=2,
                format_on_save=False,
                lsp_bin_override="/nonexistent/gridlock_missing_clangd_999",
            )
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_missing)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _open_file_in_editor(sess, src)
                time.sleep(0.5)
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "feature": "Missing Binary Fallback",
                        "server": "/nonexistent/...",
                        "details": "opened C source cleanly without crash or modal hang",
                        "status": "PASS",
                    }
                )

    def test_05_lsp_symbol_hover_tooltip(self) -> None:
        """Verify hovering a documented C++ symbol renders an LSP hover tooltip
        with type/doc text.
        """
        servers = detect_lsp_servers()
        if not servers["clangd"]:
            self.skipTest("clangd binary not installed on host")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-hover-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_lsp_config(cfg_dir, completion_preview_mode="always", min_chars=2, format_on_save=False)

            src = ws_dir / "hover_probe.cpp"
            src.write_text(
                "/** Computes scaled sum of lhs and rhs. */\n"
                "int compute_hover_sum(int lhs, int rhs) {\n"
                "    return (lhs + rhs) * 2;\n"
                "}\n"
                "int main() {\n"
                "    int unused_diag_probe = 0;\n"
                "    return compute_hover_sum(3, 4);\n"
                "}\n",
                encoding="utf-8",
            )
            _write_compile_commands(ws_dir, [src])

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, src)
                wait_for(
                    lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                    timeout=8.0,
                    interval=0.2,
                    description="clangd active for hover",
                )
                # Wait until clangd finishes parsing (diagnostic on line 6
                # published)
                diag_tree = _select_code_diagnostics_panel(sess.frame)
                wait_for(
                    lambda: _read_code_diagnostics_rows(diag_tree)[0] > 0,
                    timeout=8.0,
                    interval=0.2,
                    description="clangd parsed hover_probe.cpp",
                )

                _focus_editor_for_tab(sess, wid, src.name)
                _xdo("key", "ctrl+Home")
                time.sleep(0.15)

                tab = _find_editor_tab(sess.frame, src.name)
                self.assertIsNotNone(tab)
                assert tab is not None
                fext = sess.frame.queryComponent().getExtents(0)
                text_ext = tab.queryComponent().getExtents(0)
                base_rx = max(1, int(text_ext.x) - int(fext.x))
                # Editor viewport starts below tab bar + breadcrumb bar (~30px).
                # Line 7 ('    return compute_hover_sum(3, 4);') is ~6 line
                # heights below line 1.
                base_ry = max(1, int(text_ext.y) + int(text_ext.height) - int(fext.y))

                # 1. Calibrate mouse hover on diagnostic line 6
                # ('unused_diag_probe') so we know coordinates hit text
                diag_hover_y: int | None = None
                for dy in range(115, 195, 10):
                    _xdo("mousemove", "--window", wid, str(base_rx + 150), str(base_ry + dy))
                    time.sleep(0.55)
                    hov = _find_hover_tooltip_popup(sess.app, sess.frame)
                    if hov is not None and any("unused" in t.lower() for t in hov[1]):
                        diag_hover_y = dy
                        break
                self.assertIsNotNone(
                    diag_hover_y,
                    "Failed to calibrate mouse hover on diagnostic line 6 (LspDiagnosticHoverCard did not appear)",
                )
                assert diag_hover_y is not None

                # Dismiss diagnostic card before hovering clean symbol on line 7
                _xdo("mousemove", "--window", wid, "500", "40")
                time.sleep(0.35)

                # 2. Hover clean documented symbol 'compute_hover_sum' on line
                # 7 (1 line below line 6)
                symbol_hover_texts: list[str] = []
                for dy in (diag_hover_y + 16, diag_hover_y + 20, diag_hover_y + 24):
                    for dx in (165, 200, 235):
                        _xdo("mousemove", "--window", wid, str(base_rx + dx), str(base_ry + dy))
                        time.sleep(0.65)
                        hov = _find_hover_tooltip_popup(sess.app, sess.frame)
                        if hov is not None:
                            joined = " ".join(hov[1]).lower()
                            if any(tok in joined for tok in ("compute_hover_sum", "int lhs", "scaled sum")):
                                symbol_hover_texts = hov[1]
                                break
                    if symbol_hover_texts:
                        break

                self.assertTrue(
                    bool(symbol_hover_texts),
                    "LSP symbol hover tooltip did not render type/doc text for 'compute_hover_sum' on line 7 "
                    "(diagnostic hover calibrated cleanly on line 6; SourceCodeView::handleHoverTimeout does not "
                    "currently dispatch ClangdLspClient::requestHoverAsync outside GDB sessions)",
                )
                compact_hover = " ".join(" ".join(symbol_hover_texts).split())
                self._rows.append(
                    {
                        "feature": "LSP Symbol Hover",
                        "server": "clangd",
                        "details": f"tooltip rendered: {compact_hover[:72]}",
                        "status": "PASS",
                    }
                )

    def test_06_lsp_find_references_ui(self) -> None:
        """Verify GridLock exposes and executes an LSP Find References UI action
        backed by textDocument/references.
        """
        servers = detect_lsp_servers()
        if not servers["clangd"]:
            self.skipTest("clangd binary not installed on host")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-lsp-refs-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_lsp_config(cfg_dir, completion_preview_mode="always", min_chars=2, format_on_save=False)

            src = ws_dir / "refs_probe.cpp"
            src.write_text(
                "int ref_target_fn(int a) {\n"
                "    return a + 1;\n"
                "}\n"
                "int caller_a(int v) { return ref_target_fn(v); }\n"
                "int main() { return ref_target_fn(1) + caller_a(2); }\n",
                encoding="utf-8",
            )
            _write_compile_commands(ws_dir, [src])

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, src)
                wait_for(
                    lambda: _find_child_pids_by_name(sess.pid, "clangd") or None,
                    timeout=8.0,
                    interval=0.2,
                    description="clangd active for references check",
                )
                time.sleep(0.8)

                _navigate_to_line_dialog(sess, 1)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                _xdo("key", "Home")
                for _ in range(6):
                    _xdo("key", "Right")
                time.sleep(0.15)

                # Probe Command Palette for a real LSP Find References command
                # (distinct from text grep '/symbol')
                _dlg, fedit, plist, esc_btn = _open_command_palette(sess)
                try:
                    set_text(fedit, ">References")
                    time.sleep(0.35)
                    palette_names = [
                        _safe_node_name(it).strip()
                        for it in find_all(plist, role="list item", max_depth=2)
                        if _safe_node_name(it).strip()
                    ]
                finally:
                    _close_command_palette(sess, esc_btn)

                # Probe Edit / Refactor / View top-level menus for any Find
                # References item
                mb = find_first(sess.frame, role="menu bar", max_depth=3)
                ref_word_re = re.compile(r"\breferences?\b", re.IGNORECASE)
                menu_ref_hits: list[str] = []
                if mb is not None:
                    for top_name in ("Edit", "Refactor", "View"):
                        m = find_first(mb, role="menu item", name=top_name, max_depth=2)
                        if m is None:
                            continue
                        for item in find_all(m, role="menu item", max_depth=4):
                            nm = _safe_node_name(item).strip()
                            if ref_word_re.search(nm) and "manual" not in nm.lower():
                                menu_ref_hits.append(f"{top_name} -> {nm}")

                lsp_palette_hits = [
                    n for n in palette_names
                    if ref_word_re.search(n) and "manual" not in n.lower() and "git" not in n.lower()
                ]
                self.assertTrue(
                    bool(lsp_palette_hits or menu_ref_hits),
                    "No LSP Find References UI action found in Command Palette or Edit/Refactor/View menus "
                    f"(palette_hits={palette_names!r}, menu_hits={menu_ref_hits!r}; "
                    "ClangdLspClient::findReferences is not yet wired to a UI action/panel)",
                )

                # Actually invoke Edit -> Find References on 'ref_target_fn'
                # and assert
                # ReferencesResultsWidget ("References Results" tree) populates
                # all 3 occurrences.
                _navigate_to_line_dialog(sess, 1)
                _xdo("windowactivate", wid)
                time.sleep(0.1)
                for _ in range(6):  # Col 6: inside 'ref_target_fn'
                    _xdo("key", "Right")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "Edit", "Find References")

                def _read_references_results() -> list[str] | None:
                    ref_tree = find_first(sess.frame, role="tree table", name="References Results", max_depth=12)
                    if ref_tree is None:
                        ref_tree = find_first(sess.frame, role="tree", name="References Results", max_depth=12)
                    if ref_tree is None or "showing" not in get_state_names(ref_tree):
                        return None
                    cells = [
                        _safe_node_name(c).strip()
                        for c in find_all(ref_tree, role="table cell", max_depth=5)
                        if _safe_node_name(c).strip()
                    ]
                    if not cells:
                        cells = [
                            _safe_node_name(c).strip()
                            for c in find_all(ref_tree, role="tree item", max_depth=5)
                            if _safe_node_name(c).strip()
                        ]
                    line_hits = [c for c in cells if "refs_probe.cpp:" in c and "ref_target_fn" in c]
                    return line_hits if len(line_hits) >= 3 else None

                ref_rows = wait_for(
                    _read_references_results,
                    timeout=8.0,
                    interval=0.2,
                    description="ReferencesResultsWidget populated >= 3 references for ref_target_fn",
                )
                joined_refs = "\n".join(ref_rows)
                self.assertIn("refs_probe.cpp:1:", joined_refs, f"Missing declaration ref: {ref_rows!r}")
                self.assertIn("refs_probe.cpp:4:", joined_refs, f"Missing caller_a ref: {ref_rows!r}")
                self.assertIn("refs_probe.cpp:5:", joined_refs, f"Missing main ref: {ref_rows!r}")
                self._rows.append(
                    {
                        "feature": "LSP Find References",
                        "server": "clangd",
                        "details": f"{len(ref_rows)} populated rows (lines 1, 4, 5) via Edit -> Find References",
                        "status": "PASS",
                    }
                )
