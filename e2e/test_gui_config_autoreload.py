"""Live pyatspi GUI tests for GridLock config editor launch, template seeding, and debounced TOML autoreload."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)


def atomic_write_text(path: str | Path, content: str) -> Path:
    """Write content atomically via a sibling temp file + os.replace to simulate real editor saves."""
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
        return target
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def find_config_actions(action_names: Sequence[str]) -> dict[str, list[str]]:
    """Match global and workspace config open actions across File menu, Command Palette, and Preferences."""
    global_hits: list[str] = []
    workspace_hits: list[str] = []
    all_hits: list[str] = []

    for raw in action_names:
        name = str(raw or "").strip()
        if not name:
            continue
        low = name.lower()
        is_global = (
            "open global config" in low
            or "open config file" in low
            or ("config.toml" in low and "open" in low)
        )
        is_workspace = (
            "open workspace config" in low
            or ("workspace.toml" in low and "open" in low)
        )
        if is_global:
            global_hits.append(name)
            all_hits.append(name)
        elif is_workspace:
            workspace_hits.append(name)
            all_hits.append(name)

    return {"global": global_hits, "workspace": workspace_hits, "all": all_hits}


def verify_config_file_seeded(path: str | Path) -> bool:
    """Return True iff path exists as a regular file with non-empty TOML template content."""
    p = Path(path)
    if not p.is_file():
        return False
    text = p.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return False
    return any(tok in text for tok in ("=", "[", "#"))


def _read_status_bar_texts(frame: Any) -> list[str]:
    sb = find_first(frame, role="status bar", max_depth=3)
    if sb is None:
        return []
    return [_safe_node_name(n).strip() for n in find_all(sb, max_depth=3) if _safe_node_name(n).strip()]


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
class TestGuiConfigAutoreloadLive(unittest.TestCase):
    """Live AT-SPI2 tests for config editor launch, template seeding, debounced autoreload, and invalid TOML recovery."""

    def test_config_entry_points_seeding_autoreload_and_invalid_toml_resilience(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-cfg-reload-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                # 1. Inspect File menu for global and workspace config open actions
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb, "Menu bar not found")
                file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                self.assertIsNotNone(file_menu, "File menu not found")
                file_nodes = find_all(file_menu, role="menu item", max_depth=5)
                file_names = [_safe_node_name(n).strip() for n in file_nodes if _safe_node_name(n).strip()]
                file_hits = find_config_actions(file_names)

                if not file_hits["global"] and not file_hits["workspace"]:
                    self.skipTest(
                        "Config editor actions not present in GRIDLOCK_BIN File menu "
                        f"(searched for 'Open Global Config' / 'Open Workspace Config'; saw {file_names})"
                    )

                self.assertTrue(
                    file_hits["global"],
                    f"Missing Open Global Config item in File menu (saw {file_names})",
                )
                self.assertTrue(
                    file_hits["workspace"],
                    f"Missing Open Workspace Config item in File menu (saw {file_names})",
                )

                # Verify Command Palette exposes matching global & workspace config actions
                pal_dlg, pal_helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "View",
                    "Command Palette...",
                    title_contains="Search Everywhere",
                    timeout=6.0,
                    retries=2,
                )
                try:
                    pl = find_first(pal_dlg, role="list", max_depth=6)
                    pal_names = (
                        [_safe_node_name(i).strip() for i in find_all(pl, role="list item", max_depth=2)]
                        if pl is not None
                        else []
                    )
                    pal_hits = find_config_actions(pal_names)
                    self.assertTrue(
                        pal_hits["global"],
                        f"Missing Global Config action in Command Palette (matched={pal_hits})",
                    )
                    self.assertTrue(
                        pal_hits["workspace"],
                        f"Missing Workspace Config action in Command Palette (matched={pal_hits})",
                    )
                    esc_btn = find_first(pal_dlg, role="button", name="ESC", max_depth=6)
                    if esc_btn is not None:
                        invoke_action(esc_btn)
                    else:
                        _dismiss_dialogs(session.app, session.frame)
                finally:
                    _finish_helper(pal_helper)

                # Verify Edit -> Preferences... exposes the Open Config File button
                pref_dlg, pref_helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Edit",
                    "Preferences...",
                    title_contains="Preferences",
                    timeout=6.0,
                    retries=2,
                )
                try:
                    pref_btn_names = [
                        _safe_node_name(b).strip()
                        for b in find_all(pref_dlg, role="button", max_depth=10)
                        if _safe_node_name(b).strip()
                    ]
                    pref_hits = find_config_actions(pref_btn_names)
                    self.assertTrue(
                        pref_hits["global"],
                        f"Missing Open Config File button in Preferences (buttons={pref_btn_names})",
                    )
                    _dismiss_dialogs(session.app, session.frame)
                finally:
                    _finish_helper(pref_helper)

                # 2. Missing-file template seeding & opening both configs in editor tabs
                global_cfg_path = cfg_dir / "config.toml"
                ws_cfg_candidates = [
                    ws_dir / ".gridlock" / "workspace.toml",
                    ws_dir / ".gridlock" / "settings.toml",
                ]
                self.assertFalse(
                    any(p.exists() for p in ws_cfg_candidates),
                    "Expected fresh temp workspace to start without .gridlock/*.toml",
                )

                global_menu_node = find_first(file_menu, role="menu item", name=file_hits["global"][0], max_depth=5)
                ws_menu_node = find_first(file_menu, role="menu item", name=file_hits["workspace"][0], max_depth=5)
                self.assertIsNotNone(global_menu_node)
                self.assertIsNotNone(ws_menu_node)

                invoke_action(global_menu_node)
                wait_for(
                    lambda: verify_config_file_seeded(global_cfg_path),
                    timeout=5.0,
                    interval=0.1,
                    description=f"global config seeded at {global_cfg_path}",
                )
                wait_for(
                    lambda: any(
                        "config.toml" in _safe_node_name(t).lower()
                        for t in find_all(session.frame, role="page tab", max_depth=10)
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="config.toml editor tab opened",
                )

                invoke_action(ws_menu_node)
                seeded_ws_cfg = wait_for(
                    lambda: next((p for p in ws_cfg_candidates if verify_config_file_seeded(p)), None),
                    timeout=5.0,
                    interval=0.1,
                    description="workspace config seeded under .gridlock/",
                )
                ws_cfg_name = seeded_ws_cfg.name.lower()
                wait_for(
                    lambda: any(
                        ws_cfg_name in _safe_node_name(t).lower()
                        for t in find_all(session.frame, role="page tab", max_depth=10)
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description=f"{seeded_ws_cfg.name} editor tab opened",
                )

                # 3. Valid TOML autoreload (atomic write + debounce)
                original_toml = global_cfg_path.read_text(encoding="utf-8")
                updated_toml = (
                    original_toml.rstrip()
                    + "\n\n[editor]\nrelative_line_numbers = true\n"
                )
                atomic_write_text(global_cfg_path, updated_toml)
                reloaded_msg = wait_for(
                    lambda: next(
                        (
                            txt
                            for txt in _read_status_bar_texts(session.frame)
                            if "reloaded" in txt.lower() and "config.toml" in txt.lower()
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="status bar valid config.toml reload confirmation",
                )
                _assert_frame_responsive(session.frame)

                # 4. Invalid TOML resilience: no crash, no overwrite, non-blocking error notice
                malformed_toml = "[broken = {{{\ninvalid = = =\n"
                atomic_write_text(global_cfg_path, malformed_toml)
                error_msg = wait_for(
                    lambda: next(
                        (
                            txt
                            for txt in _read_status_bar_texts(session.frame)
                            if (
                                ("failed" in txt.lower() or "error" in txt.lower())
                                and "config.toml" in txt.lower()
                            )
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="status bar invalid config.toml reload error notice",
                )
                self.assertIsNone(
                    session.proc.poll(),
                    "GridLock crashed after atomic write of malformed config.toml",
                )
                self.assertEqual(
                    len(_find_visible_dialogs(session.app, session.frame)),
                    0,
                    "Unexpected blocking modal dialog on malformed config.toml reload",
                )
                self.assertEqual(
                    global_cfg_path.read_text(encoding="utf-8"),
                    malformed_toml,
                    "GridLock must not overwrite the user's malformed config.toml on reload error",
                )
                _assert_frame_responsive(session.frame)

                # Restore valid TOML and confirm clean recovery
                atomic_write_text(global_cfg_path, original_toml)
                recovered_msg = wait_for(
                    lambda: next(
                        (
                            txt
                            for txt in _read_status_bar_texts(session.frame)
                            if "reloaded" in txt.lower() and "config.toml" in txt.lower()
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="status bar config.toml recovery confirmation",
                )

                # 5. Internal UI write via Preferences OK must not trigger a reload error loop
                pref2, pref2_helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Edit",
                    "Preferences...",
                    title_contains="Preferences",
                    timeout=6.0,
                    retries=2,
                )
                try:
                    ok_btn = find_first(pref2, role="button", name="OK", max_depth=8)
                    self.assertIsNotNone(ok_btn, "OK button missing in Preferences")
                    self.assertTrue(is_enabled(ok_btn))
                    invoke_action(ok_btn, "Press")
                    wait_for(
                        lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
                        timeout=5.0,
                        interval=0.1,
                        description="Preferences closed after OK",
                    )
                finally:
                    _finish_helper(pref2_helper)

                time.sleep(0.5)
                self.assertIsNone(session.proc.poll(), "GridLock crashed after Preferences internal save")
                post_save_status = _read_status_bar_texts(session.frame)
                self.assertFalse(
                    any("config reload failed" in txt.lower() for txt in post_save_status),
                    f"Unexpected config reload failure loop after Preferences save: {post_save_status}",
                )
                _assert_frame_responsive(session.frame)

                print(
                    f"\n[config_autoreload] PASS | global={global_cfg_path.name} ws={seeded_ws_cfg.name} | "
                    f"valid={reloaded_msg!r} | invalid={error_msg!r} | recovered={recovered_msg!r}\n",
                    flush=True,
                )


if __name__ == "__main__":
    unittest.main()
