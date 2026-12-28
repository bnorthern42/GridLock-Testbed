"""Live pyatspi GUI tests for GridLock toolbar Search Everywhere across files,
symbols, actions, and size presets.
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
from typing import Any, Mapping, Sequence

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
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
)
from e2e.editor.search_everywhere_extra_cases import (  # noqa: E402, F401
    SearchEverywhereExtraCasesMixin,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


_FILE_EXT_HINTS: tuple[str, ...] = (
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".f90",
    ".s",
    ".odin",
    ".zig",
    ".rs",
    ".py",
    ".md",
    ".toml",
    ".json",
    ".txt",
)


def classify_search_everywhere_hit(
    text: str,
    category: str,
    *,
    needle: str | None = None,
) -> bool:
    """Return True if a Search Everywhere list-item label matches the expected
    category and optional needle.
    """
    cleaned = str(text or "").strip()
    if not cleaned:
        return False
    low = cleaned.lower()
    if needle and str(needle).strip().lower() not in low:
        return False

    cat = str(category or "").strip().lower()
    if cat == "file":
        return any(ext in low for ext in _FILE_EXT_HINTS) or "/" in cleaned
    if cat == "symbol":
        if ":" in cleaned and any(p in low for p in ("view:", "editor:", "debug:", "tools:", "git:", "file:")):
            return False
        return True
    if cat == "action":
        if any(cleaned.lower().endswith(ext) for ext in _FILE_EXT_HINTS):
            return False
        return (":" in cleaned) or (" " in cleaned) or bool(needle)
    return False


def _bounds_in_frame(
    bounds: Mapping[str, int | float],
    frame_bounds: Mapping[str, int | float],
    *,
    tolerance: int = 16,
) -> bool:
    bx = float(bounds["x"])
    by = float(bounds["y"])
    bw = float(bounds["width"])
    bh = float(bounds["height"])
    fx = float(frame_bounds["x"])
    fy = float(frame_bounds["y"])
    fw = float(frame_bounds["width"])
    fh = float(frame_bounds["height"])
    if bw <= 0 or bh <= 0 or fw <= 0 or fh <= 0:
        return False
    return (
        bx >= fx - tolerance
        and by >= fy - tolerance
        and (bx + bw) <= (fx + fw + tolerance)
        and (by + bh) <= (fy + fh + tolerance)
    )


def verify_popup_size_variant(
    small_bounds: Mapping[str, int | float],
    large_bounds: Mapping[str, int | float],
    *,
    frame_bounds: Mapping[str, int | float] | None = None,
    small_frame_bounds: Mapping[str, int | float] | None = None,
    large_frame_bounds: Mapping[str, int | float] | None = None,
    tolerance: int = 16,
) -> dict[str, Any]:
    """Verify Search Everywhere popup scales up between presets while staying
    inside its own frame bounds.
    """
    sw, sh = float(small_bounds["width"]), float(small_bounds["height"])
    lw, lh = float(large_bounds["width"]), float(large_bounds["height"])
    scaled_up = (lw > sw and lh >= sh) or (lw >= sw and lh > sh)
    eff_small_frame = small_frame_bounds if small_frame_bounds is not None else frame_bounds
    eff_large_frame = large_frame_bounds if large_frame_bounds is not None else frame_bounds
    small_ok = _bounds_in_frame(small_bounds, eff_small_frame, tolerance=tolerance) if eff_small_frame else (sw > 0 and sh > 0)
    large_ok = _bounds_in_frame(large_bounds, eff_large_frame, tolerance=tolerance) if eff_large_frame else (lw > 0 and lh > 0)
    return {
        "ok": bool(scaled_up and small_ok and large_ok),
        "scaled_up": bool(scaled_up),
        "small_in_frame": bool(small_ok),
        "large_in_frame": bool(large_ok),
        "small_size": (int(sw), int(sh)),
        "large_size": (int(lw), int(lh)),
    }


def write_search_popup_config(config_dir: str | Path, size_preset: str) -> Path:
    """Atomically write [ui] search_popup_size to an isolated config.toml."""
    cfg_root = Path(config_dir).resolve()
    cfg_root.mkdir(parents=True, exist_ok=True)
    preset = str(size_preset or "large").strip().lower()
    if preset == "compact":
        preset = "small"
    toml_text = (
        "schema_version = 1\n\n"
        "[ui]\n"
        f'search_popup_size = "{preset}"\n'
    )
    return atomic_write_text(cfg_root / "config.toml", toml_text)


def format_search_everywhere_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for Search Everywhere E2E checks."""
    cols = ("scope", "query", "result", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _node_bounds(node: Any) -> dict[str, int]:
    ext = node.queryComponent().getExtents(0)
    return {"x": int(ext.x), "y": int(ext.y), "width": int(ext.width), "height": int(ext.height)}


def _find_search_everywhere_dialog(app: Any) -> Any | None:
    for w in _safe_children(app):
        if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Search Everywhere":
            if "showing" in get_state_names(w):
                return w
    return None


def _open_toolbar_search_everywhere(
    session: GridLockSession,
    wid: str | None,
) -> tuple[Any, Any, Any, Any]:
    """Open Search Everywhere via the Main Toolbar 'Search Everywhere' button."""
    btn = find_first(session.frame, role="button", name="Search Everywhere", max_depth=6)
    if btn is None:
        raise AssertionError("Main Toolbar 'Search Everywhere' button not found")

    opened = False
    try:
        invoke_action(btn, "Press")
        opened = True
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    if not opened and wid and shutil.which("xdotool"):
        fext = session.frame.queryComponent().getExtents(0)
        bext = btn.queryComponent().getExtents(0)
        rx = max(1, int(bext.x) + int(bext.width) // 2 - int(fext.x))
        ry = max(1, int(bext.y) + int(bext.height) // 2 - int(fext.y))
        xdo = shutil.which("xdotool")
        assert xdo is not None
        subprocess.run([xdo, "windowactivate", wid], capture_output=True, text=True, shell=False, timeout=5, check=False)
        time.sleep(0.08)
        subprocess.run([xdo, "mousemove", "--window", wid, str(rx), str(ry)], capture_output=True, text=True, shell=False, timeout=5, check=False)
        time.sleep(0.05)
        subprocess.run([xdo, "click", "1"], capture_output=True, text=True, shell=False, timeout=5, check=False)
        opened = True

    if not opened:
        raise AssertionError("Could not trigger Main Toolbar 'Search Everywhere' button")

    dlg = wait_for(
        lambda: _find_search_everywhere_dialog(session.app),
        timeout=5.0,
        interval=0.08,
        description="Search Everywhere popup dialog from toolbar",
    )
    filter_edit = next(
        (t for t in find_all(dlg, role="text", max_depth=6) if len(_safe_children(t)) <= 1),
        None,
    )
    palette_list = find_first(dlg, role="list", max_depth=6)
    esc_btn = find_first(dlg, role="button", name="ESC", max_depth=6)
    if filter_edit is None or palette_list is None or esc_btn is None:
        raise AssertionError("Search Everywhere popup missing filter_edit/list/ESC controls")
    return dlg, filter_edit, palette_list, esc_btn


def _focus_search_everywhere_dialog(
    session: GridLockSession,
    dlg: Any | None = None,
) -> None:
    """Activate the Search Everywhere dialog window and focus its filter input
    before sending key events.
    """
    xdo = shutil.which("xdotool")
    if xdo and os.environ.get("DISPLAY") and session.pid:
        wproc = subprocess.run(
            [xdo, "search", "--onlyvisible", "--pid", str(session.pid)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=4.0,
            check=False,
        )
        wids = [w.strip() for w in (wproc.stdout or "").splitlines() if w.strip().isdigit()]
        se_wid: str | None = None
        for wid in wids:
            wn = subprocess.run(
                [xdo, "getwindowname", wid],
                capture_output=True,
                text=True,
                shell=False,
                timeout=3.0,
                check=False,
            )
            if "search everywhere" in (wn.stdout or "").lower():
                se_wid = wid
                break
        if se_wid is None and wids:
            se_wid = wids[-1]
        if se_wid:
            subprocess.run(
                [xdo, "windowactivate", "--sync", se_wid],
                capture_output=True,
                text=True,
                shell=False,
                timeout=4.0,
                check=False,
            )
            time.sleep(0.06)
    target_dlg = dlg or _find_search_everywhere_dialog(session.app)
    if target_dlg is not None:
        fedit = next(
            (t for t in find_all(target_dlg, role="text", max_depth=6) if len(_safe_children(t)) <= 1),
            None,
        )
        if fedit is not None:
            try:
                fedit.queryComponent().grabFocus()
            except Exception:
                # Best-effort AT-SPI2/UI probe; continue on transient error.
                pass
            time.sleep(0.05)


def _dismiss_search_everywhere(
    session: GridLockSession,
    esc_btn: Any,
    *,
    use_escape_key: bool = False,
) -> None:
    if use_escape_key:
        xdo = shutil.which("xdotool")
        if not (xdo and os.environ.get("DISPLAY")):
            raise AssertionError("use_escape_key=True requires DISPLAY and xdotool (no ESC button fallback)")
        _focus_search_everywhere_dialog(session)
        subprocess.run([xdo, "key", "Escape"], capture_output=True, text=True, shell=False, timeout=5, check=False)
        wait_for(
            lambda: _find_search_everywhere_dialog(session.app) is None,
            timeout=3.0,
            interval=0.06,
            description="Search Everywhere dismissed via Escape key",
        )
        return

    if _find_search_everywhere_dialog(session.app) is not None and is_enabled(esc_btn):
        invoke_action(esc_btn)
    wait_for(
        lambda: _find_search_everywhere_dialog(session.app) is None,
        timeout=4.0,
        interval=0.08,
        description="Search Everywhere dialog closed via ESC button",
    )


def _activate_selected_hit(
    session: GridLockSession,
    palette_list: Any,
    idx: int,
) -> None:
    palette_list.querySelection().selectChild(idx)
    time.sleep(0.08)
    xdo = shutil.which("xdotool")
    if xdo and os.environ.get("DISPLAY"):
        subprocess.run([xdo, "key", "Return"], capture_output=True, text=True, shell=False, timeout=5, check=False)
    else:
        items = find_all(palette_list, role="list item", max_depth=2)
        if 0 <= idx < len(items):
            invoke_action(items[idx])
    wait_for(
        lambda: _find_search_everywhere_dialog(session.app) is None,
        timeout=5.0,
        interval=0.08,
        description="Search Everywhere closed after activating hit",
    )


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiSearchEverywhereLive(
    SearchEverywhereExtraCasesMixin, unittest.TestCase
):
    """Live AT-SPI2 tests for toolbar Search Everywhere across files, symbols,
    actions, and size presets.
    """

    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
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
            print(f"\n[search_everywhere] Coverage Summary:\n{format_search_everywhere_report(cls._rows)}\n", flush=True)

    def test_01_toolbar_search_files_symbols_actions_and_escape(self) -> None:
        """Open toolbar Search Everywhere, open a file, jump to a C symbol, match
        an action, and test no-match/Escape.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-se-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_search_popup_config(cfg_dir, "large")

            c_file = ws_dir / "se_probe_alpha.c"
            c_file.write_text(
                "static int helper_scale(int x) {\n    return x * 3;\n}\n\n"
                "int unique_gridlock_se_fn(int v) {\n    return helper_scale(v) + 1;\n}\n\n"
                "int main(void) {\n    return unique_gridlock_se_fn(7);\n}\n",
                encoding="utf-8",
            )
            (ws_dir / "se_probe_beta.h").write_text("#pragma once\nint se_beta_decl(void);\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                if wid:
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.25)

                # 1. File search via toolbar Search Everywhere -> open
                # se_probe_alpha.c in editor
                _dlg, filter_edit, plist, esc_btn = _open_toolbar_search_everywhere(sess, wid)
                set_text(filter_edit, "se_probe_alpha.c")
                file_idx = wait_for(
                    lambda: next(
                        (
                            i
                            for i, it in enumerate(find_all(plist, role="list item", max_depth=2))
                            if classify_search_everywhere_hit(_safe_node_name(it), "file", needle="se_probe_alpha.c")
                        ),
                        None,
                    ),
                    timeout=6.0,
                    interval=0.1,
                    description="Search Everywhere file hit 'se_probe_alpha.c'",
                )
                _activate_selected_hit(sess, plist, file_idx)
                wait_for(
                    lambda: any(
                        "se_probe_alpha.c" in _safe_node_name(t).lower()
                        for t in find_all(sess.frame, role="page tab", max_depth=10)
                    ),
                    timeout=6.0,
                    interval=0.1,
                    description="editor tab 'se_probe_alpha.c' opened from Search Everywhere",
                )
                self._rows.append(
                    {
                        "scope": "Files",
                        "query": "se_probe_alpha.c",
                        "result": "matched & opened editor tab",
                        "status": "PASS",
                    }
                )

                # 2. Symbol search (@unique_gridlock_se_fn) -> jump cleanly
                _dlg, filter_edit, plist, esc_btn = _open_toolbar_search_everywhere(sess, wid)
                set_text(filter_edit, "@unique_gridlock_se_fn")
                sym_idx = wait_for(
                    lambda: next(
                        (
                            i
                            for i, it in enumerate(find_all(plist, role="list item", max_depth=2))
                            if classify_search_everywhere_hit(
                                _safe_node_name(it), "symbol", needle="unique_gridlock_se_fn"
                            )
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="Search Everywhere symbol hit 'unique_gridlock_se_fn'",
                )
                _activate_selected_hit(sess, plist, sym_idx)
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "scope": "Symbols",
                        "query": "@unique_gridlock_se_fn",
                        "result": "matched & jumped cleanly",
                        "status": "PASS",
                    }
                )

                # 3. Action search (>Breakpoints) + empty + no-match + Escape
                # dismissal
                _dlg, filter_edit, plist, esc_btn = _open_toolbar_search_everywhere(sess, wid)
                set_text(filter_edit, ">Breakpoints")
                act_hit = wait_for(
                    lambda: next(
                        (
                            _safe_node_name(it)
                            for it in find_all(plist, role="list item", max_depth=2)
                            if classify_search_everywhere_hit(_safe_node_name(it), "action", needle="Breakpoints")
                        ),
                        None,
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="Search Everywhere action hit 'Breakpoints'",
                )
                self.assertIsNotNone(act_hit)
                self._rows.append(
                    {
                        "scope": "Actions",
                        "query": ">Breakpoints",
                        "result": f"matched '{act_hit}'",
                        "status": "PASS",
                    }
                )

                # Empty query
                set_text(filter_edit, "")
                time.sleep(0.15)
                # No-match query
                set_text(filter_edit, "__gridlock_se_absent_99999__")
                wait_for(
                    lambda: len(find_all(plist, role="list item", max_depth=2)) == 0,
                    timeout=4.0,
                    interval=0.1,
                    description="Search Everywhere zero hits for no-match query",
                )
                # Escape dismissal
                _dismiss_search_everywhere(sess, esc_btn, use_escape_key=True)
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "scope": "No-Match/Esc",
                        "query": "__gridlock_se_absent_99999__",
                        "result": "0 hits & dismissed on Escape",
                        "status": "PASS",
                    }
                )

    def test_02_search_popup_size_variants_small_vs_xlarge(self) -> None:
        """Verify [ui] search_popup_size compact(small) vs xlarge scales popup
        cleanly within frame bounds.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-se-sizes-") as tmp:
            tmp_path = Path(tmp)
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "sample.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            measured: dict[str, dict[str, int]] = {}
            frame_bounds_by_preset: dict[str, dict[str, int]] = {}

            for label, preset in (("small", "small"), ("xlarge", "xlarge")):
                cfg_dir = tmp_path / f"cfg_{label}"
                write_search_popup_config(cfg_dir, preset)
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                    if wid:
                        _resize_x11_window(wid, 1440, 900)
                        time.sleep(0.25)
                    frame_bounds_by_preset[label] = _node_bounds(sess.frame)
                    dlg, _edit, _plist, esc_btn = _open_toolbar_search_everywhere(sess, wid)
                    time.sleep(0.15)
                    measured[label] = _node_bounds(dlg)
                    _dismiss_search_everywhere(sess, esc_btn, use_escape_key=False)
                    _assert_frame_responsive(sess.frame)

            res = verify_popup_size_variant(
                measured["small"],
                measured["xlarge"],
                small_frame_bounds=frame_bounds_by_preset["small"],
                large_frame_bounds=frame_bounds_by_preset["xlarge"],
            )
            self.assertTrue(
                res["ok"],
                f"Expected xlarge popup > small popup and each within its own session frame "
                f"(small_frame={frame_bounds_by_preset['small']}, xlarge_frame={frame_bounds_by_preset['xlarge']}), "
                f"got {res} (small={measured['small']}, xlarge={measured['xlarge']})",
            )
            self._rows.append(
                {
                    "scope": "Popup Size",
                    "query": "small vs xlarge",
                    "result": f"{res['small_size'][0]}x{res['small_size'][1]} -> {res['large_size'][0]}x{res['large_size'][1]} (in-frame)",
                    "status": "PASS",
                }
            )


if __name__ == "__main__":
    unittest.main()
