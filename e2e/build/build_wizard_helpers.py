"""Helper utilities for e2e/build/test_gui_build_systems_and_wizard.py."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.build.test_gui_make_autotools import (  # noqa: E402
    _select_build_bottom_tab,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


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
    """Report availability of cmake, meson, ninja, and a C compiler
    (gcc/cc/clang).
    """
    probe = which_fn or shutil.which
    has_gcc = any(probe(cc) is not None for cc in ("gcc", "cc", "clang"))
    return {
        "cmake": probe("cmake") is not None,
        "meson": probe("meson") is not None,
        "ninja": probe("ninja") is not None,
        "gcc": has_gcc,
    }


def expected_profile_flag_tokens(profile: str) -> tuple[str, ...]:
    """Return expected compiler flag substrings emitted for a GridLock Build
    Profile.
    """
    if profile not in PROFILE_FLAG_TOKENS:
        raise ValueError(f"Unknown build profile: {profile!r}")
    return PROFILE_FLAG_TOKENS[profile]


def write_meson_project(tmp_dir: str | Path) -> dict[str, Path]:
    """Create a minimal disposable Meson C executable project strictly inside
    tmp_dir.
    """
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
    """Create a minimal disposable CMake C executable project strictly inside
    tmp_dir.
    """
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
    """Create standalone single-file .c and _start .s sources (no build system
    files) inside tmp_dir.
    """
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
    """Render a compact summary table of build systems, profiles, wizard, and
    popover checks.
    """
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _write_args_probe_binary(ws_dir: Path) -> Path:
    """Compile a tiny C helper binary that records getcwd() and argv[1..] to
    ./args_probe_out.txt.
    """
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
    item = find_first(top, role="menu item", name=item_name, max_depth=6)
    if item is None:
        raise AssertionError(f"Menu item '{menu_name} -> {item_name}' not found")
    invoke_action(item)


def _read_node_text(node: Any) -> str:
    try:
        qt = node.queryText()
        if qt.characterCount > 0:
            return qt.getText(0, min(qt.characterCount, 32768))
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    return _safe_node_name(node)


def _find_build_dock_raw_log(frame: Any) -> str:
    """Return raw log contents from BuildDiagnosticsDockWidget's showing
    QPlainTextEdit.
    """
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
    """Wait until Build dock command completes, raw log contains expected tokens,
    and status settles.
    """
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
    """Locate BuildDiagnosticsDockWidget's profile QComboBox containing
    Debug/Release/Sanitizers/FP-Trap.
    """
    for combo in find_all(frame, role="combo box", max_depth=14):
        if "showing" not in get_state_names(combo):
            continue
        items = [_safe_node_name(it).strip() for it in find_all(combo, role="list item", max_depth=4)]
        if "Debug" in items and "Release" in items and "FP-Trap" in items:
            return combo
    raise AssertionError("Build profile combo box not found in Build bottom dock")


def _read_combo_selected_text(combo: Any) -> str:
    """Return QComboBox::currentText() exposed as the combo box node name in Qt6
    AT-SPI2.
    """
    return _safe_node_name(combo).strip()


def _select_build_profile(frame: Any, profile_name: str) -> None:
    """Select profile_name in the Build dock profile QComboBox and verify
    QComboBox::currentText() updates.
    """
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
    """Wait briefly for child process teardown and fail if any orphan test child
    remains.
    """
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
