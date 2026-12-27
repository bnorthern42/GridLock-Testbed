"""Live E2E mixin for Sticky Scope, Show Whitespace, Inline Variable Values, and Trojan Source bidi overlays.

Mixed into ``TestGuiLspAndEditorLive`` in ``e2e/editor/test_gui_lsp_and_editor.py``
to keep every Python file under ``e2e/`` comfortably under 700 lines.
"""

from __future__ import annotations

import io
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

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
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
from e2e.editor.explorer_safety_engine_cases import (  # noqa: E402
    write_trusted_workspace_config,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _focus_editor_for_tab,
    _go_to_line,
    _open_file_in_editor,
    _xdo,
)
from e2e.editor.lsp_editor_engine_cases import (  # noqa: E402
    _add_breakpoint_via_dock,
    _read_cursor_line,
    write_folding_and_inline_vars_c_fixture,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


def write_trojan_bidi_c_fixtures(ws_dir: Path) -> tuple[Path, Path]:
    """Write a clean C file and an identical copy containing a Trojan Source RLO.

    Args:
        ws_dir: Temporary workspace directory.

    Returns:
        Tuple ``(clean_path, bidi_path)``.
    """
    ws_dir.mkdir(parents=True, exist_ok=True)
    clean_src = (
        "int check_access(int is_admin) {\n"
        "    /* normal comment here */\n"
        "    if (is_admin) return 1;\n"
        "    return 0;\n"
        "}\n"
    )
    bidi_src = (
        "int check_access(int is_admin) {\n"
        "    /* \u202e } if (is_admin) \u2066 return 1; \u2069 */\n"
        "    if (is_admin) return 1;\n"
        "    return 0;\n"
        "}\n"
    )
    clean_path = ws_dir / "bidi_clean.c"
    bidi_path = ws_dir / "bidi_trojan.c"
    clean_path.write_text(clean_src, encoding="utf-8")
    bidi_path.write_text(bidi_src, encoding="utf-8")
    return clean_path, bidi_path


def write_deep_sticky_scope_c_fixture(ws_dir: Path) -> Path:
    """Write a C source with a 75-line function for Sticky Scope Header checks."""
    ws_dir.mkdir(parents=True, exist_ok=True)
    lines = ["int sticky_scope_outer_fn(int seed) {\n", "    int total = seed;\n"]
    for idx in range(1, 70):
        lines.append(f"    total += {idx};  // body_line_{idx:02d}\n")
    lines.append("    return total;\n}\n")
    out = ws_dir / "sticky_scope.c"
    out.write_text("".join(lines), encoding="utf-8")
    return out


def compute_image_diff_ratio(png_a: bytes, png_b: bytes) -> float:
    """Return fraction of pixels whose RGB values differ between two PNG captures."""
    from PIL import Image, ImageChops  # type: ignore[import-not-found]

    im_a = Image.open(io.BytesIO(png_a)).convert("RGB")
    im_b = Image.open(io.BytesIO(png_b)).convert("RGB")
    if im_a.size != im_b.size:
        im_b = im_b.resize(im_a.size)
    diff = ImageChops.difference(im_a, im_b)
    pixels = list(diff.get_flattened_data() if hasattr(diff, "get_flattened_data") else diff.getdata())
    if not pixels:
        return 0.0
    changed = sum(1 for r, g, b in pixels if (r + g + b) > 12)
    return changed / float(len(pixels))


def _capture_crop_png(wid: str, crop_box: tuple[int, int, int, int] | None = None) -> bytes:
    """Capture ``wid`` via ImageMagick ``import`` and optionally crop to ``crop_box``."""
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tmp_png = Path(tf.name)
    try:
        res = subprocess.run(
            ["import", "-window", wid, str(tmp_png)],
            capture_output=True,
            shell=False,
            check=False,
        )
        if res.returncode != 0 or not tmp_png.is_file():
            raise RuntimeError(f"import -window failed: {res.stderr!r}")
        raw = tmp_png.read_bytes()
    finally:
        tmp_png.unlink(missing_ok=True)
    if crop_box is None:
        return raw
    from PIL import Image  # type: ignore[import-not-found]

    im = Image.open(io.BytesIO(raw))
    x0, y0, x1, y1 = crop_box
    x0 = max(0, min(x0, im.width - 1))
    y0 = max(0, min(y0, im.height - 1))
    x1 = max(x0 + 1, min(x1, im.width))
    y1 = max(y0 + 1, min(y1, im.height))
    buf = io.BytesIO()
    im.crop((x0, y0, x1, y1)).save(buf, format="PNG")
    return buf.getvalue()


class LspEditorOverlayCasesMixin:
    """Mixin verifying Sticky Scope, Show Whitespace, Inline Variable Values, and Trojan bidi."""

    def test_07_overlays_sticky_scope_inline_vars_whitespace_and_trojan_bidi(self: Any) -> None:
        """Verify rendered Sticky Scope, Show Whitespace, Inline Variable Values,
        and Trojan Source bidi warning overlays.
        """
        if not shutil.which("xdotool") or not shutil.which("import"):
            self.skipTest("xdotool and ImageMagick import are required for rendered overlay verification")
        try:
            import PIL  # type: ignore[import-not-found]  # noqa: F401
        except ImportError:
            self.skipTest("Pillow is required for rendered overlay pixel verification")

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-overlays-e2e-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                ws_dir.mkdir(parents=True, exist_ok=True)
                cfg_path = write_trusted_workspace_config(cfg_dir, ws_dir)
                sticky_src = write_deep_sticky_scope_c_fixture(ws_dir)
                clean_bidi, trojan_bidi = write_trojan_bidi_c_fixtures(ws_dir)
                ws_spaces = ws_dir / "whitespace_probe.c"
                ws_spaces.write_text(
                    "int ws_fn(void) {\n"
                    "    \t    int a = 1;    \n"
                    "        int b = 2;        \n"
                    "    \t\treturn a + b;\n"
                    "}\n",
                    encoding="utf-8",
                )

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=str(sticky_src),
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    assert sess.pid is not None
                    wid = _find_x11_window_id(sess.pid)
                    self.assertIsNotNone(wid)
                    assert wid is not None
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.3)

                    ed_crop = (360, 140, 1080, 420)
                    top_band_crop = (360, 130, 1080, 210)

                    # 1. Sticky Scope Headers: scroll to line 60 and toggle OFF vs ON.
                    _go_to_line(sess, 60)
                    time.sleep(0.3)
                    mb = find_first(sess.frame, role="menu bar", max_depth=3)
                    view_m = find_first(mb, role="menu item", name="View", max_depth=2)
                    sticky_act = find_first(view_m, role="menu item", name="Sticky Scope Headers", max_depth=5)
                    self.assertIsNotNone(sticky_act, "View -> Editor Overlays & Hints -> Sticky Scope Headers missing")
                    if not is_checked(sticky_act):
                        invoke_action(sticky_act)
                        time.sleep(0.25)
                    png_sticky_on = _capture_crop_png(wid, top_band_crop)
                    invoke_action(sticky_act)
                    time.sleep(0.3)
                    self.assertFalse(is_checked(sticky_act))
                    png_sticky_off = _capture_crop_png(wid, top_band_crop)
                    invoke_action(sticky_act)
                    time.sleep(0.2)
                    sticky_diff = compute_image_diff_ratio(png_sticky_on, png_sticky_off)
                    self.assertGreater(
                        sticky_diff,
                        0.002,
                        f"Expected Sticky Scope Headers ON vs OFF to change top editor band (diff={sticky_diff:.5f})",
                    )

                    # 2. Show Whitespace: hot-reload [editor] show_whitespace = true vs false.
                    _open_file_in_editor(sess, ws_spaces, timeout=8.0)
                    time.sleep(0.25)
                    png_ws_off = _capture_crop_png(wid, ed_crop)
                    ws_escaped = str(ws_dir.resolve()).replace("\\", "\\\\").replace('"', '\\"')
                    cfg_path.write_text(
                        "schema_version = 1\n\n"
                        "[plugins]\n"
                        f'trusted_workspaces = ["{ws_escaped}"]\n\n'
                        "[editor]\n"
                        "show_whitespace = true\n",
                        encoding="utf-8",
                    )
                    ws_diff = wait_for(
                        lambda: (
                            d
                            if (d := compute_image_diff_ratio(png_ws_off, _capture_crop_png(wid, ed_crop))) > 0.0005
                            else None
                        ),
                        timeout=6.0,
                        interval=0.35,
                        description="Show Whitespace rendered glyph pixels changed after show_whitespace=true",
                    )
                    self.assertGreater(ws_diff, 0.0005)

                    # 3. Trojan Source bidi warning: compare clean vs \u202e bidi file rendering.
                    _open_file_in_editor(sess, clean_bidi, timeout=8.0)
                    time.sleep(0.25)
                    png_clean = _capture_crop_png(wid, ed_crop)
                    _open_file_in_editor(sess, trojan_bidi, timeout=8.0)
                    time.sleep(0.35)
                    png_bidi = _capture_crop_png(wid, ed_crop)
                    bidi_diff = compute_image_diff_ratio(png_clean, png_bidi)
                    self.assertGreater(
                        bidi_diff,
                        0.001,
                        f"Expected Trojan Source bidi file to render warning highlight (diff={bidi_diff:.5f})",
                    )
                    _assert_frame_responsive(sess.frame)

                # 4. Inline Variable Values when paused under GDB.
                if shutil.which("gdb"):
                    src_dbg, exe_dbg = write_folding_and_inline_vars_c_fixture(ws_dir)
                    ws_escaped = str(ws_dir.resolve()).replace("\\", "\\\\").replace('"', '\\"')
                    cfg_path.write_text(
                        "schema_version = 1\n\n"
                        "[plugins]\n"
                        f'trusted_workspaces = ["{ws_escaped}"]\n\n'
                        "[editor]\n"
                        "inline_variable_values = true\n",
                        encoding="utf-8",
                    )
                    with GridLockSession(
                        gridlock_bin=gridlock_bin,
                        workspace=ws_dir,
                        target=str(exe_dbg),
                        extra_args=["--config-dir", str(cfg_dir)],
                        timeout=15.0,
                        artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                    ) as sess_dbg:
                        assert sess_dbg.pid is not None
                        wid_dbg = _find_x11_window_id(sess_dbg.pid)
                        self.assertIsNotNone(wid_dbg)
                        assert wid_dbg is not None
                        _resize_x11_window(wid_dbg, 1440, 900)
                        _open_file_in_editor(sess_dbg, src_dbg, timeout=8.0)

                        # Add breakpoint on line 9 via Breakpoints dock (avoids KDE F9 collision).
                        _add_breakpoint_via_dock(sess_dbg.frame, f"{src_dbg.name}:9")

                        tb = find_first(sess_dbg.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        invoke_action(run_btn, "Press")
                        try:
                            wait_for(
                                lambda: _read_cursor_line(sess_dbg) == 9,
                                timeout=12.0,
                                interval=0.35,
                                description="Paused at line 9 for Inline Variable Values ghost text",
                            )
                            time.sleep(0.5)
                            png_inline_on = _capture_crop_png(wid_dbg, ed_crop)
                            cfg_path.write_text(
                                "schema_version = 1\n\n"
                                "[plugins]\n"
                                f'trusted_workspaces = ["{ws_escaped}"]\n\n'
                                "[editor]\n"
                                "inline_variable_values = false\n",
                                encoding="utf-8",
                            )
                            inline_diff = wait_for(
                                lambda: (
                                    d
                                    if (d := compute_image_diff_ratio(png_inline_on, _capture_crop_png(wid_dbg, ed_crop)))
                                    > 0.0005
                                    else None
                                ),
                                timeout=6.0,
                                interval=0.35,
                                description="Inline Variable Values ghost text changed when toggled off",
                            )
                            self.assertGreater(inline_diff, 0.0005)
                        finally:
                            stop_btn = find_first(tb, role="button", name="Stop Session", max_depth=2)
                            if stop_btn is not None and is_enabled(stop_btn):
                                invoke_action(stop_btn, "Press")
                                time.sleep(0.4)
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa
