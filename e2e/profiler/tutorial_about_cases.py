"""Live GUI E2E tests for TutorialDialog launch, --tutorial-mode, and AboutDialog.

Covers:
  1. Launching a built-in tutorial from ``Help -> Interactive Tutorials...``
     against a temp-staged copy so ``../Gridlock`` stays strictly read-only,
     asserting the tutorial source file opens in the editor and auto-injected
     breakpoints populate the ``Breakpoints`` dock.
  2. Launching GridLock with ``--tutorial-mode`` and verifying the modal
     tutorial catalog opens directly and exits cleanly with status 0 on Cancel.
  3. Opening ``Help -> About GridLock``, asserting Plugin C99 ABI v2.2
     (``0x00020002u``) and compiled feature badges, and clicking
     ``Copy System Info`` to validate the clipboard Markdown payload.
"""

from __future__ import annotations

import os
import platform
import re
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
    GridLockSession,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.debugger.debugger_edge_helpers import _read_breakpoints_dock_cells  # noqa: E402
from e2e.profiler.docs_reference_helpers import activate_gridlock_window  # noqa: E402
from e2e.profiler.docs_theme_import_helpers import (  # noqa: E402
    _collect_dialog_texts,
    _is_showing,
    format_docs_theme_report,
    verify_about_metadata,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _poll_gridlock_app,
    _safe_node_name,
    _terminate_process,
)

PLUGIN_ABI_V22_HEX = 0x00020002
ABI_V22_RE = re.compile(r"Plugin\s+C99\s+ABI\s+v2\.2\b", re.IGNORECASE)
MANDATORY_FEATURE_BADGES: tuple[str, ...] = (
    "DWARF/ELF",
    "OpenMP/OMPD",
    "STAT Stack Trie",
)


def verify_about_abi_and_features(text: str) -> dict[str, Any]:
    """Validate AboutDialog text contains GridLock version, ABI v2.2, and badges.

    Args:
        text: Collected plain text from AboutDialog.

    Returns:
        Dict with ``app``, ``version``, ``abi``, ``abi_hex``, and ``features``.

    Raises:
        AssertionError: If version, ABI v2.2, or compiled feature badges are missing.
    """
    meta = verify_about_metadata(text)
    if not ABI_V22_RE.search(text):
        raise AssertionError(
            f"AboutDialog text missing 'Plugin C99 ABI v2.2' (0x{PLUGIN_ABI_V22_HEX:08x}): "
            f"{text[:400]!r}"
        )
    if "compiled features:" not in text.lower():
        raise AssertionError(f"AboutDialog text missing 'Compiled Features:': {text[:400]!r}")

    missing_badges = [badge for badge in MANDATORY_FEATURE_BADGES if badge not in text]
    if missing_badges:
        raise AssertionError(
            f"AboutDialog missing mandatory compiled feature badges {missing_badges}: "
            f"{text[:400]!r}"
        )

    feat_match = re.search(r"Compiled Features:\*{0,2}\s*([^\n]+)", text, re.IGNORECASE)
    features = (
        [part.strip(" *") for part in feat_match.group(1).split(",") if part.strip(" *")]
        if feat_match
        else list(MANDATORY_FEATURE_BADGES)
    )
    return {
        "app": meta["app"],
        "version": meta["version"],
        "abi": "v2.2",
        "abi_hex": f"0x{PLUGIN_ABI_V22_HEX:08x}u",
        "features": features,
    }


def verify_system_info_markdown(markdown_text: str) -> dict[str, Any]:
    """Validate Markdown payload produced by AboutDialog's Copy System Info button.

    Args:
        markdown_text: Raw clipboard Markdown text.

    Returns:
        Parsed metadata dict returned by ``verify_about_abi_and_features``.

    Raises:
        AssertionError: If Markdown heading, version, ABI v2.2, Qt version, or
            compiled features lines are missing.
    """
    raw = str(markdown_text or "").strip()
    if not raw:
        raise AssertionError("Copied System Info Markdown is empty")
    if "### GridLock System Information" not in raw:
        raise AssertionError(
            f"Copied System Info missing Markdown header '### GridLock System Information': "
            f"{raw[:240]!r}"
        )
    for required_field in (
        "**GridLock Version:**",
        "**Qt Version:**",
        "**Compiler:**",
        "**OS & Architecture:**",
        "**Compiled Features:**",
    ):
        if required_field not in raw:
            raise AssertionError(
                f"Copied System Info Markdown missing {required_field!r}: {raw[:300]!r}"
            )
    return verify_about_abi_and_features(raw)


def stage_isolated_tutorial_tree(
    temp_root: str | Path,
    gridlock_bin: str | Path,
) -> tuple[Path, str, str, tuple[int, ...]]:
    """Stage a temp copy/hardlink of gridlock and tutorial source under temp_root.

    Staging into ``<temp_root>/bin/gridlock`` and ``<temp_root>/tutorial/<file>``
    ensures ``TutorialDialog::onLaunchClicked()`` resolves and compiles the
    tutorial strictly inside ``temp_root`` without writing to ``../Gridlock``.

    Args:
        temp_root: Temporary directory root.
        gridlock_bin: Path to the real GridLock binary.

    Returns:
        Tuple of ``(staged_bin, tutorial_title, source_filename, expected_bp_lines)``.
    """
    root = Path(temp_root).resolve()
    bin_dir = root / "bin"
    tut_dir = root / "tutorial"
    bin_dir.mkdir(parents=True, exist_ok=True)
    tut_dir.mkdir(parents=True, exist_ok=True)

    raw_bin = Path(gridlock_bin)
    src_bin = raw_bin.resolve()
    staged_bin = bin_dir / src_bin.name
    if not staged_bin.exists():
        try:
            os.link(src_bin, staged_bin)
        except OSError:
            shutil.copy2(src_bin, staged_bin)

    arch = platform.machine().lower()
    if arch in ("aarch64", "arm64"):
        title = "ARM64 (AArch64) Assembly, NEON & FPCR Inspection"
        filename = "armv8_asm_demo.s"
        expected_bps: tuple[int, ...] = (114, 154, 161)
    else:
        title = "x86-64 Assembly, Registers & Stack Inspection"
        filename = "x86_64_asm_demo.s"
        expected_bps = (117, 157, 164)

    candidates = [
        raw_bin.parent.parent / "tutorial" / filename,
        REPO_ROOT.parent / "Gridlock" / "tutorial" / filename,
        src_bin.parent.parent / "tutorial" / filename,
    ]
    upstream_src = next((c for c in candidates if c.is_file()), None)
    dest_src = tut_dir / filename
    if upstream_src is not None:
        shutil.copy2(upstream_src, dest_src)
    else:
        # Minimal valid fallback if upstream tutorial directory is absent.
        dest_src.write_text(
            ".global _start\n.text\n_start:\n    mov $60, %rax\n    xor %rdi, %rdi\n    syscall\n",
            encoding="utf-8",
        )
    return staged_bin, title, filename, expected_bps


def read_system_clipboard() -> str:
    """Read the current desktop clipboard text using wl-paste, xsel, or xclip.

    Returns:
        Clipboard string (may be empty if unavailable).
    """
    commands: list[list[str]] = []
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        commands.append([shutil.which("wl-paste") or "wl-paste", "--no-newline"])
    if shutil.which("xsel"):
        commands.append([shutil.which("xsel") or "xsel", "-ob"])
    if shutil.which("xclip"):
        commands.append([shutil.which("xclip") or "xclip", "-o", "-selection", "clipboard"])

    for cmd in commands:
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                shell=False,
                check=False,
                timeout=3.0,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout
        except Exception:
            # Try next clipboard backend when one session bridge is unavailable.
            continue
    return ""


def _clear_system_clipboard() -> None:
    """Clear clipboard before clicking Copy System Info to avoid stale reads."""
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        subprocess.run(
            [shutil.which("wl-copy") or "wl-copy", "--clear"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
            check=False,
            timeout=2.0,
        )
    if shutil.which("xsel"):
        subprocess.run(
            [shutil.which("xsel") or "xsel", "-bc"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
            check=False,
            timeout=2.0,
        )


def _find_tutorial_dialog(app: Any) -> Any:
    """Locate the showing Interactive Tutorials dialog on an AT-SPI2 app."""
    for dlg in find_all(app, role="dialog", max_depth=3):
        if _is_showing(dlg) and "tutorial" in _safe_node_name(dlg).lower():
            return dlg
    return None


class TutorialAndAboutMixin:
    """Live GUI tests for TutorialDialog launch, --tutorial-mode, and AboutDialog."""

    gridlock_bin: str

    def test_02_tutorial_dialog_live_launch_and_breakpoints(self) -> None:
        """Launch a built-in tutorial via Help -> Interactive Tutorials... and
        assert the source file opens in the editor and auto-injected breakpoints
        populate the Breakpoints dock.
        """
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_help_tut_e2e_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            staged_bin, tut_title, tut_filename, expected_bps = stage_isolated_tutorial_tree(
                root, self.gridlock_bin
            )

            env_overrides: dict[str, str] = {}
            if os.environ.get("DISPLAY") and shutil.which("xdotool"):
                env_overrides["QT_QPA_PLATFORM"] = "xcb"

            with mock.patch.dict(os.environ, env_overrides, clear=False):
                with GridLockSession(
                    gridlock_bin=str(staged_bin),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    tut_dlg, tut_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Help",
                        "Interactive Tutorials...",
                        title_contains="Tutorial",
                        timeout=6.0,
                    )
                    try:
                        self.assertIsNotNone(tut_dlg, "Interactive Tutorials dialog not found")
                        tut_list = find_first(tut_dlg, role="list", max_depth=8)
                        self.assertIsNotNone(tut_list, "Tutorial dialog missing catalog list")
                        launch_btn = find_first(
                            tut_dlg, role="button", name="Launch Tutorial", max_depth=8
                        )
                        cancel_btn = find_first(tut_dlg, role="button", name="Cancel", max_depth=8)
                        self.assertIsNotNone(
                            launch_btn, "Tutorial dialog missing Launch Tutorial button"
                        )
                        self.assertIsNotNone(cancel_btn, "Tutorial dialog missing Cancel button")
                        self.assertTrue(is_enabled(launch_btn))

                        initial_text = _collect_dialog_texts(tut_dlg)
                        self.assertGreater(
                            len(initial_text), 40, "Tutorial dialog rendered empty preview"
                        )

                        items = find_all(tut_list, role="list item", max_depth=2)
                        target_idx = next(
                            (
                                idx
                                for idx, it in enumerate(items)
                                if tut_title in _safe_node_name(it)
                            ),
                            -1,
                        )
                        self.assertGreaterEqual(
                            target_idx,
                            0,
                            f"Tutorial catalog missing {tut_title!r} "
                            f"(seen: {[_safe_node_name(it) for it in items]})",
                        )
                        xdo = shutil.which("xdotool")
                        if xdo:
                            proc_w = subprocess.run(
                                [
                                    xdo,
                                    "search",
                                    "--onlyvisible",
                                    "--pid",
                                    str(session.pid),
                                    "--name",
                                    "Interactive Tutorials",
                                ],
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                text=True,
                                shell=False,
                                check=False,
                                timeout=5.0,
                            )
                            wids = [w.strip() for w in proc_w.stdout.splitlines() if w.strip()]
                            if wids:
                                subprocess.run(
                                    [xdo, "windowactivate", "--sync", wids[-1]],
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL,
                                    shell=False,
                                    check=False,
                                    timeout=5.0,
                                )
                            else:
                                activate_gridlock_window(session.pid)
                        tut_list.queryComponent().grabFocus()
                        time.sleep(0.15)
                        if xdo:
                            keys = ["Home"] + (["Down"] * target_idx)
                            subprocess.run(
                                [xdo, "key", "--delay", "30", *keys],
                                shell=False,
                                check=False,
                                timeout=10.0,
                            )
                        else:
                            invoke_action(items[target_idx], "Toggle")

                        def _showing_preview_matches() -> bool:
                            for lbl in find_all(tut_dlg, role="label", max_depth=10):
                                if _is_showing(lbl) and tut_title in _safe_node_name(lbl):
                                    return True
                            return False

                        wait_for(
                            _showing_preview_matches,
                            timeout=4.0,
                            interval=0.1,
                            description=f"TutorialDialog showing preview updated to {tut_title!r}",
                        )

                        invoke_action(launch_btn, "Press")
                        wait_for(
                            lambda: _find_tutorial_dialog(session.app) is None,
                            timeout=6.0,
                            interval=0.1,
                            description="TutorialDialog closed after Launch Tutorial",
                        )
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(tut_helper)

                    wait_for(
                        lambda: any(
                            tut_filename in _safe_node_name(tab)
                            for tab in find_all(session.frame, role="page tab", max_depth=12)
                        ),
                        timeout=10.0,
                        interval=0.15,
                        description=f"tutorial source tab '{tut_filename}' opened in editor",
                    )

                    def _tutorial_bps_populated() -> list[str] | None:
                        cells = _read_breakpoints_dock_cells(session.frame)
                        joined = "\n".join(cells)
                        if all(f"{tut_filename}:{ln}" in joined for ln in expected_bps):
                            return cells
                        return None

                    bp_cells = wait_for(
                        _tutorial_bps_populated,
                        timeout=12.0,
                        interval=0.2,
                        description=f"Breakpoints dock populated with {tut_filename}:{expected_bps}",
                    )
                    rows.append(
                        {
                            "check": "tutorial_live_launch_and_bps",
                            "details": (
                                f"opened {tut_filename}; injected BPs {list(expected_bps)} "
                                f"in Breakpoints dock ({len(bp_cells)} cells)"
                            ),
                            "status": "PASS",
                        }
                    )

                    stop_btn = find_first(session.frame, role="button", name="Stop", max_depth=10)
                    if stop_btn is not None and is_enabled(stop_btn):
                        invoke_action(stop_btn, "Press")
                        time.sleep(0.4)
                    _assert_frame_responsive(session.frame)

        print("\n" + format_docs_theme_report(rows))

    def test_02a_about_dialog_abi_v22_and_copy_system_info(self) -> None:
        """Open Help -> About GridLock, assert Plugin C99 ABI v2.2 (0x00020002u)
        and compiled feature badges, and verify Copy System Info clipboard text.
        """
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_about_e2e_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            env_overrides: dict[str, str] = {}
            if os.environ.get("DISPLAY"):
                env_overrides["QT_QPA_PLATFORM"] = "xcb"

            _clear_system_clipboard()
            with mock.patch.dict(os.environ, env_overrides, clear=False):
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    about_dlg, about_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Help",
                        "About GridLock",
                        title_contains="About",
                        timeout=6.0,
                    )
                    try:
                        about_text = _collect_dialog_texts(about_dlg)
                        meta = verify_about_abi_and_features(about_text)
                        self.assertTrue(
                            any(
                                k in about_text.lower()
                                for k in ("license", "mit", "qt", "copyright", "workstation")
                            ),
                            f"About dialog missing license/metadata text: {about_text[:250]!r}",
                        )
                        rows.append(
                            {
                                "check": "about_dialog_abi_v22_and_badges",
                                "details": (
                                    f"v{meta['version']} ABI={meta['abi']} ({meta['abi_hex']}) "
                                    f"features={len(meta['features'])}"
                                ),
                                "status": "PASS",
                            }
                        )

                        copy_btn = find_first(
                            about_dlg, role="button", name="Copy System Info", max_depth=8
                        )
                        self.assertIsNotNone(
                            copy_btn, "AboutDialog missing 'Copy System Info' button"
                        )
                        self.assertTrue(is_enabled(copy_btn))
                        invoke_action(copy_btn, "Press")

                        wait_for(
                            lambda: find_first(about_dlg, role="button", name="Copied!", max_depth=8)
                            is not None,
                            timeout=3.0,
                            interval=0.05,
                            description="Copy System Info button feedback 'Copied!'",
                        )

                        copied_md = wait_for(
                            lambda: txt if (txt := read_system_clipboard()) else None,
                            timeout=4.0,
                            interval=0.1,
                            description="clipboard populated by Copy System Info",
                        )
                        md_meta = verify_system_info_markdown(copied_md)
                        self.assertEqual(md_meta["version"], meta["version"])
                        rows.append(
                            {
                                "check": "about_copy_system_info_clipboard",
                                "details": (
                                    f"clipboard len={len(copied_md)}; v{md_meta['version']} "
                                    f"ABI={md_meta['abi']}"
                                ),
                                "status": "PASS",
                            }
                        )

                        close_btn = (
                            find_first(about_dlg, role="button", name="OK", max_depth=6)
                            or find_first(about_dlg, role="button", name="Close", max_depth=6)
                        )
                        if close_btn is not None:
                            invoke_action(close_btn, "Press")
                    finally:
                        _dismiss_dialogs(session.app, session.frame)
                        _finish_helper(about_helper)

                    _assert_frame_responsive(session.frame)

        print("\n" + format_docs_theme_report(rows))

    def test_02b_cli_tutorial_mode_flag_launch_and_clean_shutdown(self) -> None:
        """Launch GridLock with --tutorial-mode, verify TutorialDialog opens at
        startup, and assert clicking Cancel exits cleanly with rc=0.
        """
        import pyatspi  # type: ignore[import-not-found]

        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_tut_cli_e2e_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            launch_env = {
                **os.environ,
                "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1",
            }
            proc = subprocess.Popen(
                [self.gridlock_bin, str(ws), "--config-dir", str(cfg), "--tutorial-mode"],
                cwd=str(ws),
                env=launch_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                shell=False,
            )
            try:
                app = _poll_gridlock_app(pyatspi, 15.0, target_pid=proc.pid)
                self.assertIsNotNone(
                    app, f"Timed out waiting for --tutorial-mode process (pid={proc.pid}) in AT-SPI2"
                )
                tut_dlg = wait_for(
                    lambda: _find_tutorial_dialog(app),
                    timeout=10.0,
                    interval=0.1,
                    description="TutorialDialog opened via --tutorial-mode CLI flag",
                )
                tut_list = find_first(tut_dlg, role="list", max_depth=8)
                self.assertIsNotNone(tut_list, "--tutorial-mode dialog missing catalog list")
                items = find_all(tut_list, role="list item", max_depth=2)
                self.assertGreaterEqual(
                    len(items), 5, f"Expected >= 5 built-in tutorials, got {len(items)}"
                )
                launch_btn = find_first(tut_dlg, role="button", name="Launch Tutorial", max_depth=8)
                cancel_btn = find_first(tut_dlg, role="button", name="Cancel", max_depth=8)
                self.assertIsNotNone(launch_btn, "--tutorial-mode dialog missing Launch Tutorial")
                self.assertIsNotNone(cancel_btn, "--tutorial-mode dialog missing Cancel")
                self.assertTrue(is_enabled(launch_btn))

                invoke_action(cancel_btn, "Press")
                # MainWindow::closeEvent may show "Quit GridLock" confirmation alert.
                deadline = time.monotonic() + 8.0
                while proc.poll() is None and time.monotonic() < deadline:
                    alert = find_first(app, role="alert", max_depth=3)
                    if alert is not None and _is_showing(alert):
                        yes_btn = (
                            find_first(alert, role="button", name="Yes", max_depth=6)
                            or find_first(alert, role="button", name="OK", max_depth=6)
                        )
                        if yes_btn is not None:
                            invoke_action(yes_btn, "Press")
                            break
                    time.sleep(0.1)
                rc = proc.wait(timeout=10.0)
                self.assertEqual(
                    rc,
                    0,
                    f"Expected clean rc=0 after canceling --tutorial-mode dialog, got {rc}",
                )
                rows.append(
                    {
                        "check": "cli_tutorial_mode_flag",
                        "details": f"catalog_entries={len(items)}; Cancel exited cleanly (rc=0)",
                        "status": "PASS",
                    }
                )
            finally:
                if proc.poll() is None:
                    _terminate_process(proc)
                try:
                    proc.communicate(timeout=2.0)
                except Exception:
                    # Process pipes may already be closed during cleanup.
                    pass

        print("\n" + format_docs_theme_report(rows))
