#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for GridLock build systems, Build Profiles, ProjectWizard, and Launch Options popover:
Meson build/clean/reconfigure, CMake clean/rebuild/reconfigure, standalone single-file .c and .s (-nostartfiles)
builds, Build Profiles (Debug/Release/Sanitizers/FP-Trap), File -> New Project... scaffolding + compilation, and
toolbar Launch Options popover (--args, Working Directory, Stop at main())."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.build.build_wizard_extra_cases import (  # noqa: E402
    BuildWizardExtraCasesMixin,
)
from e2e.build.open_build_file_cases import (  # noqa: E402, F401
    MAIN_BUILD_FILE_SPECS,
    OpenBuildFileCasesMixin,
    parse_opened_project_status,
    verify_no_untrusted_probe_sentinels,
    write_main_build_file_fixtures,
    write_tool_probe_sentinel_bin,
)
from e2e.build.build_wizard_helpers import (  # noqa: E402, F401
    _assert_zero_orphan_pids,
    _find_build_dock_cancel_btn,
    _find_build_dock_raw_log,
    _find_build_dock_status_label,
    _find_build_profile_combo,
    _get_x11_window_size,
    _invoke_menu_item,
    _list_x11_window_ids,
    _live_prereqs,
    _read_combo_selected_text,
    _read_node_text,
    _select_build_profile,
    _wait_build_settled,
    _write_args_probe_binary,
    detect_build_tools,
    expected_profile_flag_tokens,
    format_build_wizard_report,
    PROFILE_FLAG_TOKENS,
    PROFILE_ORDER,
    write_cmake_project,
    write_meson_project,
    write_single_file_c_and_asm,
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
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _stop_session_if_active,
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


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiBuildSystemsAndWizardLive(
    OpenBuildFileCasesMixin,
    BuildWizardExtraCasesMixin,
    unittest.TestCase,
):
    """Live pyatspi E2E tests for Meson, CMake, single-file C/ASM, Build Profiles,
    ProjectWizard, and Launch Popover.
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
            print(f"\n[build_wizard] Coverage Summary:\n{format_build_wizard_report(cls._rows)}\n", flush=True)

    def test_01_meson_build_clean_and_reconfigure(self) -> None:
        """Build, clean, reconfigure (Release), and rebuild a disposable Meson
        project in tempfile.TemporaryDirectory.
        """
        tools = detect_build_tools()
        missing = [t for t in ("meson", "ninja", "gcc") if not tools[t]]
        if missing:
            msg = f"Missing required Meson build tool(s) on PATH: {', '.join(missing)}"
            self._rows.append({"check": "meson_build_clean_reconfigure", "details": msg, "status": "SKIP"})
            self.skipTest(msg)

        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_meson_e2e_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws_meson"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                write_meson_project(ws_dir)
                write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    builddir = ws_dir / "builddir"
                    exe_path = builddir / "meson_demo"

                    # 1. Build (auto-runs meson setup + ninja)
                    _invoke_menu_item(session.frame, "Tools", "Build Target")
                    _select_build_bottom_tab(session.frame, timeout=6.0)
                    _wait_build_settled(
                        session.frame,
                        must_contain=("meson", "ninja"),
                        expect_success=True,
                        timeout=45.0,
                        description="Meson initial setup + ninja build succeeded",
                    )
                    self.assertTrue((builddir / "build.ninja").is_file(), "builddir/build.ninja missing after Meson build")
                    self.assertTrue(exe_path.is_file() and os.access(exe_path, os.X_OK), f"Meson executable missing: {exe_path}")
                    run_out = subprocess.run([str(exe_path)], capture_output=True, text=True, shell=False, check=True, timeout=5.0)
                    self.assertIn("meson ok", run_out.stdout)

                    # 2. Clean (ninja -C builddir -t clean)
                    _invoke_menu_item(session.frame, "Tools", "Clean Target")
                    _wait_build_settled(
                        session.frame,
                        must_contain=("ninja", "-t clean"),
                        expect_success=True,
                        timeout=25.0,
                        description="Meson ninja -t clean succeeded",
                    )
                    self.assertFalse(exe_path.exists(), f"Meson executable should be removed after Clean: {exe_path}")

                    # 3. Switch Build Profile -> Release & Reconfigure Build
                    # Directory
                    _select_build_profile(session.frame, "Release")
                    _invoke_menu_item(session.frame, "Tools", "Reconfigure Build Directory")
                    _wait_build_settled(
                        session.frame,
                        must_contain=("meson", "--reconfigure", "--buildtype=release"),
                        expect_success=True,
                        timeout=35.0,
                        description="Meson --reconfigure --buildtype=release succeeded",
                    )

                    # 4. Rebuild after reconfigure & confirm binary recreated
                    _invoke_menu_item(session.frame, "Tools", "Build Target")
                    _wait_build_settled(
                        session.frame,
                        must_contain=("ninja",),
                        expect_success=True,
                        timeout=35.0,
                        description="Meson build after Release reconfigure succeeded",
                    )
                    self.assertTrue(exe_path.is_file() and os.access(exe_path, os.X_OK))
                    _assert_frame_responsive(session.frame)
        finally:
            _assert_zero_orphan_pids(before_pids, "test_01_meson_build_clean_and_reconfigure")

        self._rows.append(
            {
                "check": "meson_build_clean_reconfigure",
                "details": "meson setup+ninja -> clean removed binary -> Release --reconfigure -> rebuilt ok",
                "status": "PASS",
            }
        )

    def test_02_cmake_clean_rebuild_and_reconfigure(self) -> None:
        """Build, Clean Target, Rebuild Target, and Reconfigure Build Directory on
        a disposable CMake project.
        """
        tools = detect_build_tools()
        missing = [t for t in ("cmake", "gcc") if not tools[t]]
        if missing:
            msg = f"Missing required CMake build tool(s) on PATH: {', '.join(missing)}"
            self._rows.append({"check": "cmake_clean_rebuild_reconfigure", "details": msg, "status": "SKIP"})
            self.skipTest(msg)

        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_cmake_e2e_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws_cmake"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                write_cmake_project(ws_dir)
                write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    build_dir = ws_dir / "build"
                    exe_path = build_dir / "cmake_demo"

                    # 1. Initial Build
                    _invoke_menu_item(session.frame, "Tools", "Build Target")
                    _select_build_bottom_tab(session.frame, timeout=6.0)
                    _wait_build_settled(
                        session.frame,
                        must_contain=("cmake", "--build"),
                        expect_success=True,
                        timeout=45.0,
                        description="CMake initial configure + build succeeded",
                    )
                    self.assertTrue((build_dir / "CMakeCache.txt").is_file())
                    self.assertTrue(exe_path.is_file() and os.access(exe_path, os.X_OK))
                    run_out = subprocess.run([str(exe_path)], capture_output=True, text=True, shell=False, check=True, timeout=5.0)
                    self.assertIn("cmake ok", run_out.stdout)

                    # 2. Clean Target
                    _invoke_menu_item(session.frame, "Tools", "Clean Target")
                    _wait_build_settled(
                        session.frame,
                        must_contain=("cmake", "--target clean"),
                        expect_success=True,
                        timeout=25.0,
                        description="CMake Clean Target succeeded",
                    )
                    self.assertFalse(exe_path.exists(), f"CMake executable should be removed after Clean Target: {exe_path}")

                    # 3. Rebuild Target (two-step clean then build via IBuildSystemProvider)
                    _invoke_menu_item(session.frame, "Tools", "Rebuild Target")
                    _wait_build_settled(
                        session.frame,
                        must_contain=("--target clean", "cmake --build", "Built target cmake_demo"),
                        expect_success=True,
                        timeout=45.0,
                        description="CMake Rebuild Target succeeded",
                    )
                    self.assertTrue(exe_path.is_file() and os.access(exe_path, os.X_OK))

                    # 4. Switch Build Profile -> Release & Reconfigure Build
                    # Directory
                    _select_build_profile(session.frame, "Release")
                    _invoke_menu_item(session.frame, "Tools", "Reconfigure Build Directory")
                    _wait_build_settled(
                        session.frame,
                        must_contain=("cmake", "-DCMAKE_BUILD_TYPE=Release"),
                        expect_success=True,
                        timeout=35.0,
                        description="CMake Reconfigure Build Directory (Release) succeeded",
                    )
                    cache_txt = (build_dir / "CMakeCache.txt").read_text(encoding="utf-8")
                    self.assertIn("CMAKE_BUILD_TYPE:STRING=Release", cache_txt)
                    _assert_frame_responsive(session.frame)
        finally:
            _assert_zero_orphan_pids(before_pids, "test_02_cmake_clean_rebuild_and_reconfigure")

        self._rows.append(
            {
                "check": "cmake_clean_rebuild_reconfigure",
                "details": "build -> Clean Target removed bin -> Rebuild restored bin -> Release Reconfigure updated CMakeCache.txt",
                "status": "PASS",
            }
        )

    def test_03_standalone_single_file_c_and_asm_builds(self) -> None:
        """Compile standalone single-file .c and _start .s (-nostartfiles) sources
        cleanly in temp dir.
        """
        tools = detect_build_tools()
        if not tools["gcc"]:
            self.skipTest("No C compiler/assembler (gcc/cc/clang) available on PATH")

        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_single_e2e_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws_single"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                files = write_single_file_c_and_asm(ws_dir)
                write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

                # Part A: Standalone .c single-file build
                c_bin = ws_dir / "solo_c"
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    _invoke_menu_item(session.frame, "Tools", "Build Target")
                    _select_build_bottom_tab(session.frame, timeout=6.0)
                    _wait_build_settled(
                        session.frame,
                        must_contain=("solo_c.c", "-o"),
                        expect_success=True,
                        timeout=30.0,
                        description="Standalone single-file .c build succeeded",
                    )
                    self.assertTrue(c_bin.is_file() and os.access(c_bin, os.X_OK), f"Standalone C binary missing: {c_bin}")
                    out_c = subprocess.run([str(c_bin)], capture_output=True, text=True, shell=False, check=True, timeout=5.0)
                    self.assertIn("solo_c ok", out_c.stdout)

                # Part B: Standalone .s (_start -> -nostartfiles) build via
                # positional target arg
                asm_bin = ws_dir / "solo_asm"
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    target=files["asm_src"],
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    _invoke_menu_item(session.frame, "Tools", "Build Target")
                    _select_build_bottom_tab(session.frame, timeout=6.0)
                    _wait_build_settled(
                        session.frame,
                        must_contain=("solo_asm.s", "-nostartfiles"),
                        expect_success=True,
                        timeout=30.0,
                        description="Standalone _start .s build with -nostartfiles succeeded",
                    )
                    self.assertTrue(asm_bin.is_file() and os.access(asm_bin, os.X_OK), f"Standalone ASM binary missing: {asm_bin}")
                    out_asm = subprocess.run([str(asm_bin)], capture_output=True, text=True, shell=False, check=False, timeout=5.0)
                    self.assertEqual(out_asm.returncode, 0, f"Standalone _start binary returned {out_asm.returncode}")
        finally:
            _assert_zero_orphan_pids(before_pids, "test_03_standalone_single_file_c_and_asm_builds")

        self._rows.append(
            {
                "check": "single_file_c_and_asm",
                "details": "solo_c.c -> solo_c ('solo_c ok'); solo_asm.s (_start) -> -nostartfiles -> exit 0",
                "status": "PASS",
            }
        )

    def test_04_build_profiles_compiler_flags(self) -> None:
        """Switch Build Profiles (Debug, Release, Sanitizers, FP-Trap) and verify
        raw build output flags.
        """
        tools = detect_build_tools()
        if not tools["gcc"]:
            self.skipTest("No C compiler available on PATH")

        before_pids = _snapshot_child_pids()
        profile_statuses: list[str] = []
        try:
            with tempfile.TemporaryDirectory(prefix="gl_profiles_e2e_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws_prof"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                atomic_write_text(
                    ws_dir / "profile_demo.c",
                    (
                        "#include <stdio.h>\n\n"
                        "int main(void) {\n"
                        '    printf("profile ok\\n");\n'
                        "    return 0;\n"
                        "}\n"
                    ),
                )
                write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    for profile in ("Debug", "Release", "Sanitizers", "FP-Trap"):
                        _select_build_profile(session.frame, profile)
                        _invoke_menu_item(session.frame, "Tools", "Build Target")
                        want_tokens = expected_profile_flag_tokens(profile)
                        # Sanitizers may fail at link time on hosts without
                        # libasan/libubsan installed,
                        # while still invoking the compiler with the exact
                        # sanitizer flags.
                        expect_ok: bool | None = None if profile == "Sanitizers" else True
                        status, log_txt = _wait_build_settled(
                            session.frame,
                            must_contain=("profile_demo.c", *want_tokens),
                            expect_success=expect_ok,
                            timeout=30.0,
                            description=f"Build Profile '{profile}' flags emitted in Build log",
                        )
                        if profile == "Sanitizers" and "Build Succeeded" not in status:
                            self.assertTrue(
                                any(tok in log_txt.lower() for tok in ("libasan", "libubsan", "cannot find")),
                                f"Sanitizers profile failed for unexpected reason (status={status!r}, log={log_txt[:400]!r})",
                            )
                        profile_statuses.append(f"{profile}({'ok' if 'Succeeded' in status else 'no-libasan'})")
                    _assert_frame_responsive(session.frame)
        finally:
            _assert_zero_orphan_pids(before_pids, "test_04_build_profiles_compiler_flags")

        self._rows.append(
            {
                "check": "build_profiles_flags",
                "details": ", ".join(profile_statuses),
                "status": "PASS",
            }
        )


if __name__ == "__main__":
    unittest.main()
