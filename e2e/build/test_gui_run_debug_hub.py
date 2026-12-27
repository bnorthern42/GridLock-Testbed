#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for GridLock's unified `Run / Debug Configurations`
hub, `+ Template` dynamic provider list, `Before Launch` pipeline ordering &
persistence, legacy `Default Target` migration, and native Execution Targets
(`Local Host`, `Container (Docker / Podman)`, `LXD / LXC Container`,
`Remote (SSH / gdbserver)`) UI/trust/security gates (Prompt 118).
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

from e2e.build.build_wizard_helpers import (  # noqa: E402
    _assert_zero_orphan_pids,
    _live_prereqs,
    _read_node_text,
)
from e2e.build.run_debug_hub_fixtures import (  # noqa: E402, F401
    assert_zero_sentinels_tripped,
    EXEC_TARGET_STUB_TOOLS,
    EXPECTED_HUB_TEMPLATES,
    EXTERNAL_TOOLCHAIN_ENV_VAR,
    format_run_debug_hub_report,
    run_opt_in_container_lxd_probe,
    should_run_external_toolchains,
    verify_before_launch_steps_persisted,
    verify_execution_target_persisted,
    verify_no_plaintext_passwords_in_settings,
    write_exec_target_sentinel_stubs,
    write_legacy_default_target_workspace,
)
from e2e.chrome.test_gui_all_dialogs import (  # noqa: E402
    _finish_helper,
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
from e2e.config.sessions_resilience_helpers import (  # noqa: E402
    _trigger_menu_subprocess,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _snapshot_child_pids,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


def _is_showing(node: Any) -> bool:
    """Return True if an AT-SPI2 node currently reports the `showing` state."""
    if node is None:
        return False
    return "showing" in {s.lower() for s in get_state_names(node)}


def _is_tab_visible(tab: Any) -> bool:
    """Return True when a Qt QTabBar page tab is both showing and non-zero size."""
    if not _is_showing(tab):
        return False
    try:
        import pyatspi  # type: ignore[import-not-found]

        bb = tab.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        return bb.width > 2 and bb.height > 2
    except Exception:
        # Qt6 hidden QTabBar tabs (setTabVisible(false)) raise NotImplementedError
        # on queryComponent(); treat them as hidden.
        return False


def _find_combo_with_option(root: Any, option_substr: str, *, max_depth: int = 16) -> Any | None:
    """Find a QComboBox under `root` whose current text or dropdown items match `option_substr`."""
    needle = option_substr.lower()
    for cb in find_all(root, role="combo box", max_depth=max_depth):
        if needle in _safe_node_name(cb).lower():
            return cb
        for it in find_all(cb, role="list item", max_depth=5):
            if needle in _safe_node_name(it).lower():
                return cb
    return None


def _add_template_via_popup(
    session: GridLockSession,
    dlg: Any,
    tmpl_btn: Any,
    query: str,
) -> None:
    """Click `+ Template`, verify the popup opens, filter by `query`, and press Return."""
    import pyatspi  # type: ignore[import-not-found]

    xdotool = shutil.which("xdotool")
    if not xdotool:
        raise AssertionError("xdotool required to open QToolButton::InstantPopup menu cleanly")
    wids_before = set(
        subprocess.check_output([xdotool, "search", "--pid", str(session.pid)], text=True).split()
    )
    dlg_wid = next(
        (
            w
            for w in wids_before
            if "Run / Debug" in subprocess.check_output([xdotool, "getwindowname", w], text=True)
        ),
        None,
    )
    if dlg_wid is None:
        raise AssertionError("Run / Debug Configurations X11 window not found")
    dbb = dlg.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    bbb = tmpl_btn.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    rx = int(bbb.x - dbb.x + max(6, bbb.width // 2))
    ry = int(bbb.y - dbb.y + max(4, bbb.height // 2))
    subprocess.run([xdotool, "windowactivate", "--sync", dlg_wid], shell=False, check=False, timeout=4.0)
    time.sleep(0.12)
    subprocess.run(
        [xdotool, "mousemove", "--window", dlg_wid, str(rx), str(ry), "click", "1"],
        shell=False,
        check=False,
        timeout=4.0,
    )
    wait_for(
        lambda: len(
            set(subprocess.check_output([xdotool, "search", "--pid", str(session.pid)], text=True).split())
            - wids_before
        )
        > 0,
        timeout=4.0,
        interval=0.1,
        description="+ Template popup window opened",
    )
    time.sleep(0.15)
    subprocess.run([xdotool, "type", "--delay", "25", query], shell=False, check=False, timeout=4.0)
    time.sleep(0.15)
    subprocess.run([xdotool, "key", "Return"], shell=False, check=False, timeout=4.0)
    time.sleep(0.25)


def _open_run_debug_hub_modal(session: GridLockSession) -> tuple[Any, Any]:
    """Open `Debug -> Attach & Launch -> Run / Debug Configurations...`."""
    assert session.pid is not None
    helper = _trigger_menu_subprocess(
        session.pid,
        "Debug",
        "Attach & Launch",
        "Run / Debug Configurations...",
    )
    try:
        dlg = wait_for(
            lambda: next(
                (
                    w
                    for w in _safe_children(session.app)
                    if _safe_node_role(w).lower() == "dialog"
                    and "run / debug configurations" in _safe_node_name(w).lower()
                ),
                None,
            ),
            timeout=8.0,
            interval=0.1,
            description="Run / Debug Configurations modal opened",
        )
        return dlg, helper
    except Exception:
        _finish_helper(helper)
        raise


def _close_hub_by_button(session: GridLockSession, dlg: Any, button_name: str) -> None:
    """Click `button_name` in `Run / Debug Configurations` and wait for close."""
    btn = find_first(dlg, role="button", name=button_name, max_depth=10)
    if btn is None:
        btn = next(
            (
                b
                for b in find_all(dlg, role="button", max_depth=10)
                if button_name.lower() in _safe_node_name(b).lower()
            ),
            None,
        )
    if btn is None:
        raise AssertionError(f"Button {button_name!r} not found in Run / Debug Configurations")
    invoke_action(btn)
    wait_for(
        lambda: all(
            "run / debug configurations" not in _safe_node_name(w).lower()
            for w in _safe_children(session.app)
            if _safe_node_role(w).lower() == "dialog"
        ),
        timeout=8.0,
        interval=0.1,
        description="Run / Debug Configurations closed",
    )


def _select_hub_tab(dlg: Any, tab_name: str) -> Any:
    """Select a tab by name inside `Configuration Sections`."""
    tab = find_first(dlg, role="page tab", name=tab_name, max_depth=10)
    if tab is None:
        tab = next(
            (
                t
                for t in find_all(dlg, role="page tab", max_depth=10)
                if tab_name.lower() in _safe_node_name(t).lower()
            ),
            None,
        )
    if tab is None:
        seen = [_safe_node_name(t) for t in find_all(dlg, role="page tab", max_depth=10)]
        raise AssertionError(f"Tab {tab_name!r} not found in Run / Debug Configurations (seen: {seen})")
    if "selected" not in get_state_names(tab):
        invoke_action(tab)
        wait_for(
            lambda: "selected" in get_state_names(tab),
            timeout=4.0,
            interval=0.1,
            description=f"Tab {tab_name!r} selected",
        )
    return tab


def _select_combo_option(combo: Any, option_substr: str) -> None:
    """Select a QComboBox option by substring using AT-SPI2 + xdotool keys."""
    items = find_all(combo, role="list item", max_depth=5)
    target_idx = next(
        (idx for idx, it in enumerate(items) if option_substr.lower() in _safe_node_name(it).lower()),
        -1,
    )
    if target_idx < 0:
        seen = [_safe_node_name(it) for it in items]
        raise AssertionError(f"Combo option matching {option_substr!r} not found (seen: {seen})")
    if option_substr.lower() in _safe_node_name(combo).lower():
        return
    xdotool = shutil.which("xdotool")
    if not xdotool:
        raise AssertionError("xdotool required to switch QComboBox cleanly on X11")
    invoke_action(combo)
    time.sleep(0.2)
    keys = ["Home"] + (["Down"] * target_idx) + ["Return"]
    subprocess.run([xdotool, "key", "--delay", "45", *keys], shell=False, check=False, timeout=5.0)
    wait_for(
        lambda: option_substr.lower() in _safe_node_name(combo).lower(),
        timeout=5.0,
        interval=0.1,
        description=f"Combo box switched to {option_substr!r}",
    )


def _wait_showing_button(dlg: Any, name: str, description: str, timeout: float = 4.0) -> Any:
    """Wait for a button matching `name` inside `dlg` to become showing."""
    return wait_for(
        lambda: next(
            (b for b in find_all(dlg, role="button", name=name, max_depth=18) if _is_showing(b)),
            None,
        ),
        timeout=timeout,
        interval=0.1,
        description=description,
    )


def _table_step_labels(table_node: Any) -> list[str]:
    """Extract ordered step labels from column 1 of BeforeLaunchStepsWidget."""
    cells = [_safe_node_name(c).strip() for c in find_all(table_node, role="table cell", max_depth=5)]
    # 3 columns per row: On (checkbox), Step (label), Target / Arguments
    return [cells[i] for i in range(1, len(cells), 3) if cells[i]]


def _collect_showing_labels(dlg: Any) -> list[str]:
    """Collect text/names of all currently showing labels inside `dlg`."""
    out: list[str] = []
    for lbl in find_all(dlg, role="label", max_depth=18):
        if not _is_showing(lbl):
            continue
        txt = (_read_node_text(lbl) or _safe_node_name(lbl)).strip()
        if txt:
            out.append(txt)
    return out


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiRunDebugHubLive(unittest.TestCase):
    """Live pyatspi E2E tests for unified Run / Debug Configurations hub and
    native Execution Targets (`Local Host`, Container, LXD/LXC, Remote SSH).
    """

    gridlock_bin: str = ""
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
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
            print(
                f"\n[run_debug_hub] Coverage Summary:\n{format_run_debug_hub_report(cls._rows)}\n",
                flush=True,
            )

    def _record(self, area: str, check: str, details: str, status: str = "PASS") -> None:
        self._rows.append({"area": area, "check": check, "status": status, "details": details})

    def test_01_unified_hub_templates_before_launch_and_legacy_migration(self) -> None:
        """Verify legacy Default Target migration, dynamic + Template list,
        default Build Before Launch step, and + / Up / Down / - persistence.
        """
        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_hub_bl_") as td:
                root = Path(td).resolve()
                cfg_dir = root / "cfg"
                ws_dir = root / "ws"
                cfg_dir.mkdir()
                write_legacy_default_target_workspace(ws_dir)

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _assert_frame_responsive(sess.frame)
                    dlg, helper = _open_run_debug_hub_modal(sess)
                    try:
                        # 1. Verify legacy Default Target loaded cleanly.
                        name_edit = find_first(dlg, role="text", name="Configuration name", max_depth=12)
                        args_edit = find_first(dlg, role="text", name="Program Arguments", max_depth=14)
                        self.assertIsNotNone(name_edit, "Configuration name input missing")
                        self.assertIsNotNone(args_edit, "Program Arguments input missing")
                        self.assertIn("Default Target", _read_node_text(name_edit))
                        self.assertEqual(_read_node_text(args_edit).strip(), "--legacy-flag 7")
                        self._record("RunDebugHub", "legacy_default_target", "Migrated Default Target + --legacy-flag 7")

                        # 2. Verify dynamic built-in providers populate from BuildSystemRegistry
                        #    and + Template popup creates a new provider config via keyboard filter.
                        prov_combo = _find_combo_with_option(dlg, "Rust (Cargo)", max_depth=12)
                        self.assertIsNotNone(prov_combo, "Provider/Type combo missing in Run / Debug Configurations")
                        prov_items = [_safe_node_name(it).strip() for it in find_all(prov_combo, role="list item", max_depth=5)]
                        for expected_tmpl in EXPECTED_HUB_TEMPLATES:
                            self.assertIn(
                                expected_tmpl,
                                prov_items,
                                f"Missing built-in template {expected_tmpl!r} in provider templates: {prov_items}",
                            )
                        tmpl_btn = find_first(dlg, role="push button menu", name="Add configuration from template", max_depth=12)
                        if tmpl_btn is None:
                            tmpl_btn = find_first(dlg, name="Add configuration from template", max_depth=12)
                        self.assertIsNotNone(tmpl_btn, "+ Template menu button missing")
                        _add_template_via_popup(sess, dlg, tmpl_btn, "Odin")
                        cfg_tree = find_first(dlg, role="tree", name="Run and Debug configurations tree", max_depth=12)
                        self.assertIsNotNone(cfg_tree, "Configurations sidebar tree missing")
                        wait_for(
                            lambda: any(
                                "Odin" in _safe_node_name(c)
                                for c in find_all(cfg_tree, role="table cell", max_depth=5)
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="Odin config added via + Template popup",
                        )
                        # Remove temporary Odin config so Default Target stays active for Before Launch check.
                        rem_cfg_btn = find_first(dlg, role="button", name="Remove selected configuration", max_depth=12)
                        self.assertIsNotNone(rem_cfg_btn)
                        invoke_action(rem_cfg_btn)
                        wait_for(
                            lambda: "Default Target" in _read_node_text(name_edit),
                            timeout=4.0,
                            interval=0.1,
                            description="Returned to Default Target after removing temp Odin template",
                        )
                        self._record("RunDebugHub", "template_picker", f"Verified {len(EXPECTED_HUB_TEMPLATES)} dynamic providers + live + Template creation")

                        # 3. Verify Before Launch defaults to Build and supports +, -, Up, Down + persistence.
                        _select_hub_tab(dlg, "Instrumentation")
                        bl_toggle = find_first(dlg, role="check box", name_regex=r"Before Launch Pipeline", max_depth=16)
                        if bl_toggle is None:
                            bl_toggle = find_first(dlg, name_regex=r"Before Launch Pipeline", max_depth=16)
                        self.assertIsNotNone(bl_toggle, "Before Launch Pipeline toggle missing")
                        if not is_checked(bl_toggle):
                            invoke_action(bl_toggle)
                            wait_for(
                                lambda: is_checked(bl_toggle),
                                timeout=3.0,
                                interval=0.1,
                                description="Before Launch Pipeline drawer expanded",
                            )
                        bl_table = find_first(dlg, role="table", name="Before launch pipeline steps", max_depth=16)
                        self.assertIsNotNone(bl_table, "Before launch pipeline steps table missing")
                        self.assertEqual(_table_step_labels(bl_table), ["Build"])

                        kind_combo = _find_combo_with_option(dlg, "Generate compile_commands.json", max_depth=16)
                        add_step_btn = find_first(dlg, role="button", name="Add before launch step", max_depth=16)
                        rem_step_btn = find_first(dlg, role="button", name="Remove selected before launch step", max_depth=16)
                        up_step_btn = find_first(dlg, role="button", name="Move selected step up", max_depth=16)
                        down_step_btn = find_first(dlg, role="button", name="Move selected step down", max_depth=16)
                        self.assertIsNotNone(kind_combo)
                        self.assertIsNotNone(add_step_btn)
                        self.assertIsNotNone(rem_step_btn)
                        self.assertIsNotNone(up_step_btn)
                        self.assertIsNotNone(down_step_btn)

                        # Add 'Check', reorder Up -> Down -> Up, remove temporary 'Configure' step.
                        _select_combo_option(kind_combo, "Check")
                        invoke_action(add_step_btn)
                        wait_for(
                            lambda: _table_step_labels(bl_table) == ["Build", "Check"],
                            timeout=3.0,
                            interval=0.1,
                            description="Added Check before launch step",
                        )
                        invoke_action(up_step_btn)
                        wait_for(
                            lambda: _table_step_labels(bl_table) == ["Check", "Build"],
                            timeout=3.0,
                            interval=0.1,
                            description="Moved Check step above Build",
                        )
                        invoke_action(down_step_btn)
                        wait_for(
                            lambda: _table_step_labels(bl_table) == ["Build", "Check"],
                            timeout=3.0,
                            interval=0.1,
                            description="Moved Check step back below Build",
                        )
                        invoke_action(up_step_btn)
                        wait_for(
                            lambda: _table_step_labels(bl_table) == ["Check", "Build"],
                            timeout=3.0,
                            interval=0.1,
                            description="Restored Check before Build",
                        )
                        _select_combo_option(kind_combo, "Configure")
                        invoke_action(add_step_btn)
                        wait_for(
                            lambda: _table_step_labels(bl_table) == ["Check", "Build", "Configure"],
                            timeout=3.0,
                            interval=0.1,
                            description="Added temporary Configure step",
                        )
                        invoke_action(rem_step_btn)
                        wait_for(
                            lambda: _table_step_labels(bl_table) == ["Check", "Build"],
                            timeout=3.0,
                            interval=0.1,
                            description="Removed temporary Configure step",
                        )

                        _close_hub_by_button(sess, dlg, "Save and close Run and Debug Configurations")
                    finally:
                        _finish_helper(helper)

                    # Verify persistence on disk and across dialog reopen.
                    verify_before_launch_steps_persisted(ws_dir, expected_kinds=("check", "build"))
                    dlg2, helper2 = _open_run_debug_hub_modal(sess)
                    try:
                        _select_hub_tab(dlg2, "Instrumentation")
                        bl_toggle2 = find_first(dlg2, role="check box", name_regex=r"Before Launch Pipeline", max_depth=16)
                        if bl_toggle2 is None:
                            bl_toggle2 = find_first(dlg2, name_regex=r"Before Launch Pipeline", max_depth=16)
                        if bl_toggle2 is not None and not is_checked(bl_toggle2):
                            invoke_action(bl_toggle2)
                            time.sleep(0.2)
                        bl_table2 = find_first(dlg2, role="table", name="Before launch pipeline steps", max_depth=16)
                        self.assertIsNotNone(bl_table2)
                        self.assertEqual(_table_step_labels(bl_table2), ["Check", "Build"])
                        _close_hub_by_button(sess, dlg2, "Cancel")
                    finally:
                        _finish_helper(helper2)
                    self._record("BeforeLaunch", "order_and_persist", "Default Build -> Check+Build reordered & persisted across reopen")
        finally:
            _assert_zero_orphan_pids(before_pids, "test_01_unified_hub_templates_before_launch")

    def test_02_execution_targets_ui_swapping_trust_gates_and_injection_rejection(self) -> None:
        """Verify Run On contextual swapping (Local Host / Container / LXD / Remote),
        untrusted probe blocks, SSH/LXD flag-injection safety, and zero plaintext passwords.
        """
        before_pids = _snapshot_child_pids()
        prev_path = os.environ.get("PATH", "")
        try:
            with tempfile.TemporaryDirectory(prefix="gl_hub_exec_") as td:
                root = Path(td).resolve()
                cfg_dir = root / "cfg"
                ws_dir = root / "ws"
                cfg_dir.mkdir()
                write_legacy_default_target_workspace(ws_dir)
                sentinels = write_exec_target_sentinel_stubs(root / "stub_bin", root / "sentinels")
                os.environ["PATH"] = f"{root / 'stub_bin'}{os.pathsep}{prev_path}"

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _assert_frame_responsive(sess.frame)
                    dlg, helper = _open_run_debug_hub_modal(sess)
                    try:
                        # 1. Untrusted workspace: Local Host hides Execution Target tab (zero clutter).
                        labels = _collect_showing_labels(dlg)
                        self.assertTrue(
                            any("Untrusted Workspace:" in l for l in labels),
                            f"Untrusted banner missing: {labels}",
                        )
                        exec_tab = find_first(dlg, role="page tab", name="Execution Target", max_depth=10)
                        self.assertFalse(_is_tab_visible(exec_tab), "Execution Target tab must stay hidden on Local Host")
                        for target_btn_name in (
                            "Probe container runtime availability",
                            "Probe LXD or LXC availability",
                            "Test SSH connection to remote target",
                        ):
                            self.assertFalse(
                                _is_showing(find_first(dlg, role="button", name=target_btn_name, max_depth=16)),
                                f"Local Host must not clutter UI with {target_btn_name!r}",
                            )
                        run_on_combo = _find_combo_with_option(dlg, "Container (Docker / Podman)", max_depth=14)
                        self.assertIsNotNone(run_on_combo, "Run On combo box missing")

                        # 2. Switch Run On -> Container (Docker / Podman): untrusted Probe disabled.
                        _select_combo_option(run_on_combo, "Container (Docker / Podman)")
                        c_probe = _wait_showing_button(dlg, "Probe container runtime availability", "Container settings showing")
                        self.assertFalse(is_enabled(c_probe), "Container Probe must be disabled when untrusted")

                        # 3. Switch Run On -> LXD / LXC Container: untrusted Probe disabled.
                        _select_hub_tab(dlg, "General")
                        _select_combo_option(run_on_combo, "LXD / LXC Container")
                        l_probe = _wait_showing_button(dlg, "Probe LXD or LXC availability", "LXD/LXC settings showing")
                        self.assertFalse(is_enabled(l_probe), "LXD/LXC Probe must be disabled when untrusted")

                        # 4. Switch Run On -> Remote (SSH / gdbserver): untrusted Test Connection disabled.
                        _select_hub_tab(dlg, "General")
                        _select_combo_option(run_on_combo, "Remote (SSH / gdbserver)")
                        r_test = _wait_showing_button(dlg, "Test SSH connection to remote target", "Remote settings showing")
                        self.assertFalse(is_enabled(r_test), "Remote Test Connection must be disabled when untrusted")
                        self.assertTrue(
                            any("no passwords stored" in l.lower() for l in _collect_showing_labels(dlg)),
                            "Expected key/agent-only no-passwords notice on Remote panel",
                        )

                        # 5. Switch back to Local Host -> Execution Target tab hides again.
                        _select_hub_tab(dlg, "General")
                        _select_combo_option(run_on_combo, "Local Host")
                        wait_for(
                            lambda: not _is_showing(find_first(dlg, role="button", name="Test SSH connection to remote target", max_depth=18))
                            and not _is_tab_visible(find_first(dlg, role="page tab", name="Execution Target", max_depth=10)),
                            timeout=3.0,
                            interval=0.1,
                            description="Execution Target tab hidden again on Local Host",
                        )
                        assert_zero_sentinels_tripped(sentinels, context="untrusted execution target switching")
                        self._record("RunOn", "untrusted_swap_and_gates", "Local/Container/LXD/Remote swap clean; probes disabled; 0 sentinels")

                        # 6. Trust workspace inline -> verify SSH flag injection rejected without running ssh.
                        trust_btn = find_first(dlg, role="button", name="Trust this workspace for build tools and launch probes", max_depth=12)
                        self.assertIsNotNone(trust_btn)
                        invoke_action(trust_btn)
                        wait_for(lambda: not _is_showing(trust_btn), timeout=4.0, interval=0.1, description="Trust banner hidden after trusting")

                        _select_combo_option(run_on_combo, "Remote (SSH / gdbserver)")
                        host_edit = find_first(dlg, role="text", name="Remote SSH host", max_depth=16)
                        user_edit = find_first(dlg, role="text", name="Remote SSH User", max_depth=16)
                        r_test = find_first(dlg, role="button", name="Test SSH connection to remote target", max_depth=16)
                        self.assertIsNotNone(host_edit)
                        self.assertIsNotNone(user_edit)
                        self.assertIsNotNone(r_test)
                        self.assertTrue(is_enabled(r_test), "Test Connection should enable once trusted")

                        # Flag-like SSH host rejected cleanly.
                        set_text(host_edit, "-oProxyCommand=x")
                        invoke_action(r_test)
                        wait_for(
                            lambda: any("must not start with '-'" in l for l in _collect_showing_labels(dlg)),
                            timeout=4.0,
                            interval=0.1,
                            description="Flag-like SSH host rejection message shown",
                        )
                        assert_zero_sentinels_tripped(sentinels, context="SSH flag-like host rejection")

                        # Flag-like SSH user rejected cleanly.
                        set_text(host_edit, "hpc-node.example.invalid")
                        set_text(user_edit, "-oProxyCommand=x")
                        invoke_action(r_test)
                        wait_for(
                            lambda: any("must not start with '-'" in l for l in _collect_showing_labels(dlg)),
                            timeout=4.0,
                            interval=0.1,
                            description="Flag-like SSH user rejection message shown",
                        )
                        assert_zero_sentinels_tripped(sentinels, context="SSH flag-like user rejection")

                        # Save valid remote config -> verify settings.toml has zero plaintext passwords.
                        set_text(user_edit, "researcher")
                        apply_btn = find_first(dlg, role="button", name="Apply launch configuration changes", max_depth=10)
                        self.assertIsNotNone(apply_btn)
                        invoke_action(apply_btn)
                        time.sleep(0.25)
                        verify_execution_target_persisted(
                            ws_dir,
                            expected_target="remote",
                            expected_opts={"host": "hpc-node.example.invalid", "user": "researcher"},
                        )
                        verify_no_plaintext_passwords_in_settings(ws_dir)
                        self._record("RunOn", "ssh_flag_injection_and_no_passwords", "-oProxyCommand=x host/user rejected; 0 ssh runs; 0 passwords in TOML")

                        # 7. Switch to LXD/LXC: verify empty-instance hint & -oProxyCommand=x never spawns lxc.
                        _select_hub_tab(dlg, "General")
                        _select_combo_option(run_on_combo, "LXD / LXC Container")
                        inst_edit = find_first(dlg, role="text", name="Container or instance name", max_depth=16)
                        remote_edit = find_first(dlg, role="text", name="LXD Remote Name", max_depth=16)
                        push_chk = find_first(dlg, role="check box", name="Push Binary Before Launch", max_depth=16)
                        self.assertIsNotNone(inst_edit)
                        self.assertIsNotNone(remote_edit)
                        self.assertIsNotNone(push_chk)
                        self.assertTrue(
                            any("required: lxd/lxc" in l.lower() for l in _collect_showing_labels(dlg)),
                            "Expected inline Required LXD/LXC instance hint",
                        )
                        set_text(inst_edit, "-oProxyCommand=x")
                        set_text(remote_edit, "-evil-remote")
                        if not is_checked(push_chk):
                            invoke_action(push_chk)
                        _close_hub_by_button(sess, dlg, "Save and close Run and Debug Configurations")
                    finally:
                        _finish_helper(helper)

                    assert_zero_sentinels_tripped(sentinels, context="LXD flag-like instance/remote persistence")
                    verify_no_plaintext_passwords_in_settings(ws_dir)
                    self._record("RunOn", "lxd_lxc_guards", "Empty hint shown; -oProxyCommand=x/-evil-remote never executed lxc; 0 passwords")
        finally:
            os.environ["PATH"] = prev_path
            _assert_zero_orphan_pids(before_pids, "test_02_execution_targets_ui_and_trust")

    def test_03_opt_in_live_container_and_lxd_probes(self) -> None:
        """Opt-in live docker/podman/lxc/lxc-attach daemon/CLI checks gated behind
        `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` and `shutil.which(...)`.
        """
        if not should_run_external_toolchains():
            self._record("external_targets", "docker/podman/lxc/lxc-attach", f"SKIP ({EXTERNAL_TOOLCHAIN_ENV_VAR}!=1)", status="SKIP")
            self.skipTest(
                f"{EXTERNAL_TOOLCHAIN_ENV_VAR}=1 not set; skipping opt-in live container/LXD/LXC probes"
            )
        ran = 0
        for tool in ("docker", "podman", "lxc", "lxc-attach"):
            st, det = run_opt_in_container_lxd_probe(tool)
            self._record("external_targets", tool, det, status=st)
            if st == "FAIL":
                self.fail(f"Live external execution-target probe failed for {tool}: {det}")
            if st == "PASS":
                ran += 1
        if ran == 0:
            self.skipTest("GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1 set, but none of docker/podman/lxc/lxc-attach found on PATH")


if __name__ == "__main__":
    unittest.main()
