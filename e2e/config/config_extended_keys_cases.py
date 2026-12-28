"""Live AT-SPI2 mixin tests for extended config.toml keys and restartRequired.

Mixed into ``TestGuiConfigAutoreloadLive`` in
``e2e/config/test_gui_config_autoreload.py`` (T-049).
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.all_dialogs_helpers import _is_showing  # noqa: E402
from e2e.chrome.all_dialogs_prefs_pages_cases import _click_prefs_category  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_checked,
    wait_for,
)
from e2e.config.config_autoreload_helpers import (  # noqa: E402
    atomic_write_text,
    build_extended_config_toml,
    parse_restart_required_status,
)
from e2e.config.sessions_resilience_helpers import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
    find_visible_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


def _read_status_bar_texts(frame: Any) -> list[str]:
    sb = find_first(frame, role="status bar", max_depth=3)
    if sb is None:
        return []
    return [
        _safe_node_name(n).strip()
        for n in find_all(sb, max_depth=3)
        if _safe_node_name(n).strip()
    ]


class ConfigExtendedKeysCasesMixin:
    """Mixin verifying extended config.toml keys and restartRequired notices."""

    def test_03_extended_config_toml_keys_and_restart_required_indicator(
        self: Any,
    ) -> None:
        """Load all 14 untested config.toml sections cleanly, assert live UI
        reflection, and verify restartRequired status indicator on hot-reload.
        """
        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl-cfg-ext-") as tmp:
                root = Path(tmp).resolve()
                cfg_dir = root / "cfg"
                ws_dir = root / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                (ws_dir / "visible_probe.c").write_text(
                    "int main(void) { return 0; }\n", encoding="utf-8"
                )
                (ws_dir / ".e2e_hidden_probe").write_text(
                    "hidden_sentinel\n", encoding="utf-8"
                )

                cfg_path = cfg_dir / "config.toml"
                initial_toml = build_extended_config_toml(
                    ws_dir,
                    gdb_path="gdb",
                    clangd_path="clangd",
                    disabled_ids=(),
                    default_ranks=4,
                    show_hidden_files=True,
                    inlay_enabled=False,
                    inlay_hide_in_zen=False,
                    show_edge_column=False,
                )
                atomic_write_text(cfg_path, initial_toml)
                parsed_init = tomllib.loads(initial_toml)
                for req_sec in (
                    "toolbar",
                    "appearance",
                    "theme",
                    "debugger",
                    "ui",
                    "terminal",
                    "workspace",
                    "logging",
                    "editor",
                    "caliper",
                    "plugins",
                ):
                    self.assertIn(req_sec, parsed_init)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    assert sess.pid is not None
                    _assert_frame_responsive(sess.frame)

                    # 1. Verify [debugger] default_ranks=4, [toolbar]
                    # show_execution_button_labels=true, and [terminal]
                    # font_size=12 reflected in Preferences UI.
                    dlg, helper = _open_menu_dialog(
                        sess.app,
                        sess.frame,
                        sess.pid,
                        "Edit",
                        "Preferences...",
                        title_contains="Preferences",
                        timeout=8.0,
                    )
                    try:
                        self.assertTrue(_click_prefs_category(dlg, "Debugger"))
                        wait_for(
                            lambda: any(
                                _is_showing(sp)
                                and int(round(sp.queryValue().currentValue))
                                == 4
                                for sp in find_all(
                                    dlg, role="spin button", max_depth=14
                                )
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="[debugger] default_ranks=4 in Preferences -> Debugger",
                        )

                        self.assertTrue(_click_prefs_category(dlg, "Terminal"))
                        wait_for(
                            lambda: any(
                                _is_showing(sp)
                                and int(round(sp.queryValue().currentValue))
                                == 12
                                for sp in find_all(
                                    dlg, role="spin button", max_depth=14
                                )
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="[terminal] font_size=12 in Preferences -> Terminal",
                        )

                        self.assertTrue(_click_prefs_category(dlg, "Toolbar"))
                        wait_for(
                            lambda: any(
                                _is_showing(cb)
                                and "execution" in _safe_node_name(cb).lower()
                                and is_checked(cb)
                                for cb in find_all(
                                    dlg, role="check box", max_depth=14
                                )
                            )
                            and any(
                                _is_showing(combo)
                                and _safe_node_name(combo).strip() == "Large"
                                for combo in find_all(
                                    dlg, role="combo box", max_depth=14
                                )
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="[toolbar] show_execution_button_labels=true & size=Large in Preferences -> Toolbar",
                        )

                        cancel_btn = find_first(
                            dlg, role="push button", name="Cancel", max_depth=10
                        ) or find_first(
                            dlg, role="button", name="Cancel", max_depth=10
                        )
                        self.assertIsNotNone(cancel_btn)
                        invoke_action(cancel_btn)
                        wait_for(
                            lambda: find_visible_dialog(
                                sess.app, sess.frame, title_contains="Preferences"
                            )
                            is None,
                            timeout=5.0,
                            interval=0.1,
                            description="Preferences closed after key inspection",
                        )
                    finally:
                        _dismiss_dialogs(sess.app, sess.frame)
                        _finish_helper(helper)

                    # 2. Verify [workspace] show_hidden_files = true exposes
                    # .e2e_hidden_probe in Project / Files dock.
                    proj_dock = find_first(
                        sess.frame,
                        role="panel",
                        name="Project / Files",
                        max_depth=4,
                    )
                    self.assertIsNotNone(proj_dock, "Project / Files dock missing")
                    wait_for(
                        lambda: any(
                            ".e2e_hidden_probe" in _safe_node_name(c)
                            for c in find_all(
                                proj_dock, role="table cell", max_depth=8
                            )
                        ),
                        timeout=6.0,
                        interval=0.15,
                        description="[workspace] show_hidden_files=true shows dotfiles",
                    )

                    # 3. Verify [editor.inlay_hints] enabled = false reflected
                    # in View -> Editor Overlays & Hints -> Show LSP Inlay Hints.
                    mb = find_first(sess.frame, role="menu bar", max_depth=3)
                    view_menu = find_first(
                        mb, role="menu item", name="View", max_depth=2
                    )
                    inlay_act = find_first(
                        view_menu,
                        role="menu item",
                        name="Show LSP Inlay Hints",
                        max_depth=5,
                    )
                    self.assertIsNotNone(
                        inlay_act, "Show LSP Inlay Hints menu action missing"
                    )
                    self.assertFalse(
                        is_checked(inlay_act),
                        "[editor.inlay_hints] enabled=false should uncheck Show LSP Inlay Hints",
                    )

                    # 4. Mutate restartRequired keys via atomic config.toml
                    # writes and assert restartRequired status indicator fires.
                    restart_cases = (
                        (
                            "debugger.gdb_path",
                            build_extended_config_toml(
                                ws_dir,
                                gdb_path="/usr/bin/gdb",
                                clangd_path="clangd",
                                disabled_ids=(),
                            ),
                        ),
                        (
                            "lsp.clangd_path",
                            build_extended_config_toml(
                                ws_dir,
                                gdb_path="/usr/bin/gdb",
                                clangd_path="/usr/bin/clangd",
                                disabled_ids=(),
                            ),
                        ),
                        (
                            "plugins.disabled_ids",
                            build_extended_config_toml(
                                ws_dir,
                                gdb_path="/usr/bin/gdb",
                                clangd_path="/usr/bin/clangd",
                                disabled_ids=("org.example.restart_probe",),
                            ),
                        ),
                    )
                    for expected_key, next_toml in restart_cases:
                        time.sleep(0.25)
                        atomic_write_text(cfg_path, next_toml)
                        wait_for(
                            lambda want=expected_key: want
                            in parse_restart_required_status(
                                _read_status_bar_texts(sess.frame)
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description=(
                                f"restartRequired status notice for {expected_key}"
                            ),
                        )
                    _assert_frame_responsive(sess.frame)
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa
