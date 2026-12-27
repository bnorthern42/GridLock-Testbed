"""Live E2E mixin for Go to Address or Symbol (Ctrl+G + Return) valid & invalid seeks.

Mixed into ``TestGuiChromeAndMenusLive`` in ``e2e/chrome/test_gui_chrome_and_menus.py``.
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
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)

ERROR_HINT_TOKENS = ("invalid", "error", "unknown", "unresolved", "not found", "cannot", "failed")


def detect_seek_error_feedback(
    status_texts: list[str],
    *,
    invalid_token: str,
    prev_pc_seek: int | None,
    curr_pc_seek: int | None,
) -> tuple[bool, str]:
    """Evaluate whether GridLock handled an invalid seek cleanly with error feedback.

    Args:
        status_texts: Visible status bar label strings after submitting invalid seek.
        invalid_token: Invalid seek input string (e.g. ``"0xdeadbeef_invalid"``).
        prev_pc_seek: Integer PC/SEEK address prior to the invalid submission.
        curr_pc_seek: Integer PC/SEEK address after the invalid submission.

    Returns:
        Tuple ``(ok, reason)`` where ``ok`` is True if an error message was shown
        and the invalid token did not corrupt ``PC/SEEK:``.
    """
    joined = " | ".join(t for t in status_texts if t)
    low = joined.lower()
    corrupted_pc = f"pc/seek: {invalid_token.lower()}" in low
    if corrupted_pc:
        return False, f"Status bar corrupted PC/SEEK with invalid token: {joined!r}"
    has_err_msg = any(tok in low for tok in ERROR_HINT_TOKENS)
    if not has_err_msg:
        return False, f"No error feedback displayed in status bar for {invalid_token!r}: {joined!r}"
    if prev_pc_seek is not None and curr_pc_seek is not None and curr_pc_seek != prev_pc_seek:
        return False, f"PC/SEEK changed from {hex(prev_pc_seek)} to {hex(curr_pc_seek)} on invalid input"
    return True, "Clean error feedback without corrupting PC/SEEK"


class ChromeSeekCasesMixin:
    """Mixin verifying Ctrl+G Go to Address or Symbol valid jumps and invalid rejection."""

    def test_10_go_to_address_or_symbol_valid_and_invalid(self: Any) -> None:
        """Submit a real symbol and hex address via Ctrl+G + Return asserting jump;
        submit invalid 0xdeadbeef_invalid + Return asserting a clean error (no crash).
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required for Ctrl+G + Return seekBar verification")
        demo_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
        if not demo_bin.is_file():
            self.skipTest(f"Prebuilt binary missing: {demo_bin}")

        from e2e.chrome.test_gui_chrome_and_menus import (
            _find_x11_window_id,
            _read_pc_seek,
            check_address_space_toolbar,
            check_main_toolbar,
            parse_section_label_address,
        )

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-seek-e2e-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=REPO_ROOT,
                    target=str(demo_bin),
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    assert sess.pid is not None
                    wid = wait_for(
                        lambda: _find_x11_window_id(sess.pid or 0),
                        timeout=5.0,
                        interval=0.1,
                        description="X11 window for seek test",
                    )
                    assert wid is not None
                    controls = check_main_toolbar(sess.frame)
                    binary_chk = controls["BINARY"]
                    invoke_action(binary_chk, "Press")
                    wait_for(
                        lambda: is_checked(binary_chk),
                        timeout=4.0,
                        interval=0.05,
                        description="BINARY perspective active",
                    )
                    sec_labels = wait_for(
                        lambda: check_address_space_toolbar(sess.frame),
                        timeout=6.0,
                        interval=0.15,
                        description="Address Space Navigation section pills populated",
                    )
                    rodata_addr = parse_section_label_address(_safe_node_name(sec_labels[".rodata"]))
                    self.assertIsNotNone(rodata_addr)
                    assert rodata_addr is not None

                    def _ctrl_g_submit(text: str) -> None:
                        subprocess.run(["xdotool", "windowactivate", "--sync", wid], shell=False, check=False)
                        time.sleep(0.15)
                        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+g"], shell=False, check=False)
                        seek_edit = wait_for(
                            lambda: (
                                e
                                if (e := controls["Go to Address or Symbol"]) is not None
                                and "focused" in get_state_names(e)
                                else None
                            ),
                            timeout=4.0,
                            interval=0.05,
                            description="Ctrl+G focused Go to Address or Symbol edit",
                        )
                        self.assertIsNotNone(seek_edit)
                        subprocess.run(["xdotool", "key", "ctrl+a", "BackSpace"], shell=False, check=False)
                        time.sleep(0.08)
                        subprocess.run(["xdotool", "type", "--delay", "20", text], shell=False, check=False)
                        time.sleep(0.1)
                        subprocess.run(["xdotool", "key", "Return"], shell=False, check=False)
                        time.sleep(0.3)

                    # 1. Submit real ELF symbol "main" via Ctrl+G + Return.
                    _ctrl_g_submit("main")
                    main_addr = wait_for(
                        lambda: (a if (a := _read_pc_seek(sess.frame)) is not None and a > 0 else None),
                        timeout=5.0,
                        interval=0.1,
                        description="PC/SEEK updated to non-zero address for symbol 'main'",
                    )
                    self.assertGreater(main_addr, 0)

                    # 2. Submit real hex address (.rodata base) via Ctrl+G + Return.
                    rodata_hex = f"0x{rodata_addr:x}"
                    _ctrl_g_submit(rodata_hex)
                    wait_for(
                        lambda: _read_pc_seek(sess.frame) == rodata_addr,
                        timeout=5.0,
                        interval=0.1,
                        description=f"PC/SEEK jumped to {rodata_hex}",
                    )
                    prev_addr = _read_pc_seek(sess.frame)
                    self.assertEqual(prev_addr, rodata_addr)

                    # 3. Submit invalid "0xdeadbeef_invalid" + Return -> assert no crash + clean error.
                    bad_token = "0xdeadbeef_invalid"
                    _ctrl_g_submit(bad_token)
                    self.assertTrue(is_enabled(controls["SOURCE"]), "GridLock became unresponsive after invalid seek")
                    sb = find_first(sess.frame, role="status bar", max_depth=3)
                    sb_texts: list[str] = []
                    if sb is not None:
                        sb_own = _safe_node_name(sb).strip()
                        if sb_own:
                            sb_texts.append(sb_own)
                        try:
                            ti = sb.queryText()
                            sb_txt = ti.getText(0, ti.characterCount).strip()
                            if sb_txt:
                                sb_texts.append(sb_txt)
                        except Exception:
                            # Some Qt status bars expose showMessage via name rather than Text interface.
                            pass
                        for lbl in find_all(sb, role="label", max_depth=4):
                            nm = _safe_node_name(lbl).strip()
                            if nm:
                                sb_texts.append(nm)
                    ok, reason = detect_seek_error_feedback(
                        sb_texts,
                        invalid_token=bad_token,
                        prev_pc_seek=prev_addr,
                        curr_pc_seek=_read_pc_seek(sess.frame),
                    )
                    self.assertTrue(
                        ok,
                        f"Expected clean error on invalid seek '{bad_token}' "
                        f"(MainWindowBinaryNav.cpp:133-138): {reason}",
                    )
                    # Also verify restoreSeekBarToPrevious() restored the seek input text.
                    seek_edit = controls["Go to Address or Symbol"]
                    seek_val = seek_edit.queryText().getText(0, seek_edit.queryText().characterCount).strip()
                    self.assertNotIn("deadbeef_invalid", seek_val.lower())
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa
