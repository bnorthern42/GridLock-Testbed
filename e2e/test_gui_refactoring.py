"""Live pyatspi GUI tests for GridLock C/C++ Refactoring Engines (T-028) and Polyglot Refactoring / Comment Toggles (T-058)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.test_gui_chrome_and_menus import _find_x11_window_id  # noqa: E402
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.test_gui_treesitter_polyglot import _open_file_in_editor  # noqa: E402

POLYGLOT_TOOLCHAINS: tuple[str, ...] = (
    "gcc",
    "g++",
    "gfortran",
    "rustc",
    "zig",
    "odin",
    "as",
    "aarch64-linux-gnu-as",
)

CPP_CLASS_ONLY_MENU_PREFIXES: tuple[str, ...] = (
    "Generate Constructor...",
    "Generate Special Members (Rule of 5)...",
    "Generate Comparison Operators...",
)

CPP_REFACTOR_MENU_PREFIXES: tuple[str, ...] = (
    "Extract Function / Method...",
    *CPP_CLASS_ONLY_MENU_PREFIXES,
    "Move Definition to",
)

_FALLBACK_FLUX_HPP = """#pragma once

#include <cstddef>
#include <string>
#include <vector>

namespace gridlock_refactor {

class FluxModel {
public:
    virtual ~FluxModel() = default;
    virtual std::string label() const = 0;
    virtual double evaluate_face(double left_val, double right_val, double dt) const = 0;
};

class LaxFriedrichsModel : public FluxModel {
public:
    std::string label() const override;
    double evaluate_face(double left_val, double right_val, double dt) const override;
};

double compute_flux_step(const FluxModel &model, std::vector<double> &cells, double dt);

} // namespace gridlock_refactor
"""

_FALLBACK_FLUX_CPP = """#include "flux_solver.hpp"

namespace gridlock_refactor {

std::string LaxFriedrichsModel::label() const {
    return "LaxFriedrichs";
}

double LaxFriedrichsModel::evaluate_face(double left_val, double right_val, double dt) const {
    return 0.5 * (left_val + right_val) - 0.5 * dt * (right_val - left_val);
}

double compute_flux_step(const FluxModel &model, std::vector<double> &cells, double dt) {
    if (cells.size() < 2) {
        return 0.0;
    }

    std::vector<double> updated = cells;
    double total_flux = 0.0;

    /* Extract-Function candidate block */
    for (std::size_t i = 1; i + 1 < cells.size(); ++i) {
        double f_left = model.evaluate_face(cells[i - 1], cells[i], dt);
        double f_right = model.evaluate_face(cells[i], cells[i + 1], dt);
        double delta = f_right - f_left;
        updated[i] = cells[i] - dt * delta;
        total_flux += delta;
    }

    cells = updated;
    return total_flux;
}

} // namespace gridlock_refactor
"""

_C_CALC_H = """#ifndef GRIDLOCK_C_CALC_H
#define GRIDLOCK_C_CALC_H

int c_accum_range(const int *vals, int count);

#endif
"""

_C_CALC_C = """#include "c_calc.h"

int c_accum_range(const int *vals, int count) {
    int total = 0;
    for (int i = 0; i < count; ++i) {
        int term = vals[i] * 2;
        total += term + 1;
    }
    return total;
}
"""

_PARTICLE_MODEL_HPP = """#pragma once

namespace gridlock_refactor {

class ParticleState {
public:
    int id;
    double mass;
    double velocity;

    double kinetic_energy() const {
        return 0.5 * mass * velocity * velocity;
    }
};

double total_momentum(const ParticleState& p);

} // namespace gridlock_refactor
"""

_PARTICLE_MODEL_CPP = """#include "particle_model.hpp"

namespace gridlock_refactor {

double total_momentum(const ParticleState& p) {
    return p.mass * p.velocity;
}

} // namespace gridlock_refactor
"""

_ASM_X86_64_SRC = """.text
.globl asm_add_x86
.type asm_add_x86, @function
asm_add_x86:
    movq %rdi, %rax
    addq %rsi, %rax
    ret
.size asm_add_x86, .-asm_add_x86
"""

_ASM_AARCH64_SRC = """.text
.globl asm_add_arm64
.type asm_add_arm64, %function
asm_add_arm64:
    add x0, x0, x1
    ret
.size asm_add_arm64, .-asm_add_arm64
"""

_ASM_NASM_SRC = """section .text
global asm_add_nasm
asm_add_nasm:
    mov rax, rdi
    add rax, rsi
    ret
"""

_ODIN_SRC = """package poly_refactor

odin_add :: proc(a: int, b: int) -> int {
    sum := a + b
    return sum
}
"""

_RUST_SRC = """pub fn rust_add(a: i64, b: i64) -> i64 {
    let sum = a + b;
    sum
}
"""

_ZIG_SRC = """pub fn zigAdd(a: i64, b: i64) i64 {
    const sum = a + b;
    return sum;
}
"""

_FORTRAN_SRC = """module poly_refactor_mod
  implicit none
contains
  pure function fortran_add(a, b) result(res)
    integer, intent(in) :: a, b
    integer :: res
    res = a + b
  end function fortran_add
end module poly_refactor_mod
"""


def write_polyglot_refactor_fixtures(tmp_dir: str | Path) -> dict[str, Path]:
    """Create disposable C++, x86_64/AArch64/NASM ASM, Odin, Rust, Zig, and Fortran fixtures in tmp_dir."""
    root = Path(tmp_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)

    flux_hpp = root / "flux_solver.hpp"
    flux_cpp = root / "flux_solver.cpp"
    repo_flux_hpp = REPO_ROOT / "refactor" / "flux_solver.hpp"
    repo_flux_cpp = REPO_ROOT / "refactor" / "flux_solver.cpp"
    if repo_flux_hpp.is_file() and repo_flux_cpp.is_file():
        shutil.copy2(repo_flux_hpp, flux_hpp)
        shutil.copy2(repo_flux_cpp, flux_cpp)
    else:
        flux_hpp.write_text(_FALLBACK_FLUX_HPP, encoding="utf-8")
        flux_cpp.write_text(_FALLBACK_FLUX_CPP, encoding="utf-8")

    c_h = root / "c_calc.h"
    c_c = root / "c_calc.c"
    c_h.write_text(_C_CALC_H, encoding="utf-8")
    c_c.write_text(_C_CALC_C, encoding="utf-8")

    cpp_hpp = root / "particle_model.hpp"
    cpp_cpp = root / "particle_model.cpp"
    cpp_hpp.write_text(_PARTICLE_MODEL_HPP, encoding="utf-8")
    cpp_cpp.write_text(_PARTICLE_MODEL_CPP, encoding="utf-8")

    asm_x86 = root / "asm_x86_64.s"
    asm_x86.write_text(_ASM_X86_64_SRC, encoding="utf-8")

    asm_arm64 = root / "asm_aarch64.s"
    asm_arm64.write_text(_ASM_AARCH64_SRC, encoding="utf-8")

    asm_nasm = root / "asm_nasm.nasm"
    asm_nasm.write_text(_ASM_NASM_SRC, encoding="utf-8")

    odin_dir = root / "odin_pkg"
    odin_dir.mkdir(parents=True, exist_ok=True)
    odin_file = odin_dir / "poly_odin.odin"
    odin_file.write_text(_ODIN_SRC, encoding="utf-8")

    rust_file = root / "poly_rust.rs"
    rust_file.write_text(_RUST_SRC, encoding="utf-8")

    zig_file = root / "poly_zig.zig"
    zig_file.write_text(_ZIG_SRC, encoding="utf-8")

    fortran_file = root / "poly_fortran.f90"
    fortran_file.write_text(_FORTRAN_SRC, encoding="utf-8")

    return {
        "c_header": c_h,
        "c_source": c_c,
        "flux_header": flux_hpp,
        "flux_source": flux_cpp,
        "cpp_header": cpp_hpp,
        "cpp_source": cpp_cpp,
        "asm_x86_64": asm_x86,
        "asm_aarch64": asm_arm64,
        "asm_nasm": asm_nasm,
        "odin": odin_file,
        "rust": rust_file,
        "zig": zig_file,
        "fortran": fortran_file,
    }


def verify_comment_toggle_roundtrip(
    original: str,
    commented: str,
    restored: str,
    prefix: str,
) -> bool:
    """Assert Toggle Comment inserted exact comment prefix and second toggle restored original text."""
    if not prefix:
        raise AssertionError("Comment prefix must be non-empty")
    if commented == original:
        raise AssertionError(f"Toggle Comment produced no change (expected prefix {prefix!r})")

    orig_lines = original.splitlines()
    comm_lines = commented.splitlines()
    if len(orig_lines) != len(comm_lines):
        raise AssertionError(
            f"Toggle Comment altered line count ({len(orig_lines)} -> {len(comm_lines)})"
        )

    changed_indices: list[int] = []
    for idx, (orig_ln, comm_ln) in enumerate(zip(orig_lines, comm_lines)):
        if orig_ln == comm_ln:
            continue
        changed_indices.append(idx)
        indent_len = len(orig_ln) - len(orig_ln.lstrip(" \t"))
        indent = orig_ln[:indent_len]
        body = orig_ln[indent_len:]
        if not comm_ln.startswith(indent):
            raise AssertionError(
                f"Line {idx + 1} lost indentation on Toggle Comment: {orig_ln!r} -> {comm_ln!r}"
            )
        after_indent = comm_ln[indent_len:]
        if not after_indent.startswith(prefix):
            raise AssertionError(
                f"Line {idx + 1} commented with wrong prefix (expected {prefix!r}): {comm_ln!r}"
            )
        remainder = after_indent[len(prefix) :]
        if remainder.startswith(" "):
            remainder = remainder[1:]
        if remainder != body:
            raise AssertionError(
                f"Line {idx + 1} body corrupted on Toggle Comment: {body!r} vs {remainder!r}"
            )

    if not changed_indices:
        raise AssertionError(f"Expected at least one line commented with {prefix!r}")
    if restored != original:
        raise AssertionError(
            f"Second Toggle Comment did not restore original content.\n"
            f"Expected:\n{original}\nActual:\n{restored}"
        )
    return True


def detect_polyglot_toolchains(
    which_fn: Callable[[str], str | None] | None = None,
) -> dict[str, str | None]:
    """Return mapping of polyglot compiler/assembler binary names to resolved paths (or None)."""
    resolver = which_fn if which_fn is not None else shutil.which
    return {tool: resolver(tool) for tool in POLYGLOT_TOOLCHAINS}


def verify_refactor_diff_preview(
    diff_text: str,
    expected_tokens: Sequence[str] = (),
) -> bool:
    """Assert RefactorPreviewDialog diff preview contains diff markers and all expected tokens."""
    body = str(diff_text or "").strip()
    if not body:
        raise AssertionError("RefactorPreviewDialog diff preview is empty")
    lines = body.splitlines()
    has_diff_marker = any(
        ln.startswith(("+", "-", "@@", "---", "+++")) for ln in lines
    )
    if not has_diff_marker:
        raise AssertionError(
            f"RefactorPreviewDialog preview missing unified diff markers (+/-/@): {body[:240]!r}"
        )
    for tok in expected_tokens:
        if tok and tok not in body:
            raise AssertionError(
                f"RefactorPreviewDialog preview missing expected token {tok!r}: {body[:320]!r}"
            )
    return True


def format_refactor_summary_table(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact ASCII summary table of refactoring and comment-toggle results."""
    cols = ("language", "action", "status", "details")
    widths = {
        c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c)
        for c in cols
    }
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _read_text_node(node: Any) -> str:
    try:
        ti = node.queryText()
        n = int(getattr(ti, "characterCount", 0))
        if n > 0:
            return str(ti.getText(0, min(n, 65536)) or "")
    except Exception:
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


def _open_and_wait_tab(session: GridLockSession, file_path: Path, *, timeout: float = 8.0) -> None:
    """Open file_path via File -> Open Source File... and wait for its editor tab to be visible."""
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
    """Use Edit -> Go to Line... to position cursor at line_num (1-based) and focus SourceCodeView."""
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
    """Open top-level Refactor menu (firing aboutToShow) and trigger the matching action asynchronously."""
    snippet = "\n".join(
        [
            "import sys, time, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app, _safe_node_name",
            "from e2e.pyatspi_harness import find_all, find_first, invoke_action, is_enabled",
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
    """Open Refactor menu (triggering aboutToShow), capture {label: enabled}, and dismiss menu with Escape."""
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


def _click_preview_button(session: GridLockSession, preview_dlg: Any, button_prefix: str) -> None:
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


def _compile_c_file(gcc: str, c_path: Path, out_obj: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [gcc, "-std=c17", "-Wall", "-Wextra", "-c", str(c_path), "-o", str(out_obj)],
        capture_output=True,
        text=True,
        shell=False,
        timeout=20.0,
        check=False,
    )


def _compile_cpp_file(gxx: str, cpp_path: Path, out_obj: Path) -> subprocess.CompletedProcess[str]:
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
    """Syntax-check or compile file_path when its toolchain is installed; return ('PASS'|'SKIP'|'FAIL', detail)."""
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


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiRefactoringLive(unittest.TestCase):
    """Live AT-SPI2 E2E suite for C/C++ refactoring engines (T-028) and polyglot comment/refusal checks (T-058)."""

    def _run_comment_toggle_check(
        self,
        session: GridLockSession,
        file_path: Path,
        target_substring: str,
        expected_prefix: str,
    ) -> None:
        original = file_path.read_text(encoding="utf-8")
        line_num = _find_line_number_containing(file_path, target_substring)
        _go_to_line_via_menu(session, line_num)

        # Toggle ON -> Save -> read disk
        _invoke_menu_sync(session.frame, "Edit", "Toggle Comment")
        time.sleep(0.25)
        _save_active_file(session.frame)
        commented = file_path.read_text(encoding="utf-8")

        # Toggle OFF -> Save -> read disk (only when first toggle actually changed content)
        if commented != original:
            _invoke_menu_sync(session.frame, "Edit", "Toggle Comment")
            time.sleep(0.25)
            _save_active_file(session.frame)
        restored = file_path.read_text(encoding="utf-8")

        verify_comment_toggle_roundtrip(original, commented, restored, expected_prefix)

    def test_01_cpp_extract_function_cancel_and_apply_compiles(self) -> None:
        """Exercise Extract Function on flux_solver.cpp with RefactorPreviewDialog Cancel (no-op) and Apply (g++ compiles)."""
        toolchains = detect_polyglot_toolchains()
        gxx = toolchains["g++"]
        if not gxx:
            self.skipTest("g++ not installed")

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ref-extract-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                scratch = root / "scratch"
                ws.mkdir()
                cfg.mkdir()
                scratch.mkdir()
                fixtures = write_polyglot_refactor_fixtures(ws)
                flux_cpp = fixtures["flux_source"]
                orig_text = flux_cpp.read_text(encoding="utf-8")

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=16.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    wid = _find_x11_window_id(session.pid)
                    self.assertIsNotNone(wid, "No visible X11 window found for GridLock")
                    assert wid is not None
                    _open_and_wait_tab(session, flux_cpp)

                    def _select_extract_loop() -> None:
                        start_ln = _find_line_number_containing(flux_cpp, "for (std::size_t i = 1;")
                        end_ln = _find_line_number_containing(flux_cpp, "total_flux += delta;") + 2
                        line_span = max(2, end_ln - start_ln)
                        _go_to_line_via_menu(session, start_ln)
                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", wid],
                            shell=False,
                            check=False,
                            timeout=4.0,
                        )
                        time.sleep(0.1)
                        keys = ["Home"] + ["shift+Down"] * line_span
                        subprocess.run(
                            ["xdotool", "key", "--delay", "35", *keys],
                            shell=False,
                            check=False,
                            timeout=6.0,
                        )
                        time.sleep(0.2)

                    # 1. Extract Function -> ExtractDialog -> RefactorPreviewDialog -> Cancel leaves disk untouched
                    _select_extract_loop()
                    h1 = _trigger_dynamic_refactor_action_async(session.pid, "Extract Function")
                    try:
                        ext_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if "extract" in _safe_node_name(d).lower()
                                    and find_first(d, role="text", name="Extracted function name", max_depth=8)
                                    is not None
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="ExtractDialog opened for Extract Function",
                        )
                        name_edit = find_first(ext_dlg, role="text", name="Extracted function name", max_depth=8)
                        self.assertIsNotNone(name_edit)
                        set_text(name_edit, "accumulate_face_flux")
                        ext_btn = find_first(ext_dlg, role="button", name_regex=r"^Extract", max_depth=8)
                        self.assertIsNotNone(ext_btn)
                        self.assertTrue(is_enabled(ext_btn))
                        invoke_action(ext_btn, "Press")

                        prev_dlg = _wait_for_refactor_preview_dialog(session)
                        diff_txt = _read_preview_diff_text(prev_dlg)
                        verify_refactor_diff_preview(diff_txt, expected_tokens=("accumulate_face_flux",))
                        _click_preview_button(session, prev_dlg, "Cancel")
                    finally:
                        _finish_helper(h1)

                    _save_active_file(session.frame)
                    self.assertEqual(
                        flux_cpp.read_text(encoding="utf-8"),
                        orig_text,
                        "Cancelling Extract Function preview must leave flux_solver.cpp unchanged on disk",
                    )

                    # 2. Extract Function -> Apply -> Save -> verify disk updated & compiles cleanly with g++
                    _select_extract_loop()
                    h2 = _trigger_dynamic_refactor_action_async(session.pid, "Extract Function")
                    try:
                        ext_dlg2 = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if "extract" in _safe_node_name(d).lower()
                                    and find_first(d, role="text", name="Extracted function name", max_depth=8)
                                    is not None
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="ExtractDialog opened for Apply pass",
                        )
                        name_edit2 = find_first(ext_dlg2, role="text", name="Extracted function name", max_depth=8)
                        set_text(name_edit2, "accumulate_face_flux")
                        ext_btn2 = find_first(ext_dlg2, role="button", name_regex=r"^Extract", max_depth=8)
                        invoke_action(ext_btn2, "Press")

                        prev_dlg2 = _wait_for_refactor_preview_dialog(session)
                        diff_txt2 = _read_preview_diff_text(prev_dlg2)
                        verify_refactor_diff_preview(diff_txt2, expected_tokens=("accumulate_face_flux",))
                        _click_preview_button(session, prev_dlg2, "Apply")
                    finally:
                        _finish_helper(h2)

                    _save_active_file(session.frame)
                    updated_text = flux_cpp.read_text(encoding="utf-8")
                    self.assertNotEqual(updated_text, orig_text)
                    self.assertIn("accumulate_face_flux", updated_text)

                    comp = _compile_cpp_file(gxx, flux_cpp, scratch / "flux_solver.o")
                    self.assertEqual(
                        comp.returncode,
                        0,
                        f"Extracted flux_solver.cpp failed g++ compile:\n{comp.stderr}\n---\n{updated_text}",
                    )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_02_c_extract_function_toggle_comment_and_cpp_generator_refusal(self) -> None:
        """Exercise pure C17 Extract Function (Cancel+Apply+gcc compile), Toggle Comment (//), and C++-only generator refusal."""
        toolchains = detect_polyglot_toolchains()
        gcc = toolchains["gcc"] or shutil.which("cc")
        if not gcc:
            self.skipTest("gcc/cc not installed")

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ref-c17-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                scratch = root / "scratch"
                ws.mkdir()
                cfg.mkdir()
                scratch.mkdir()
                fixtures = write_polyglot_refactor_fixtures(ws)
                c_path = fixtures["c_source"]
                orig_text = c_path.read_text(encoding="utf-8")

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=16.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    wid = _find_x11_window_id(session.pid)
                    self.assertIsNotNone(wid, "No visible X11 window found for GridLock")
                    assert wid is not None
                    _open_and_wait_tab(session, c_path)

                    # 1. C17 Toggle Comment ('//') roundtrip + gcc compile verification
                    self._run_comment_toggle_check(session, c_path, "int term = vals[i] * 2;", "//")
                    self.assertEqual(c_path.read_text(encoding="utf-8"), orig_text)

                    # 2. Verify C++-only class generators are disabled on pure C files
                    menu_states = _inspect_refactor_menu_states(session)
                    for prefix in CPP_CLASS_ONLY_MENU_PREFIXES:
                        matched = [en for nm, en in menu_states.items() if nm.startswith(prefix)]
                        self.assertTrue(matched, f"Expected Refactor menu entry '{prefix}' on C file: {menu_states}")
                        self.assertFalse(
                            any(matched),
                            f"C++-only generator '{prefix}' must be disabled on pure C file: {menu_states}",
                        )

                    # 3. Extract Function in pure C17: Cancel (no-op) then Apply + Save + strict gcc -std=c17 compile
                    def _select_c_loop() -> None:
                        start_ln = _find_line_number_containing(c_path, "for (int i = 0; i < count; ++i)")
                        end_ln = _find_line_number_containing(c_path, "total += term + 1;") + 2
                        line_span = max(2, end_ln - start_ln)
                        _go_to_line_via_menu(session, start_ln)
                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", wid],
                            shell=False,
                            check=False,
                            timeout=4.0,
                        )
                        time.sleep(0.1)
                        keys = ["Home"] + ["shift+Down"] * line_span
                        subprocess.run(
                            ["xdotool", "key", "--delay", "35", *keys],
                            shell=False,
                            check=False,
                            timeout=6.0,
                        )
                        time.sleep(0.2)

                    _select_c_loop()
                    hc = _trigger_dynamic_refactor_action_async(session.pid, "Extract Function")
                    try:
                        ext_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if "extract" in _safe_node_name(d).lower()
                                    and find_first(d, role="text", name="Extracted function name", max_depth=8)
                                    is not None
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="ExtractDialog opened for pure C file",
                        )
                        set_text(
                            find_first(ext_dlg, role="text", name="Extracted function name", max_depth=8),
                            "accumulate_doubled",
                        )
                        invoke_action(find_first(ext_dlg, role="button", name_regex=r"^Extract", max_depth=8), "Press")

                        prev_dlg = _wait_for_refactor_preview_dialog(session)
                        verify_refactor_diff_preview(
                            _read_preview_diff_text(prev_dlg),
                            expected_tokens=("accumulate_doubled",),
                        )
                        _click_preview_button(session, prev_dlg, "Cancel")
                    finally:
                        _finish_helper(hc)

                    _save_active_file(session.frame)
                    self.assertEqual(
                        c_path.read_text(encoding="utf-8"),
                        orig_text,
                        "Cancelling C Extract Function preview must leave c_calc.c unchanged on disk",
                    )

                    _select_c_loop()
                    ha = _trigger_dynamic_refactor_action_async(session.pid, "Extract Function")
                    try:
                        ext_dlg2 = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if "extract" in _safe_node_name(d).lower()
                                    and find_first(d, role="text", name="Extracted function name", max_depth=8)
                                    is not None
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="ExtractDialog (Apply) opened for pure C file",
                        )
                        set_text(
                            find_first(ext_dlg2, role="text", name="Extracted function name", max_depth=8),
                            "accumulate_doubled",
                        )
                        invoke_action(find_first(ext_dlg2, role="button", name_regex=r"^Extract", max_depth=8), "Press")

                        prev_dlg2 = _wait_for_refactor_preview_dialog(session)
                        verify_refactor_diff_preview(
                            _read_preview_diff_text(prev_dlg2),
                            expected_tokens=("accumulate_doubled",),
                        )
                        _click_preview_button(session, prev_dlg2, "Apply")
                    finally:
                        _finish_helper(ha)

                    _save_active_file(session.frame)
                    updated_c = c_path.read_text(encoding="utf-8")
                    self.assertNotEqual(updated_c, orig_text)
                    self.assertIn("accumulate_doubled", updated_c)
                    comp = _compile_c_file(gcc, c_path, scratch / "c_calc.o")
                    self.assertEqual(
                        comp.returncode,
                        0,
                        f"Extracted c_calc.c failed gcc -std=c17 compile:\n{comp.stderr}\n---\n{updated_c}",
                    )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_03_cpp_generators_move_header_source_and_comment_toggle(self) -> None:
        """Exercise Constructor, Rule of 5, Comparison Operators, Move Definition to Source, and C++ Toggle Comment."""
        toolchains = detect_polyglot_toolchains()
        gxx = toolchains["g++"]
        if not gxx:
            self.skipTest("g++ not installed")

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ref-cpp-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                scratch = root / "scratch"
                ws.mkdir()
                cfg.mkdir()
                scratch.mkdir()
                fixtures = write_polyglot_refactor_fixtures(ws)
                hpp_path = fixtures["cpp_header"]
                cpp_path = fixtures["cpp_source"]
                rows: list[dict[str, str]] = []

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=16.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    _open_and_wait_tab(session, hpp_path)

                    def _run_picker_generator(
                        menu_prefix: str,
                        dialog_title_sub: str,
                        expected_diff_tokens: tuple[str, ...],
                        expected_disk_regex: str,
                    ) -> None:
                        before_text = hpp_path.read_text(encoding="utf-8")
                        field_ln = _find_line_number_containing(hpp_path, "double mass;")

                        # Pass 1: Picker -> Generate -> RefactorPreviewDialog -> Cancel (must not modify disk)
                        _go_to_line_via_menu(session, field_ln)
                        hc = _trigger_dynamic_refactor_action_async(session.pid or 0, menu_prefix)
                        try:
                            picker = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if dialog_title_sub.lower() in _safe_node_name(d).lower()
                                        and find_first(d, role="button", name_regex=r"^Generate", max_depth=8)
                                        is not None
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description=f"FieldMethodPickerDialog for {menu_prefix}",
                            )
                            gen_btn = find_first(picker, role="button", name_regex=r"^Generate", max_depth=8)
                            self.assertIsNotNone(gen_btn)
                            invoke_action(gen_btn, "Press")

                            prev_dlg = _wait_for_refactor_preview_dialog(session)
                            diff_txt = _read_preview_diff_text(prev_dlg)
                            verify_refactor_diff_preview(diff_txt, expected_tokens=expected_diff_tokens)
                            _click_preview_button(session, prev_dlg, "Cancel")
                        finally:
                            _finish_helper(hc)

                        _save_active_file(session.frame)
                        self.assertEqual(
                            hpp_path.read_text(encoding="utf-8"),
                            before_text,
                            f"Cancelling {menu_prefix} preview must leave {hpp_path.name} unchanged",
                        )

                        # Pass 2: Picker -> Generate -> RefactorPreviewDialog -> Apply -> Save -> g++ compile
                        _go_to_line_via_menu(session, field_ln)
                        ha = _trigger_dynamic_refactor_action_async(session.pid or 0, menu_prefix)
                        try:
                            picker2 = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if dialog_title_sub.lower() in _safe_node_name(d).lower()
                                        and find_first(d, role="button", name_regex=r"^Generate", max_depth=8)
                                        is not None
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description=f"FieldMethodPickerDialog (Apply) for {menu_prefix}",
                            )
                            gen_btn2 = find_first(picker2, role="button", name_regex=r"^Generate", max_depth=8)
                            invoke_action(gen_btn2, "Press")

                            prev_dlg2 = _wait_for_refactor_preview_dialog(session)
                            diff_txt2 = _read_preview_diff_text(prev_dlg2)
                            verify_refactor_diff_preview(diff_txt2, expected_tokens=expected_diff_tokens)
                            _click_preview_button(session, prev_dlg2, "Apply")
                        finally:
                            _finish_helper(ha)

                        _save_active_file(session.frame)
                        after_text = hpp_path.read_text(encoding="utf-8")
                        self.assertNotEqual(after_text, before_text)
                        self.assertRegex(
                            after_text,
                            expected_disk_regex,
                            f"{menu_prefix} output missing expected pattern {expected_disk_regex!r}:\n{after_text}",
                        )
                        comp = _compile_cpp_file(gxx, cpp_path, scratch / "particle_model.o")
                        self.assertEqual(
                            comp.returncode,
                            0,
                            f"{menu_prefix} produced non-compiling C++:\n{comp.stderr}\n---\n{after_text}",
                        )
                        rows.append({"language": "cpp", "action": menu_prefix, "status": "PASS", "details": "Cancel+Apply+g++ ok"})

                    _run_picker_generator(
                        "Generate Constructor...",
                        "Generate Constructor",
                        ("ParticleState(",),
                        r"ParticleState\s*\(",
                    )
                    _run_picker_generator(
                        "Generate Special Members (Rule of 5)...",
                        "Special Members",
                        ("~ParticleState",),
                        r"~ParticleState\s*\(",
                    )
                    _run_picker_generator(
                        "Generate Comparison Operators...",
                        "Comparison Operators",
                        ("operator",),
                        r"operator\s*(?:==|<=>)",
                    )

                    # Move Definition to Source (multi-file .hpp -> .cpp with Cancel then Apply + g++ compile)
                    # Place cursor on the method body line so byte offset at col 0 lies inside [declStartByte, defEndByte].
                    before_hpp = hpp_path.read_text(encoding="utf-8")
                    before_cpp = cpp_path.read_text(encoding="utf-8")
                    ke_ln = _find_line_number_containing(hpp_path, "return 0.5 * mass * velocity * velocity;")

                    _go_to_line_via_menu(session, ke_ln)
                    hm_cancel = _trigger_dynamic_refactor_action_async(session.pid, "Move Definition to Source")
                    try:
                        prev_m1 = _wait_for_refactor_preview_dialog(session)
                        files_list = find_first(prev_m1, role="list", name="Affected files", max_depth=8)
                        if files_list is not None:
                            f_items = find_all(files_list, role="list item", max_depth=3)
                            self.assertGreaterEqual(
                                len(f_items),
                                2,
                                f"Expected 2 affected files in Move Definition preview, got {len(f_items)}",
                            )
                        verify_refactor_diff_preview(_read_preview_diff_text(prev_m1), expected_tokens=("kinetic_energy",))
                        _click_preview_button(session, prev_m1, "Cancel")
                    finally:
                        _finish_helper(hm_cancel)

                    _save_all_files(session.frame)
                    self.assertEqual(hpp_path.read_text(encoding="utf-8"), before_hpp)
                    self.assertEqual(cpp_path.read_text(encoding="utf-8"), before_cpp)

                    _go_to_line_via_menu(session, ke_ln)
                    hm_apply = _trigger_dynamic_refactor_action_async(session.pid, "Move Definition to Source")
                    try:
                        prev_m2 = _wait_for_refactor_preview_dialog(session)
                        verify_refactor_diff_preview(_read_preview_diff_text(prev_m2), expected_tokens=("kinetic_energy",))
                        _click_preview_button(session, prev_m2, "Apply")
                    finally:
                        _finish_helper(hm_apply)

                    _save_all_files(session.frame)
                    after_hpp = hpp_path.read_text(encoding="utf-8")
                    after_cpp = cpp_path.read_text(encoding="utf-8")
                    self.assertIn(
                        "ParticleState::kinetic_energy",
                        after_cpp,
                        f"Expected out-of-line ParticleState::kinetic_energy in {cpp_path.name}:\n{after_cpp}",
                    )
                    self.assertIn(
                        "double kinetic_energy() const;",
                        after_hpp,
                        f"Expected declaration 'double kinetic_energy() const;' in {hpp_path.name}:\n{after_hpp}",
                    )
                    comp_move = _compile_cpp_file(gxx, cpp_path, scratch / "particle_moved.o")
                    self.assertEqual(
                        comp_move.returncode,
                        0,
                        f"Moved definition failed g++ compile:\n{comp_move.stderr}\nHPP:\n{after_hpp}\nCPP:\n{after_cpp}",
                    )
                    rows.append({"language": "cpp", "action": "Move Definition to Source", "status": "PASS", "details": "2-file Cancel+Apply+g++ ok"})

                    # C++ Toggle Comment roundtrip ('//') on particle_model.cpp
                    _open_and_wait_tab(session, cpp_path)
                    self._run_comment_toggle_check(session, cpp_path, "return p.mass * p.velocity;", "//")
                    rows.append({"language": "cpp", "action": "Toggle Comment (//)", "status": "PASS", "details": "roundtrip ok"})

                print("\n" + format_refactor_summary_table(rows) + "\n", flush=True)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_04_polyglot_refactor_refusal_fortran_nasm_comments_and_toolchains(self) -> None:
        """Verify Fortran (!) & NASM (;) comment toggles, safe C++-only Refactor refusal across all 6 polyglot targets, and toolchain syntax checks."""
        toolchains = detect_polyglot_toolchains()
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ref-poly-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                scratch = root / "scratch"
                ws.mkdir()
                cfg.mkdir()
                scratch.mkdir()
                fixtures = write_polyglot_refactor_fixtures(ws)
                rows: list[dict[str, str]] = []

                # 1. Verify baseline fixture syntax with installed polyglot toolchains (explicitly SKIP missing ones)
                for lang_key in ("fortran", "asm_x86_64", "asm_aarch64", "odin", "rust", "zig"):
                    st, detail = _validate_polyglot_file_syntax(lang_key, fixtures[lang_key], toolchains, scratch)
                    rows.append({"language": lang_key, "action": "Toolchain Check", "status": st, "details": detail[:60]})
                    if st == "FAIL":
                        self.fail(f"Baseline polyglot fixture '{lang_key}' failed syntax check: {detail}")

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=16.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    # 2. Fortran (.f90): verify '!' Toggle Comment roundtrip + post-toggle gfortran check + C++ actions disabled
                    f90 = fixtures["fortran"]
                    _open_and_wait_tab(session, f90)
                    self._run_comment_toggle_check(session, f90, "res = a + b", "!")
                    f_st, f_det = _validate_polyglot_file_syntax("fortran", f90, toolchains, scratch)
                    self.assertNotEqual(f_st, "FAIL", f"Fortran post-toggle syntax check failed: {f_det}")
                    rows.append({"language": "fortran", "action": "Toggle Comment (!)", "status": "PASS", "details": f"roundtrip + {f_st}"})

                    f90_menu = _inspect_refactor_menu_states(session)
                    for prefix in CPP_REFACTOR_MENU_PREFIXES:
                        matched = [en for nm, en in f90_menu.items() if nm.startswith(prefix)]
                        self.assertTrue(matched, f"Expected Refactor action '{prefix}' in menu on Fortran file: {f90_menu}")
                        self.assertFalse(any(matched), f"C++-only action '{prefix}' must be disabled on Fortran: {f90_menu}")

                    # 3. NASM ASM (.nasm): verify ';' Toggle Comment roundtrip + C++ actions disabled
                    nasm_file = fixtures["asm_nasm"]
                    _open_and_wait_tab(session, nasm_file)
                    self._run_comment_toggle_check(session, nasm_file, "add rax, rsi", ";")
                    rows.append({"language": "asm_nasm", "action": "Toggle Comment (;)", "status": "PASS", "details": "roundtrip ok"})

                    # 4. Verify safe C++-only Refactor menu refusal & zero file corruption across x86_64 ASM, AArch64 ASM, Odin, Rust, Zig
                    for lang_key, marker in (
                        ("asm_x86_64", "addq %rsi, %rax"),
                        ("asm_aarch64", "add x0, x0, x1"),
                        ("odin", "sum := a + b"),
                        ("rust", "let sum = a + b;"),
                        ("zig", "const sum = a + b;"),
                    ):
                        fpath = fixtures[lang_key]
                        orig = fpath.read_text(encoding="utf-8")
                        _open_and_wait_tab(session, fpath)
                        _go_to_line_via_menu(session, _find_line_number_containing(fpath, marker))
                        menu_states = _inspect_refactor_menu_states(session)
                        for prefix in CPP_REFACTOR_MENU_PREFIXES:
                            matched = [en for nm, en in menu_states.items() if nm.startswith(prefix)]
                            self.assertTrue(
                                matched,
                                f"Expected Refactor menu entry '{prefix}' on {lang_key}: {menu_states}",
                            )
                            self.assertFalse(
                                any(matched),
                                f"C++-only Refactor action '{prefix}' should be disabled on {lang_key}: {menu_states}",
                            )
                        self.assertEqual(
                            fpath.read_text(encoding="utf-8"),
                            orig,
                            f"Inspecting Refactor menu corrupted {fpath.name} on disk",
                        )
                        rows.append({"language": lang_key, "action": "Refactor Refusal", "status": "PASS", "details": "5 C++ actions disabled, disk clean"})

                print("\n" + format_refactor_summary_table(rows) + "\n", flush=True)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_05_polyglot_comment_toggle_odin_rust_zig_and_gas_asm(self) -> None:
        """Verify Edit -> Toggle Comment roundtrip across Odin (//), Rust (//), Zig (//), x86_64 GAS (#), and AArch64 GAS (//)."""
        toolchains = detect_polyglot_toolchains()
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ref-poly-cmt-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                scratch = root / "scratch"
                ws.mkdir()
                cfg.mkdir()
                scratch.mkdir()
                fixtures = write_polyglot_refactor_fixtures(ws)
                rows: list[dict[str, str]] = []
                failures: list[str] = []

                targets: tuple[tuple[str, str, str], ...] = (
                    ("odin", "sum := a + b", "//"),
                    ("rust", "let sum = a + b;", "//"),
                    ("zig", "const sum = a + b;", "//"),
                    ("asm_x86_64", "addq %rsi, %rax", "#"),
                    ("asm_aarch64", "add x0, x0, x1", "//"),
                )

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=16.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    for lang_key, marker, expected_prefix in targets:
                        fpath = fixtures[lang_key]
                        _open_and_wait_tab(session, fpath)
                        try:
                            self._run_comment_toggle_check(session, fpath, marker, expected_prefix)
                            st, det = _validate_polyglot_file_syntax(lang_key, fpath, toolchains, scratch)
                            self.assertNotEqual(st, "FAIL", f"{lang_key} syntax failed after Toggle Comment: {det}")
                            rows.append(
                                {
                                    "language": lang_key,
                                    "action": f"Toggle Comment ({expected_prefix})",
                                    "status": "PASS",
                                    "details": f"roundtrip + {st}",
                                }
                            )
                        except AssertionError as exc:
                            rows.append(
                                {
                                    "language": lang_key,
                                    "action": f"Toggle Comment ({expected_prefix})",
                                    "status": "FAIL",
                                    "details": str(exc)[:72],
                                }
                            )
                            failures.append(f"{lang_key} ({fpath.name}, prefix={expected_prefix!r}): {exc}")

                print("\n" + format_refactor_summary_table(rows) + "\n", flush=True)
                if failures:
                    self.fail(
                        "Edit -> Toggle Comment failed for polyglot language(s):\n- "
                        + "\n- ".join(failures)
                    )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa


if __name__ == "__main__":
    unittest.main()
