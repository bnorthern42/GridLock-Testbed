#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for Plugin ABI v2.2 `plugin_ide_api.h` 7-hook
provider probe and `lang_pack_template` validation (`T-060`).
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
    GridLockSession,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
)
from e2e.debugger.attach_core_remote_helpers import (  # noqa: E402
    _find_table_by_header_local,
    _select_bottom_build_tab,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _focus_editor_for_tab,
    _invoke_menu,
    _open_file_in_editor,
    _xdo,
)
from e2e.editor.treesitter_polyglot_helpers import (  # noqa: E402
    _query_ast_outline_symbols,
    _run_palette_command,
)
from e2e.plugins.c99_plugin_abi_helpers import (  # noqa: E402
    _find_gridlock_include_dir,
    _live_prereqs,
)
from e2e.plugins.plugin_abi_ui_helpers import (  # noqa: E402
    _click_dialog_button,
    _collect_plugins_table_texts,
    _select_preferences_plugins_page,
    _toggle_plugin_global_checkbox_via_ui,
)
from e2e.plugins.plugin_abi_v22_fixtures import (  # noqa: E402
    compile_c99_plugin,
)
from e2e.plugins.plugin_ide_abi_v22_fixtures import (  # noqa: E402, F401
    find_lang_pack_template_source,
    format_ide_abi_v22_report,
    IDE_HOOK_PAIRS,
    parse_ide_probe_log,
    write_bar_workspace_fixtures,
    write_ide_abi_v22_probe_source,
    write_toy_workspace_fixtures,
)
from e2e.plugins.test_gui_plugin_abi_and_lockfile import (  # noqa: E402
    _resolve_gridlock_root_from_bin,
    run_verify_plugin_cli,
)
from e2e.plugins.workspace_trust_helpers import (  # noqa: E402
    write_trust_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


def _open_refactor_menu_and_find(frame: Any, item_name: str) -> Any | None:
    """Open the top-level Refactor menu (triggering dynamic populateRefactorMenu)
    and return the matching menu item, if present.
    """
    mb = find_first(frame, role="menu bar", max_depth=3)
    ref_menu = find_first(mb, role="menu item", name="Refactor", max_depth=2) if mb else None
    if ref_menu is None:
        return None
    try:
        invoke_action(ref_menu, "Click")
    except Exception:
        try:
            invoke_action(ref_menu)
        except Exception:
            # Best-effort menu open before scanning children.
            pass
    time.sleep(0.25)
    return find_first(ref_menu, role="menu item", name=item_name, max_depth=4)


def _close_open_menus() -> None:
    """Dismiss any open top-level Qt menu popup safely via Escape."""
    xdotool = shutil.which("xdotool")
    if xdotool:
        subprocess.run([xdotool, "key", "Escape"], shell=False, check=False, timeout=3.0)
        time.sleep(0.15)


def _disable_and_hot_reload_plugin(session: GridLockSession) -> None:
    """Toggle Global enable OFF on Preferences -> Plugins, Apply, and Hot-Reload."""
    dialog, helper = _select_preferences_plugins_page(session)
    try:
        toggled = _toggle_plugin_global_checkbox_via_ui(dialog, pid=session.pid)
        if not toggled:
            raise AssertionError("Failed toggling Global plugin enable checkbox in Preferences -> Plugins")
        if not _click_dialog_button(dialog, r"^Apply$"):
            raise AssertionError("Expected enabled Apply button after toggling plugin checkbox")
        time.sleep(0.25)
        reloaded = _click_dialog_button(dialog, r"Hot-Reload\s+Now") or _click_dialog_button(
            dialog, r"Reload\s*/\s*Recompile"
        )
        if not reloaded:
            raise AssertionError("Expected Hot-Reload Now or Reload / Recompile button")
        time.sleep(0.4)
    finally:
        _dismiss_dialogs(session.app, session.frame)
        _finish_helper(helper)


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiPluginIdeAbiV22Live(unittest.TestCase):
    """Live pyatspi E2E tests for ABI v2.2 `plugin_ide_api.h` 7-hook probe and
    `lang_pack_template` validation (`T-060`).
    """

    gridlock_bin: str = ""
    gridlock_root: Path = REPO_ROOT.parent / "Gridlock"
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
        cls.gridlock_root = _resolve_gridlock_root_from_bin(cls.gridlock_bin)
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
            print(f"\n[plugin_ide_abi_v22] Coverage Summary:\n{format_ide_abi_v22_report(cls._rows)}\n", flush=True)

    def _require_compiler_and_headers(self) -> tuple[str, Path]:
        cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("No C compiler (cc/gcc/clang) found for pure-C99 IDE ABI v2.2 probe")
        inc_dir = _find_gridlock_include_dir(self.gridlock_root)
        if inc_dir is None:
            self.skipTest(f"GridLock include/gridlock/plugin_api.h not found under {self.gridlock_root}")
        return cc, inc_dir

    def test_01_ide_abi_v22_all_seven_hooks_live_ui_and_clean_unload(self) -> None:
        """T-060: Compile pure-C99 7-hook IDE probe, verify all 7 hooks register
        and render observable UI/disk side effects, then unload cleanly.
        """
        cc, inc_dir = self._require_compiler_and_headers()

        with tempfile.TemporaryDirectory(prefix="gl_ide_abi_v22_t060_") as td:
            root = Path(td).resolve()
            cfg_dir = root / "cfg"
            plug_dir = cfg_dir / "plugins"
            ws_dir = root / "ws_bar"
            plug_dir.mkdir(parents=True, exist_ok=True)

            _barfile, demo_bar = write_bar_workspace_fixtures(ws_dir)
            probe_log = root / "ide_v22_probe.log"
            src_path = write_ide_abi_v22_probe_source(root / "src", probe_log)
            so_path = plug_dir / "libe2e_ide_v22_probe.so"

            comp = compile_c99_plugin(cc, src_path, so_path, inc_dir)
            self.assertEqual(comp.returncode, 0, f"Pure-C99 7-hook probe compile failed:\n{comp.stderr}")

            vcfg = root / "cfg_verify"
            vcfg.mkdir(parents=True, exist_ok=True)
            vcli = run_verify_plugin_cli(self.gridlock_bin, so_path, config_dir=vcfg)
            self.assertTrue(vcli["passed"], f"Expected --verify-plugin PASS for 7-hook IDE probe: {vcli}")
            self.assertEqual(vcli["abi"], "2.2")
            probe_log.unlink(missing_ok=True)

            write_trust_config(cfg_dir, trusted_workspaces=[ws_dir])

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                if wid:
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.25)

                # 1. Verify all 7 IDE hooks registered with rc=0 and non-zero handles.
                wait_for(
                    lambda: (
                        probe_log.is_file()
                        and not parse_ide_probe_log(probe_log.read_text(encoding="utf-8"))["missing_hooks"]
                    ),
                    timeout=8.0,
                    interval=0.1,
                    description="all 7 gridlock_ide_api_t hooks registered",
                )
                parsed_init = parse_ide_probe_log(probe_log.read_text(encoding="utf-8"))
                self.assertEqual(parsed_init["host_abi"], "0x00020002")
                self.assertEqual(parsed_init["failed_hooks"], [], f"IDE hook failures: {parsed_init}")

                # 2. Verify Project Explorer shows Barfile & demo.bar (Hook 5 file icon active).
                wait_for(
                    lambda: any(
                        "demo.bar" in _safe_node_name(n)
                        for n in find_all(sess.frame, role="table cell", max_depth=10)
                    ),
                    timeout=6.0,
                    interval=0.15,
                    description="demo.bar visible in Project Explorer with BAR icon",
                )

                # 3. Open demo.bar -> test Hook 6 (language metadata '##' comment toggle).
                _open_file_in_editor(sess, demo_bar)
                if wid:
                    _focus_editor_for_tab(sess, wid, demo_bar.name)
                    _xdo("key", "ctrl+Home")
                    time.sleep(0.1)
                _invoke_menu(sess.frame, "Edit", "Toggle Comment")
                time.sleep(0.2)
                _invoke_menu(sess.frame, "File", "Save Source File")
                wait_for(
                    lambda: demo_bar.read_text(encoding="utf-8").startswith("## "),
                    timeout=5.0,
                    interval=0.1,
                    description="Hook 6 language metadata '##' line comment persisted on disk",
                )

                # 4. Test Hook 4 (in-process formatter via Format Document).
                self.assertTrue(_run_palette_command(sess, ">Format Document"))
                wait_for(
                    lambda: parse_ide_probe_log(probe_log.read_text(encoding="utf-8"))["callbacks"].get("formatter", 0)
                    >= 1,
                    timeout=6.0,
                    interval=0.1,
                    description="Hook 4 formatter callback invoked",
                )
                time.sleep(0.2)
                _invoke_menu(sess.frame, "File", "Save Source File")
                wait_for(
                    lambda: "FORMATTED_BAR_OK" in demo_bar.read_text(encoding="utf-8"),
                    timeout=5.0,
                    interval=0.1,
                    description="Hook 4 formatter output FORMATTED_BAR_OK saved to disk",
                )

                # 5. Test Hook 2 (custom Refactor provider action via Refactor menu).
                ref_item = _open_refactor_menu_and_find(sess.frame, "BarLang: Insert Banner")
                self.assertIsNotNone(ref_item, "Custom plugin action 'BarLang: Insert Banner' missing in Refactor menu")
                self.assertTrue(is_enabled(ref_item), "Expected 'BarLang: Insert Banner' enabled in Refactor menu")
                invoke_action(ref_item)
                _close_open_menus()
                wait_for(
                    lambda: parse_ide_probe_log(probe_log.read_text(encoding="utf-8"))["callbacks"].get(
                        "refactor_plan", 0
                    )
                    >= 1,
                    timeout=6.0,
                    interval=0.1,
                    description="Hook 2 refactor plan_action callback invoked",
                )
                time.sleep(0.2)
                _invoke_menu(sess.frame, "File", "Save Source File")
                wait_for(
                    lambda: "## BAR_REFACTOR_BANNER" in demo_bar.read_text(encoding="utf-8"),
                    timeout=5.0,
                    interval=0.1,
                    description="Hook 2 refactor edit '## BAR_REFACTOR_BANNER' saved to disk",
                )

                # 6. Test Hook 1 (Build provider) + Hook 7 (Diagnostic parser) via Tools -> Build Target.
                _select_bottom_build_tab(sess.frame)
                _invoke_menu(sess.frame, "Tools", "Build Target")
                wait_for(
                    lambda: (
                        (cb := parse_ide_probe_log(probe_log.read_text(encoding="utf-8"))["callbacks"]).get(
                            "build_emit", 0
                        )
                        >= 1
                        and cb.get("diag_parse", 0) >= 1
                    ),
                    timeout=14.0,
                    interval=0.2,
                    description="Hook 1 build_emit and Hook 7 diag_parse callbacks",
                )
                diag_tbl = wait_for(
                    lambda: _find_table_by_header_local(sess.frame, "Severity", max_depth=16),
                    timeout=6.0,
                    interval=0.15,
                    description="Build Diagnostics table populated",
                )

                def _has_bar_diag_row() -> bool:
                    ti = diag_tbl.queryTable()
                    for r in range(int(ti.nRows)):
                        row_txt = " ".join(
                            _safe_node_name(ti.getAccessibleAt(r, c))
                            for c in range(min(4, int(ti.nColumns)))
                            if ti.getAccessibleAt(r, c) is not None
                        )
                        if "demo.bar" in row_txt and "4" in row_txt and "synthetic plugin diag" in row_txt:
                            return True
                    return False

                wait_for(
                    _has_bar_diag_row,
                    timeout=8.0,
                    interval=0.2,
                    description="Hook 7 parsed diagnostic row (demo.bar:4 'synthetic plugin diag') in Build Diagnostics",
                )

                # 7. Unload plugin via Preferences -> Plugins -> assert all adapters tear down cleanly.
                fmt_calls_before_unload = parse_ide_probe_log(probe_log.read_text(encoding="utf-8"))["callbacks"].get(
                    "formatter", 0
                )
                _disable_and_hot_reload_plugin(sess)
                wait_for(
                    lambda: (
                        (p := parse_ide_probe_log(probe_log.read_text(encoding="utf-8")))["shutdown"]
                        and not p["missing_destroys"]
                    ),
                    timeout=8.0,
                    interval=0.15,
                    description="shutdown + all 4 destroy_user_data callbacks on unload",
                )

                # Verify custom Refactor entry disappeared & post-unload UI ops do not crash.
                gone_item = _open_refactor_menu_and_find(sess.frame, "BarLang: Insert Banner")
                _close_open_menus()
                self.assertIsNone(gone_item, "Dangling 'BarLang: Insert Banner' menu item remained after unload")
                self.assertTrue(_run_palette_command(sess, ">Format Document"))
                time.sleep(0.3)
                fmt_calls_after_unload = parse_ide_probe_log(probe_log.read_text(encoding="utf-8"))["callbacks"].get(
                    "formatter", 0
                )
                self.assertEqual(
                    fmt_calls_after_unload,
                    fmt_calls_before_unload,
                    "Unloaded formatter callback must not run after plugin teardown",
                )
                _assert_frame_responsive(sess.frame)

        self._rows.extend(
            [
                {
                    "check": "t060_ide_7_hooks_registered",
                    "details": "build, refactor, lsp, formatter, file_icon, lang_metadata, diag_parser all rc=0",
                    "status": "PASS",
                },
                {
                    "check": "t060_ide_live_ui_side_effects",
                    "details": "## comment, FORMATTED_BAR_OK, ## BAR_REFACTOR_BANNER, BarBuild -> demo.bar:4 diag row",
                    "status": "PASS",
                },
                {
                    "check": "t060_ide_clean_unload_teardown",
                    "details": "shutdown + 4/4 destroy_user_data fired; refactor item removed; post-unload Format ok",
                    "status": "PASS",
                },
            ]
        )

    def test_02_lang_pack_template_copy_compile_load_and_unload(self) -> None:
        """T-060: Copy ../Gridlock/plugins/examples/lang_pack_template into temp
        dir, compile strict C99, load in isolated config-dir, verify live ToyLang
        hooks, and unload cleanly.
        """
        cc, inc_dir = self._require_compiler_and_headers()
        template_c = find_lang_pack_template_source(self.gridlock_root)
        if template_c is None:
            self.skipTest(
                f"plugins/examples/lang_pack_template/lang_pack_template.c not found under {self.gridlock_root}"
            )

        with tempfile.TemporaryDirectory(prefix="gl_lang_pack_tpl_") as td:
            root = Path(td).resolve()
            tpl_copy_dir = root / "lang_pack_template_copy"
            shutil.copytree(template_c.parent, tpl_copy_dir)
            copied_c = tpl_copy_dir / "lang_pack_template.c"
            self.assertTrue(copied_c.is_file())

            cfg_dir = root / "cfg"
            plug_dir = cfg_dir / "plugins"
            ws_dir = root / "ws_toy"
            plug_dir.mkdir(parents=True, exist_ok=True)
            _toyfile, hello_toy = write_toy_workspace_fixtures(ws_dir)
            so_path = plug_dir / "liblang_pack_template.so"

            comp = subprocess.run(
                [
                    cc,
                    "-std=c99",
                    "-Wall",
                    "-Wextra",
                    "-Wpedantic",
                    "-Werror",
                    "-shared",
                    "-fPIC",
                    "-fvisibility=hidden",
                    "-O0",
                    "-g",
                    f"-I{inc_dir}",
                    str(copied_c),
                    "-o",
                    str(so_path),
                ],
                capture_output=True,
                text=True,
                shell=False,
                timeout=20,
                check=False,
            )
            self.assertEqual(comp.returncode, 0, f"lang_pack_template strict C99 compile failed:\n{comp.stderr}")
            so_path.chmod(0o755)

            vcfg = root / "cfg_verify"
            vcfg.mkdir(parents=True, exist_ok=True)
            vcli = run_verify_plugin_cli(self.gridlock_bin, so_path, config_dir=vcfg)
            self.assertTrue(vcli["passed"], f"Expected --verify-plugin PASS for lang_pack_template: {vcli}")
            self.assertEqual(vcli["abi"], "2.2")

            write_trust_config(cfg_dir, trusted_workspaces=[ws_dir])
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                if wid:
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.25)

                dialog, helper = _select_preferences_plugins_page(sess)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    joined = " | ".join(texts)
                    self.assertIn("ToyLang Language Pack Template", joined)
                    self.assertIn("Loaded", [t.strip() for t in texts])
                finally:
                    _dismiss_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)

                _open_file_in_editor(sess, hello_toy)

                def _poll_toy_outline() -> list[str] | None:
                    syms = _query_ast_outline_symbols(sess)
                    return syms if any("toy_compute" in s for s in syms) else None

                wait_for(
                    _poll_toy_outline,
                    timeout=6.0,
                    interval=0.2,
                    description="ToyLang '@toy_compute' outline entry populated",
                )

                # Verify ToyLang's custom Refactor action is present while loaded.
                toy_ref = _open_refactor_menu_and_find(sess.frame, "Insert ToyLang Doc Header")
                _close_open_menus()
                self.assertIsNotNone(toy_ref, "Expected 'Insert ToyLang Doc Header' in Refactor menu while loaded")

                # Exercise ToyLang formatter (trims trailing whitespace) + Save.
                self.assertTrue(_run_palette_command(sess, ">Format Document"))
                time.sleep(0.25)
                _invoke_menu(sess.frame, "File", "Save Source File")
                wait_for(
                    lambda: not any(ln.endswith("   ") for ln in hello_toy.read_text(encoding="utf-8").splitlines()),
                    timeout=5.0,
                    interval=0.1,
                    description="ToyLang formatter trimmed trailing spaces in hello.toy",
                )

                # Unload ToyLang cleanly and verify its Refactor adapter is removed without crash.
                _disable_and_hot_reload_plugin(sess)
                wait_for(
                    lambda: (
                        (item := _open_refactor_menu_and_find(sess.frame, "Insert ToyLang Doc Header")) is None
                        and (_close_open_menus() or True)
                    ),
                    timeout=6.0,
                    interval=0.3,
                    description="ToyLang 'Insert ToyLang Doc Header' removed from Refactor menu after unload",
                )
                _assert_frame_responsive(sess.frame)

        self._rows.append(
            {
                "check": "t060_lang_pack_template",
                "details": "temp copy compiled -std=c99 -Wpedantic -Werror -> Loaded -> @toy_compute + trim fmt -> unloaded ok",
                "status": "PASS",
            }
        )


if __name__ == "__main__":
    unittest.main()
