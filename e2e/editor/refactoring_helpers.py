"""Helper utilities for e2e/editor/test_gui_refactoring.py."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.editor.refactoring_fixtures import (  # noqa: E402, F401
    _ASM_AARCH64_SRC,
    _ASM_NASM_SRC,
    _ASM_X86_64_SRC,
    _C_CALC_C,
    _C_CALC_H,
    _FALLBACK_FLUX_CPP,
    _FALLBACK_FLUX_HPP,
    _FORTRAN_SRC,
    _ODIN_SRC,
    _PARTICLE_MODEL_CPP,
    _PARTICLE_MODEL_HPP,
    _RUST_SRC,
    _ZIG_SRC,
    CPP_CLASS_ONLY_MENU_PREFIXES,
    CPP_REFACTOR_MENU_PREFIXES,
    detect_polyglot_toolchains,
    format_refactor_summary_table,
    POLYGLOT_TOOLCHAINS,
    verify_comment_toggle_roundtrip,
    verify_refactor_diff_preview,
    write_polyglot_refactor_fixtures,
)
from e2e.editor.test_gui_treesitter_polyglot import (  # noqa: E402
    _open_file_in_editor,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


def _read_text_node(node: Any) -> str:
    try:
        ti = node.queryText()
        n = int(getattr(ti, "characterCount", 0))
        if n > 0:
            return str(ti.getText(0, min(n, 65536)) or "")
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    return _safe_node_name(node)


def _find_line_number_containing(file_path: Path, substring: str) -> int:
    for idx, ln in enumerate(file_path.read_text(encoding="utf-8").splitlines(), start=1):
        if substring in ln:
            return idx
    raise AssertionError(f"Substring {substring!r} not found in {file_path}")


def _invoke_menu_sync(frame: Any, menu_name: str, item_name: str) -> None:
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    top = find_first(mb, role="menu item", name=menu_name, max_depth=2)
    if top is None:
        raise AssertionError(f"Top menu '{menu_name}' not found")
    item = find_first(top, role="menu item", name=item_name, max_depth=5)
    if item is None:
        raise AssertionError(f"Menu item '{menu_name} -> {item_name}' not found")
    invoke_action(item)


def _save_active_file(frame: Any) -> None:
    _invoke_menu_sync(frame, "File", "Save Source File")
    time.sleep(0.25)


def _save_all_files(frame: Any) -> None:
    mb = find_first(frame, role="menu bar", max_depth=3)
    file_m = find_first(mb, role="menu item", name="File", max_depth=2) if mb is not None else None
    save_all = find_first(file_m, role="menu item", name="Save All", max_depth=5) if file_m is not None else None
    if save_all is not None and is_enabled(save_all):
        invoke_action(save_all)
        time.sleep(0.25)
    _save_active_file(frame)


def _open_and_wait_tab(
    session: GridLockSession,
    file_path: Path,
    *,
    timeout: float = 8.0,
) -> None:
    """Open file_path via File -> Open Source File... and wait for its editor tab
    to be visible.
    """
    _open_file_in_editor(session, file_path, timeout=timeout)
    fname = file_path.name.lower()
    wait_for(
        lambda: any(
            fname in _safe_node_name(t).lower()
            for t in find_all(session.frame, role="page tab", max_depth=10)
        ),
        timeout=timeout,
        interval=0.1,
        description=f"Editor tab '{file_path.name}' visible",
    )
    time.sleep(0.2)


def _go_to_line_via_menu(session: GridLockSession, line_num: int) -> None:
    """Use Edit -> Go to Line... to position cursor at line_num (1-based) and
    focus SourceCodeView.
    """
    assert session.pid is not None
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Edit",
        "Go to Line...",
        title_contains="Go to Line",
        timeout=5.0,
        retries=2,
    )
    try:
        spin = find_first(dlg, role="spin button", max_depth=6)
        if spin is not None:
            set_spin_value(spin, line_num)
        else:
            edits = find_all(dlg, role="text", max_depth=6)
            if not edits:
                raise AssertionError("Go to Line dialog missing spin button / text input")
            set_text(edits[0], str(line_num))
        ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
        if ok_btn is None:
            raise AssertionError("Go to Line dialog missing OK button")
        invoke_action(ok_btn, "Press")
        wait_for(
            lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
            timeout=5.0,
            interval=0.1,
            description="Go to Line dialog closed",
        )
        time.sleep(0.15)
    finally:
        _finish_helper(helper)


def _trigger_dynamic_refactor_action_async(
    target_pid: int,
    item_prefix: str,
) -> subprocess.Popen[str]:
    """Open top-level Refactor menu (firing aboutToShow) and trigger the matching
    action asynchronously.
    """
    snippet = "\n".join(
        [
            "import sys, time, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app, _safe_node_name",
            "from e2e.common.pyatspi_harness import find_all, find_first, invoke_action, is_enabled",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "mb = find_first(app[0], role='menu bar', max_depth=3)",
            "ref_m = find_first(mb, role='menu item', name='Refactor', max_depth=2)",
            "if ref_m is None:",
            "    sys.exit(2)",
            "invoke_action(ref_m)",
            "time.sleep(0.2)",
            "needle = sys.argv[2].lower()",
            "target = None",
            "for it in find_all(ref_m, role='menu item', max_depth=5):",
            "    if it == ref_m:",
            "        continue",
            "    nm = _safe_node_name(it).strip()",
            "    if nm.lower().startswith(needle) or needle in nm.lower():",
            "        target = it",
            "        break",
            "if target is None:",
            "    sys.exit(3)",
            "if not is_enabled(target):",
            "    sys.exit(4)",
            "invoke_action(target)",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), item_prefix],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )


def _inspect_refactor_menu_states(session: GridLockSession) -> dict[str, bool]:
    """Open Refactor menu (triggering aboutToShow), capture {label: enabled}, and
    dismiss menu with Escape.
    """
    mb = find_first(session.frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    ref_m = find_first(mb, role="menu item", name="Refactor", max_depth=2)
    if ref_m is None:
        raise AssertionError("Top-level 'Refactor' menu not found")
    invoke_action(ref_m)
    time.sleep(0.25)
    states: dict[str, bool] = {}
    for it in find_all(ref_m, role="menu item", max_depth=5):
        if it == ref_m:
            continue
        nm = _safe_node_name(it).strip()
        if nm:
            states[nm] = is_enabled(it)
    # Close the open menu cleanly without clicking any action
    if shutil.which("xdotool"):
        subprocess.run(["xdotool", "key", "Escape"], shell=False, check=False, timeout=4.0)
        time.sleep(0.15)
    else:
        try:
            invoke_action(ref_m)
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    return states


def _wait_for_refactor_preview_dialog(
    session: GridLockSession,
    *,
    timeout: float = 8.0,
) -> Any:
    return wait_for(
        lambda: next(
            (
                d
                for d in _find_visible_dialogs(session.app, session.frame)
                if "refactor preview" in _safe_node_name(d).lower()
                and find_first(d, role="button", name_regex=r"^Apply", max_depth=8) is not None
            ),
            None,
        ),
        timeout=timeout,
        interval=0.1,
        description="RefactorPreviewDialog opened",
    )


def _read_preview_diff_text(preview_dlg: Any) -> str:
    diff_node = find_first(preview_dlg, role="text", name="Refactoring diff preview", max_depth=8)
    if diff_node is None:
        texts = find_all(preview_dlg, role="text", max_depth=8)
        diff_node = texts[-1] if texts else None
    if diff_node is None:
        return ""
    return _read_text_node(diff_node)


def _click_preview_button(
    session: GridLockSession,
    preview_dlg: Any,
    button_prefix: str,
) -> None:
    btn = find_first(preview_dlg, role="button", name_regex=rf"^{re.escape(button_prefix)}", max_depth=8)
    if btn is None or not is_enabled(btn):
        raise AssertionError(f"RefactorPreviewDialog missing enabled '{button_prefix}' button")
    invoke_action(btn, "Press")
    wait_for(
        lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
        timeout=6.0,
        interval=0.1,
        description=f"RefactorPreviewDialog closed after '{button_prefix}'",
    )
    time.sleep(0.2)


def _compile_c_file(
    gcc: str,
    c_path: Path,
    out_obj: Path,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [gcc, "-std=c17", "-Wall", "-Wextra", "-c", str(c_path), "-o", str(out_obj)],
        capture_output=True,
        text=True,
        shell=False,
        timeout=20.0,
        check=False,
    )


def _compile_cpp_file(
    gxx: str,
    cpp_path: Path,
    out_obj: Path,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [gxx, "-std=c++20", "-Wall", "-Wextra", "-c", str(cpp_path), "-o", str(out_obj)],
        capture_output=True,
        text=True,
        shell=False,
        timeout=20.0,
        check=False,
    )


def _validate_polyglot_file_syntax(
    lang: str,
    file_path: Path,
    toolchains: Mapping[str, str | None],
    scratch_dir: Path,
) -> tuple[str, str]:
    """Syntax-check or compile file_path when its toolchain is installed; return
    ('PASS'|'SKIP'|'FAIL', detail).
    """
    if lang == "fortran":
        gf = toolchains.get("gfortran")
        if not gf:
            return ("SKIP", "gfortran not on PATH")
        proc = subprocess.run(
            [gf, "-fsyntax-only", f"-J{scratch_dir}", str(file_path)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=15.0,
            check=False,
        )
        return ("PASS" if proc.returncode == 0 else "FAIL", (proc.stderr or "gfortran ok").strip())

    if lang == "asm_x86_64":
        as_bin = toolchains.get("as")
        if not as_bin:
            return ("SKIP", "GNU as not on PATH")
        out_o = scratch_dir / "asm_x86_64.o"
        proc = subprocess.run(
            [as_bin, "--64", str(file_path), "-o", str(out_o)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=15.0,
            check=False,
        )
        return ("PASS" if proc.returncode == 0 else "FAIL", (proc.stderr or "as --64 ok").strip())

    if lang == "asm_aarch64":
        arm_as = toolchains.get("aarch64-linux-gnu-as")
        if not arm_as:
            return ("SKIP", "aarch64-linux-gnu-as not on PATH")
        out_o = scratch_dir / "asm_aarch64.o"
        proc = subprocess.run(
            [arm_as, str(file_path), "-o", str(out_o)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=15.0,
            check=False,
        )
        return ("PASS" if proc.returncode == 0 else "FAIL", (proc.stderr or "aarch64 as ok").strip())

    if lang == "odin":
        odin = toolchains.get("odin")
        if not odin:
            return ("SKIP", "odin not on PATH")
        proc = subprocess.run(
            [odin, "check", str(file_path.parent), "-no-entry-point"],
            capture_output=True,
            text=True,
            shell=False,
            timeout=20.0,
            check=False,
        )
        return ("PASS" if proc.returncode == 0 else "FAIL", (proc.stderr or proc.stdout or "odin check ok").strip())

    if lang == "rust":
        rustc = toolchains.get("rustc")
        if not rustc:
            return ("SKIP", "rustc not on PATH")
        out_meta = scratch_dir / "libpoly_rust.rmeta"
        proc = subprocess.run(
            [rustc, "--crate-type", "lib", "--emit=metadata", "-o", str(out_meta), str(file_path)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=20.0,
            check=False,
        )
        return ("PASS" if proc.returncode == 0 else "FAIL", (proc.stderr or "rustc metadata ok").strip())

    if lang == "zig":
        zig = toolchains.get("zig")
        if not zig:
            return ("SKIP", "zig not on PATH")
        proc = subprocess.run(
            [zig, "ast-check", str(file_path)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=20.0,
            check=False,
        )
        return ("PASS" if proc.returncode == 0 else "FAIL", (proc.stderr or "zig ast-check ok").strip())

    return ("SKIP", f"no validator configured for {lang}")


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    if not shutil.which("xdotool"):
        return False, "xdotool not installed (required for selection and menu navigation)"

    return True, ""
