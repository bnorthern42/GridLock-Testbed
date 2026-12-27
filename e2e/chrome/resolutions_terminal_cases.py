"""Live Terminal E2E test mixin for e2e/chrome/test_gui_resolutions_and_ocr.py.

Exercises both fallback (``HAVE_QTERMWIDGET6=0``) and ``QTermWidget6``
(``HAVE_QTERMWIDGET6=1``) terminal backends:
  1. Interactive echo I/O with unique-token cropped OCR (never matching window
     title chrome), ``Ctrl+C`` interrupt, window resize / ``SIGWINCH`` reflow,
     and shell exit/respawn.
  2. Multi-tab creation, rename, and close (``TerminalSessionContainer``),
     ``Ctrl+Shift+C`` / ``Ctrl+Shift+V`` clipboard round-trip, and
     ``TerminalThemeBridge`` ``.colorscheme`` output under isolated
     ``$XDG_CACHE_HOME/gridlock/terminal_themes/``.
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

from e2e.chrome.resolutions_ocr_helpers import (  # noqa: E402
    _capture_window_screenshot,
    _find_x11_window_id,
    _resize_x11_window,
    _run_tesseract_ocr,
    _select_bottom_tab_with_category,
    detect_capture_and_ocr_tools,
)
from e2e.chrome.terminal_io_helpers import (  # noqa: E402
    _find_terminal_container_and_surface,
    _list_child_shell_pids,
    _probe_terminal_state,
    clear_x11_clipboard,
    crop_png_to_surface,
    DEFAULT_TERMINAL_LOAD_TIMEOUT,
    detect_terminal_backend,
    focus_terminal_surface,
    list_terminal_tab_nodes,
    open_context_menu_and_send_keys,
    parse_stty_size,
    read_x11_clipboard,
    send_terminal_line,
    verify_shell_exit_and_respawn,
    verify_terminal_colorscheme_file,
    verify_terminal_echo_ocr,
    verify_terminal_resize_reflow,
    wait_for_terminal_loaded,
    write_x11_clipboard,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    GridLockSession,
    invoke_action,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)

UNIQUE_ECHO_OCR_TOKEN = "PTYTOK9472"
CLIP_COPY_TOKEN = "CLIPCOPY8254"
CLIP_PASTE_TOKEN = "CLIPPASTE7391"


class ResolutionsTerminalCasesMixin:
    """Live Terminal test cases mixed into TestGuiResolutionsAndOcrLive."""

    def test_terminal_interactive_io_sigwinch_and_respawn(self) -> None:
        """Verify live Terminal echo I/O (with unique-token OCR), Ctrl+C
        interrupt, resize/SIGWINCH reflow, and shell exit/respawn.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool not installed; required for interactive Terminal keyboard input")

        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        backend = detect_terminal_backend(gridlock_bin)
        if os.environ.get("GRIDLOCK_REQUIRE_QTERMWIDGET6") == "1":
            self.assertEqual(
                backend,
                "qtermwidget6",
                f"GRIDLOCK_REQUIRE_QTERMWIDGET6=1 but {gridlock_bin} uses backend={backend}",
            )
        tools = detect_capture_and_ocr_tools()

        with tempfile.TemporaryDirectory(prefix="gridlock-term-io-") as tmp:
            root = Path(tmp).resolve()
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            xdg_cache = root / "xdg_cache"
            for d in (cfg_dir, ws_dir, xdg_cache):
                d.mkdir(parents=True, exist_ok=True)

            env_patch = {
                "QT_QPA_PLATFORM": "xcb",
                "XDG_CACHE_HOME": str(xdg_cache),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    wid = wait_for(
                        lambda: _find_x11_window_id(session.pid),
                        timeout=6.0,
                        interval=0.1,
                        description="X11 window ID for Terminal interactive test",
                    )
                    _resize_x11_window(wid, 1280, 720)
                    time.sleep(0.25)

                    _select_bottom_tab_with_category(session.frame, "Terminal", "Terminal")
                    term_load = wait_for_terminal_loaded(
                        session.frame,
                        pid=session.pid,
                        timeout=DEFAULT_TERMINAL_LOAD_TIMEOUT,
                        interval=0.2,
                        backend=backend,
                    )
                    self.assertTrue(
                        term_load["loaded"],
                        f"Terminal failed to load (backend={backend}): {term_load['reason']}",
                    )

                    surf = focus_terminal_surface(session.frame, wid, backend=backend, pyatspi=pyatspi)

                    # 1. Echo command I/O verification with unique non-chrome token.
                    echo_file = ws_dir / "echo_ok.txt"
                    send_terminal_line(f"echo {UNIQUE_ECHO_OCR_TOKEN} | tee {echo_file}")
                    wait_for(
                        lambda: echo_file.is_file()
                        and UNIQUE_ECHO_OCR_TOKEN in echo_file.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.1,
                        description=f"{UNIQUE_ECHO_OCR_TOKEN} echoed by embedded Terminal",
                    )
                    if backend == "fallback":
                        wait_for(
                            lambda: UNIQUE_ECHO_OCR_TOKEN
                            in _probe_terminal_state(session.frame, backend=backend)["text"],
                            timeout=4.0,
                            interval=0.1,
                            description=f"{UNIQUE_ECHO_OCR_TOKEN} visible in fallback Terminal view",
                        )
                    elif tools.get("ocr_bin"):
                        art_dir = REPO_ROOT / "qa_results" / "artifacts" / "resolutions"
                        art_dir.mkdir(parents=True, exist_ok=True)
                        term_png = art_dir / "terminal_echo_qterm.png"
                        crop_png = art_dir / "terminal_echo_qterm_crop.png"
                        cap_ok, _ = _capture_window_screenshot(term_png, wid=wid, tools=tools)
                        self.assertTrue(cap_ok, "Failed to capture QTermWidget6 screenshot for OCR")
                        ocr_target = crop_png_to_surface(
                            term_png, crop_png, session.frame, surf, pyatspi
                        )
                        t_ok, ocr_out = _run_tesseract_ocr(ocr_target, str(tools["ocr_bin"]))
                        self.assertTrue(t_ok, f"Tesseract OCR failed on {ocr_target}: {ocr_out}")
                        tok_ok, tok_msg = verify_terminal_echo_ocr(ocr_out, UNIQUE_ECHO_OCR_TOKEN)
                        self.assertTrue(tok_ok, tok_msg)

                    # 2. Ctrl+C signal handling verification.
                    after_int_file = ws_dir / "after_ctrlc.txt"
                    if backend == "qtermwidget6":
                        send_terminal_line("sleep 30")
                        time.sleep(0.3)
                        subprocess.run(
                            ["xdotool", "key", "ctrl+c"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.35)
                        send_terminal_line(f"echo AFTER_CTRLC_OK > {after_int_file}")
                        wait_for(
                            lambda: after_int_file.is_file()
                            and "AFTER_CTRLC_OK" in after_int_file.read_text(encoding="utf-8"),
                            timeout=6.0,
                            interval=0.1,
                            description="QTermWidget6 shell responsive after Ctrl+C interrupted sleep",
                        )
                    else:
                        sigint_file = ws_dir / "sigint_hit.txt"
                        send_terminal_line(f"trap 'echo SIGINT_HIT > {sigint_file}' INT")
                        time.sleep(0.25)
                        subprocess.run(
                            ["xdotool", "key", "ctrl+c"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.35)
                        send_terminal_line(f"echo AFTER_CTRLC_OK > {after_int_file}")
                        wait_for(
                            lambda: sigint_file.is_file()
                            and "SIGINT_HIT" in sigint_file.read_text(encoding="utf-8")
                            and after_int_file.is_file()
                            and "AFTER_CTRLC_OK" in after_int_file.read_text(encoding="utf-8"),
                            timeout=6.0,
                            interval=0.1,
                            description="fallback Terminal SIGINT delivery and post-Ctrl+C command",
                        )

                    # 3. Window resize & SIGWINCH reflow verification.
                    stty_before_file = ws_dir / "stty_before.txt"
                    stty_after_file = ws_dir / "stty_after.txt"
                    ext_before_raw = surf.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    extents_before = (int(ext_before_raw.width), int(ext_before_raw.height))
                    send_terminal_line(f"stty size > {stty_before_file} 2>&1 || true")
                    wait_for(
                        lambda: stty_before_file.is_file() and stty_before_file.stat().st_size > 0,
                        timeout=5.0,
                        interval=0.1,
                        description="stty size recorded before resize",
                    )

                    _resize_x11_window(wid, 1800, 960)
                    time.sleep(0.4)
                    ext_after_raw = surf.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    extents_after = (int(ext_after_raw.width), int(ext_after_raw.height))
                    send_terminal_line(f"stty size > {stty_after_file} 2>&1 || true")
                    wait_for(
                        lambda: stty_after_file.is_file() and stty_after_file.stat().st_size > 0,
                        timeout=5.0,
                        interval=0.1,
                        description="stty size recorded after resize",
                    )
                    size_before = parse_stty_size(stty_before_file.read_text(encoding="utf-8"))
                    size_after = parse_stty_size(stty_after_file.read_text(encoding="utf-8"))
                    reflow_ok, reflow_msg = verify_terminal_resize_reflow(
                        backend=backend,
                        size_before=size_before,
                        size_after=size_after,
                        extents_before=extents_before,
                        extents_after=extents_after,
                    )
                    self.assertTrue(reflow_ok, reflow_msg)

                    # 4. Shell exit and respawn verification.
                    pids_before = [p for p, _ in _list_child_shell_pids(session.pid)]
                    self.assertTrue(pids_before, f"Expected active child shell under PID {session.pid}")
                    send_terminal_line("exit")
                    wait_for(
                        lambda: not (set(pids_before) & {p for p, _ in _list_child_shell_pids(session.pid)}),
                        timeout=6.0,
                        interval=0.1,
                        description="original Terminal child shell exited",
                    )
                    pids_after_exit = [p for p, _ in _list_child_shell_pids(session.pid)]

                    subprocess.run(
                        ["xdotool", "key", "Return"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.6)
                    pids_after_respawn = [p for p, _ in _list_child_shell_pids(session.pid)]
                    if not (set(pids_after_respawn) - set(pids_before)):
                        new_tab_btn = find_first(
                            session.frame, role="button", name="New Terminal Tab", max_depth=12
                        )
                        if new_tab_btn is not None:
                            invoke_action(new_tab_btn, "Press")
                            wait_for(
                                lambda: bool(
                                    {p for p, _ in _list_child_shell_pids(session.pid)}
                                    - set(pids_before)
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description="new Terminal shell spawned via New Terminal Tab",
                            )
                            pids_after_respawn = [p for p, _ in _list_child_shell_pids(session.pid)]

                    respawn_ok, respawn_msg = verify_shell_exit_and_respawn(
                        pids_before, pids_after_exit, pids_after_respawn
                    )
                    self.assertTrue(respawn_ok, respawn_msg)

                    focus_terminal_surface(session.frame, wid, backend=backend, pyatspi=pyatspi)
                    respawn_file = ws_dir / "respawn_ok.txt"
                    send_terminal_line(f"echo GRIDLOCK_RESPAWN_OK > {respawn_file}")
                    wait_for(
                        lambda: respawn_file.is_file()
                        and "GRIDLOCK_RESPAWN_OK" in respawn_file.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.1,
                        description="respawned Terminal shell executed echo command",
                    )

                    print(
                        f"\n[term_io] backend={backend} token={UNIQUE_ECHO_OCR_TOKEN} ctrl_c=OK "
                        f"resize={extents_before}->{extents_after} stty={size_before}->{size_after} "
                        f"shell_pids={pids_before}->exit->{pids_after_respawn}\n",
                        flush=True,
                    )

    def test_terminal_tabs_clipboard_and_theme_bridge(self) -> None:
        """Verify Terminal multi-tab create/rename/close, Ctrl+Shift+C/V
        clipboard round-trip, and TerminalThemeBridge .colorscheme generation
        under isolated $XDG_CACHE_HOME/gridlock/terminal_themes/.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool not installed; required for Terminal tab/clipboard checks")
        if not (shutil.which("xsel") or shutil.which("xclip")):
            self.skipTest("xsel or xclip is required for X11 clipboard round-trip verification")

        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        backend = detect_terminal_backend(gridlock_bin)
        if os.environ.get("GRIDLOCK_REQUIRE_QTERMWIDGET6") == "1":
            self.assertEqual(
                backend,
                "qtermwidget6",
                f"GRIDLOCK_REQUIRE_QTERMWIDGET6=1 but {gridlock_bin} uses backend={backend}",
            )

        with tempfile.TemporaryDirectory(prefix="gridlock-term-tabs-") as tmp:
            root = Path(tmp).resolve()
            ws_dir = root / "ws"
            xdg_cfg = root / "xdg_cfg"
            xdg_cache = root / "xdg_cache"
            xdg_state = root / "xdg_state"
            for d in (ws_dir, xdg_cfg, xdg_cache, xdg_state):
                d.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            # Use isolated XDG_CONFIG_HOME / XDG_CACHE_HOME / XDG_STATE_HOME
            # (without --config-dir) so ConfigManager::cacheDirectory() maps
            # directly to $XDG_CACHE_HOME/gridlock/ while never touching ~/.config.
            env_patch = {
                "QT_QPA_PLATFORM": "xcb",
                "XDG_CONFIG_HOME": str(xdg_cfg),
                "XDG_CACHE_HOME": str(xdg_cache),
                "XDG_STATE_HOME": str(xdg_state),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    wid = wait_for(
                        lambda: _find_x11_window_id(session.pid),
                        timeout=6.0,
                        interval=0.1,
                        description="X11 window ID for Terminal tabs/clipboard test",
                    )
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.25)

                    _select_bottom_tab_with_category(session.frame, "Terminal", "Terminal")
                    term_load = wait_for_terminal_loaded(
                        session.frame,
                        pid=session.pid,
                        timeout=DEFAULT_TERMINAL_LOAD_TIMEOUT,
                        interval=0.2,
                        backend=backend,
                    )
                    self.assertTrue(
                        term_load["loaded"],
                        f"Terminal failed to load (backend={backend}): {term_load['reason']}",
                    )

                    container, _ = _find_terminal_container_and_surface(
                        session.frame, backend=backend
                    )
                    self.assertIsNotNone(container, "TerminalSessionContainer not found")

                    # 1. Multi-tab create -> rename -> close.
                    initial_tabs = [_safe_node_name(t) for t in list_terminal_tab_nodes(container)]
                    self.assertIn("Terminal 1", initial_tabs)

                    new_tab_btn = find_first(
                        container, role="button", name="New Terminal Tab", max_depth=6
                    )
                    self.assertIsNotNone(new_tab_btn, "New Terminal Tab '+' button missing")
                    invoke_action(new_tab_btn, "Press")

                    wait_for(
                        lambda: any(
                            _safe_node_name(t) == "Terminal 2"
                            for t in list_terminal_tab_nodes(container)
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="'Terminal 2' tab created",
                    )

                    tab2 = next(
                        t
                        for t in list_terminal_tab_nodes(container)
                        if _safe_node_name(t) == "Terminal 2"
                    )
                    # Tab menu: New Tab (1), Rename Tab... (2), Close Tab (3).
                    open_context_menu_and_send_keys(
                        session.pid,
                        session.frame,
                        wid,
                        tab2,
                        ["Down", "Down", "Return"],
                        "terminal tab context menu (Rename Tab...)",
                        pyatspi,
                    )
                    rename_dlg = wait_for(
                        lambda: find_first(
                            session.app, role="dialog", name="Rename Terminal Tab", max_depth=3
                        ),
                        timeout=4.0,
                        interval=0.08,
                        description="'Rename Terminal Tab' QInputDialog",
                    )
                    rename_edit = find_first(rename_dlg, role="text", max_depth=6)
                    ok_btn = find_first(rename_dlg, role="button", name="OK", max_depth=6)
                    self.assertIsNotNone(rename_edit, "Rename Terminal Tab input missing")
                    self.assertIsNotNone(ok_btn, "Rename Terminal Tab OK button missing")
                    set_text(rename_edit, "BuildShell")
                    invoke_action(ok_btn, "Press")

                    wait_for(
                        lambda: any(
                            _safe_node_name(t) == "BuildShell"
                            for t in list_terminal_tab_nodes(container)
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Terminal tab renamed to 'BuildShell'",
                    )

                    renamed_tab = next(
                        t
                        for t in list_terminal_tab_nodes(container)
                        if _safe_node_name(t) == "BuildShell"
                    )
                    open_context_menu_and_send_keys(
                        session.pid,
                        session.frame,
                        wid,
                        renamed_tab,
                        ["Down", "Down", "Down", "Return"],
                        "terminal tab context menu (Close Tab)",
                        pyatspi,
                    )
                    wait_for(
                        lambda: all(
                            _safe_node_name(t) != "BuildShell"
                            for t in list_terminal_tab_nodes(container)
                        )
                        and len(list_terminal_tab_nodes(container)) == 1,
                        timeout=5.0,
                        interval=0.1,
                        description="'BuildShell' tab closed cleanly",
                    )

                    # 2. Ctrl+Shift+C / Ctrl+Shift+V clipboard round-trip.
                    surf = focus_terminal_surface(session.frame, wid, backend=backend, pyatspi=pyatspi)
                    copy_sentinel = ws_dir / "clip_copy_ready.txt"
                    send_terminal_line(f"echo {CLIP_COPY_TOKEN} | tee {copy_sentinel}")
                    wait_for(
                        lambda: copy_sentinel.is_file()
                        and CLIP_COPY_TOKEN in copy_sentinel.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.1,
                        description=f"{CLIP_COPY_TOKEN} printed in terminal",
                    )
                    time.sleep(0.25)

                    clear_x11_clipboard()
                    # Surface menu ends with Select All, separator, Clear Terminal;
                    # Up x 2 always lands on Select All regardless of Copy/Paste state.
                    open_context_menu_and_send_keys(
                        session.pid,
                        session.frame,
                        wid,
                        surf,
                        ["Up", "Up", "Return"],
                        "terminal surface context menu (Select All)",
                        pyatspi,
                    )
                    subprocess.run(
                        ["xdotool", "key", "--clearmodifiers", "ctrl+shift+c"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    copied = wait_for(
                        lambda: txt if CLIP_COPY_TOKEN in (txt := read_x11_clipboard()) else None,
                        timeout=5.0,
                        interval=0.1,
                        description=f"Ctrl+Shift+C copied {CLIP_COPY_TOKEN} to clipboard",
                    )
                    self.assertIn(CLIP_COPY_TOKEN, copied)

                    paste_sentinel = ws_dir / "clip_paste_ok.txt"
                    paste_cmd = f"echo {CLIP_PASTE_TOKEN} > {paste_sentinel}"
                    self.assertTrue(
                        write_x11_clipboard(paste_cmd),
                        "Failed to populate X11 clipboard for Ctrl+Shift+V test",
                    )
                    focus_terminal_surface(session.frame, wid, backend=backend, pyatspi=pyatspi)
                    subprocess.run(
                        ["xdotool", "key", "--clearmodifiers", "ctrl+shift+v"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.2)
                    subprocess.run(
                        ["xdotool", "key", "Return"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    wait_for(
                        lambda: paste_sentinel.is_file()
                        and CLIP_PASTE_TOKEN in paste_sentinel.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.1,
                        description=f"Ctrl+Shift+V pasted and executed {CLIP_PASTE_TOKEN}",
                    )

                    # 3. TerminalThemeBridge .colorscheme under $XDG_CACHE_HOME/gridlock/terminal_themes/.
                    scheme_dir = xdg_cache / "gridlock" / "terminal_themes"
                    scheme_note = "fallback backend (QTermWidget6 .colorscheme skipped)"
                    if backend == "qtermwidget6":
                        schemes = wait_for(
                            lambda: sorted(scheme_dir.glob("GridLock_*.colorscheme"))
                            if scheme_dir.is_dir()
                            else [],
                            timeout=5.0,
                            interval=0.1,
                            description=f".colorscheme generated under {scheme_dir}",
                        )
                        checked = verify_terminal_colorscheme_file(schemes[0])
                        scheme_note = f"{checked['name']} ({checked['size']}B)"

                    print(
                        f"\n[term_tabs] backend={backend} tabs=create+rename+close(OK) "
                        f"clipboard=Ctrl+Shift+C/V(OK) theme_bridge={scheme_note}\n",
                        flush=True,
                    )
