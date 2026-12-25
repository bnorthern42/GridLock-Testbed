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

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.test_gui_all_dialogs import (  # noqa: E402
    _finish_helper,
    _trigger_menu_subprocess,
)
from e2e.test_gui_config_autoreload import atomic_write_text  # noqa: E402
from e2e.test_gui_hpc_execution import _stop_session_if_active  # noqa: E402
from e2e.test_gui_make_autotools import _select_build_bottom_tab  # noqa: E402
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.test_gui_workspace_trust import write_trust_config  # noqa: E402

PROFILE_FLAG_TOKENS: dict[str, tuple[str, ...]] = {
    "Debug": ("-g", "-O0"),
    "Release": ("-O3", "-DNDEBUG"),
    "RelWithDebInfo": ("-O2", "-g"),
    "Sanitizers": ("-fsanitize=address,undefined", "-fno-omit-frame-pointer"),
    "FP-Trap": ("-ffpe-trap=invalid,zero,overflow",),
}

PROFILE_ORDER: tuple[str, ...] = (
    "Debug",
    "Release",
    "RelWithDebInfo",
    "Sanitizers",
    "FP-Trap",
)


def detect_build_tools(
    which_fn: Callable[[str], str | None] | None = None,
) -> dict[str, bool]:
    """Report availability of cmake, meson, ninja, and a C compiler (gcc/cc/clang)."""
    probe = which_fn or shutil.which
    has_gcc = any(probe(cc) is not None for cc in ("gcc", "cc", "clang"))
    return {
        "cmake": probe("cmake") is not None,
        "meson": probe("meson") is not None,
        "ninja": probe("ninja") is not None,
        "gcc": has_gcc,
    }


def expected_profile_flag_tokens(profile: str) -> tuple[str, ...]:
    """Return expected compiler flag substrings emitted for a GridLock Build Profile."""
    if profile not in PROFILE_FLAG_TOKENS:
        raise ValueError(f"Unknown build profile: {profile!r}")
    return PROFILE_FLAG_TOKENS[profile]


def write_meson_project(tmp_dir: str | Path) -> dict[str, Path]:
    """Create a minimal disposable Meson C executable project strictly inside tmp_dir."""
    ws = Path(tmp_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    meson_build = (
        "project('meson_demo', 'c', default_options: ['buildtype=debug'])\n"
        "executable('meson_demo', 'main.c')\n"
    )
    main_c = (
        "#include <stdio.h>\n\n"
        "int main(void) {\n"
        '    printf("meson ok\\n");\n'
        "    return 0;\n"
        "}\n"
    )
    return {
        "workspace": ws,
        "meson_build": atomic_write_text(ws / "meson.build", meson_build),
        "main_c": atomic_write_text(ws / "main.c", main_c),
    }


def write_cmake_project(tmp_dir: str | Path) -> dict[str, Path]:
    """Create a minimal disposable CMake C executable project strictly inside tmp_dir."""
    ws = Path(tmp_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    cmakelists = (
        "cmake_minimum_required(VERSION 3.16)\n"
        "project(cmake_demo C)\n"
        "add_executable(cmake_demo main.c)\n"
    )
    main_c = (
        "#include <stdio.h>\n\n"
        "int main(void) {\n"
        '    printf("cmake ok\\n");\n'
        "    return 0;\n"
        "}\n"
    )
    return {
        "workspace": ws,
        "cmakelists": atomic_write_text(ws / "CMakeLists.txt", cmakelists),
        "main_c": atomic_write_text(ws / "main.c", main_c),
    }


def write_single_file_c_and_asm(tmp_dir: str | Path) -> dict[str, Path]:
    """Create standalone single-file .c and _start .s sources (no build system files) inside tmp_dir."""
    ws = Path(tmp_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    c_src = (
        "#include <stdio.h>\n\n"
        "int main(void) {\n"
        '    printf("solo_c ok\\n");\n'
        "    return 0;\n"
        "}\n"
    )
    arch = platform.machine().lower()
    if arch in ("aarch64", "arm64"):
        asm_src = (
            ".text\n"
            ".global _start\n"
            "_start:\n"
            "    mov x8, #93\n"
            "    mov x0, #0\n"
            "    svc #0\n"
        )
    else:
        asm_src = (
            ".text\n"
            ".global _start\n"
            "_start:\n"
            "    movq $60, %rax\n"
            "    xorq %rdi, %rdi\n"
            "    syscall\n"
        )
    return {
        "workspace": ws,
        "c_src": atomic_write_text(ws / "solo_c.c", c_src),
        "asm_src": atomic_write_text(ws / "solo_asm.s", asm_src),
    }


def format_build_wizard_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table of build systems, profiles, wizard, and popover checks."""
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _write_args_probe_binary(ws_dir: Path) -> Path:
    """Compile a tiny C helper binary that records getcwd() and argv[1..] to ./args_probe_out.txt."""
    cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        raise RuntimeError("No C compiler found to build args_probe fixture")
    src_path = atomic_write_text(
        ws_dir / "args_probe.c",
        (
            "#include <stdio.h>\n"
            "#include <unistd.h>\n"
            "#include <limits.h>\n\n"
            "int main(int argc, char **argv) {\n"
            "    char cwd[PATH_MAX];\n"
            "    if (!getcwd(cwd, sizeof(cwd))) cwd[0] = '\\0';\n"
            '    FILE *fp = fopen("args_probe_out.txt", "w");\n'
            "    if (fp) {\n"
            '        fprintf(fp, "CWD=%s\\n", cwd);\n'
            '        fprintf(fp, "ARGC=%d\\n", argc);\n'
            "        for (int i = 1; i < argc; ++i) {\n"
            '            fprintf(fp, "ARG=%s\\n", argv[i]);\n'
            "        }\n"
            "        fclose(fp);\n"
            "    }\n"
            '    printf("CWD=%s ARGC=%d\\n", cwd, argc);\n'
            "    fflush(stdout);\n"
            "    return 0;\n"
            "}\n"
        ),
    )
    bin_path = ws_dir / "args_probe"
    res = subprocess.run(
        [cc, "-g", "-O0", str(src_path), "-o", str(bin_path)],
        cwd=str(ws_dir),
        capture_output=True,
        text=True,
        shell=False,
        check=False,
        timeout=20.0,
    )
    if res.returncode != 0 or not bin_path.is_file():
        raise RuntimeError(f"Failed to compile args_probe: {res.stderr}")
    return bin_path


def _invoke_menu_item(frame: Any, menu_name: str, item_name: str) -> None:
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Main menu bar not found")
    top = find_first(mb, role="menu item", name=menu_name, max_depth=2)
    if top is None:
        raise AssertionError(f"Top-level menu '{menu_name}' not found")
    item = find_first(top, role="menu item", name=item_name, max_depth=4)
    if item is None:
        raise AssertionError(f"Menu item '{menu_name} -> {item_name}' not found")
    invoke_action(item)


def _read_node_text(node: Any) -> str:
    try:
        qt = node.queryText()
        if qt.characterCount > 0:
            return qt.getText(0, min(qt.characterCount, 32768))
    except Exception:
        pass
    return _safe_node_name(node)


def _find_build_dock_raw_log(frame: Any) -> str:
    """Return raw log contents from BuildDiagnosticsDockWidget's showing QPlainTextEdit."""
    chunks: list[str] = []
    for node in find_all(frame, role="text", max_depth=14):
        if "showing" not in get_state_names(node):
            continue
        txt = _read_node_text(node)
        if not txt:
            continue
        low = txt.lower()
        if (
            txt.lstrip().startswith("$ ")
            or "meson" in low
            or "ninja" in low
            or "cmake" in low
            or "gcc" in low
            or "mpicc" in low
            or "clang" in low
            or "-nostartfiles" in low
            or "-fsanitize=" in low
            or "-ffpe-trap=" in low
        ):
            chunks.append(txt)
    return "\n".join(chunks)


def _find_build_dock_status_label(frame: Any) -> str:
    for lbl in find_all(frame, role="label", max_depth=14):
        if "showing" not in get_state_names(lbl):
            continue
        txt = _safe_node_name(lbl).strip()
        if any(
            tok in txt
            for tok in (
                "Build Succeeded",
                "Build Failed",
                "Cancelled",
                "BUILDING",
                "CLEANING",
                "REBUILDING",
                "RECONFIGURING",
                "CONFIGURING",
                "Reconfigure Unavailable",
            )
        ):
            return txt
    return ""


def _find_build_dock_cancel_btn(frame: Any) -> Any | None:
    for btn in find_all(frame, role="button", name="Cancel", max_depth=14):
        if "showing" in get_state_names(btn):
            return btn
    return None


def _wait_build_settled(
    frame: Any,
    *,
    must_contain: Sequence[str],
    expect_success: bool | None = True,
    timeout: float = 40.0,
    description: str = "build action settled",
) -> tuple[str, str]:
    """Wait until Build dock command completes, raw log contains expected tokens, and status settles."""
    state: dict[str, str] = {"status": "", "log": ""}

    def _ready() -> bool:
        cancel_btn = _find_build_dock_cancel_btn(frame)
        if cancel_btn is not None and is_enabled(cancel_btn):
            return False
        status = _find_build_dock_status_label(frame)
        raw_log = _find_build_dock_raw_log(frame)
        state["status"] = status
        state["log"] = raw_log
        if not any(tok in status for tok in ("Build Succeeded", "Build Failed", "Cancelled")):
            return False
        if not all(tok in raw_log for tok in must_contain):
            return False
        if expect_success is True and "Build Succeeded" not in status:
            return False
        return True

    try:
        wait_for(_ready, timeout=timeout, interval=0.15, description=description)
    except TimeoutError as exc:
        raise AssertionError(
            f"{exc} (last status={state['status']!r}, expected tokens={list(must_contain)!r}, "
            f"log_head={state['log'][:500]!r})"
        ) from exc
    return state["status"], state["log"]


def _find_build_profile_combo(frame: Any) -> Any:
    """Locate BuildDiagnosticsDockWidget's profile QComboBox containing Debug/Release/Sanitizers/FP-Trap."""
    for combo in find_all(frame, role="combo box", max_depth=14):
        if "showing" not in get_state_names(combo):
            continue
        items = [_safe_node_name(it).strip() for it in find_all(combo, role="list item", max_depth=4)]
        if "Debug" in items and "Release" in items and "FP-Trap" in items:
            return combo
    raise AssertionError("Build profile combo box not found in Build bottom dock")


def _read_combo_selected_text(combo: Any) -> str:
    """Return QComboBox::currentText() exposed as the combo box node name in Qt6 AT-SPI2."""
    return _safe_node_name(combo).strip()


def _select_build_profile(frame: Any, profile_name: str) -> None:
    """Select profile_name in the Build dock profile QComboBox and verify QComboBox::currentText() updates."""
    _select_build_bottom_tab(frame, timeout=6.0)
    combo = _find_build_profile_combo(frame)
    if _read_combo_selected_text(combo) == profile_name:
        return

    items = find_all(combo, role="list item", max_depth=4)
    target_idx = next(
        (idx for idx, it in enumerate(items) if _safe_node_name(it).strip() == profile_name),
        -1,
    )
    if target_idx < 0:
        seen = [_safe_node_name(it).strip() for it in items]
        raise AssertionError(f"Profile '{profile_name}' not found in Build profile combo (seen: {seen})")

    xdotool = shutil.which("xdotool")
    if not xdotool:
        raise AssertionError("xdotool required to switch Build profile QComboBox cleanly on X11")

    invoke_action(combo)
    time.sleep(0.2)
    keys = ["Home"] + (["Down"] * target_idx) + ["Return"]
    subprocess.run([xdotool, "key", "--delay", "45", *keys], shell=False, check=False, timeout=5.0)

    wait_for(
        lambda: _read_combo_selected_text(_find_build_profile_combo(frame)) == profile_name,
        timeout=5.0,
        interval=0.1,
        description=f"Build profile combo switched to '{profile_name}'",
    )


def _list_x11_window_ids(xdotool: str, pid: int) -> set[str]:
    res = subprocess.run(
        [xdotool, "search", "--pid", str(pid)],
        capture_output=True,
        text=True,
        shell=False,
        check=False,
        timeout=4.0,
    )
    if res.returncode != 0:
        return set()
    return {ln.strip() for ln in res.stdout.splitlines() if ln.strip()}


def _get_x11_window_size(xdotool: str, wid: str) -> tuple[int, int]:
    res = subprocess.run(
        [xdotool, "getwindowgeometry", wid],
        capture_output=True,
        text=True,
        shell=False,
        check=False,
        timeout=4.0,
    )
    for line in res.stdout.splitlines():
        if "Geometry:" in line:
            dims = line.split("Geometry:", 1)[1].strip()
            w_str, h_str = dims.split("x", 1)
            return int(w_str), int(h_str)
    return 402, 164


def _assert_zero_orphan_pids(before_pids: dict[int, str], context: str) -> None:
    """Wait briefly for child process teardown and fail if any orphan test child remains."""
    deadline = time.monotonic() + 4.0
    orphans: list[tuple[int, str]] = []
    while time.monotonic() < deadline:
        after_pids = _snapshot_child_pids()
        orphans = [
            (pid, comm)
            for pid, comm in detect_child_orphans(before_pids, after_pids)
            if comm in ("gridlock", "gdb", "mpirun", "orterun", "prterun", "args_probe", "cmake", "meson", "ninja")
        ]
        if not orphans:
            return
        time.sleep(0.15)
    if orphans:
        raise AssertionError(f"Orphan child process(es) leaked after {context}: {orphans}")


def _live_prereqs() -> tuple[bool, str]:
    if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
        return False, "Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1"
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError as exc:
        return False, f"python3-pyatspi unavailable: {exc}"
    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiBuildSystemsAndWizardLive(unittest.TestCase):
    """Live pyatspi E2E tests for Meson, CMake, single-file C/ASM, Build Profiles, ProjectWizard, and Launch Popover."""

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
        """Build, clean, reconfigure (Release), and rebuild a disposable Meson project in tempfile.TemporaryDirectory."""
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

                    # 3. Switch Build Profile -> Release & Reconfigure Build Directory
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
        """Build, Clean Target, Rebuild Target, and Reconfigure Build Directory on a disposable CMake project."""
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

                    # 3. Rebuild Target (chained clean && build)
                    _invoke_menu_item(session.frame, "Tools", "Rebuild Target")
                    _wait_build_settled(
                        session.frame,
                        must_contain=("--target clean", "&&", "cmake --build"),
                        expect_success=True,
                        timeout=45.0,
                        description="CMake Rebuild Target succeeded",
                    )
                    self.assertTrue(exe_path.is_file() and os.access(exe_path, os.X_OK))

                    # 4. Switch Build Profile -> Release & Reconfigure Build Directory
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
        """Compile standalone single-file .c and _start .s (-nostartfiles) sources cleanly in temp dir."""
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

                # Part B: Standalone .s (_start -> -nostartfiles) build via positional target arg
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
        """Switch Build Profiles (Debug, Release, Sanitizers, FP-Trap) and verify raw build output flags."""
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
                        # Sanitizers may fail at link time on hosts without libasan/libubsan installed,
                        # while still invoking the compiler with the exact sanitizer flags.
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

    def test_05_project_wizard_scaffold_and_compile(self) -> None:
        """Scaffold a real project via File -> New Project... inside temp dir, verify files on disk, and compile it."""
        tools = detect_build_tools()
        if not tools["cmake"] or not tools["gcc"]:
            self.skipTest("cmake and a C/C++ compiler are required to compile scaffolded ProjectWizard project")

        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_wizard_e2e_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                init_ws = root / "init_ws"
                wizard_base = root / "wizard_projects"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                init_ws.mkdir(parents=True, exist_ok=True)
                wizard_base.mkdir(parents=True, exist_ok=True)
                proj_name = "wizard_e2e_app"
                expected_proj_dir = (wizard_base / proj_name).resolve()
                write_trust_config(cfg_dir, trusted_workspaces=[init_ws.resolve(), expected_proj_dir])

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=init_ws,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    helper = _trigger_menu_subprocess(session.pid, "File", "New Project...")
                    try:
                        wiz_dlg = wait_for(
                            lambda: next(
                                (
                                    w
                                    for w in _safe_children(session.app)
                                    if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "New Project"
                                ),
                                None,
                            ),
                            timeout=8.0,
                            interval=0.1,
                            description="New Project wizard dialog opened",
                        )

                        # Identify Project Name (initial 'mpi_app'), Base Location, and Target Directory edits.
                        edits = find_all(wiz_dlg, role="text", max_depth=14)
                        name_edit = next((e for e in edits if _read_node_text(e).strip() == "mpi_app"), None)
                        self.assertIsNotNone(name_edit, "ProjectWizard Project Name QLineEdit ('mpi_app') not found")
                        name_idx = edits.index(name_edit)
                        self.assertGreater(len(edits), name_idx + 2, "Expected Base Location and Target Directory edits after Project Name")
                        base_edit = edits[name_idx + 1]
                        target_dir_edit = edits[name_idx + 2]

                        set_text(name_edit, proj_name)
                        set_text(base_edit, str(wizard_base))
                        wait_for(
                            lambda: proj_name in _read_node_text(target_dir_edit)
                            and str(wizard_base) in _read_node_text(target_dir_edit),
                            timeout=4.0,
                            interval=0.1,
                            description="ProjectWizard synthesized target directory path",
                        )

                        create_btn = find_first(wiz_dlg, role="button", name="Create Project", max_depth=12)
                        self.assertIsNotNone(create_btn, "Create Project button not found in ProjectWizard")
                        self.assertTrue(is_enabled(create_btn), "Create Project button is disabled")
                        invoke_action(create_btn)

                        wait_for(
                            lambda: all(
                                _safe_node_name(w) != "New Project"
                                for w in _safe_children(session.app)
                                if _safe_node_role(w).lower() == "dialog"
                            ),
                            timeout=10.0,
                            interval=0.1,
                            description="ProjectWizard closed after scaffolding",
                        )
                    finally:
                        _finish_helper(helper)

                    # Assert scaffolded project tree exists on disk.
                    self.assertTrue(expected_proj_dir.is_dir(), f"Scaffolded project directory missing: {expected_proj_dir}")
                    self.assertTrue((expected_proj_dir / "CMakeLists.txt").is_file(), "Scaffolded CMakeLists.txt missing")
                    self.assertTrue((expected_proj_dir / ".gitignore").is_file(), "Scaffolded .gitignore missing")
                    src_file = expected_proj_dir / "src" / "main.cpp"
                    if not src_file.is_file():
                        src_file = expected_proj_dir / "src" / "main.c"
                    self.assertTrue(src_file.is_file(), f"Scaffolded primary source file missing under {expected_proj_dir / 'src'}")

                    # Compile the scaffolded project directly via GridLock's Tools -> Build Target!
                    _invoke_menu_item(session.frame, "Tools", "Build Target")
                    _select_build_bottom_tab(session.frame, timeout=6.0)
                    _wait_build_settled(
                        session.frame,
                        must_contain=("cmake", "--build"),
                        expect_success=True,
                        timeout=60.0,
                        description="Scaffolded ProjectWizard CMake project compiled cleanly",
                    )
                    built_bin = expected_proj_dir / "build" / proj_name
                    self.assertTrue(
                        built_bin.is_file() and os.access(built_bin, os.X_OK),
                        f"Expected compiled executable from ProjectWizard scaffold at {built_bin}",
                    )
                    _assert_frame_responsive(session.frame)
        finally:
            _assert_zero_orphan_pids(before_pids, "test_05_project_wizard_scaffold_and_compile")

        self._rows.append(
            {
                "check": "project_wizard_scaffold_compile",
                "details": "File -> New Project... scaffolded CMakeLists.txt/src/main.cpp/.gitignore & compiled cleanly",
                "status": "PASS",
            }
        )

    def test_06_toolbar_launch_options_popover_args_cwd_and_stop_at_main(self) -> None:
        """Configure --args, CWD, and Stop at main() via #toolbarLaunchOptionsBtn ('Config') and verify runtime delivery."""
        tools = detect_build_tools()
        if not tools["gcc"] or not shutil.which("gdb"):
            self.skipTest("gcc and gdb are required for Launch Options popover live execution test")
        xdotool = shutil.which("xdotool")
        if not xdotool:
            self.skipTest("xdotool is required to interact with QToolButton::InstantPopup menu without blocking AT-SPI2")

        import pyatspi  # type: ignore[import-not-found]

        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_popover_e2e_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws_pop"
                custom_cwd = ws_dir / "run_cwd"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                custom_cwd.mkdir(parents=True, exist_ok=True)
                probe_bin = _write_args_probe_binary(ws_dir)
                write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

                expected_args = "--alpha 42 --beta gridlock_popover_token"
                out_file = custom_cwd / "args_probe_out.txt"

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    target=probe_bin,
                    extra_args=["--config-dir", str(cfg_dir), "--ranks", "1"],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    assert session.pid is not None
                    try:
                        # 1. Activate main window and open #toolbarLaunchOptionsBtn ('Config') via WINDOW_COORDS click.
                        wids_before = _list_x11_window_ids(xdotool, session.pid)
                        self.assertTrue(wids_before, "No X11 window found for GridLock PID")
                        main_wid = sorted(wids_before)[0]
                        subprocess.run([xdotool, "windowactivate", "--sync", main_wid], shell=False, check=False, timeout=4.0)
                        time.sleep(0.2)

                        cfg_btn = find_first(session.frame, role="push button menu", name="Config", max_depth=8)
                        if cfg_btn is None:
                            cfg_btn = find_first(session.frame, name="Config", max_depth=8)
                        self.assertIsNotNone(cfg_btn, "Toolbar Launch Options 'Config' button not found")
                        wbb = cfg_btn.queryComponent().getExtents(pyatspi.WINDOW_COORDS)
                        rx = int(wbb.x + max(6, wbb.width // 2))
                        ry = int(wbb.y + max(4, wbb.height // 2))
                        subprocess.run(
                            [xdotool, "mousemove", "--window", main_wid, str(rx), str(ry), "click", "1"],
                            shell=False,
                            check=False,
                            timeout=4.0,
                        )

                        pop_wid = wait_for(
                            lambda: next(iter(_list_x11_window_ids(xdotool, session.pid) - wids_before), None),
                            timeout=6.0,
                            interval=0.1,
                            description="Toolbar Launch Options popover X11 window opened",
                        )
                        pop_w, pop_h = _get_x11_window_size(xdotool, pop_wid)
                        self.assertGreaterEqual(pop_w, 240, f"Unexpectedly narrow Launch Options popover: {pop_w}x{pop_h}")
                        self.assertGreaterEqual(pop_h, 110, f"Unexpectedly short Launch Options popover: {pop_w}x{pop_h}")

                        # 2. Populate Row 1 (Program Arguments --args) and Row 2 (Working Directory);
                        # Row 3 (Stop at main()) is checked by default and exercised during Debug -> Run Target below.
                        field_x = str(int(pop_w * 0.65))
                        args_y = str(int(pop_h * 0.14))
                        cwd_y = str(int(pop_h * 0.34))
                        subprocess.run(
                            [xdotool, "mousemove", "--window", pop_wid, field_x, args_y, "click", "1"],
                            shell=False,
                            check=False,
                            timeout=4.0,
                        )
                        time.sleep(0.1)
                        subprocess.run([xdotool, "key", "ctrl+a"], shell=False, check=False, timeout=4.0)
                        subprocess.run(
                            [xdotool, "type", "--delay", "8", "--", expected_args],
                            shell=False,
                            check=False,
                            timeout=8.0,
                        )
                        time.sleep(0.1)
                        subprocess.run(
                            [xdotool, "mousemove", "--window", pop_wid, field_x, cwd_y, "click", "1"],
                            shell=False,
                            check=False,
                            timeout=4.0,
                        )
                        time.sleep(0.1)
                        subprocess.run([xdotool, "key", "ctrl+a"], shell=False, check=False, timeout=4.0)
                        subprocess.run(
                            [xdotool, "type", "--delay", "8", "--", str(custom_cwd.resolve())],
                            shell=False,
                            check=False,
                            timeout=8.0,
                        )
                        time.sleep(0.1)

                        # Dismiss popover with Escape -> fires QMenu::aboutToHide -> persistLaunchOpts().
                        subprocess.run([xdotool, "key", "Escape"], shell=False, check=False, timeout=4.0)
                        wait_for(
                            lambda: pop_wid not in _list_x11_window_ids(xdotool, session.pid),
                            timeout=5.0,
                            interval=0.1,
                            description="Toolbar Launch Options popover closed",
                        )

                        # 3. Verify persistence in <ws>/.gridlock/settings.toml (camelCase project keys).
                        settings_path = ws_dir / ".gridlock" / "settings.toml"
                        wait_for(
                            lambda: settings_path.is_file()
                            and "gridlock_popover_token" in settings_path.read_text(encoding="utf-8"),
                            timeout=5.0,
                            interval=0.1,
                            description="Launch Options persisted to .gridlock/settings.toml",
                        )
                        parsed = tomllib.loads(settings_path.read_text(encoding="utf-8"))
                        proj_tbl = parsed.get("project", parsed)
                        saved_args = str(
                            proj_tbl.get("targetArguments")
                            or proj_tbl.get("programArguments")
                            or proj_tbl.get("target_arguments")
                            or ""
                        )
                        saved_wd = str(proj_tbl.get("workingDirectory") or proj_tbl.get("working_directory") or "")
                        self.assertIn("gridlock_popover_token", saved_args)
                        self.assertEqual(Path(saved_wd).resolve(), custom_cwd.resolve())

                        # 4. Launch with Run Target (zero user breakpoints) -> verify Stop at main() pauses before file write!
                        _invoke_menu_item(session.frame, "Debug", "Run Target")
                        wait_for(
                            lambda: (
                                (cont := find_first(session.frame, role="button", name="Continue", max_depth=8))
                                is not None
                                and is_enabled(cont)
                            ),
                            timeout=18.0,
                            interval=0.15,
                            description="Debugger paused at main() via Stop at main()",
                        )
                        # Give stop event a brief beat to settle and confirm program has not run past main() yet.
                        time.sleep(0.35)
                        self.assertFalse(
                            out_file.exists(),
                            "args_probe_out.txt already existed while supposedly stopped at main()",
                        )

                        # 5. Continue execution to completion via Debug -> Continue -> assert exact --args and CWD delivered!
                        _invoke_menu_item(session.frame, "Debug", "Continue")

                        wait_for(
                            lambda: out_file.is_file() and "ARG=gridlock_popover_token" in out_file.read_text(encoding="utf-8"),
                            timeout=12.0,
                            interval=0.15,
                            description="args_probe wrote exact --args inside custom CWD",
                        )
                        lines = [ln.strip() for ln in out_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
                        cwd_line = next((ln.split("=", 1)[1] for ln in lines if ln.startswith("CWD=")), "")
                        got_args = [ln.split("=", 1)[1] for ln in lines if ln.startswith("ARG=")]
                        self.assertEqual(Path(cwd_line).resolve(), custom_cwd.resolve())
                        self.assertEqual(got_args, ["--alpha", "42", "--beta", "gridlock_popover_token"])
                        _assert_frame_responsive(session.frame)
                    finally:
                        # Cleanly terminate any active debug session and allow MainWindow/GdbRankCoordinator
                        # destructors to reap rank GDB processes before GridLockSession.__exit__.
                        _stop_session_if_active(session.frame)
                        try:
                            _invoke_menu_item(session.frame, "File", "Exit")
                            if session.proc is not None:
                                session.proc.wait(timeout=6.0)
                        except Exception:
                            pass
        finally:
            _assert_zero_orphan_pids(before_pids, "test_06_toolbar_launch_options_popover_args_cwd_and_stop_at_main")

        self._rows.append(
            {
                "check": "toolbar_launch_options_popover",
                "details": "Config popover -> --args + custom CWD + Stop at main() paused then delivered exact argv/CWD",
                "status": "PASS",
            }
        )


if __name__ == "__main__":
    unittest.main()
