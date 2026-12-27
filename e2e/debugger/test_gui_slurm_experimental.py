#!/usr/bin/env python3
"""Live pyatspi GUI tests for GridLock opt-in experimental SLURM support (T-045).

Verifies:
1. ``Debug -> Attach & Launch -> Submit Slurm Job...`` is hidden/disabled by
   default when experimental SLURM opt-in is off, and becomes visible/enabled
   immediately after enabling it in ``Preferences -> HPC / Cluster``.
2. ``Preferences -> HPC Integration`` configures ``--nodes`` and
   ``--ntasks-per-node`` / ``--ntasks`` and live-syncs the ``sbatch`` script
   preview, persisting into isolated ``debugger.conf``.
3. ``Submit Slurm Job...`` dismisses cleanly via ``Cancel`` when no target
   binary is selected (zero submission), and generates a real staged
   ``gridlock_job_*.sbatch`` script via ``LocalSlurmBackend`` /
   ``SlurmScriptBuilder`` containing exact ``#SBATCH --ntasks=``,
   ``#SBATCH --nodes=``, and temp target binary path without ever contacting a
   real SLURM controller (intercepted by a disposable dry-run ``sbatch`` stub).
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_first,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _finish_helper,
    _open_menu_dialog,
    find_visible_dialog,
)
from e2e.debugger.slurm_experimental_helpers import (  # noqa: E402, F401
    dismiss_all_dialogs,
    find_dialog_button,
    find_script_template_editor,
    find_slurm_spinboxes,
    find_submit_slurm_menu_item,
    is_submit_slurm_menu_available,
    live_prereqs,
    parse_debugger_conf_value,
    read_captured_script,
    read_plain_text,
    select_preferences_category,
    verify_sbatch_script,
    write_capture_sbatch_stub,
    write_disposable_target_binary,
    write_sbatch_template_fixture,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


_LIVE_READY, _LIVE_SKIP_REASON = live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiSlurmExperimentalLive(unittest.TestCase):
    """Live AT-SPI2 GUI tests for opt-in experimental SLURM support."""

    _prev_qpa: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa

    def _gridlock_bin(self) -> Path:
        binary = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        self.assertIsNotNone(binary, "GridLock binary not found")
        assert binary is not None
        return binary

    def test_01_slurm_menu_hidden_by_default_and_enabled_via_preferences(
        self,
    ) -> None:
        """Verify Submit Slurm Job is gated off by default and toggles live."""
        gridlock_bin = self._gridlock_bin()
        with tempfile.TemporaryDirectory(prefix="gl_slurm_gate_") as tmp:
            root = Path(tmp)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                assert sess.pid is not None
                _assert_frame_responsive(sess.frame)

                # 1. Default state: Submit Slurm Job... must be hidden/disabled.
                self.assertFalse(
                    is_submit_slurm_menu_available(sess.frame),
                    "Submit Slurm Job... must be hidden/disabled by default "
                    "when experimental SLURM opt-in is off",
                )

                # 2. Open Preferences -> HPC / Cluster and enable SLURM opt-in.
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
                    select_preferences_category(dlg, "HPC / Cluster")
                    slurm_cb = wait_for(
                        lambda: find_first(
                            dlg,
                            role="check box",
                            name_regex=r"Submit Slurm Job",
                            max_depth=14,
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="HPC / Cluster experimental SLURM checkbox",
                    )
                    self.assertTrue(
                        is_enabled(slurm_cb),
                        "Experimental SLURM checkbox should be enabled",
                    )
                    self.assertFalse(
                        is_checked(slurm_cb),
                        "Experimental SLURM checkbox must be unchecked by default",
                    )
                    invoke_action(slurm_cb)
                    wait_for(
                        lambda: is_checked(slurm_cb),
                        timeout=3.0,
                        interval=0.05,
                        description="Experimental SLURM checkbox checked ON",
                    )

                    ok_btn = find_dialog_button(dlg, name="OK")
                    self.assertIsNotNone(ok_btn, "Preferences OK button missing")
                    invoke_action(ok_btn)
                    wait_for(
                        lambda: find_visible_dialog(
                            sess.app, sess.frame, title_contains="Preferences"
                        )
                        is None,
                        timeout=5.0,
                        interval=0.1,
                        description="Preferences closed after enabling SLURM",
                    )
                finally:
                    dismiss_all_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)

                # 3. Verify menu item becomes visible/enabled immediately.
                wait_for(
                    lambda: is_submit_slurm_menu_available(sess.frame),
                    timeout=5.0,
                    interval=0.1,
                    description=(
                        "Debug -> Attach & Launch -> Submit Slurm Job... visible"
                    ),
                )

                # 4. Verify persistence in isolated debugger.conf.
                conf_path = cfg_dir / "debugger.conf"
                wait_for(
                    lambda: parse_debugger_conf_value(
                        conf_path, "hpc", "enable_slurm_menu"
                    )
                    == "true",
                    timeout=4.0,
                    interval=0.1,
                    description="hpc/enable_slurm_menu=true in debugger.conf",
                )

    def test_02_hpc_integration_configures_nodes_ntasks_and_syncs_preview(
        self,
    ) -> None:
        """Configure nodes/tasks and explicit --ntasks in HPC Integration UI."""
        gridlock_bin = self._gridlock_bin()
        with tempfile.TemporaryDirectory(prefix="gl_slurm_cfg_") as tmp:
            root = Path(tmp)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                assert sess.pid is not None
                _assert_frame_responsive(sess.frame)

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
                    select_preferences_category(dlg, "HPC / Cluster")
                    jump_btn = wait_for(
                        lambda: find_dialog_button(
                            dlg,
                            name_regex=r"Configure Slurm Script",
                            max_depth=14,
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Configure Slurm Script & Paths button",
                    )
                    invoke_action(jump_btn)

                    sync_btn = wait_for(
                        lambda: find_dialog_button(
                            dlg, name_regex=r"Sync Fields", max_depth=14
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="HPC Integration Sync Fields button",
                    )
                    nodes_spin, tasks_spin = find_slurm_spinboxes(dlg)
                    set_spin_value(nodes_spin, 2)
                    set_spin_value(tasks_spin, 4)
                    invoke_action(sync_btn)

                    tpl_edit = find_script_template_editor(dlg)
                    wait_for(
                        lambda: "#SBATCH --nodes=2" in read_plain_text(tpl_edit)
                        and "#SBATCH --ntasks-per-node=4"
                        in read_plain_text(tpl_edit),
                        timeout=4.0,
                        interval=0.1,
                        description="HPC Integration live sbatch preview synced",
                    )
                    preview_txt = read_plain_text(tpl_edit)
                    ok_preview, errs_preview = verify_sbatch_script(
                        preview_txt,
                        8,
                        2,
                        "{FILE}",
                        allow_ntasks_per_node=True,
                    )
                    self.assertTrue(
                        ok_preview,
                        f"HPC Integration preview invalid: {errs_preview}\n{preview_txt}",
                    )

                    # Also verify explicit #SBATCH --ntasks=8 + --nodes=2 edit
                    # persists cleanly via OK without touching a real cluster.
                    explicit_template = (
                        "#!/bin/bash\n"
                        "#SBATCH --job-name=e2e_slurm_probe\n"
                        "#SBATCH --partition=batch\n"
                        "#SBATCH --nodes=2\n"
                        "#SBATCH --ntasks=8\n"
                        "#SBATCH --cpus-per-task=1\n"
                        "\n"
                        'srun "{FILE}"\n'
                    )
                    set_text(tpl_edit, explicit_template)
                    wait_for(
                        lambda: "#SBATCH --ntasks=8"
                        in read_plain_text(tpl_edit),
                        timeout=3.0,
                        interval=0.1,
                        description="Explicit #SBATCH --ntasks=8 set in template",
                    )

                    ok_btn = find_dialog_button(dlg, name="OK")
                    self.assertIsNotNone(ok_btn, "Preferences OK button missing")
                    invoke_action(ok_btn)
                    wait_for(
                        lambda: find_visible_dialog(
                            sess.app, sess.frame, title_contains="Preferences"
                        )
                        is None,
                        timeout=5.0,
                        interval=0.1,
                        description="Preferences closed after saving SLURM config",
                    )
                finally:
                    dismiss_all_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)

                conf_path = cfg_dir / "debugger.conf"
                wait_for(
                    lambda: parse_debugger_conf_value(
                        conf_path, "slurm", "nodes"
                    )
                    == "2",
                    timeout=4.0,
                    interval=0.1,
                    description="slurm/nodes=2 persisted in debugger.conf",
                )
                self.assertEqual(
                    parse_debugger_conf_value(
                        conf_path, "slurm", "tasks_per_node"
                    ),
                    "4",
                )
                saved_tpl = parse_debugger_conf_value(
                    conf_path, "slurm", "script_template"
                )
                self.assertIsNotNone(saved_tpl)
                assert saved_tpl is not None
                self.assertIn("--ntasks=8", saved_tpl)
                self.assertIn("--nodes=2", saved_tpl)

    def test_03_submit_slurm_job_cancel_and_staged_sbatch_script(self) -> None:
        """Verify Cancel dismisses without submitting and staged sbatch matches."""
        gridlock_bin = self._gridlock_bin()
        with tempfile.TemporaryDirectory(prefix="gl_slurm_stage_") as tmp:
            root = Path(tmp)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)

            target_bin = write_disposable_target_binary(ws_dir)
            tpl_path = write_sbatch_template_fixture(root, ntasks=8, nodes=2)
            capture_file = root / "dry_run_sbatch_capture.txt"
            stub_sbatch = write_capture_sbatch_stub(root / "bin", capture_file)

            tpl_escaped = (
                tpl_path.read_text(encoding="utf-8")
                .replace("\\", "\\\\")
                .replace("\n", "\\n")
                .replace('"', '\\"')
            )
            (cfg_dir / "debugger.conf").write_text(
                "[hpc]\n"
                "enable_slurm_menu=true\n"
                "\n"
                "[slurm]\n"
                "nodes=2\n"
                "tasks_per_node=4\n"
                f"sbatch_path={stub_sbatch}\n"
                f'script_template="{tpl_escaped}"\n',
                encoding="utf-8",
            )

            # Part A: With no target binary loaded, Submit Slurm Job... opens
            # QFileDialog; clicking Cancel dismisses cleanly without submitting.
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                assert sess.pid is not None
                _assert_frame_responsive(sess.frame)
                wait_for(
                    lambda: is_submit_slurm_menu_available(sess.frame),
                    timeout=5.0,
                    interval=0.1,
                    description="Submit Slurm Job... menu item enabled",
                )
                file_dlg, helper = _open_menu_dialog(
                    sess.app,
                    sess.frame,
                    sess.pid,
                    "Debug",
                    "Attach & Launch",
                    "Submit Slurm Job...",
                    title_contains="Slurm",
                    timeout=8.0,
                )
                try:
                    cancel_btn = find_dialog_button(file_dlg, name="Cancel")
                    self.assertIsNotNone(
                        cancel_btn,
                        "Select Target Executable dialog missing Cancel button",
                    )
                    invoke_action(cancel_btn)
                    wait_for(
                        lambda: find_visible_dialog(
                            sess.app, sess.frame, title_contains="Slurm"
                        )
                        is None,
                        timeout=5.0,
                        interval=0.1,
                        description="Slurm target picker dismissed via Cancel",
                    )
                finally:
                    dismiss_all_dialogs(sess.app, sess.frame)
                    _finish_helper(helper)

                time.sleep(0.3)
                self.assertFalse(
                    capture_file.exists(),
                    "Cancel must not invoke sbatch or stage a SLURM submission",
                )
                _assert_frame_responsive(sess.frame)

            # Part B: Configure workspace targetBinary in .gridlock/settings.toml
            # so Submit Slurm Job... stages gridlock_job_*.sbatch via
            # LocalSlurmBackend / SlurmScriptBuilder and hands it to our
            # dry-run interceptor (zero live SLURM controller contact).
            gl_dir = ws_dir / ".gridlock"
            gl_dir.mkdir(parents=True, exist_ok=True)
            bin_toml = str(target_bin).replace("\\", "\\\\").replace('"', '\\"')
            (gl_dir / "settings.toml").write_text(
                f'[project]\ntargetBinary = "{bin_toml}"\n',
                encoding="utf-8",
            )
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                assert sess.pid is not None
                _assert_frame_responsive(sess.frame)
                wait_for(
                    lambda: is_submit_slurm_menu_available(sess.frame),
                    timeout=5.0,
                    interval=0.1,
                    description="Submit Slurm Job... enabled with target loaded",
                )
                submit_item = find_submit_slurm_menu_item(sess.frame)
                self.assertIsNotNone(submit_item)
                invoke_action(submit_item)

                wait_for(
                    lambda: capture_file.is_file()
                    and "---END-SCRIPT---"
                    in capture_file.read_text(encoding="utf-8"),
                    timeout=8.0,
                    interval=0.1,
                    description=(
                        "Dry-run sbatch stub captured staged SLURM script"
                    ),
                )

                staged_script = read_captured_script(capture_file)
                ok, errors = verify_sbatch_script(
                    staged_script, 8, 2, str(target_bin)
                )
                self.assertTrue(
                    ok,
                    f"Generated staged sbatch script invalid: {errors}\n"
                    f"--- Staged Script ---\n{staged_script}",
                )
                self.assertIn(
                    "GRIDLOCK_GDBSERVER_BASE_PORT=",
                    staged_script,
                    "Staged script missing GRIDLOCK_GDBSERVER_BASE_PORT export",
                )
                self.assertIn(
                    "gridlock_gdbserver_wrap.sh",
                    staged_script,
                    "Staged script missing gdbserver wrapper invocation",
                )
                staging_dir = ws_dir / ".gridlock" / "slurm_staging"
                self.assertTrue(
                    (staging_dir / "gridlock_gdbserver_wrap.sh").is_file(),
                    f"Expected wrapper script under {staging_dir}",
                )
                _assert_frame_responsive(sess.frame)


if __name__ == "__main__":
    unittest.main()
