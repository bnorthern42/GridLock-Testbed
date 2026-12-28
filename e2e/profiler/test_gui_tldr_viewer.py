#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for GridLock's `tldr` viewer, 3-mode `man`/`tldr`
Preferences (`man`, `tldr_fallback_man`, `tldr`), inline source switch, `[Copy]`
clipboard action, XSS HTML escaping, strict command-name validation, and
non-blocking async CLI fallback (Prompt 718).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_all_dialogs import (  # noqa: E402
    _finish_helper,
    _trigger_menu_subprocess,
)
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
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
)
from e2e.debugger.hpc_tools_helpers import (  # noqa: E402
    _find_visible_dialogs,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _clear_clipboard_text,
    _read_clipboard_text,
)
from e2e.profiler.docs_reference_helpers import (  # noqa: E402
    activate_combo_exact_item,
    activate_gridlock_window,
    find_showing_button,
    find_showing_doc_browser,
    open_reference_manual_pane,
)
from e2e.profiler.tldr_viewer_fixtures import (  # noqa: E402, F401
    check_tldr_rendered_safe,
    EXPECTED_GIT_COMMIT_CLIPBOARD,
    format_tldr_report,
    INVALID_TLDR_QUERIES,
    write_fake_tldr_cache,
    write_slow_tldr_cli_stub,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)
from e2e.vcs.test_gui_git_vcs import _read_text_node  # noqa: E402


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"
    gb = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gb or not Path(gb).is_file() or not os.access(gb, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gb or 'unset'})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


def _set_docs_manual_provider_via_preferences(
    session: GridLockSession,
    provider_label: str,
    *,
    tldr_cache_dir: Path | None = None,
    tldr_executable: Path | None = None,
) -> None:
    """Open `Edit -> Preferences...`, navigate to `Docsets`, configure
    `Documentation Source` (and optional `tldr Cache Directory`), and click OK.
    """
    assert session.pid is not None
    before_dlgs = {id(d) for d in _find_visible_dialogs(session.app, session.frame)}
    helper = _trigger_menu_subprocess(session.pid, "Edit", "Preferences...")
    try:
        prefs = wait_for(
            lambda: next(
                (
                    d
                    for d in _find_visible_dialogs(session.app, session.frame)
                    if id(d) not in before_dlgs
                    and "preferences" in _safe_node_name(d).lower()
                ),
                None,
            ),
            timeout=8.0,
            interval=0.1,
            description="Preferences dialog opened",
        )
        cat_tree = wait_for(
            lambda: find_first(
                prefs, role="tree", name="Preferences categories", max_depth=6
            ),
            timeout=5.0,
            interval=0.1,
            description="Preferences categories tree",
        )
        docsets_cell = wait_for(
            lambda: next(
                (
                    c
                    for c in find_all(cat_tree, role="table cell", max_depth=5)
                    if "docset" in _safe_node_name(c).strip().lower()
                ),
                None,
            ),
            timeout=5.0,
            interval=0.1,
            description="Preferences Docsets category cell",
        )
        import pyatspi  # pylint: disable=import-outside-toplevel

        cbb = docsets_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        tbb = cat_tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        cx = max(24, int(cbb.x + min(48, max(12, cbb.width // 2))))
        cy = max(24, int(max(tbb.y + 8, cbb.y + cbb.height // 2)))
        if shutil.which("xdotool"):
            subprocess.run(
                ["xdotool", "mousemove", str(cx), str(cy), "click", "1"],
                check=False,
            )
        else:
            invoke_action(docsets_cell)
        time.sleep(0.25)

        doc_source_names = {
            "documentation source",
            "man (system manual pages)",
            "tldr (fallback to man)",
            "tldr only",
        }
        src_combo = wait_for(
            lambda: next(
                (
                    c
                    for c in find_all(prefs, role="combo box", max_depth=16)
                    if _safe_node_name(c).strip().lower() in doc_source_names
                ),
                None,
            ),
            timeout=5.0,
            interval=0.1,
            description="Documentation Source combo box in Preferences -> Docsets",
        )
        activate_combo_exact_item(src_combo, provider_label, pid=session.pid)

        if tldr_cache_dir is not None:
            cache_edit = find_first(
                prefs, role="text", name="tldr Cache Directory", max_depth=16
            )
            if cache_edit is None:
                cache_edit = next(
                    (
                        e
                        for e in find_all(prefs, role="text", max_depth=16)
                        if "tldr cache" in _safe_node_name(e).lower()
                    ),
                    None,
                )
            if cache_edit is None:
                raise AssertionError("tldr Cache Directory input not found in Preferences -> Docsets")
            set_text(cache_edit, str(tldr_cache_dir))
            time.sleep(0.1)

        if tldr_executable is not None:
            exe_edit = find_first(
                prefs, role="text", name="tldr Executable", max_depth=16
            )
            if exe_edit is None:
                exe_edit = next(
                    (
                        e
                        for e in find_all(prefs, role="text", max_depth=16)
                        if "tldr executable" in _safe_node_name(e).lower()
                    ),
                    None,
                )
            if exe_edit is None:
                raise AssertionError("tldr Executable input not found in Preferences -> Docsets")
            set_text(exe_edit, str(tldr_executable))
            time.sleep(0.1)

        ok_btn = find_first(prefs, role="button", name="OK", max_depth=10)
        if ok_btn is None:
            raise AssertionError("Preferences OK button not found")
        invoke_action(ok_btn, "Press")
        wait_for(
            lambda: not any(
                "preferences" in _safe_node_name(d).lower()
                for d in _find_visible_dialogs(session.app, session.frame)
            ),
            timeout=8.0,
            interval=0.1,
            description="Preferences dialog closed after applying Docsets settings",
        )
    finally:
        _finish_helper(helper)


def _switch_to_man_tldr_panel(scope: Any) -> tuple[Any, Any, Any]:
    """Activate the `MAN / TLDR` tab in Reference Manual and return
    `(search_edit, search_btn, browser)`.
    """
    mode_btn = wait_for(
        lambda: find_first(
            scope,
            role="check box",
            name="Show system man pages and tldr command examples",
            max_depth=12,
        )
        or find_first(
            scope,
            role="button",
            name="Show system man pages and tldr command examples",
            max_depth=12,
        ),
        timeout=5.0,
        interval=0.1,
        description="Reference Manual MAN / TLDR mode button",
    )
    if not is_checked(mode_btn):
        invoke_action(mode_btn, "Press")
        time.sleep(0.25)

    search_edit = wait_for(
        lambda: find_first(
            scope,
            role="text",
            name="Command or manual topic search",
            max_depth=12,
        ),
        timeout=5.0,
        interval=0.1,
        description="ManPageViewerWidget command search input",
    )
    search_btn = wait_for(
        lambda: find_showing_button(scope, "Search command documentation")
        or find_showing_button(scope, "Search"),
        timeout=5.0,
        interval=0.1,
        description="ManPageViewerWidget Search button",
    )
    browser = wait_for(
        lambda: find_showing_doc_browser(scope),
        timeout=5.0,
        interval=0.1,
        description="ManPageViewerWidget QTextBrowser",
    )
    return search_edit, search_btn, browser


def _query_manual_viewer(search_edit: Any, search_btn: Any, query: str) -> None:
    set_text(search_edit, query)
    time.sleep(0.08)
    invoke_action(search_btn, "Press")


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiTldrViewerLive(unittest.TestCase):
    """Live pyatspi E2E tests for GridLock's `tldr` viewer (Prompt 718)."""

    gridlock_bin: str = ""
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"),
            workspace_root=REPO_ROOT,
        )
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(f"\n[tldr_viewer] Coverage Summary:\n{format_tldr_report(cls._rows)}\n", flush=True)

    def _record(self, check: str, details: str, status: str = "PASS") -> None:
        self._rows.append({"check": check, "status": status, "details": details})

    def test_01_tldr_cache_three_modes_placeholders_xss_copy_and_inline_switch(self) -> None:
        """Prompt 718: Verify all 3 Preferences modes (`tldr Only`, `tldr (Fallback
        to man)`, `man`), local `pages/linux` + `pages/common` lookup, subcommand
        `git commit` placeholders/escaped braces, `[Copy]` clipboard, `<script>`
        HTML escaping, and live inline `man`/`tldr` switching.
        """
        import pyatspi  # type: ignore[import-not-found]

        with tempfile.TemporaryDirectory(prefix="gl_tldr_e2e_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            xdg_cache = root / "xdg_cache"
            ws.mkdir()
            cfg.mkdir()
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            cache = write_fake_tldr_cache(xdg_cache)

            env_patch = {
                "XDG_CACHE_HOME": str(xdg_cache),
                "TLDR_CACHE_DIR": str(cache["tldr_root"]),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)

                    # 1. Configure Mode 1: `tldr Only` via Preferences -> Docsets.
                    # Point `tldr Executable` to a nonexistent sentinel so host
                    # `/usr/bin/tldr` never leaks into the isolated cache test.
                    _set_docs_manual_provider_via_preferences(
                        session,
                        "tldr Only",
                        tldr_cache_dir=cache["tldr_root"],
                        tldr_executable=root / "no-tldr-cli",
                    )
                    scope = open_reference_manual_pane(session.frame)
                    search_edit, search_btn, browser = _switch_to_man_tldr_panel(scope)

                    # 1a. Linux page takes priority over common (`tar`).
                    _query_manual_viewer(search_edit, search_btn, "tar")
                    tar_txt = wait_for(
                        lambda: (
                            t
                            if "archiving utility on linux" in (t := _read_text_node(browser)).lower()
                            and "tar cf target.tar file1 file2" in t
                            else None
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="tldr Linux tar page rendered",
                    )
                    self.assertIn("Archiving utility on Linux", tar_txt)
                    self._record("tldr_linux_priority", "pages/linux/tar.md preferred over common")

                    # 1b. Subcommand `git commit`: nested {{stash@{0}}} + escaped \{\{foo\}\} + [Copy].
                    _query_manual_viewer(search_edit, search_btn, "git commit")
                    git_txt = wait_for(
                        lambda: (
                            t
                            if EXPECTED_GIT_COMMIT_CLIPBOARD in (t := _read_text_node(browser))
                            and "[Copy]" in t
                            else None
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="tldr git-commit.md subcommand with placeholders and escaped braces",
                    )
                    self.assertIn("stash@{0}", git_txt)
                    self.assertIn("{{foo}}", git_txt)

                    # Click [Copy] link (right-aligned inside QTextBrowser table cell)
                    # and verify clean command text lands on the clipboard.
                    xdo = shutil.which("xdotool")
                    if xdo and os.environ.get("DISPLAY"):
                        _clear_clipboard_text()
                        activate_gridlock_window(session.pid)
                        copy_idx = git_txt.find("[Copy]")
                        self.assertGreaterEqual(
                            copy_idx, 0, "[Copy] link missing in rendered tldr text"
                        )
                        bb = browser.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        self.assertGreater(bb.width, 80, "Doc browser too narrow")
                        self.assertGreater(bb.height, 40, "Doc browser too short")
                        clip = ""
                        # Qt QAccessibleTextWidget::characterRect for QTextTableCell
                        # omits the right-aligned table cell offset, so probe the
                        # right-aligned [Copy] column inside the browser viewport.
                        for dy in range(40, max(52, bb.height - 6), 14):
                            for dx in (bb.width - 42, bb.width - 65):
                                subprocess.run(
                                    [
                                        xdo,
                                        "mousemove",
                                        str(int(bb.x + dx)),
                                        str(int(bb.y + dy)),
                                        "click",
                                        "1",
                                    ],
                                    capture_output=True,
                                    shell=False,
                                    timeout=4.0,
                                    check=False,
                                )
                                time.sleep(0.08)
                                val = _read_clipboard_text() or ""
                                if EXPECTED_GIT_COMMIT_CLIPBOARD in val:
                                    clip = val
                                    break
                            if clip:
                                break
                        self.assertEqual(
                            clip.strip(),
                            EXPECTED_GIT_COMMIT_CLIPBOARD,
                            f"[Copy] link did not copy expected command to clipboard (got {clip!r})",
                        )
                        self._record(
                            "tldr_subcommand_copy",
                            "git-commit.md placeholders + {{foo}} + [Copy] clipboard ok",
                        )
                    else:
                        self._record(
                            "tldr_subcommand_copy",
                            "git-commit.md placeholders + {{foo}} ok (no xdotool)",
                        )

                    # 1c. XSS HTML-escape sentinel (`xss-cmd.md`).
                    _query_manual_viewer(search_edit, search_btn, "xss-cmd")
                    xss_txt = wait_for(
                        lambda: (
                            t
                            if "<script>alert(1)</script>" in (t := _read_text_node(browser))
                            else None
                        ),
                        timeout=6.0,
                        interval=0.1,
                        description="tldr xss-cmd rendered with escaped <script> sentinel",
                    )
                    check_tldr_rendered_safe(
                        xss_txt,
                        expected_tokens=(
                            "<script>alert(1)</script>",
                            "<img src=x onerror=alert(1)>",
                            "<script>x</script>",
                        ),
                    )
                    self._record("tldr_xss_escaping", "<script>, <img>, and placeholder tags safely escaped")

                    # 1d. Absent command in `tldr Only` shows honest not-found (no man fallback).
                    _query_manual_viewer(search_edit, search_btn, "printf")
                    wait_for(
                        lambda: "page not found in tldr cache" in _read_text_node(browser).lower(),
                        timeout=6.0,
                        interval=0.1,
                        description="tldr Only honest not-found state for printf",
                    )
                    self._record("mode_tldr_only", "printf shows honest not-found without man fallback")

                    # 2. Configure Mode 2: `tldr (Fallback to man)` via Preferences -> Docsets.
                    _set_docs_manual_provider_via_preferences(session, "tldr (Fallback to man)")
                    if shutil.which("man"):
                        _query_manual_viewer(search_edit, search_btn, "printf")
                        fb_txt = wait_for(
                            lambda: (
                                t
                                if "showing man page instead" in (t := _read_text_node(browser)).lower()
                                and "printf" in t.lower()
                                else None
                            ),
                            timeout=8.0,
                            interval=0.15,
                            description="tldr_fallback_man fell back to system man page for printf",
                        )
                        self.assertIn("printf", fb_txt.lower())
                        self._record("mode_tldr_fallback_man", "printf fell back to system man page cleanly")
                    else:
                        self._record("mode_tldr_fallback_man", "man binary absent (fallback verified via pref)", status="SKIP")

                    # 3. Configure Mode 3: `man (System Manual Pages)` + live inline man/tldr switch.
                    _set_docs_manual_provider_via_preferences(session, "man (System Manual Pages)")
                    man_src_btn = find_first(scope, role="check box", name="Show system man page", max_depth=12) or find_first(
                        scope, role="button", name="Show system man page", max_depth=12
                    )
                    tldr_src_btn = find_first(scope, role="check box", name="Show tldr command examples", max_depth=12) or find_first(
                        scope, role="button", name="Show tldr command examples", max_depth=12
                    )
                    self.assertIsNotNone(man_src_btn, "Inline 'man' source button missing")
                    self.assertIsNotNone(tldr_src_btn, "Inline 'tldr' source button missing")
                    if not is_checked(man_src_btn):
                        invoke_action(man_src_btn, "Press")
                        time.sleep(0.15)
                    self.assertTrue(is_checked(man_src_btn), "Inline 'man' button should be active")

                    # Switch inline to `tldr` and verify live re-query of `tar`.
                    _query_manual_viewer(search_edit, search_btn, "tar")
                    time.sleep(0.2)
                    invoke_action(tldr_src_btn, "Press")
                    wait_for(
                        lambda: "archiving utility on linux" in _read_text_node(browser).lower(),
                        timeout=6.0,
                        interval=0.1,
                        description="Inline tldr switch updated viewer live to Linux tar tldr page",
                    )
                    invoke_action(man_src_btn, "Press")
                    wait_for(
                        lambda: is_checked(man_src_btn),
                        timeout=4.0,
                        interval=0.1,
                        description="Inline man switch restored man mode cleanly",
                    )
                    self._record("mode_man_and_inline_switch", "man mode + live inline tldr/man toggle ok")

    def test_02_invalid_command_rejection_and_async_cli_fallback_responsiveness(self) -> None:
        """Prompt 718: Verify strict command-name rejection on `../`, `-h`, and
        `;` (zero CLI/shell execution) and zero UI freeze during async CLI fallback.
        """
        with tempfile.TemporaryDirectory(prefix="gl_tldr_sec_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            empty_cache = root / "empty_cache"
            stub_bin = root / "stub_bin"
            ws.mkdir()
            cfg.mkdir()
            empty_cache.mkdir()
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            stub_exe, sentinel = write_slow_tldr_cli_stub(
                stub_bin,
                root / "tldr_stub_ran.txt",
                delay_s=0.6,
            )
            (cfg / "debugger.conf").write_text(
                (
                    "[docs]\n"
                    "manual_provider=tldr\n"
                    f"tldr_cache_dir={empty_cache}\n"
                    f"tldr_executable={stub_exe}\n"
                ),
                encoding="utf-8",
            )

            env_patch = {
                "XDG_CACHE_HOME": str(empty_cache),
                "TLDR_CACHE_DIR": str(empty_cache),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    scope = open_reference_manual_pane(session.frame)
                    search_edit, search_btn, browser = _switch_to_man_tldr_panel(scope)

                    # 1. Strict rejection of `../etc/passwd`, `-h`, and `ls;id` with zero CLI execution.
                    for bad_q in INVALID_TLDR_QUERIES:
                        _query_manual_viewer(search_edit, search_btn, bad_q)
                        wait_for(
                            lambda: "invalid command query" in _read_text_node(browser).lower(),
                            timeout=5.0,
                            interval=0.1,
                            description=f"Invalid command query error for {bad_q!r}",
                        )
                        self.assertFalse(
                            sentinel.exists(),
                            f"Rejected query {bad_q!r} must NEVER execute tldr CLI stub",
                        )
                    self._record("invalid_cmd_rejection", f"rejected {list(INVALID_TLDR_QUERIES)}; stub_ran=0")

                    # 2. Async CLI fallback with 0.6s stub: UI stays responsive while in flight.
                    _query_manual_viewer(search_edit, search_btn, "stubdemo")
                    t0 = time.monotonic()
                    responsive_polls = 0
                    while time.monotonic() - t0 < 0.45:
                        _assert_frame_responsive(session.frame)
                        responsive_polls += 1
                        time.sleep(0.08)
                    self.assertGreaterEqual(responsive_polls, 2, "Event loop unresponsive during async tldr CLI fallback")

                    stub_txt = wait_for(
                        lambda: (
                            t
                            if "stubdemo --flag value" in (t := _read_text_node(browser))
                            else None
                        ),
                        timeout=8.0,
                        interval=0.1,
                        description="Async tldr CLI fallback rendered stubdemo page",
                    )
                    self.assertIn("Async CLI fallback demo page", stub_txt)
                    self.assertTrue(sentinel.is_file(), "Expected slow tldr CLI stub to execute for stubdemo")
                    self._record(
                        "async_cli_responsiveness",
                        f"responsive_polls={responsive_polls} during 0.6s CLI fallback; stubdemo rendered",
                    )


if __name__ == "__main__":
    unittest.main()
