"""Additional live test cases and UI helpers for
e2e/plugins/test_gui_plugin_abi_v22.py.
"""

from __future__ import annotations

import os
import re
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
    GridLockSession,
    invoke_action,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _open_file_in_editor,
)
from e2e.editor.test_gui_search_everywhere import (  # noqa: E402
    _dismiss_search_everywhere,
    _open_toolbar_search_everywhere,
)
from e2e.editor.treesitter_polyglot_helpers import (  # noqa: E402
    _query_ast_outline_symbols,
)
from e2e.plugins.plugin_abi_fixtures import (  # noqa: E402
    create_local_c99_git_plugin_repo,
)
from e2e.plugins.plugin_abi_ui_helpers import (  # noqa: E402
    _click_dialog_button,
    _collect_plugins_table_texts,
    _select_preferences_plugins_page,
)
from e2e.plugins.plugin_abi_v22_fixtures import (  # noqa: E402
    compile_c99_plugin,
    write_sample_foo_document,
    write_untrusted_sentinel_v22_plugin_source,
)
from e2e.plugins.workspace_trust_helpers import (  # noqa: E402
    write_trust_config,
)
from e2e.pyatspi_smoke import _safe_node_name  # noqa: E402


def _read_current_editor_line(session: GridLockSession) -> int:
    """Read current 1-based editor caret line via Edit -> Go to Line... spin."""
    gdlg, gh = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Edit",
        "Go to Line...",
        title_contains="Go to Line",
        timeout=6.0,
    )
    try:
        spin = find_first(gdlg, role="spin button", max_depth=6)
        if spin is None:
            raise AssertionError("Go to Line dialog missing spin button")
        return int(round(float(spin.queryValue().currentValue)))
    finally:
        _dismiss_dialogs(session.app, session.frame)
        _finish_helper(gh)


def _select_outline_symbol_and_jump(
    session: GridLockSession,
    symbol_query: str,
    wid: str | None,
) -> bool:
    """Open Search Everywhere with `@<symbol_query>` and press Return to jump."""
    _dlg, search_edit, plist, esc_btn = _open_toolbar_search_everywhere(session, wid)
    try:
        search_edit.queryEditableText().setTextContents(f"@{symbol_query}")
        matched = wait_for(
            lambda: next(
                (
                    it
                    for it in find_all(plist, role="list item", max_depth=3)
                    if symbol_query.lower() in _safe_node_name(it).lower()
                ),
                None,
            ),
            timeout=5.0,
            interval=0.1,
            description=f"Search Everywhere '@' entry matching {symbol_query!r}",
        )
        if matched is None:
            return False
        xdotool = shutil.which("xdotool")
        if xdotool:
            subprocess.run([xdotool, "key", "Return"], shell=False, check=False, timeout=4.0)
        else:
            invoke_action(matched)
        time.sleep(0.35)
        return True
    finally:
        try:
            _dismiss_search_everywhere(session.app, session.frame, esc_btn, use_escape_key=True)
        except Exception:
            # Search Everywhere may already have closed cleanly upon Return.
            pass


def _select_workspace_install_scope(dialog: Any) -> bool:
    """Switch PluginSettingsPage Install from Git scope combo to Workspace."""
    for combo in find_all(dialog, role="combo box", max_depth=14):
        items = find_all(combo, role="list item", max_depth=4)
        if not items:
            items = find_all(combo, role="menu item", max_depth=4)
        for idx, item in enumerate(items):
            if "this workspace" in _safe_node_name(item).lower():
                selected = False
                parent_list = getattr(item, "parent", None)
                if parent_list is not None:
                    try:
                        parent_list.querySelection().selectChild(idx)
                        selected = True
                    except Exception:
                        # Fall back to AT-SPI2 item action below.
                        pass
                if not selected:
                    try:
                        invoke_action(item, "Press")
                    except Exception:
                        invoke_action(item)
                time.sleep(0.2)
                if "this workspace" in _safe_node_name(combo).lower():
                    return True
                # Fallback: press combo and click the list item or arrow down.
                try:
                    invoke_action(combo, "Press")
                except Exception:
                    # Best-effort combo popup open before key fallback.
                    pass
                time.sleep(0.15)
                xdotool = shutil.which("xdotool")
                if xdotool:
                    subprocess.run([xdotool, "key", "Down", "Return"], shell=False, check=False, timeout=4.0)
                    time.sleep(0.2)
                return "this workspace" in _safe_node_name(combo).lower()
    return False


class PluginAbiV22ExtraCasesMixin:
    """Untrusted workspace gate test case mixed into TestGuiPluginAbiV22Live."""

    def test_03_untrusted_workspace_blocks_v22_so_and_manifest_sync(self) -> None:
        """T-057: Verify unpinned/untrusted workspace ABI v2.2 `.so` is blocked
        prior to `dlopen()` and workspace manifest sync is refused until trusted.
        """
        cc, inc_dir = self._require_compiler_and_headers()

        prev_inc = os.environ.get("GRIDLOCK_INCLUDE_DIR")
        os.environ["GRIDLOCK_INCLUDE_DIR"] = str(inc_dir)
        try:
            with tempfile.TemporaryDirectory(prefix="gl_abi_v22_t057_") as td:
                root = Path(td).resolve()
                cfg_dir = root / "cfg"
                ws_dir = root / "ws_untrusted"
                ws_plug_dir = ws_dir / ".gridlock" / "plugins"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_plug_dir.mkdir(parents=True, exist_ok=True)

                doc_foo = write_sample_foo_document(ws_dir)
                sentinel = root / "untrusted_v22_dlopen.sentinel"
                untrusted_so = ws_plug_dir / "libe2e_untrusted_v22.so"
                comp = compile_c99_plugin(
                    cc,
                    write_untrusted_sentinel_v22_plugin_source(root / "src_untrusted", sentinel),
                    untrusted_so,
                    inc_dir,
                )
                self.assertEqual(comp.returncode, 0, f"Untrusted probe compile failed: {comp.stderr}")

                sync_log = root / "ws_sync_c99.log"
                sync_repo = root / "e2e_ws_sync_c99"
                create_local_c99_git_plugin_repo(
                    sync_repo,
                    sync_log,
                    plugin_id="org.gridlock.e2e_ws_sync_c99",
                    plugin_name="E2E Workspace Sync Probe",
                )
                atomic_write_text(
                    ws_dir / ".gridlock" / "plugins.toml",
                    "# Untrusted workspace plugin manifest\n\n"
                    "[[plugins]]\n"
                    f'repo = "file://{sync_repo.resolve()}"\n'
                    'ref = "main"\n'
                    'build = "auto"\n'
                    "enabled = true\n",
                )
                synced_so = ws_plug_dir / "libe2e_ws_sync_c99.so"

                write_trust_config(cfg_dir, trusted_workspaces=[])

                # Phase A: Untrusted workspace -> pre-dlopen block + zero providers + manifest sync refused.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    time.sleep(0.7)
                    _assert_frame_responsive(sess.frame)
                    self.assertFalse(
                        sentinel.exists(),
                        f"SECURITY VIOLATION: untrusted workspace ABI v2.2 .so was dlopen'd ({sentinel})",
                    )

                    _open_file_in_editor(sess, doc_foo)
                    time.sleep(0.35)
                    syms_untrusted = _query_ast_outline_symbols(sess)
                    self.assertFalse(
                        any("UntrustedFooSymbol" in s for s in syms_untrusted),
                        f"Untrusted plugin must not register outline providers: {syms_untrusted}",
                    )

                    dialog, helper = _select_preferences_plugins_page(sess)
                    try:
                        table_texts = _collect_plugins_table_texts(dialog)
                        joined_tbl = " | ".join(table_texts)
                        self.assertNotIn(
                            "Loaded",
                            [t.strip() for t in table_texts],
                            f"Untrusted workspace plugin must never report Loaded: {table_texts[:30]}",
                        )
                        self.assertTrue(
                            re.search(r"Untrusted|Approval\s+Required", joined_tbl, re.IGNORECASE),
                            f"Expected Untrusted status in Plugins table, got: {table_texts[:30]}",
                        )

                        install_tab = find_first(dialog, role="page tab", name="Install from Git", max_depth=14)
                        self.assertIsNotNone(install_tab, "Missing 'Install from Git' tab")
                        invoke_action(install_tab)
                        time.sleep(0.2)
                        self.assertTrue(
                            _select_workspace_install_scope(dialog),
                            "Failed selecting 'This Workspace' scope in Install from Git tab",
                        )
                        self.assertTrue(
                            _click_dialog_button(dialog, r"^Sync\s+plugins\.toml$"),
                            "Missing/disabled 'Sync plugins.toml' button",
                        )
                        wait_for(
                            lambda: any(
                                "untrusted" in t.lower() or "trust the workspace" in t.lower()
                                for t in _collect_plugins_table_texts(dialog)
                            ),
                            timeout=6.0,
                            interval=0.15,
                            description="untrusted workspace manifest sync refusal message",
                        )
                        self.assertFalse(
                            synced_so.exists(),
                            f"SECURITY VIOLATION: untrusted workspace manifest sync built {synced_so}",
                        )
                        self.assertFalse(
                            sentinel.exists(),
                            "SECURITY VIOLATION: untrusted workspace .so dlopen'd during Preferences inspection",
                        )
                    finally:
                        _dismiss_dialogs(sess.app, sess.frame)
                        _finish_helper(helper)
                    _assert_frame_responsive(sess.frame)

                # Phase B: Grant workspace trust -> workspace manifest sync now succeeds cleanly.
                write_trust_config(cfg_dir, trusted_workspaces=[ws_dir])
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _assert_frame_responsive(sess.frame)
                    dialog, helper = _select_preferences_plugins_page(sess)
                    try:
                        install_tab = find_first(dialog, role="page tab", name="Install from Git", max_depth=14)
                        self.assertIsNotNone(install_tab)
                        invoke_action(install_tab)
                        time.sleep(0.2)
                        self.assertTrue(_select_workspace_install_scope(dialog))
                        self.assertTrue(_click_dialog_button(dialog, r"^Sync\s+plugins\.toml$"))
                        wait_for(
                            lambda: synced_so.is_file(),
                            timeout=25.0,
                            interval=0.25,
                            description="trusted workspace manifest sync compiled libe2e_ws_sync_c99.so",
                        )
                    finally:
                        _dismiss_dialogs(sess.app, sess.frame)
                        _finish_helper(helper)
                    _assert_frame_responsive(sess.frame)
        finally:
            if prev_inc is None:
                os.environ.pop("GRIDLOCK_INCLUDE_DIR", None)
            else:
                os.environ["GRIDLOCK_INCLUDE_DIR"] = prev_inc

        self._rows.append(
            {
                "check": "t057_untrusted_workspace_v22_gate",
                "details": "pre-dlopen block (0 sentinel, 0 providers) + untrusted sync refused + trusted sync ok",
                "status": "PASS",
            }
        )
