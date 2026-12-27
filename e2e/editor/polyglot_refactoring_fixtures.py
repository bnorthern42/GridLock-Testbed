"""Disposable polyglot AST/CFG refactoring fixtures and opt-in external
toolchain helpers for e2e/editor/test_gui_polyglot_refactoring.py.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence


EXTERNAL_TOOLCHAIN_ENV_VAR: str = "GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS"

POLYGLOT_AST_FIXTURE_KEYS: tuple[str, ...] = (
    "rust",
    "zig",
    "odin",
    "asm_nasm",
    "asm_gas_x86_64",
    "asm_gas_aarch64",
    "asm_gas_arm32",
    "asm_ambiguous",
)

_RUST_AST_SRC = """use std::io;
use std::collections::HashMap;

pub fn helper_scale(x: i32) -> i32 {
    let temp_val = x + 1;
    temp_val * 2
}

pub fn compute(a: i32, b: i32, flag: bool) -> i32 {
    let mut map: HashMap<i32, i32> = HashMap::new();
    map.insert(1, a);
    let _ = io::ErrorKind::Other;
    if flag {
        return helper_scale(a) + b;
    } else {
        return helper_scale(b) - a;
    }
}
"""

_ZIG_AST_SRC = """const std = @import("std");
const unused_builtin = @import("builtin");

pub fn helper_scale(x: i32) i32 {
    const temp_val = x + 1;
    return temp_val * 2;
}

pub fn compute(a: i32, b: i32, flag: bool) i32 {
    _ = std.math.maxInt(i32);
    if (flag) {
        return helper_scale(a) + b;
    } else {
        return helper_scale(b) - a;
    }
}
"""

_ODIN_AST_SRC = """package demo

import "core:os"
import "core:fmt"

helper_scale :: proc(x: int) -> int {
    temp_val := x + 1
    return temp_val * 2
}

compute :: proc(a: int, b: int, flag: bool) -> int {
    _ = fmt.tprintf("%d", a)
    if flag {
        return helper_scale(a) + b
    } else {
        return helper_scale(b) - a
    }
}
"""

_ASM_NASM_AST_SRC = """section .text
global compute_nasm
%define SCALE_VAL 4

compute_nasm:
    mov rax, rdi
    add rax, SCALE_VAL
    cmp rax, rsi
    je .done
    add rax, 1
.done:
    ret
"""

_ASM_GAS_X86_64_AST_SRC = """.text
.globl compute_x86
.equ FACTOR, 8

compute_x86:
    movq %rdi, %rax
    addq $FACTOR, %rax
    addq %rsi, %rax
    ret
"""

_ASM_GAS_AARCH64_AST_SRC = """.text
.globl compute_arm64
.equ SHIFT_K, 2

compute_arm64:
    add x0, x0, x1
    add x0, x0, #SHIFT_K
    ret
"""

_ASM_GAS_ARM32_AST_SRC = """.syntax unified
.arm
.text
.globl compute_arm32
.equ BIAS_K, 3

compute_arm32:
    add r0, r0, r1
    add r0, r0, #BIAS_K
    bx lr
"""

_ASM_AMBIGUOUS_SRC = """section .text
.globl ambiguous_entry
ambiguous_entry:
    movq %rdi, %rax
    add x0, x0, x1
    ret
"""


def write_polyglot_ast_fixtures(ws_dir: str | Path) -> dict[str, Path]:
    """Write disposable Rust, Zig, Odin, NASM, GAS (x86-64/AArch64/ARM32), and
    ambiguous `.s` fixtures into `ws_dir`.

    Args:
        ws_dir: Disposable workspace directory.

    Returns:
        Mapping from language key to written file path.
    """
    ws = Path(ws_dir)
    ws.mkdir(parents=True, exist_ok=True)
    specs: dict[str, tuple[str, str]] = {
        "rust": ("solver_demo.rs", _RUST_AST_SRC),
        "zig": ("solver_demo.zig", _ZIG_AST_SRC),
        "odin": ("solver_demo.odin", _ODIN_AST_SRC),
        "asm_nasm": ("kernel_nasm.nasm", _ASM_NASM_AST_SRC),
        "asm_gas_x86_64": ("kernel_x86_64.s", _ASM_GAS_X86_64_AST_SRC),
        "asm_gas_aarch64": ("kernel_aarch64.s", _ASM_GAS_AARCH64_AST_SRC),
        "asm_gas_arm32": ("kernel_arm32.s", _ASM_GAS_ARM32_AST_SRC),
        "asm_ambiguous": ("mixed_unknown.s", _ASM_AMBIGUOUS_SRC),
    }
    written: dict[str, Path] = {}
    for key, (fname, content) in specs.items():
        path = ws / fname
        path.write_text(content, encoding="utf-8")
        written[key] = path
    return written


def should_run_external_toolchains(
    env: Mapping[str, str] | None = None,
) -> bool:
    """Return True only when `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` is set.

    Args:
        env: Optional environment mapping (defaults to `os.environ`).

    Returns:
        Boolean indicating whether opt-in live compiler checks are enabled.
    """
    source = os.environ if env is None else env
    return str(source.get(EXTERNAL_TOOLCHAIN_ENV_VAR, "")).strip() == "1"


def run_opt_in_toolchain_check(
    lang_key: str,
    file_path: str | Path,
    scratch_dir: str | Path,
    *,
    env: Mapping[str, str] | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> tuple[str, str]:
    """Run an opt-in external compiler/assembler syntax check for `lang_key`.

    Args:
        lang_key: One of `rust`, `zig`, `odin`, `asm_nasm`, `asm_gas_x86_64`,
            `asm_gas_aarch64`, `asm_gas_arm32`.
        file_path: Source file to syntax-check.
        scratch_dir: Temporary directory for object/metadata output.
        env: Optional environment mapping.
        which_fn: Callable resolving binary name on PATH.

    Returns:
        Tuple of `(status, details)` where status is `PASS`, `FAIL`, or `SKIP`.
    """
    if not should_run_external_toolchains(env):
        return ("SKIP", f"{EXTERNAL_TOOLCHAIN_ENV_VAR}!=1 (opt-in disabled)")

    fpath = Path(file_path).resolve()
    scratch = Path(scratch_dir).resolve()
    scratch.mkdir(parents=True, exist_ok=True)

    tool_map: dict[str, tuple[str, list[str]]] = {
        "rust": ("rustc", ["--crate-type", "lib", "--emit=metadata", "-o", str(scratch / "rust.rmeta"), str(fpath)]),
        "zig": ("zig", ["ast-check", str(fpath)]),
        "odin": ("odin", ["check", str(fpath.parent), "-no-entry-point"]),
        "asm_nasm": ("nasm", ["-f", "elf64", str(fpath), "-o", str(scratch / "nasm.o")]),
        "asm_gas_x86_64": ("as", ["--64", str(fpath), "-o", str(scratch / "x86_64.o")]),
        "asm_gas_aarch64": ("aarch64-linux-gnu-as", [str(fpath), "-o", str(scratch / "aarch64.o")]),
        "asm_gas_arm32": ("arm-linux-gnueabihf-as", [str(fpath), "-o", str(scratch / "arm32.o")]),
    }
    if lang_key not in tool_map:
        return ("SKIP", f"no external compiler check configured for {lang_key}")

    exe_name, args = tool_map[lang_key]
    exe = which_fn(exe_name)
    if not exe:
        return ("SKIP", f"{exe_name} not installed on PATH")

    proc = subprocess.run(
        [exe, *args],
        capture_output=True,
        text=True,
        shell=False,
        timeout=25,
        check=False,
    )
    if proc.returncode == 0:
        return ("PASS", f"{exe_name} ok")
    msg = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
    return ("FAIL", f"{exe_name} failed: {msg[:160]}")


def verify_polyglot_rewrite_output(
    before_text: str,
    after_text: str,
    *,
    expected_substrings: Sequence[str],
    forbidden_substrings: Sequence[str] = (),
) -> None:
    """Assert deterministic AST rewrite output changed cleanly as expected.

    Args:
        before_text: Original file text prior to refactor Apply.
        after_text: Resulting file text saved after refactor Apply.
        expected_substrings: Substrings that must appear in `after_text`.
        forbidden_substrings: Substrings that must not appear in `after_text`.

    Raises:
        AssertionError: If the text did not change or violates expectations.
    """
    if after_text == before_text:
        raise AssertionError("Expected AST refactor Apply to modify document, but content is unchanged")
    for token in expected_substrings:
        if token not in after_text:
            raise AssertionError(f"Expected rewritten token {token!r} missing from output:\n{after_text}")
    for bad in forbidden_substrings:
        if bad in after_text:
            raise AssertionError(f"Forbidden token {bad!r} still present after rewrite:\n{after_text}")


def format_polyglot_refactor_table(rows: Sequence[Mapping[str, Any]]) -> str:
    """Format a compact ASCII summary table for polyglot AST refactoring runs.

    Args:
        rows: Sequence of dicts with `language`, `action`, `details`, `status`.

    Returns:
        Multi-line aligned summary table string.
    """
    headers = ("language", "action", "details", "status")
    widths = [len(h) for h in headers]
    norm: list[tuple[str, str, str, str]] = []
    for r in rows:
        vals = (
            str(r.get("language", "")),
            str(r.get("action", "")),
            str(r.get("details", "")),
            str(r.get("status", "")),
        )
        norm.append(vals)
        for i, v in enumerate(vals):
            widths[i] = max(widths[i], len(v))
    sep = "-+-".join("-" * w for w in widths)
    lines = [" | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)), sep]
    for vals in norm:
        lines.append(" | ".join(vals[i].ljust(widths[i]) for i in range(4)))
    return "\n".join(lines)
