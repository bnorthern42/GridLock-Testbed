"""Live GUI E2E test mixin for Reference Manual, ManPageViewer, and DocsetViewer.

Exercises bundled offline guides (C, C++, MPI, GDB, Slurm), Quick Topics
navigation, ``Ctrl+F`` in-page search, zoom controls, ``ManPageViewerWidget``
``printf`` lookup, empty-docset resilience, and disposable SQLite ``.docset``
indexing/search.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest import mock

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
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
)
from e2e.profiler.docs_reference_helpers import (  # noqa: E402, F401
    activate_combo_exact_item,
    activate_gridlock_window,
    binary_supports_qt_sql,
    browser_char_height,
    build_isolated_docset_env,
    BUNDLED_REFERENCE_GUIDES,
    click_node_center,
    create_disposable_sqlite_docset,
    DEFAULT_DOCSET_SYMBOLS,
    find_combo_containing_item,
    find_showing_button,
    find_showing_doc_browser,
    open_reference_manual_pane,
    verify_sqlite_docset_bundle,
)
from e2e.profiler.docs_theme_import_helpers import (  # noqa: E402
    _is_showing,
    _read_selected_combo_text,
    format_docs_theme_report,
)
from e2e.pyatspi_smoke import _safe_node_name  # noqa: E402
from e2e.vcs.test_gui_git_vcs import _read_text_node  # noqa: E402


class DocsReferenceManualMixin:
    """Live GUI tests for Reference Manual, ManPageViewer, and DocsetViewer."""

    gridlock_bin: str

    def test_01_docs_category_and_reference_manual_browser(self) -> None:
        """Verify empty-docset resilience, bundled offline manuals (C, CPP, MPI,
        GDB, Slurm), Quick Topics navigation, Ctrl+F search, and zoom controls.
        """
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_docs_ref_e2e_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            fake_home = root / "home"
            xdg_data = fake_home / ".local" / "share"
            empty_docsets = root / "empty_docsets"
            for directory in (ws, cfg, fake_home, xdg_data, empty_docsets):
                directory.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            (cfg / "debugger.conf").write_text(
                f"[docsets]\ndirectory={empty_docsets}\n",
                encoding="utf-8",
            )

            env_patch = build_isolated_docset_env(fake_home, xdg_data)
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    _assert_frame_responsive(session.frame)
                    scope = open_reference_manual_pane(session.frame)

                    # 1. Empty-docset state: zero external bundles attached.
                    bundle_combo = wait_for(
                        lambda: find_combo_containing_item(scope, "Built-in MPI/ABI"),
                        timeout=5.0,
                        description="Documentation bundle filter combo box",
                    )
                    bundle_selected = _read_selected_combo_text(bundle_combo)
                    self.assertIn(
                        "All Docsets (1)",
                        bundle_selected,
                        f"Expected empty-docset bundle filter 'All Docsets (1)', "
                        f"got {bundle_selected!r}",
                    )

                    search_edit = wait_for(
                        lambda: find_first(
                            scope,
                            role="text",
                            name="Search reference manual symbols",
                            max_depth=12,
                        ),
                        timeout=5.0,
                        description="Reference manual symbol search input",
                    )
                    set_text(search_edit, "__gridlock_no_docset_match_999__")
                    time.sleep(0.3)
                    set_text(search_edit, "")
                    time.sleep(0.25)
                    rows.append(
                        {
                            "check": "empty_docset_resilience",
                            "details": f"bundle='{bundle_selected}'; zero-match search clean",
                            "status": "PASS",
                        }
                    )

                    # 2. Quick Topics navigation across all 5 bundled manuals.
                    quick_combo = wait_for(
                        lambda: find_combo_containing_item(scope, "ref:slurm"),
                        timeout=5.0,
                        description="Quick reference topic selector combo box",
                    )
                    browser = wait_for(
                        lambda: find_showing_doc_browser(scope),
                        timeout=5.0,
                        description="DocsetViewerWidget QTextBrowser",
                    )

                    rendered_lengths: list[str] = []
                    for topic, expected_tokens in BUNDLED_REFERENCE_GUIDES:
                        activate_combo_exact_item(quick_combo, topic, pid=session.pid)

                        def _guide_rendered(
                            tokens: tuple[str, ...] = expected_tokens,
                        ) -> str | None:
                            txt = _read_text_node(browser)
                            low = txt.lower()
                            if len(txt.strip()) >= 80 and all(tok in low for tok in tokens):
                                return txt
                            return None

                        guide_text = wait_for(
                            _guide_rendered,
                            timeout=6.0,
                            interval=0.1,
                            description=f"bundled manual {topic} rendered text",
                        )
                        rendered_lengths.append(f"{topic}={len(guide_text)}")

                    rows.append(
                        {
                            "check": "bundled_manuals_and_quick_topics",
                            "details": ", ".join(rendered_lengths),
                            "status": "PASS",
                        }
                    )

                    # 3. Zoom controls (A+, A-, 100% reset) with observable font height delta.
                    zoom_in_btn = find_showing_button(scope, "Zoom in documentation")
                    zoom_out_btn = find_showing_button(scope, "Zoom out documentation")
                    zoom_reset_btn = find_showing_button(scope, "Reset documentation zoom")
                    self.assertIsNotNone(zoom_in_btn, "HtmlDocBrowser missing Zoom in button")
                    self.assertIsNotNone(zoom_out_btn, "HtmlDocBrowser missing Zoom out button")
                    self.assertIsNotNone(zoom_reset_btn, "HtmlDocBrowser missing Reset zoom button")

                    base_h = browser_char_height(browser)
                    invoke_action(zoom_in_btn)
                    invoke_action(zoom_in_btn)
                    invoke_action(zoom_in_btn)
                    time.sleep(0.2)
                    zoomed_in_h = browser_char_height(browser)
                    self.assertGreater(
                        zoomed_in_h,
                        base_h,
                        f"Expected Zoom In to increase rendered char height "
                        f"(base={base_h}, zoomed={zoomed_in_h})",
                    )

                    invoke_action(zoom_out_btn)
                    time.sleep(0.15)
                    zoomed_step_h = browser_char_height(browser)
                    self.assertLessEqual(zoomed_step_h, zoomed_in_h)

                    invoke_action(zoom_reset_btn)
                    time.sleep(0.2)
                    reset_h = browser_char_height(browser)
                    self.assertEqual(
                        reset_h,
                        base_h,
                        f"Expected Reset Zoom to restore char height {base_h}, got {reset_h}",
                    )
                    rows.append(
                        {
                            "check": "reference_manual_zoom_controls",
                            "details": (
                                f"char_h base={base_h}px -> in={zoomed_in_h}px -> "
                                f"out={zoomed_step_h}px -> reset={reset_h}px"
                            ),
                            "status": "PASS",
                        }
                    )

                    # 4. Ctrl+F in-page search inside HtmlDocBrowser.
                    xdo = shutil.which("xdotool")
                    if xdo:
                        activate_gridlock_window(session.pid)
                        browser.queryComponent().grabFocus()
                        time.sleep(0.15)
                        subprocess.run(
                            [xdo, "key", "--clearmodifiers", "ctrl+f"],
                            shell=False,
                            check=False,
                            timeout=5.0,
                        )
                    else:
                        find_btn = find_showing_button(scope, "Find in documentation page")
                        self.assertIsNotNone(find_btn, "HtmlDocBrowser missing Find button")
                        invoke_action(find_btn)

                    find_edit = wait_for(
                        lambda: next(
                            (
                                node
                                for node in find_all(
                                    scope,
                                    role="text",
                                    name="Find text in documentation",
                                    max_depth=14,
                                )
                                if _is_showing(node)
                            ),
                            None,
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="HtmlDocBrowser Ctrl+F find input showing",
                    )
                    next_btn = find_showing_button(scope, "Find next match")
                    prev_btn = find_showing_button(scope, "Find previous match")
                    close_btn = find_showing_button(scope, "Close find bar")
                    self.assertIsNotNone(next_btn, "HtmlDocBrowser missing Find next match button")
                    self.assertIsNotNone(prev_btn, "HtmlDocBrowser missing Find previous match button")
                    self.assertIsNotNone(close_btn, "HtmlDocBrowser missing Close find bar button")

                    set_text(find_edit, "Slurm")
                    invoke_action(next_btn)
                    time.sleep(0.15)
                    invoke_action(prev_btn)
                    time.sleep(0.15)
                    no_match_showing = any(
                        _is_showing(lbl)
                        for lbl in find_all(scope, role="label", name="No match", max_depth=14)
                    )
                    self.assertFalse(
                        no_match_showing,
                        "Expected 'Slurm' to match inside ref:slurm guide",
                    )

                    set_text(find_edit, "__gridlock_absent_find_token_777__")
                    invoke_action(next_btn)
                    wait_for(
                        lambda: any(
                            _is_showing(lbl)
                            for lbl in find_all(scope, role="label", name="No match", max_depth=14)
                        ),
                        timeout=4.0,
                        interval=0.1,
                        description="HtmlDocBrowser 'No match' label on absent query",
                    )

                    invoke_action(close_btn)
                    wait_for(
                        lambda: not _is_showing(find_edit),
                        timeout=4.0,
                        interval=0.1,
                        description="HtmlDocBrowser find bar closed",
                    )
                    rows.append(
                        {
                            "check": "reference_manual_ctrl_f_search",
                            "details": "Ctrl+F opened find bar; hit='Slurm', miss='No match', closed",
                            "status": "PASS",
                        }
                    )

                    _assert_frame_responsive(session.frame)

        print("\n" + format_docs_theme_report(rows))

    def test_01b_man_page_viewer_printf_lookup(self) -> None:
        """Switch to ManPageViewerWidget and query system man page 'printf'."""
        if not shutil.which("man"):
            self.skipTest("system 'man' utility is not installed on PATH")

        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_manpage_e2e_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                scope = open_reference_manual_pane(session.frame)

                man_mode_btn = wait_for(
                    lambda: find_first(
                        scope,
                        role="check box",
                        name="Show system man pages",
                        max_depth=12,
                    ),
                    timeout=5.0,
                    description="Reference Manual MAN PAGES mode button",
                )
                invoke_action(man_mode_btn, "Press")
                time.sleep(0.25)

                search_btn = wait_for(
                    lambda: find_showing_button(scope, "Search"),
                    timeout=5.0,
                    interval=0.1,
                    description="ManPageViewerWidget Search button",
                )

                man_edits = [
                    n
                    for n in find_all(scope, role="text", max_depth=12)
                    if _is_showing(n)
                    and is_enabled(n)
                    and "editable" in get_state_names(n)
                    and _safe_node_name(n) != "Find text in documentation"
                ]
                self.assertTrue(man_edits, "ManPageViewerWidget search input not found")
                set_text(man_edits[0], "printf")
                invoke_action(search_btn)

                def _man_printf_loaded() -> str | None:
                    browser = find_showing_doc_browser(scope)
                    if browser is None:
                        return None
                    txt = _read_text_node(browser)
                    low = txt.lower()
                    if "loading man page" in low or "man page not found" in low:
                        return None
                    if len(txt.strip()) >= 120 and "printf" in low and (
                        "synopsis" in low or "description" in low or "format" in low
                    ):
                        return txt
                    return None

                man_text = wait_for(
                    _man_printf_loaded,
                    timeout=10.0,
                    interval=0.15,
                    description="ManPageViewerWidget rendered 'printf' man page",
                )
                rows.append(
                    {
                        "check": "man_page_viewer_printf",
                        "details": f"rendered printf man page ({len(man_text)} chars)",
                        "status": "PASS",
                    }
                )
                _assert_frame_responsive(session.frame)

        print("\n" + format_docs_theme_report(rows))

    def test_01c_sqlite_docset_indexing_and_search(self) -> None:
        """Build a disposable Zeal/Dash SQLite .docset, index it in
        DocsetViewerWidget, search symbols, and assert custom HTML renders.
        """
        if not binary_supports_qt_sql(self.gridlock_bin):
            self.skipTest("GridLock binary built without Qt6::Sql (GRIDLOCK_HAS_QT_SQL=0)")

        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_sqlite_docset_e2e_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            fake_home = root / "home"
            xdg_data = fake_home / ".local" / "share"
            docsets_root = xdg_data / "Zeal" / "Zeal" / "docsets"
            for directory in (ws, cfg, fake_home, docsets_root):
                directory.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            docset_path = create_disposable_sqlite_docset(docsets_root, bundle_name="GridLockE2e")
            indexed_rows = verify_sqlite_docset_bundle(docset_path)
            self.assertEqual(len(indexed_rows), 2)

            (cfg / "debugger.conf").write_text(
                f"[docsets]\ndirectory={docsets_root}\n",
                encoding="utf-8",
            )

            env_patch = build_isolated_docset_env(fake_home, xdg_data)
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    _assert_frame_responsive(session.frame)
                    scope = open_reference_manual_pane(session.frame)

                    bundle_combo = wait_for(
                        lambda: find_combo_containing_item(scope, "Built-in MPI/ABI"),
                        timeout=5.0,
                        description="Documentation bundle filter combo box",
                    )
                    bundle_items = [
                        _safe_node_name(it).strip()
                        for it in (
                            find_all(bundle_combo, role="menu item", max_depth=4)
                            or find_all(bundle_combo, role="list item", max_depth=4)
                        )
                    ]
                    self.assertIn(
                        "GridLockE2e",
                        bundle_items,
                        f"Expected disposable SQLite docset 'GridLockE2e' in bundle "
                        f"filter, got {bundle_items}",
                    )
                    rows.append(
                        {
                            "check": "sqlite_docset_discovery",
                            "details": f"attached GridLockE2e.docset (bundles={bundle_items})",
                            "status": "PASS",
                        }
                    )

                    search_edit = wait_for(
                        lambda: find_first(
                            scope,
                            role="text",
                            name="Search reference manual symbols",
                            max_depth=12,
                        ),
                        timeout=5.0,
                        description="DocsetViewerWidget search edit",
                    )
                    results_list = wait_for(
                        lambda: find_first(
                            scope,
                            role="list",
                            name="Reference manual search results",
                            max_depth=12,
                        ),
                        timeout=5.0,
                        description="DocsetViewerWidget results list",
                    )
                    browser = wait_for(
                        lambda: find_showing_doc_browser(scope),
                        timeout=5.0,
                        description="DocsetViewerWidget QTextBrowser",
                    )

                    xdo = shutil.which("xdotool")
                    set_text(search_edit, "GridlockE2eSolver")
                    wait_for(
                        lambda: (
                            len(
                                items := find_all(
                                    results_list, role="list item", max_depth=3
                                )
                            )
                            == 1
                            and "GridlockE2eSolverInit" in _safe_node_name(items[0])
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="GridlockE2eSolverInit filtered as sole search result",
                    )
                    activate_gridlock_window(session.pid)
                    results_list.queryComponent().grabFocus()
                    time.sleep(0.1)
                    if xdo:
                        subprocess.run(
                            [xdo, "key", "--clearmodifiers", "Down"],
                            shell=False,
                            check=False,
                            timeout=5.0,
                        )
                    else:
                        results_list.querySelection().selectChild(0)

                    solver_text = wait_for(
                        lambda: (
                            txt
                            if "GRIDLOCK_E2E_DOCSET_SOLVER_BODY_TOKEN_42"
                            in (txt := _read_text_node(browser))
                            else None
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="GridlockE2eSolverInit HTML body rendered",
                    )
                    self.assertIn("GridlockE2eSolverInit", solver_text)

                    activate_combo_exact_item(bundle_combo, "GridLockE2e", pid=session.pid)
                    set_text(search_edit, "GridlockE2eMesh")
                    wait_for(
                        lambda: (
                            len(
                                items := find_all(
                                    results_list, role="list item", max_depth=3
                                )
                            )
                            == 1
                            and "GridlockE2eMeshPartition" in _safe_node_name(items[0])
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="GridlockE2eMeshPartition filtered as sole GridLockE2e result",
                    )
                    activate_gridlock_window(session.pid)
                    results_list.queryComponent().grabFocus()
                    time.sleep(0.1)
                    if xdo:
                        subprocess.run(
                            [xdo, "key", "--clearmodifiers", "Down"],
                            shell=False,
                            check=False,
                            timeout=5.0,
                        )
                    else:
                        results_list.querySelection().selectChild(0)

                    mesh_text = wait_for(
                        lambda: (
                            txt
                            if "GRIDLOCK_E2E_DOCSET_MESH_BODY_TOKEN_99"
                            in (txt := _read_text_node(browser))
                            else None
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="GridlockE2eMeshPartition HTML body rendered",
                    )
                    self.assertIn("GridlockE2eMeshPartition", mesh_text)

                    rows.append(
                        {
                            "check": "sqlite_docset_search_and_render",
                            "details": "indexed & rendered GridlockE2eSolverInit + GridlockE2eMeshPartition",
                            "status": "PASS",
                        }
                    )
                    _assert_frame_responsive(session.frame)

        print("\n" + format_docs_theme_report(rows))
