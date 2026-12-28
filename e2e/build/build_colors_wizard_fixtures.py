"""Fixtures, ANSI escape validators, chromatic pixel probes, and ASCII report
helpers for `e2e/build/test_gui_build_colors_and_wizard.py` (Prompts 721 + 722).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence


WIZARD_CATEGORY_HEADERS: tuple[str, ...] = (
    "PARALLEL & HPC",
    "APPLICATIONS",
    "OTHER LANGUAGES",
    "IMPORT & EXISTING",
)

WIZARD_PROJECT_TYPES: tuple[str, ...] = (
    "HPC / Parallel Application",
    "C / C++ Application",
    "Fortran Application",
    "Assembly",
    "Rust Application",
    "Odin Application",
    "Zig Application",
    "Import Existing Source Tree",
    "Existing Binary / Slurm Target",
)


def write_ansi_error_cmake_project(ws: str | Path) -> dict[str, Path]:
    """Create a disposable CMake/C workspace that emits ANSI-colored GCC errors.

    Uses `-fdiagnostics-color=always` so the compiler emits real ANSI SGR
    sequences (`\\x1b[01;31merror:\\x1b[m`) alongside `bad.c:3:12` diagnostics.

    Args:
        ws: Target workspace directory.

    Returns:
        Mapping with `workspace`, `cmake`, and `source` paths.
    """
    root = Path(ws).resolve()
    root.mkdir(parents=True, exist_ok=True)
    src = root / "bad.c"
    src.write_text(
        (
            "int main(void) {\n"
            "  int x = 1;\n"
            "  return missing_ansi_symbol + x;\n"
            "}\n"
        ),
        encoding="utf-8",
    )
    cmake = root / "CMakeLists.txt"
    cmake.write_text(
        (
            "cmake_minimum_required(VERSION 3.16)\n"
            "project(ansi_diag_demo C)\n"
            "add_executable(ansi_diag_demo bad.c)\n"
            "target_compile_options(ansi_diag_demo PRIVATE -g -O0 -fdiagnostics-color=always)\n"
        ),
        encoding="utf-8",
    )
    return {"workspace": root, "cmake": cmake, "source": src}


def write_existing_project_collision(base_dir: str | Path, folder_name: str) -> Path:
    """Create a non-empty colliding folder containing `CMakeLists.txt`.

    Args:
        base_dir: Parent directory for wizard projects.
        folder_name: Name of the colliding project directory.

    Returns:
        Path to the created colliding directory.
    """
    target = Path(base_dir).resolve() / folder_name
    target.mkdir(parents=True, exist_ok=True)
    (target / "CMakeLists.txt").write_text("# existing project\n", encoding="utf-8")
    return target


def assert_no_raw_ansi_escapes(text: str) -> None:
    """Assert rendered UI text contains zero raw ANSI escape sequences.

    Args:
        text: Plain text read from a build log or GDB console widget.

    Raises:
        AssertionError: If raw ESC (`\\x1b`) or BEL (`\\x07`) control chars appear.
    """
    if "\x1b" in text or "\x07" in text:
        raise AssertionError(
            f"Raw ANSI control escape leaked into UI text: {text[:240]!r}"
        )


def count_chromatic_pixels_in_png(png_path: str | Path) -> int:
    """Count clearly chromatic (non-grayscale) pixels in a cropped widget PNG.

    Used to compare ANSI colorization ON vs OFF visually when Pillow is
    installed; returns `-1` if Pillow is unavailable.

    Args:
        png_path: Path to a PNG screenshot cropped to a text/log widget.

    Returns:
        Count of pixels with `max(r,g,b) - min(r,g,b) >= 45`, or `-1`.
    """
    try:
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError:
        return -1
    with Image.open(png_path) as img:
        rgb = img.convert("RGB")
        count = 0
        for r, g, b in rgb.getdata():
            if max(r, g, b) - min(r, g, b) >= 45:
                count += 1
        return count


def format_721_722_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Format an ASCII summary table for Prompt 721 + 722 checks.

    Args:
        rows: Sequence of dicts with `check`, `status`, and `details` keys.

    Returns:
        ASCII-only tabular summary string with zero Unicode em-dashes.
    """
    headers = ("check", "status", "details")
    widths = [len(h) for h in headers]
    data: list[tuple[str, str, str]] = []
    for row in rows:
        vals = (
            str(row.get("check", "")),
            str(row.get("status", "")),
            str(row.get("details", "")),
        )
        for i, v in enumerate(vals):
            widths[i] = max(widths[i], len(v))
        data.append(vals)
    sep = "-+-".join("-" * w for w in widths)
    lines = [" | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)), sep]
    for vals in data:
        lines.append(" | ".join(vals[i].ljust(widths[i]) for i in range(3)))
    return "\n".join(lines)
