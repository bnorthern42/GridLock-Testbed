"""Polyglot refactoring fixture sources and offline validation helpers."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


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
