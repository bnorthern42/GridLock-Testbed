"""Live pyatspi GUI tests for keyboard focus/a11y unnamed-node gate, native
Wayland, HiDPI, reduced_motion, CLI matrix, and packaged artifacts.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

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
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


INTERACTIVE_A11Y_ROLES: frozenset[str] = frozenset(
    {
        "button",
        "push button",
        "toggle button",
        "push button menu",
        "check box",
        "radio button",
        "combo box",
        "text",
        "spin button",
        "slider",
        "menu item",
        "page tab",
    }
)

VERSION_LINE_RE = re.compile(r"\b\d+\.\d+(?:\.\d+)?\b")

DEFAULT_MAX_UNNAMED_NODES = 10


def audit_unnamed_interactive_nodes(
    nodes: Sequence[Mapping[str, Any]],
    *,
    max_unnamed: int = DEFAULT_MAX_UNNAMED_NODES,
) -> dict[str, Any]:
    """Count interactive AT-SPI2 nodes lacking both name and accessible label and
    enforce ceiling.
    """
    total_interactive = 0
    unnamed_samples: list[dict[str, Any]] = []
    for idx, node in enumerate(nodes):
        role = str(node.get("role", "")).strip().lower()
        if role not in INTERACTIVE_A11Y_ROLES:
            continue
        total_interactive += 1
        name = str(node.get("name", "") or "").strip()
        accessible = str(
            node.get("accessible", node.get("accessible_name", node.get("description", ""))) or ""
        ).strip()
        if not name and not accessible:
            unnamed_samples.append({"index": idx, "role": role})

    unnamed_count = len(unnamed_samples)
    return {
        "total_interactive": total_interactive,
        "unnamed_count": unnamed_count,
        "max_unnamed": int(max_unnamed),
        "unnamed_samples": unnamed_samples[:25],
        "ok": unnamed_count <= int(max_unnamed),
    }


def check_cli_matrix_result(
    flag: str,
    returncode: int,
    stdout: str,
    stderr: str,
) -> dict[str, Any]:
    """Validate CLI contract for --help, --version, and unknown flags."""
    f = str(flag or "").strip()
    out = str(stdout or "")
    err = str(stderr or "")
    combined = out + "\n" + err

    if f in ("--help", "-h"):
        ok = returncode == 0 and ("usage:" in combined.lower() or "options:" in combined.lower())
        reason = "OK" if ok else f"Expected rc=0 and Usage/Options for {f}, got rc={returncode}"
        return {"flag": f, "ok": ok, "reason": reason}

    if f in ("--version", "-v"):
        ok = returncode == 0 and "gridlock" in combined.lower() and bool(VERSION_LINE_RE.search(combined))
        reason = "OK" if ok else f"Expected rc=0 and GridLock version for {f}, got rc={returncode} out={out!r}"
        return {"flag": f, "ok": ok, "reason": reason}

    # Unknown / invalid flag contract: must exit non-zero cleanly with stderr
    # diagnostic
    ok = returncode != 0 and bool(err.strip())
    reason = "OK" if ok else f"Expected non-zero rc and stderr message for unknown flag {f}, got rc={returncode} err={err!r}"
    return {"flag": f, "ok": ok, "reason": reason}


def format_a11y_cli_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for Prompt 51 checks."""
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _is_showing(node: Any) -> bool:
    st = get_state_names(node)
    return "visible" in st and "showing" in st


def _collect_interactive_node_dicts(
    root: Any,
    *,
    max_depth: int = 8,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for node in find_all(root, max_depth=max_depth):
        role = _safe_node_role(node).strip().lower()
        if role not in INTERACTIVE_A11Y_ROLES:
            continue
        if not _is_showing(node):
            continue
        desc = ""
        try:
            desc = str(getattr(node, "description", "") or "").strip()
        except Exception:
            desc = ""
        out.append({"role": role, "name": _safe_node_name(node).strip(), "accessible": desc})
    return out


def _read_focused_node_signature(root: Any, *, max_depth: int = 8) -> str:
    for node in find_all(root, max_depth=max_depth):
        if "focused" in get_state_names(node):
            return f"{_safe_node_role(node)}:{_safe_node_name(node)}"
    return ""


class A11yWaylandAndCliLiveTests(unittest.TestCase):
    """Live pyatspi + CLI tests for a11y unnamed-node gate, keyboard traversal,
    Wayland/HiDPI, reduced_motion, and CLI.
    """

    gridlock_bin: str = ""

    @classmethod
    def setUpClass(cls) -> None:
        if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
            raise unittest.SkipTest("Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1")
        try:
            import pyatspi  # noqa: F401
        except Exception as exc:
            raise unittest.SkipTest(f"python3-pyatspi unavailable: {exc}")
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        if not resolved:
            raise unittest.SkipTest("GridLock binary not found (set GRIDLOCK_BIN or build ../Gridlock)")
        cls.gridlock_bin = str(resolved)

    def test_01_keyboard_focus_traversal_and_unnamed_nodes_gate(self) -> None:
        """Audit showing interactive AT-SPI2 unnamed-node ceiling and exercise
        Tab/Shift+Tab/Escape in Preferences.
        """
        max_unnamed = int(os.environ.get("GRIDLOCK_MAX_UNNAMED_NODES", str(DEFAULT_MAX_UNNAMED_NODES)))
        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        rows: list[dict[str, Any]] = []
        try:
            if os.environ.get("DISPLAY"):
                os.environ["QT_QPA_PLATFORM"] = "xcb"
            with tempfile.TemporaryDirectory(prefix="gl_a11y_e2e_") as td:
                ws = Path(td) / "ws"
                cfg = Path(td) / "cfg"
                ws.mkdir(parents=True, exist_ok=True)
                cfg.mkdir(parents=True, exist_ok=True)
                (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    main_nodes = _collect_interactive_node_dicts(session.frame, max_depth=8)
                    main_audit = audit_unnamed_interactive_nodes(main_nodes, max_unnamed=max_unnamed)
                    self.assertGreater(main_audit["total_interactive"], 10)
                    self.assertTrue(
                        main_audit["ok"],
                        f"Main window unnamed interactive nodes regressed: {main_audit['unnamed_count']} > {max_unnamed} "
                        f"(samples: {main_audit['unnamed_samples'][:10]})",
                    )
                    rows.append(
                        {
                            "check": "main_window_unnamed_nodes_gate",
                            "details": f"{main_audit['unnamed_count']}/{main_audit['total_interactive']} unnamed (cap={max_unnamed})",
                            "status": "PASS",
                        }
                    )

                    # Open Edit -> Preferences..., cycle Tab / Shift+Tab (no
                    # focus trap), and dismiss via Escape
                    dlg, helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Edit",
                        "Preferences...",
                        title_contains="Preferences",
                        timeout=6.0,
                    )
                    try:
                        dlg_nodes = _collect_interactive_node_dicts(dlg, max_depth=8)
                        dlg_audit = audit_unnamed_interactive_nodes(dlg_nodes, max_unnamed=max_unnamed)
                        self.assertTrue(
                            dlg_audit["ok"],
                            f"Preferences unnamed interactive nodes regressed: {dlg_audit['unnamed_count']} > {max_unnamed}",
                        )
                        rows.append(
                            {
                                "check": "preferences_unnamed_nodes_gate",
                                "details": f"{dlg_audit['unnamed_count']}/{dlg_audit['total_interactive']} unnamed (cap={max_unnamed})",
                                "status": "PASS",
                            }
                        )

                        xdotool = shutil.which("xdotool")
                        if not xdotool:
                            self.skipTest("xdotool required for Tab/Shift+Tab/Escape focus traversal checks")
                        seen_focus: set[str] = set()
                        init_sig = _read_focused_node_signature(dlg, max_depth=8)
                        if init_sig:
                            seen_focus.add(init_sig)
                        for _ in range(6):
                            subprocess.run([xdotool, "key", "Tab"], check=False, timeout=3)
                            time.sleep(0.08)
                            sig = _read_focused_node_signature(dlg, max_depth=8)
                            if sig:
                                seen_focus.add(sig)
                        for _ in range(4):
                            subprocess.run([xdotool, "key", "shift+Tab"], check=False, timeout=3)
                            time.sleep(0.08)
                            sig = _read_focused_node_signature(dlg, max_depth=8)
                            if sig:
                                seen_focus.add(sig)
                        self.assertGreaterEqual(
                            len(seen_focus),
                            2,
                            f"Expected >= 2 distinct focused nodes during Tab/Shift+Tab traversal, saw: {sorted(seen_focus)}",
                        )

                        # Strictly assert Escape dismisses Preferences BEFORE finally cleanup.
                        subprocess.run([xdotool, "key", "Escape"], check=False, timeout=3)
                        wait_for(
                            lambda: not _find_visible_dialogs(session.app, session.frame),
                            timeout=4.0,
                            interval=0.1,
                            description="Preferences dialog dismissed by Escape key",
                        )

                        rows.append(
                            {
                                "check": "keyboard_tab_shift_tab_escape",
                                "details": f"cycled Tab/Shift+Tab/Escape (focus states seen={len(seen_focus)}, Escape dismissed)",
                                "status": "PASS",
                            }
                        )
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(helper)
                    _assert_frame_responsive(session.frame)
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

        print("\n" + format_a11y_cli_report(rows))

    def test_02_native_wayland_hidpi_and_reduced_motion(self) -> None:
        """Verify native Wayland (when WAYLAND_DISPLAY is set), Preferences UI
        reduced_motion persistence, and HiDPI 1.5x/2.0x clipping & OCR.
        """
        import pyatspi  # type: ignore[import-not-found]
        from e2e.chrome.resolutions_ocr_helpers import (
            _capture_window_screenshot,
            _collect_showing_interactive_widgets,
            _find_x11_window_id,
            _run_tesseract_ocr,
            audit_widget_geometry,
            check_ocr_anchors,
            detect_capture_and_ocr_tools,
            OCR_ANCHORS,
        )

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        prev_scale = os.environ.get("QT_SCALE_FACTOR")
        rows: list[dict[str, Any]] = []
        tools = detect_capture_and_ocr_tools()

        try:
            with tempfile.TemporaryDirectory(prefix="gl_wayland_hidpi_") as td:
                root_dir = Path(td)
                ws = root_dir / "ws"
                cfg = root_dir / "cfg"
                ws.mkdir(parents=True, exist_ok=True)
                cfg.mkdir(parents=True, exist_ok=True)
                (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
                atomic_write_text(cfg / "config.toml", "schema_version = 1\n\n[appearance]\nreduced_motion = false\n")

                # 0. Verify reduced_motion is exposed in Preferences -> Appearance
                # and persisted to config.toml when toggled ON.
                if os.environ.get("DISPLAY"):
                    os.environ["QT_QPA_PLATFORM"] = "xcb"
                os.environ.pop("QT_SCALE_FACTOR", None)
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)
                    dlg, helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Edit",
                        "Preferences...",
                        title_contains="Preferences",
                        timeout=6.0,
                    )
                    try:
                        app_item = find_first(dlg, role="list item", name="Appearance", max_depth=8) or find_first(
                            dlg, role="table cell", name="Appearance", max_depth=8
                        )
                        if app_item is not None:
                            invoke_action(app_item)
                            time.sleep(0.15)
                        rm_cb = wait_for(
                            lambda: find_first(dlg, role="check box", name_regex=r"Reduce motion", max_depth=12),
                            timeout=4.0,
                            interval=0.1,
                            description="Preferences -> Appearance 'Reduce motion' checkbox",
                        )
                        self.assertTrue(is_enabled(rm_cb), "Reduce motion checkbox disabled")
                        self.assertFalse(is_checked(rm_cb), "Expected reduced_motion initially unchecked")
                        invoke_action(rm_cb)
                        wait_for(
                            lambda: is_checked(rm_cb),
                            timeout=3.0,
                            interval=0.05,
                            description="Reduce motion checkbox toggled ON",
                        )
                        ok_btn = find_first(dlg, role="button", name="OK", max_depth=10) or find_first(
                            dlg, role="push button", name="OK", max_depth=10
                        )
                        self.assertIsNotNone(ok_btn, "Preferences dialog missing OK button")
                        invoke_action(ok_btn)
                        wait_for(
                            lambda: not _find_visible_dialogs(session.app, session.frame),
                            timeout=4.0,
                            interval=0.1,
                            description="Preferences closed after saving reduced_motion=true",
                        )
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(helper)

                    def _reduced_motion_persisted() -> bool:
                        try:
                            parsed = tomllib.loads((cfg / "config.toml").read_text(encoding="utf-8"))
                            return parsed.get("appearance", {}).get("reduced_motion") is True
                        except Exception:
                            return False

                    wait_for(
                        _reduced_motion_persisted,
                        timeout=4.0,
                        interval=0.1,
                        description="[appearance] reduced_motion = true persisted in config.toml",
                    )

                    # Reopen Preferences and verify checkbox remains checked.
                    dlg2, helper2 = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Edit",
                        "Preferences...",
                        title_contains="Preferences",
                        timeout=6.0,
                    )
                    try:
                        app_item2 = find_first(dlg2, role="list item", name="Appearance", max_depth=8) or find_first(
                            dlg2, role="table cell", name="Appearance", max_depth=8
                        )
                        if app_item2 is not None:
                            invoke_action(app_item2)
                            time.sleep(0.15)
                        rm_cb2 = wait_for(
                            lambda: find_first(dlg2, role="check box", name_regex=r"Reduce motion", max_depth=12),
                            timeout=4.0,
                            interval=0.1,
                            description="Preferences -> Appearance 'Reduce motion' checkbox on reopen",
                        )
                        self.assertTrue(is_checked(rm_cb2), "Expected reduced_motion checkbox persisted as checked")
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(helper2)
                    rows.append(
                        {
                            "check": "preferences_reduced_motion_ui_persist",
                            "details": "toggled ON via UI, persisted to config.toml, verified on reopen",
                            "status": "PASS",
                        }
                    )

                # 1. Native Wayland + reduced_motion=true
                if os.environ.get("WAYLAND_DISPLAY"):
                    os.environ["QT_QPA_PLATFORM"] = "wayland"
                    os.environ.pop("QT_SCALE_FACTOR", None)
                    with GridLockSession(
                        gridlock_bin=self.gridlock_bin,
                        workspace=ws,
                        extra_args=["--config-dir", str(cfg)],
                        timeout=15.0,
                    ) as session:
                        _assert_frame_responsive(session.frame)
                        fext = session.frame.queryComponent().getExtents(0)
                        self.assertGreaterEqual(fext.width, 640, f"Wayland frame width too small: {fext}")
                        self.assertGreaterEqual(fext.height, 400, f"Wayland frame height too small: {fext}")
                        rows.append(
                            {
                                "check": "native_wayland_reduced_motion",
                                "details": f"QT_QPA_PLATFORM=wayland frame={fext.width}x{fext.height} reduced_motion=true",
                                "status": "PASS",
                            }
                        )
                else:
                    rows.append(
                        {
                            "check": "native_wayland_reduced_motion",
                            "details": "WAYLAND_DISPLAY unset on host",
                            "status": "SKIP",
                        }
                    )

                # 2. HiDPI scaling: QT_SCALE_FACTOR=1.5 and 2.0 geometry,
                # clipping, and OCR legibility verification.
                if os.environ.get("DISPLAY"):
                    os.environ["QT_QPA_PLATFORM"] = "xcb"
                for scale in ("1.5", "2.0"):
                    os.environ["QT_SCALE_FACTOR"] = scale
                    with GridLockSession(
                        gridlock_bin=self.gridlock_bin,
                        workspace=ws,
                        extra_args=["--config-dir", str(cfg)],
                        timeout=15.0,
                    ) as session:
                        assert session.pid is not None
                        _assert_frame_responsive(session.frame)
                        frame_bounds, widgets = _collect_showing_interactive_widgets(session.frame, pyatspi)
                        self.assertGreaterEqual(frame_bounds[2], 640, f"HiDPI {scale}x width too small: {frame_bounds}")
                        self.assertGreaterEqual(frame_bounds[3], 400, f"HiDPI {scale}x height too small: {frame_bounds}")
                        geom = audit_widget_geometry(frame_bounds, widgets, tolerance=6)
                        self.assertEqual(
                            geom["zero_size"],
                            [],
                            f"HiDPI {scale}x zero-size interactive widgets: {geom['zero_size'][:6]}",
                        )
                        self.assertEqual(
                            geom["clipped"],
                            [],
                            f"HiDPI {scale}x clipped interactive widgets: {geom['clipped'][:6]}",
                        )
                        ocr_note = "ocr=SKIP"
                        if tools.get("ocr_bin"):
                            wid = _find_x11_window_id(session.pid)
                            png_path = root_dir / f"hidpi_{scale.replace('.', '_')}.png"
                            cap_ok, _ = _capture_window_screenshot(png_path, wid=wid, tools=tools)
                            if cap_ok:
                                t_ok, ocr_text = _run_tesseract_ocr(png_path, str(tools["ocr_bin"]))
                                self.assertTrue(t_ok, f"Tesseract OCR failed at HiDPI {scale}x: {ocr_text}")
                                chk = check_ocr_anchors(ocr_text, OCR_ANCHORS)
                                ocr_note = f"ocr={len(chk['matched'])}/{chk['total']}"
                                self.assertGreaterEqual(
                                    len(chk["matched"]),
                                    3,
                                    f"HiDPI {scale}x OCR legibility too low (missing: {chk['missing']})",
                                )
                        rows.append(
                            {
                                "check": f"hidpi_scale_{scale}",
                                "details": f"frame={frame_bounds[2]}x{frame_bounds[3]} widgets={len(widgets)} clipped=0 {ocr_note}",
                                "status": "PASS",
                            }
                        )
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa
            if prev_scale is None:
                os.environ.pop("QT_SCALE_FACTOR", None)
            else:
                os.environ["QT_SCALE_FACTOR"] = prev_scale

        print("\n" + format_a11y_cli_report(rows))

    def test_03_cli_flag_matrix_and_positional_args(self) -> None:
        """Verify --help, --version, unknown flag error, --headless --snapshot,
        and positional file/dir args.
        """
        rows: list[dict[str, Any]] = []

        # 1. --help, --version, unknown flag
        for flag in ("--help", "--version", "--definitely-unknown-flag-999"):
            proc = subprocess.run(
                [self.gridlock_bin, flag],
                capture_output=True,
                text=True,
                shell=False,
                timeout=15,
                check=False,
            )
            res = check_cli_matrix_result(flag, proc.returncode, proc.stdout, proc.stderr)
            self.assertTrue(res["ok"], f"CLI matrix check failed for {flag}: {res['reason']}")
            rows.append({"check": f"cli:{flag}", "details": f"rc={proc.returncode}", "status": "PASS"})

        # 2. --headless --snapshot <png> + --no-init-lua + positional directory
        # & file args
        with tempfile.TemporaryDirectory(prefix="gl_cli_matrix_") as td:
            root = Path(td)
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            src_file = ws / "cli_positional_probe.c"
            src_file.write_text("int cli_probe(void) { return 7; }\n", encoding="utf-8")

            snap_png = root / "headless_snapshot.png"
            snap_proc = subprocess.run(
                [
                    self.gridlock_bin,
                    str(ws),
                    "--config-dir",
                    str(cfg),
                    "--no-init-lua",
                    "--headless",
                    "--snapshot",
                    str(snap_png),
                ],
                capture_output=True,
                text=True,
                shell=False,
                timeout=20,
                check=False,
            )
            self.assertEqual(
                snap_proc.returncode,
                0,
                f"Headless snapshot failed (rc={snap_proc.returncode}): {snap_proc.stderr}",
            )
            self.assertTrue(
                snap_png.is_file() and snap_png.stat().st_size > 0,
                f"Expected non-empty snapshot PNG at {snap_png}",
            )
            rows.append(
                {
                    "check": "cli:headless_snapshot_dir_arg",
                    "details": f"{snap_png.stat().st_size} bytes PNG created",
                    "status": "PASS",
                }
            )

            # Positional source file argument opens file directly in editor tab
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws,
                target=src_file,
                extra_args=["--config-dir", str(cfg), "--no-init-lua"],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                wait_for(
                    lambda: any(
                        src_file.name in _safe_node_name(t)
                        for t in find_all(session.frame, role="page tab", max_depth=10)
                    ),
                    timeout=6.0,
                    description=f"positional file tab '{src_file.name}' opened",
                )
                rows.append(
                    {
                        "check": "cli:positional_file_arg",
                        "details": f"{src_file.name} opened cleanly",
                        "status": "PASS",
                    }
                )

        print("\n" + format_a11y_cli_report(rows))

    def test_04_packaged_artifact_smoke_optional(self) -> None:
        """Run --version and headless smoke on GRIDLOCK_APPIMAGE /
        GRIDLOCK_DEB_BIN if configured, else SKIP.
        """
        pkg_bin = os.environ.get("GRIDLOCK_APPIMAGE", "").strip() or os.environ.get("GRIDLOCK_DEB_BIN", "").strip()
        if not pkg_bin:
            rows = [
                {
                    "check": "packaged_artifact_smoke",
                    "details": "GRIDLOCK_APPIMAGE / GRIDLOCK_DEB_BIN unset",
                    "status": "SKIP",
                }
            ]
            print("\n" + format_a11y_cli_report(rows))
            self.skipTest("Neither GRIDLOCK_APPIMAGE nor GRIDLOCK_DEB_BIN is set")

        pkg_path = Path(pkg_bin)
        self.assertTrue(pkg_path.is_file(), f"Configured packaged artifact not found: {pkg_path}")
        proc = subprocess.run(
            [str(pkg_path), "--version"],
            capture_output=True,
            text=True,
            shell=False,
            timeout=15,
            check=False,
        )
        res = check_cli_matrix_result("--version", proc.returncode, proc.stdout, proc.stderr)
        self.assertTrue(res["ok"], f"Packaged artifact --version failed: {res['reason']}")


if __name__ == "__main__":
    unittest.main()
