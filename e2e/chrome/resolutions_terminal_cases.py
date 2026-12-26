"""Additional live test case mixin for e2e/chrome/test_gui_resolutions_and_ocr.py."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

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
    DEFAULT_TERMINAL_LOAD_TIMEOUT,
    detect_terminal_backend,
    parse_stty_size,
    verify_shell_exit_and_respawn,
    verify_terminal_resize_reflow,
    wait_for_terminal_loaded,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    GridLockSession,
    invoke_action,
    wait_for,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


class ResolutionsTerminalCasesMixin:
    """Additional live test cases mixed into TestGuiResolutionsAndOcrLive."""

    def test_terminal_interactive_io_sigwinch_and_respawn(self) -> None:
        """Verify live Terminal echo I/O, Ctrl+C interrupt, resize/SIGWINCH
        reflow, and shell exit/respawn.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool not installed; required for interactive Terminal keyboard input")

        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        backend = detect_terminal_backend(gridlock_bin)
        tools = detect_capture_and_ocr_tools()

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-term-io-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                ws_dir = Path(tmp) / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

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

                    def _focus_terminal_surface() -> Any:
                        _, surf = _find_terminal_container_and_surface(session.frame, backend=backend)
                        self.assertIsNotNone(surf, f"Terminal surface node missing (backend={backend})")
                        fext = session.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        sext = surf.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                        rx = int((sext.x - fext.x) + max(16, sext.width // 2))
                        ry = int((sext.y - fext.y) + max(16, sext.height // 2))
                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", wid],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.08)
                        subprocess.run(
                            ["xdotool", "mousemove", "--window", wid, str(max(8, rx)), str(max(8, ry))],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.05)
                        subprocess.run(
                            ["xdotool", "click", "1"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        if backend == "fallback":
                            subprocess.run(
                                ["xdotool", "key", "ctrl+End"],
                                capture_output=True,
                                timeout=4.0,
                                shell=False,
                                check=False,
                            )
                        time.sleep(0.12)
                        return surf

                    def _send_line(cmd_text: str) -> None:
                        subprocess.run(
                            ["xdotool", "type", "--clearmodifiers", "--delay", "10", cmd_text],
                            capture_output=True,
                            timeout=8.0,
                            shell=False,
                            check=False,
                        )
                        subprocess.run(
                            ["xdotool", "key", "Return"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )

                    surf = _focus_terminal_surface()

                    # 1. Echo command I/O verification
                    echo_file = ws_dir / "echo_ok.txt"
                    _send_line(f"echo GRIDLOCK_TERM_OK | tee {echo_file}")
                    wait_for(
                        lambda: echo_file.is_file() and "GRIDLOCK_TERM_OK" in echo_file.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.1,
                        description="GRIDLOCK_TERM_OK echoed by embedded Terminal",
                    )
                    if backend == "fallback":
                        wait_for(
                            lambda: "GRIDLOCK_TERM_OK" in _probe_terminal_state(session.frame, backend=backend)["text"],
                            timeout=4.0,
                            interval=0.1,
                            description="GRIDLOCK_TERM_OK visible in fallback Terminal view",
                        )
                    elif tools.get("ocr_bin"):
                        term_png = REPO_ROOT / "qa_results" / "artifacts" / "resolutions" / "terminal_echo_qterm.png"
                        cap_ok, _ = _capture_window_screenshot(term_png, wid=wid, tools=tools)
                        if cap_ok:
                            t_ok, ocr_out = _run_tesseract_ocr(term_png, str(tools["ocr_bin"]))
                            if t_ok:
                                self.assertIn(
                                    "gridlock",
                                    ocr_out.lower(),
                                    f"Expected GRIDLOCK_TERM_OK rendered in QTermWidget6 OCR: {ocr_out[:300]!r}",
                                )

                    # 2. Ctrl+C signal handling verification
                    after_int_file = ws_dir / "after_ctrlc.txt"
                    if backend == "qtermwidget6":
                        _send_line("sleep 30")
                        time.sleep(0.3)
                        subprocess.run(
                            ["xdotool", "key", "ctrl+c"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.35)
                        _send_line(f"echo AFTER_CTRLC_OK > {after_int_file}")
                        wait_for(
                            lambda: after_int_file.is_file()
                            and "AFTER_CTRLC_OK" in after_int_file.read_text(encoding="utf-8"),
                            timeout=6.0,
                            interval=0.1,
                            description="QTermWidget6 shell responsive after Ctrl+C interrupted sleep 30",
                        )
                    else:
                        sigint_file = ws_dir / "sigint_hit.txt"
                        _send_line(f"trap 'echo SIGINT_HIT > {sigint_file}' INT")
                        time.sleep(0.25)
                        subprocess.run(
                            ["xdotool", "key", "ctrl+c"],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.35)
                        _send_line(f"echo AFTER_CTRLC_OK > {after_int_file}")
                        wait_for(
                            lambda: sigint_file.is_file()
                            and "SIGINT_HIT" in sigint_file.read_text(encoding="utf-8")
                            and after_int_file.is_file()
                            and "AFTER_CTRLC_OK" in after_int_file.read_text(encoding="utf-8"),
                            timeout=6.0,
                            interval=0.1,
                            description="fallback Terminal SIGINT trap delivery and post-Ctrl+C command",
                        )

                    # 3. Window resize & SIGWINCH reflow verification
                    stty_before_file = ws_dir / "stty_before.txt"
                    stty_after_file = ws_dir / "stty_after.txt"
                    ext_before_raw = surf.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    extents_before = (int(ext_before_raw.width), int(ext_before_raw.height))
                    _send_line(f"stty size > {stty_before_file} 2>&1 || true")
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
                    _send_line(f"stty size > {stty_after_file} 2>&1 || true")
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

                    # 4. Shell exit and respawn verification
                    pids_before = [p for p, _ in _list_child_shell_pids(session.pid)]
                    self.assertTrue(pids_before, f"Expected active child shell under PID {session.pid}")
                    _send_line("exit")
                    wait_for(
                        lambda: not (set(pids_before) & {p for p, _ in _list_child_shell_pids(session.pid)}),
                        timeout=6.0,
                        interval=0.1,
                        description="original Terminal child shell exited",
                    )
                    pids_after_exit = [p for p, _ in _list_child_shell_pids(session.pid)]

                    # Trigger respawn: Enter respawns fallback shell;
                    # QTermWidget6 spawns fresh shell on '+' tab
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
                        new_tab_btn = find_first(session.frame, role="button", name="New Terminal Tab", max_depth=12)
                        if new_tab_btn is not None:
                            invoke_action(new_tab_btn, "Press")
                            wait_for(
                                lambda: bool({p for p, _ in _list_child_shell_pids(session.pid)} - set(pids_before)),
                                timeout=6.0,
                                interval=0.1,
                                description="new Terminal shell spawned via New Terminal Tab",
                            )
                            pids_after_respawn = [p for p, _ in _list_child_shell_pids(session.pid)]

                    respawn_ok, respawn_msg = verify_shell_exit_and_respawn(
                        pids_before, pids_after_exit, pids_after_respawn
                    )
                    self.assertTrue(respawn_ok, respawn_msg)

                    # Confirm the respawned shell accepts live commands cleanly
                    _focus_terminal_surface()
                    respawn_file = ws_dir / "respawn_ok.txt"
                    _send_line(f"echo GRIDLOCK_RESPAWN_OK > {respawn_file}")
                    wait_for(
                        lambda: respawn_file.is_file()
                        and "GRIDLOCK_RESPAWN_OK" in respawn_file.read_text(encoding="utf-8"),
                        timeout=6.0,
                        interval=0.1,
                        description="respawned Terminal shell executed echo command",
                    )

                    print(
                        f"\n[term_io] backend={backend} echo=OK ctrl_c=OK "
                        f"resize={extents_before}->{extents_after} stty={size_before}->{size_after} "
                        f"shell_pids={pids_before}->exit->{pids_after_respawn}\n",
                        flush=True,
                    )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa
