"""Helper utilities for e2e/editor/test_gui_refactoring.py."""

from __future__ import annotations

import os
import re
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
from e2e.editor.test_gui_treesitter_polyglot import (  # noqa: E402
    _open_file_in_editor,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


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
    """Create disposable C++, x86_64/AArch64/NASM ASM, Odin, Rust, Zig, and
    Fortran fixtures in tmp_dir.
    """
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
    """Assert Toggle Comment inserted exact comment prefix and second toggle
    restored original text.
    """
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
    """Return mapping of polyglot compiler/assembler binary names to resolved
    paths (or None).
    """
    resolver = which_fn if which_fn is not None else shutil.which
    return {tool: resolver(tool) for tool in POLYGLOT_TOOLCHAINS}


def verify_refactor_diff_preview(
    diff_text: str,
    expected_tokens: Sequence[str] = (),
) -> bool:
    """Assert RefactorPreviewDialog diff preview contains diff markers and all
    expected tokens.
    """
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
    """Render a compact ASCII summary table of refactoring and comment-toggle
    results.
    """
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
