#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for GridLock's `BuildSystemRegistry` providers,
`RustOdinZigDialog`, `GenericScriptBuildProvider` trust gates, and expanded
`ProjectWizard` polyglot templates (`T-062`).

Default runs verify detection, scaffolding, UI wiring, and workspace trust
gates cleanly without requiring external build toolchains on PATH. Live
external builds (`cargo`, `odin`, `zig`, `fpm`, `xmake`, `spack`, `bazel`) opt
in behind `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`.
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
    _invoke_menu_item,
    _live_prereqs,
    _read_node_text,
    _wait_build_settled,
)
from e2e.build.polyglot_build_fixtures import (  # noqa: E402, F401
    EXTERNAL_TOOLCHAIN_ENV_VAR,
    format_polyglot_build_report,
    PROVIDER_FIXTURE_KEYS,
    PROVIDER_STUB_EXPECTED_TOKENS,
    run_opt_in_external_build,
    should_run_external_toolchains,
    verify_odin_settings_toml,
    verify_sentinel_state,
    write_cargo_project,
    write_generic_script_project,
    write_odin_project,
    write_provider_fixture,
    write_provider_stub_bin,
    write_zig_project,
)
from e2e.build.test_gui_make_autotools import (  # noqa: E402
    _select_build_bottom_tab,
)
from e2e.chrome.test_gui_all_dialogs import (  # noqa: E402
    _finish_helper,
    _trigger_menu_subprocess,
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
    _snapshot_child_pids,
)
from e2e.plugins.test_gui_workspace_trust import (  # noqa: E402
    write_trust_config,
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


def _open_rust_odin_zig_dialog(session: GridLockSession) -> tuple[Any, Any]:
    """Open `Tools -> Rust, Odin & Zig Project...` and return `(dialog, helper)`."""
    assert session.pid is not None
    helper = _trigger_menu_subprocess(session.pid, "Tools", "Rust, Odin & Zig Project...")
    try:
        dlg = wait_for(
            lambda: next(
                (
                    w
                    for w in _safe_children(session.app)
                    if _safe_node_role(w).lower() == "dialog"
                    and "rust, odin" in _safe_node_name(w).lower()
                ),
                None,
            ),
            timeout=8.0,
            interval=0.1,
            description="RustOdinZigDialog opened",
        )
        return dlg, helper
    except Exception:
        _finish_helper(helper)
        raise


def _close_dialog_by_button(
    session: GridLockSession,
    dlg: Any,
    *,
    button_name: str,
    title_substr: str,
) -> None:
    """Click `button_name` inside `dlg` and wait for the dialog to close."""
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
        raise AssertionError(f"Dialog button {button_name!r} not found")
    invoke_action(btn)
    wait_for(
        lambda: all(
            title_substr.lower() not in _safe_node_name(w).lower()
            for w in _safe_children(session.app)
            if _safe_node_role(w).lower() == "dialog"
        ),
        timeout=8.0,
        interval=0.1,
        description=f"Dialog containing {title_substr!r} closed",
    )


def _collect_dialog_label_texts(dlg: Any) -> list[str]:
    """Return non-empty text strings across labels in `dlg`."""
    texts: list[str] = []
    for lbl in find_all(dlg, role="label", max_depth=12):
        txt = (_read_node_text(lbl) or _safe_node_name(lbl)).strip()
        if txt:
            texts.append(txt)
    return texts


def _combo_item_names(combo: Any) -> list[str]:
    """Return all option names inside a QComboBox AT-SPI node."""
    items = find_all(combo, role="list item", max_depth=6)
    if not items:
        items = find_all(combo, role="menu item", max_depth=6)
    return [_safe_node_name(it).strip() for it in items if _safe_node_name(it).strip()]


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiPolyglotBuildProvidersLive(unittest.TestCase):
    """Live pyatspi E2E tests for BuildSystemRegistry providers,
    RustOdinZigDialog, GenericScriptBuildProvider trust gates, and expanded
    ProjectWizard polyglot templates (`T-062`).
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
                f"\n[polyglot_build_providers] Coverage Summary:\n{format_polyglot_build_report(cls._rows)}\n",
                flush=True,
            )

    def _record(self, area: str, check: str, details: str, status: str = "PASS") -> None:
        self._rows.append({"area": area, "check": check, "status": status, "details": details})

    def test_01_rust_odin_zig_dialog_trust_gate_detection_and_odin_persistence(self) -> None:
        """T-062: Verify RustOdinZigDialog untrusted custom-tool probe blocking,
        Cargo/Odin/Zig detection, and Odin `.gridlock/settings.toml` persistence.
        """
        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_roz_e2e_") as td:
                root = Path(td).resolve()
                cfg_untrusted = root / "cfg_untrusted"
                cfg_trusted = root / "cfg_trusted"
                cfg_untrusted.mkdir()
                cfg_trusted.mkdir()

                ws_odin_untrusted = root / "ws_odin_untrusted"
                odin_u = write_odin_project(ws_odin_untrusted, include_sentinel_tool=True)
                ws_cargo = root / "ws_cargo"
                write_cargo_project(ws_cargo, pkg_name="demo_rust_pkg")
                ws_odin = root / "ws_odin_trusted"
                write_odin_project(ws_odin, include_sentinel_tool=False)
                ws_zig = root / "ws_zig"
                write_zig_project(ws_zig, pkg_name="demo_zig_pkg")

                write_trust_config(cfg_trusted, trusted_workspaces=[ws_cargo, ws_odin, ws_zig])

                # 1. Untrusted Odin workspace: custom odin_path probe must be deferred/blocked.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_odin_untrusted,
                    extra_args=["--config-dir", str(cfg_untrusted)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    dlg, helper = _open_rust_odin_zig_dialog(sess)
                    try:
                        labels = _collect_dialog_label_texts(dlg)
                        joined = "\n".join(labels)
                        self.assertIn(
                            "Workspace is untrusted.",
                            joined,
                            f"Untrusted workspace banner missing in RustOdinZigDialog: {labels}",
                        )
                        trust_btn = find_first(
                            dlg,
                            role="button",
                            name="Trust this workspace for Rust, Odin, and Zig builds",
                            max_depth=10,
                        )
                        self.assertIsNotNone(trust_btn, "Trust Workspace button missing in untrusted RustOdinZigDialog")
                        self.assertTrue(_is_showing(trust_btn), "Trust Workspace button should be visible when untrusted")
                        odin_tbl = find_first(dlg, role="table", name="Odin collections from ols.json", max_depth=14)
                        self.assertIsNotNone(odin_tbl, "Odin collections table missing")
                        self.assertTrue(_is_showing(odin_tbl), "Odin page should be active for untrusted Odin workspace")
                        tbl_cells = [_safe_node_name(c) for c in find_all(odin_tbl, role="table cell", max_depth=4)]
                        self.assertIn("core_local", tbl_cells, f"Expected ols.json collection 'core_local': {tbl_cells}")
                        build_btn = find_first(dlg, role="button", name="Build Odin target", max_depth=12)
                        self.assertIsNotNone(build_btn, "Build Odin target button missing")
                        self.assertTrue(_is_showing(build_btn), "Build Odin target button should be visible on Odin page")
                        self.assertFalse(is_enabled(build_btn), "Odin Build button must be disabled in untrusted workspace")
                        verify_sentinel_state(odin_u["sentinel"], expect_exists=False)
                        _close_dialog_by_button(sess, dlg, button_name="Close", title_substr="rust, odin")
                    finally:
                        _finish_helper(helper)
                self._record("RustOdinZigDialog", "untrusted_probe_block", "Odin page active; trust banner shown; sentinel absent; Build disabled")

                # 2. Trusted Cargo workspace: static Cargo.toml detection + buttons enabled.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_cargo,
                    extra_args=["--config-dir", str(cfg_trusted)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    dlg, helper = _open_rust_odin_zig_dialog(sess)
                    try:
                        joined = "\n".join(_collect_dialog_label_texts(dlg))
                        self.assertIn("Package: demo_rust_pkg", joined, f"Cargo package name missing in manifest summary: {joined}")
                        rust_build = find_first(dlg, role="button", name="Build Rust project", max_depth=12)
                        self.assertIsNotNone(rust_build)
                        self.assertTrue(_is_showing(rust_build), "Rust page should be active for Cargo workspace")
                        self.assertTrue(is_enabled(rust_build), "Rust Build button should be enabled in trusted workspace")
                        _close_dialog_by_button(sess, dlg, button_name="Close", title_substr="rust, odin")
                    finally:
                        _finish_helper(helper)
                self._record("RustOdinZigDialog", "cargo_detection", "Cargo page active + demo_rust_pkg summary + Build enabled")

                # 3. Trusted Odin workspace: detection + ols.json + persist settings.toml.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_odin,
                    extra_args=["--config-dir", str(cfg_trusted)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    dlg, helper = _open_rust_odin_zig_dialog(sess)
                    try:
                        odin_tbl = find_first(dlg, role="table", name="Odin collections from ols.json", max_depth=14)
                        self.assertIsNotNone(odin_tbl)
                        self.assertTrue(_is_showing(odin_tbl), "Odin page should be active in trusted workspace")
                        odin_build = find_first(dlg, role="button", name="Build Odin target", max_depth=12)
                        self.assertIsNotNone(odin_build)
                        self.assertTrue(is_enabled(odin_build), "Odin Build button should be enabled in trusted workspace")
                        vet_chk = find_first(dlg, role="check box", name="Enable Odin vet checks", max_depth=12)
                        self.assertIsNotNone(vet_chk, "Odin -vet checkbox missing")
                        if not is_checked(vet_chk):
                            invoke_action(vet_chk)
                            wait_for(
                                lambda: is_checked(vet_chk),
                                timeout=3.0,
                                interval=0.1,
                                description="Odin -vet checkbox checked",
                            )
                        save_btn = find_first(
                            dlg,
                            role="button",
                            name="Save polyglot build settings to workspace",
                            max_depth=10,
                        )
                        self.assertIsNotNone(save_btn, "Save Settings button missing")
                        invoke_action(save_btn)
                        wait_for(
                            lambda: (ws_odin / ".gridlock" / "settings.toml").is_file(),
                            timeout=4.0,
                            interval=0.1,
                            description="Odin .gridlock/settings.toml saved",
                        )
                        verify_odin_settings_toml(ws_odin, expected_vet=True, expected_opt="none")
                        _close_dialog_by_button(sess, dlg, button_name="Close", title_substr="rust, odin")
                    finally:
                        _finish_helper(helper)
                self._record("RustOdinZigDialog", "odin_detect_and_persist", "Odin page active + settings.toml persisted odin_vet=true")

                # 4. Trusted Zig workspace: build.zig + build.zig.zon detection.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_zig,
                    extra_args=["--config-dir", str(cfg_trusted)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    dlg, helper = _open_rust_odin_zig_dialog(sess)
                    try:
                        joined = "\n".join(_collect_dialog_label_texts(dlg))
                        self.assertIn("Package: demo_zig_pkg", joined, f"Zig build.zig.zon summary missing demo_zig_pkg: {joined}")
                        zig_build = find_first(dlg, role="button", name="Build Zig project", max_depth=12)
                        self.assertIsNotNone(zig_build)
                        self.assertTrue(_is_showing(zig_build), "Zig page should be active for Zig workspace")
                        self.assertTrue(is_enabled(zig_build), "Zig Build button should be enabled in trusted workspace")
                        _close_dialog_by_button(sess, dlg, button_name="Close", title_substr="rust, odin")
                    finally:
                        _finish_helper(helper)
                self._record("RustOdinZigDialog", "zig_detection", "Zig page active + demo_zig_pkg build.zig.zon + Build enabled")
        finally:
            _assert_zero_orphan_pids(before_pids, "test_01_rust_odin_zig_dialog")

    def test_02_build_system_registry_providers_and_generic_script_trust_gate(self) -> None:
        """T-062: Verify BuildSystemRegistry detection (Bazel, Ninja, FPM, Spack,
        Xmake) via hermetic stub PATH and GenericScriptBuildProvider trust gate.
        """
        before_pids = _snapshot_child_pids()
        prev_path = os.environ.get("PATH", "")
        try:
            with tempfile.TemporaryDirectory(prefix="gl_bsr_e2e_") as td:
                root = Path(td).resolve()
                cfg_trusted = root / "cfg_trusted"
                cfg_untrusted = root / "cfg_untrusted"
                cfg_trusted.mkdir()
                cfg_untrusted.mkdir()
                stub_bin = write_provider_stub_bin(root / "fake_bin")

                provider_workspaces: dict[str, Path] = {}
                for key in PROVIDER_FIXTURE_KEYS:
                    ws = root / f"ws_{key}"
                    write_provider_fixture(ws, key)
                    provider_workspaces[key] = ws

                ws_gen_untrusted = root / "ws_gen_untrusted"
                gen_u = write_generic_script_project(ws_gen_untrusted)
                ws_gen_trusted = root / "ws_gen_trusted"
                gen_t = write_generic_script_project(ws_gen_trusted)

                write_trust_config(
                    cfg_trusted,
                    trusted_workspaces=[*provider_workspaces.values(), ws_gen_trusted],
                )

                # 1. Verify all 5 BuildSystemRegistry providers with hermetic stubs on PATH.
                os.environ["PATH"] = f"{stub_bin}{os.pathsep}{prev_path}"
                for key in PROVIDER_FIXTURE_KEYS:
                    ws = provider_workspaces[key]
                    cmd_tok, stub_marker = PROVIDER_STUB_EXPECTED_TOKENS[key]
                    with GridLockSession(
                        gridlock_bin=self.gridlock_bin,
                        workspace=ws,
                        extra_args=["--config-dir", str(cfg_trusted)],
                        timeout=18.0,
                        artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                    ) as sess:
                        _assert_frame_responsive(sess.frame)
                        _invoke_menu_item(sess.frame, "Tools", "Build Target")
                        _select_build_bottom_tab(sess.frame, timeout=6.0)
                        _wait_build_settled(
                            sess.frame,
                            must_contain=(cmd_tok, stub_marker),
                            expect_success=True,
                            timeout=20.0,
                            description=f"BuildSystemRegistry detected and ran {key} provider",
                        )
                    self._record("BuildSystemRegistry", f"detect_{key}", f"{cmd_tok} -> {stub_marker} ok")
                os.environ["PATH"] = prev_path

                # 2. GenericScriptBuildProvider: untrusted workspace MUST block script.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_gen_untrusted,
                    extra_args=["--config-dir", str(cfg_untrusted)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _assert_frame_responsive(sess.frame)
                    _invoke_menu_item(sess.frame, "Tools", "Build Target")
                    _select_build_bottom_tab(sess.frame, timeout=6.0)
                    wait_for(
                        lambda: any(
                            "untrusted" in _safe_node_name(lbl).lower()
                            for lbl in find_all(sess.frame, role="label", max_depth=14)
                            if _is_showing(lbl)
                        ),
                        timeout=8.0,
                        interval=0.15,
                        description="GenericScript untrusted workspace status diagnostic",
                    )
                    time.sleep(0.4)
                    verify_sentinel_state(gen_u["sentinel"], expect_exists=False)
                self._record("GenericScriptBuildProvider", "untrusted_blocked", "Workspace Untrusted diagnostic; sentinel absent")

                # 3. GenericScriptBuildProvider: trusted workspace runs script & captures stdout.
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_gen_trusted,
                    extra_args=["--config-dir", str(cfg_trusted)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    _assert_frame_responsive(sess.frame)
                    _invoke_menu_item(sess.frame, "Tools", "Build Target")
                    _select_build_bottom_tab(sess.frame, timeout=6.0)
                    _wait_build_settled(
                        sess.frame,
                        must_contain=("python3", "run_build.py", "GRIDLOCK_GENERIC_BUILD_OK"),
                        expect_success=True,
                        timeout=20.0,
                        description="GenericScript trusted workspace ran and captured output",
                    )
                    verify_sentinel_state(gen_t["sentinel"], expect_exists=True)
                    self.assertIn("GENERIC_BUILD_SENTINEL_OK", gen_t["sentinel"].read_text(encoding="utf-8"))
                self._record("GenericScriptBuildProvider", "trusted_exec", "GRIDLOCK_GENERIC_BUILD_OK captured; sentinel written")
        finally:
            os.environ["PATH"] = prev_path
            _assert_zero_orphan_pids(before_pids, "test_02_build_system_registry_providers")

    def test_03_expanded_project_wizard_polyglot_templates_spack_and_mpi_hiding(self) -> None:
        """T-062: Verify expanded ProjectWizard templates (C++23, Fortran/FPM,
        Rust/Cargo, Odin, Zig), template-filtered build systems, MPI control
        hiding, and optional `spack.yaml` generation on disk.
        """
        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_poly_wiz_e2e_") as td:
                root = Path(td).resolve()
                cfg_dir = root / "cfg"
                init_ws = root / "init_ws"
                out_base = root / "projects"
                cfg_dir.mkdir()
                init_ws.mkdir()
                out_base.mkdir()
                write_trust_config(cfg_dir, trusted_workspaces=[init_ws, out_base])

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=init_ws,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    assert sess.pid is not None
                    helper = _trigger_menu_subprocess(sess.pid, "File", "New Project...")
                    try:
                        wiz = wait_for(
                            lambda: next(
                                (
                                    w
                                    for w in _safe_children(sess.app)
                                    if _safe_node_role(w).lower() == "dialog"
                                    and _safe_node_name(w) == "New Project"
                                ),
                                None,
                            ),
                            timeout=8.0,
                            interval=0.1,
                            description="New Project wizard opened",
                        )
                        tmpl_list = find_first(wiz, role="list", name="Project templates list", max_depth=14)
                        self.assertIsNotNone(tmpl_list, "Project templates list not found")
                        combos = find_all(wiz, role="combo box", max_depth=16)
                        bs_combo = next(
                            (
                                c
                                for c in combos
                                if "cmake" in _safe_node_name(c).lower()
                                or "build system" in _safe_node_name(c).lower()
                                or any("cmake" in opt.lower() for opt in _combo_item_names(c))
                            ),
                            None,
                        )
                        self.assertIsNotNone(
                            bs_combo,
                            f"Build system selector combo not found among {[_safe_node_name(c) for c in combos]}",
                        )
                        spack_chk = find_first(
                            wiz,
                            role="check box",
                            name="Generate starter Spack environment spack.yaml",
                            max_depth=16,
                        )
                        if spack_chk is None:
                            spack_chk = next(
                                (
                                    c
                                    for c in find_all(wiz, role="check box", max_depth=16)
                                    if "spack.yaml" in _safe_node_name(c).lower()
                                ),
                                None,
                            )
                        self.assertIsNotNone(spack_chk, "Spack environment checkbox not found")

                        def _select_template(prefix: str) -> Any:
                            items = find_all(tmpl_list, role="list item", max_depth=4)
                            target_idx = next(
                                (i for i, it in enumerate(items) if _safe_node_name(it).startswith(prefix)),
                                None,
                            )
                            self.assertIsNotNone(target_idx, f"Template {prefix!r} missing in ProjectWizard list")
                            assert target_idx is not None
                            target_item = items[target_idx]
                            xdo = shutil.which("xdotool")
                            if xdo:
                                import pyatspi  # type: ignore[import-not-found]

                                ibb = target_item.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                lbb = tmpl_list.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                if ibb.y < lbb.y or (ibb.y + ibb.height) > (lbb.y + lbb.height):
                                    try:
                                        target_item.queryComponent().scrollTo(pyatspi.SCROLL_ANYWHERE)
                                        time.sleep(0.05)
                                        ibb = target_item.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                    except Exception:
                                        # Best-effort scroll; proceed with clamped list viewport coordinates.
                                        pass
                                abs_x = int(ibb.x + min(40, max(10, ibb.width // 2)))
                                abs_y = int(max(lbb.y + 8, min(lbb.y + lbb.height - 8, ibb.y + ibb.height // 2)))
                                subprocess.run([xdo, "mousemove", str(abs_x), str(abs_y)], capture_output=True, timeout=4.0, shell=False, check=False)
                                time.sleep(0.05)
                                subprocess.run([xdo, "click", "1"], capture_output=True, timeout=4.0, shell=False, check=False)
                            else:
                                invoke_action(target_item)
                            wait_for(
                                lambda: any(
                                    _safe_node_name(lbl).strip() == prefix
                                    for lbl in find_all(wiz, role="label", max_depth=14)
                                ),
                                timeout=3.0,
                                interval=0.1,
                                description=f"ProjectWizard switched to template {prefix!r}",
                            )
                            return items[target_idx]

                        def _mpi_ranks_showing() -> bool:
                            spins = find_all(wiz, role="spin button", max_depth=14)
                            return any(_is_showing(sp) for sp in spins)

                        # Baseline: MPI C++23 template MUST show MPI rank spin control.
                        _select_template("MPI C++23 Application")
                        self.assertTrue(_mpi_ranks_showing(), "MPI template should display MPI ranks control")

                        # Verify all 5 non-MPI templates: filtered build systems + hidden MPI controls.
                        template_specs = (
                            ("C++23 Application", ("CMake", "Meson", "Bazel"), ("Cargo", "Odin")),
                            ("Fortran Application (FPM)", ("FPM", "CMake"), ("Cargo", "Odin")),
                            ("Rust Application (Cargo)", ("Cargo", "Bazel"), ("CMake", "FPM")),
                            ("Odin Application", ("Odin",), ("CMake", "Cargo")),
                            ("Zig Application", ("Zig",), ("CMake", "Cargo")),
                        )
                        for t_name, want_bs, forbid_bs in template_specs:
                            _select_template(t_name)
                            self.assertFalse(
                                _mpi_ranks_showing(),
                                f"MPI controls must be hidden for non-MPI template {t_name!r}",
                            )
                            opts = _combo_item_names(bs_combo)
                            joined_opts = " | ".join(opts).lower()
                            for w in want_bs:
                                self.assertIn(w.lower(), joined_opts, f"Expected {w!r} in build systems for {t_name!r}: {opts}")
                            for f in forbid_bs:
                                self.assertNotIn(f.lower(), joined_opts, f"Forbidden {f!r} in build systems for {t_name!r}: {opts}")
                            self._record("ProjectWizard", t_name, f"MPI hidden; build systems={len(opts)} filtered ok")

                        # Scaffold Rust Application (Cargo) with optional spack.yaml enabled.
                        _select_template("Rust Application (Cargo)")
                        if not is_checked(spack_chk):
                            invoke_action(spack_chk)
                            wait_for(
                                lambda: is_checked(spack_chk),
                                timeout=3.0,
                                interval=0.1,
                                description="spack.yaml checkbox checked",
                            )

                        edits = find_all(wiz, role="text", max_depth=14)
                        name_edit = next((e for e in edits if _read_node_text(e).strip() == "mpi_app"), None)
                        self.assertIsNotNone(name_edit, "Project Name edit ('mpi_app') not found")
                        name_idx = edits.index(name_edit)
                        base_edit = edits[name_idx + 1]
                        target_dir_edit = edits[name_idx + 2]
                        proj_name = "poly_rust_spack"
                        set_text(name_edit, proj_name)
                        set_text(base_edit, str(out_base))
                        wait_for(
                            lambda: proj_name in _read_node_text(target_dir_edit)
                            and str(out_base) in _read_node_text(target_dir_edit),
                            timeout=4.0,
                            interval=0.1,
                            description="Synthesized Rust project target dir",
                        )

                        # Confirm spack.yaml & Cargo.toml appear in Generated Workspace Files preview.
                        preview_texts = "\n".join(_read_node_text(e) for e in edits)
                        self.assertIn("Cargo.toml", preview_texts)
                        self.assertIn("spack.yaml", preview_texts)

                        _close_dialog_by_button(sess, wiz, button_name="Create Project", title_substr="new project")
                    finally:
                        _finish_helper(helper)

                    proj_dir = out_base / "poly_rust_spack"
                    self.assertTrue((proj_dir / "Cargo.toml").is_file(), f"Missing Cargo.toml in {proj_dir}")
                    self.assertTrue((proj_dir / "src" / "main.rs").is_file(), f"Missing src/main.rs in {proj_dir}")
                    self.assertTrue((proj_dir / "spack.yaml").is_file(), f"Missing spack.yaml in {proj_dir}")
                    self.assertTrue((proj_dir / ".gitignore").is_file(), f"Missing .gitignore in {proj_dir}")
                    self._record("ProjectWizard", "scaffold_rust_with_spack", "Cargo.toml + src/main.rs + spack.yaml + .gitignore written")
        finally:
            _assert_zero_orphan_pids(before_pids, "test_03_expanded_project_wizard")

    def test_04_opt_in_live_external_toolchain_builds(self) -> None:
        """T-062: Opt-in live external toolchain builds gated behind
        `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` and `shutil.which(...)`.
        """
        if not should_run_external_toolchains():
            self._record("external_builds", "cargo/odin/zig/fpm/xmake/spack/bazel", f"SKIP ({EXTERNAL_TOOLCHAIN_ENV_VAR}!=1)", status="SKIP")
            self.skipTest(
                f"{EXTERNAL_TOOLCHAIN_ENV_VAR}=1 not set; skipping opt-in external build provider execution"
            )

        with tempfile.TemporaryDirectory(prefix="gl_ext_builds_") as td:
            root = Path(td).resolve()
            workspaces: dict[str, Path] = {
                "cargo": root / "ws_cargo",
                "odin": root / "ws_odin",
                "zig": root / "ws_zig",
            }
            write_cargo_project(workspaces["cargo"])
            write_odin_project(workspaces["odin"])
            write_zig_project(workspaces["zig"])
            for key in ("fpm", "xmake", "spack", "bazel"):
                workspaces[key] = root / f"ws_{key}"
                write_provider_fixture(workspaces[key], key)

            ran = 0
            for key, ws in workspaces.items():
                st, detail = run_opt_in_external_build(key, ws)
                self._rows.append({"area": "external_builds", "check": key, "status": st, "details": detail})
                if st == "FAIL":
                    self.fail(f"External build check failed for {key}: {detail}")
                if st == "PASS":
                    ran += 1
            if ran == 0:
                self.skipTest("GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1 set, but no external build tools found on PATH")


if __name__ == "__main__":
    unittest.main()
