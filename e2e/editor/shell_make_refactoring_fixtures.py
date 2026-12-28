"""Disposable shell script fixtures, `#` comment round-trip helpers, `/proc`
descendant inspection, and opt-in shell linter gates for
`e2e/editor/test_gui_shell_and_make_refactoring.py` (`T-067`).
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence


EXTERNAL_TOOLCHAIN_ENV_VAR: str = "GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS"

SHELL_DIALECT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "dialect": "sh",
        "filename": "deploy_posix.sh",
        "comment_token": 'TARGET_DIR="build_out"',
        "outline_symbol": "deploy_release",
    },
    {
        "dialect": "bash",
        "filename": "pipeline_runner.bash",
        "comment_token": 'STAGE_NAME="compile_step"',
        "outline_symbol": "run_stage",
    },
    {
        "dialect": "fish",
        "filename": "helpers_env.fish",
        "comment_token": 'set -l target_env "release"',
        "outline_symbol": None,
    },
    {
        "dialect": "zsh",
        "filename": "prompt_tools.zsh",
        "comment_token": 'local prompt_tag="gridlock"',
        "outline_symbol": "format_prompt",
    },
    {
        "dialect": "csh",
        "filename": "env_setup.csh",
        "comment_token": 'set build_mode = "debug"',
        "outline_symbol": None,
    },
)


def should_run_external_toolchains(
    env: Mapping[str, str] | None = None,
) -> bool:
    """Return True only when `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` is set.

    Args:
        env: Optional environment mapping (defaults to `os.environ`).

    Returns:
        Boolean indicating whether opt-in live shell syntax checks are enabled.
    """
    source = os.environ if env is None else env
    return str(source.get(EXTERNAL_TOOLCHAIN_ENV_VAR, "")).strip() == "1"


def detect_shell_lint_tools(
    which_fn: Callable[[str], str | None] = shutil.which,
) -> dict[str, bool]:
    """Return availability flags for optional shell syntax/lint binaries.

    Args:
        which_fn: Binary lookup callable (defaults to `shutil.which`).

    Returns:
        Mapping of tool name (`sh`, `bash`, `fish`, `zsh`, `shellcheck`) to bool.
    """
    return {
        tool: bool(which_fn(tool))
        for tool in ("sh", "bash", "fish", "zsh", "shellcheck")
    }


def write_shell_dialect_fixtures(ws_dir: str | Path) -> dict[str, Path]:
    """Write minimal disposable shell scripts for sh, bash, fish, zsh, and csh.

    Each script contains realistic keywords, variables, strings, numbers,
    comments, functions, and control blocks so syntax highlighting produces
    multi-color tokens and comment-toggle/refactoring tests remain deterministic.

    Args:
        ws_dir: Target temporary workspace directory.

    Returns:
        Mapping of dialect key (`sh`, `bash`, `fish`, `zsh`, `csh`) to Path.
    """
    ws = Path(ws_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)

    contents: dict[str, str] = {
        "sh": (
            "#!/bin/sh\n"
            "# POSIX shell deployment helper\n"
            "deploy_release() {\n"
            '  TARGET_DIR="build_out"\n'
            "  COUNT=42\n"
            '  if [ "$COUNT" -gt 0 ]; then\n'
            '    printf "%s:%d\\n" "$TARGET_DIR" "$COUNT"\n'
            "  fi\n"
            "}\n"
            "deploy_release\n"
        ),
        "bash": (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            "# Bash pipeline stage helper\n"
            "run_stage() {\n"
            '  STAGE_NAME="compile_step"\n'
            "  local retries=3\n"
            '  if [[ -n "$STAGE_NAME" && "$retries" -gt 0 ]]; then\n'
            '    echo "stage=$STAGE_NAME retries=$retries"\n'
            "  fi\n"
            "}\n"
            "run_stage\n"
        ),
        "fish": (
            "#!/usr/bin/env fish\n"
            "# Fish helper function\n"
            "function greet_fish\n"
            '  set -l target_env "release"\n'
            "  set -l workers 8\n"
            '  if test "$workers" -gt 0\n'
            '    echo "env=$target_env workers=$workers"\n'
            "  end\n"
            "end\n"
            "greet_fish\n"
        ),
        "zsh": (
            "#!/usr/bin/env zsh\n"
            "# Zsh prompt formatting helper\n"
            "format_prompt() {\n"
            '  local prompt_tag="gridlock"\n'
            "  local -i width=80\n"
            '  if [[ "$width" -ge 40 ]]; then\n'
            '    print -r -- "$prompt_tag:$width"\n'
            "  fi\n"
            "}\n"
            "format_prompt\n"
        ),
        "csh": (
            "#!/bin/csh -f\n"
            "# C shell environment setup\n"
            'set build_mode = "debug"\n'
            "set rank_count = 4\n"
            "if ($rank_count > 0) then\n"
            '  echo "mode=$build_mode ranks=$rank_count"\n'
            "endif\n"
        ),
    }

    written: dict[str, Path] = {}
    for spec in SHELL_DIALECT_SPECS:
        dialect = str(spec["dialect"])
        out_path = ws / str(spec["filename"])
        out_path.write_text(contents[dialect], encoding="utf-8")
        written[dialect] = out_path
    return written


def apply_hash_comment_toggle(content: str, line_number: int) -> str:
    """Toggle a `# ` line comment on 1-based `line_number` in `content`.

    Matches GridLock's `LineCommentAction("#")` behavior for a single non-blank
    line: inserts `# ` after leading indentation when uncommented, or removes
    `# ` / `#` after leading indentation when commented.

    Args:
        content: Full UTF-8 source buffer text.
        line_number: 1-based line number to toggle.

    Returns:
        Updated source text with the target line toggled.

    Raises:
        IndexError: If `line_number` is outside `[1, line_count]`.
    """
    lines = content.splitlines(keepends=True)
    if line_number < 1 or line_number > len(lines):
        raise IndexError(f"Line {line_number} out of range 1..{len(lines)}")
    idx = line_number - 1
    raw = lines[idx]
    ending = ""
    if raw.endswith("\r\n"):
        body, ending = raw[:-2], "\r\n"
    elif raw.endswith("\n"):
        body, ending = raw[:-1], "\n"
    else:
        body = raw

    stripped = body.lstrip(" \t")
    indent = body[: len(body) - len(stripped)]
    if stripped.startswith("# "):
        toggled = indent + stripped[2:]
    elif stripped.startswith("#"):
        toggled = indent + stripped[1:]
    else:
        toggled = f"{indent}# {stripped}" if stripped else f"{indent}#"
    lines[idx] = toggled + ending
    return "".join(lines)


def verify_hash_comment_roundtrip(
    original: str,
    commented: str,
    restored: str,
    *,
    target_line: int,
) -> None:
    """Assert `#` comment toggle mutated `target_line` and round-tripped cleanly.

    Args:
        original: Text before first toggle.
        commented: Text after first toggle.
        restored: Text after second toggle (or Undo).
        target_line: 1-based line number toggled.

    Raises:
        AssertionError: If the target line was not commented with `#` or if the
            second toggle failed to restore `original` identically.
    """
    orig_lines = original.splitlines()
    comm_lines = commented.splitlines()
    if target_line < 1 or target_line > len(orig_lines):
        raise AssertionError(f"target_line={target_line} out of range")
    if len(orig_lines) != len(comm_lines):
        raise AssertionError(
            f"Line count changed on comment toggle: {len(orig_lines)} -> {len(comm_lines)}"
        )
    before_ln = orig_lines[target_line - 1]
    after_ln = comm_lines[target_line - 1]
    if after_ln == before_ln or not after_ln.lstrip().startswith("#"):
        raise AssertionError(
            f"Line {target_line} did not gain '#' comment: {before_ln!r} -> {after_ln!r}"
        )
    if restored != original:
        raise AssertionError(
            f"Comment toggle round-trip did not restore exact original content:\n"
            f"expected={original!r}\nactual={restored!r}"
        )


def find_descendant_process_names(root_pid: int) -> set[str]:
    """Return process `comm` names for all live descendants of `root_pid`.

    Args:
        root_pid: Parent PID (e.g., GridLock process ID).

    Returns:
        Set of lowercase process command names under `root_pid`.
    """
    if root_pid <= 0:
        return set()
    children_map: dict[int, list[int]] = {}
    comms: dict[int, str] = {}
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return set()
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            stat_txt = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            rparen = stat_txt.rfind(")")
            if rparen < 0:
                continue
            comm = stat_txt[stat_txt.find("(") + 1 : rparen].strip().lower()
            fields = stat_txt[rparen + 2 :].split()
            if len(fields) < 2:
                continue
            ppid = int(fields[1])
            comms[pid] = comm
            children_map.setdefault(ppid, []).append(pid)
        except (OSError, ValueError):
            # Process exited while scanning /proc; skip cleanly.
            continue

    found: set[str] = set()
    stack = list(children_map.get(root_pid, ()))
    seen: set[int] = set()
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        if cur in comms:
            found.add(comms[cur])
        stack.extend(children_map.get(cur, ()))
    return found


def run_opt_in_shell_syntax_check(
    dialect: str,
    file_path: str | Path,
    *,
    env: Mapping[str, str] | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> tuple[str, str]:
    """Run opt-in syntax validation (`-n` / `shellcheck`) for a shell fixture.

    Args:
        dialect: One of `sh`, `bash`, `fish`, `zsh`, `shellcheck`.
        file_path: Path to shell script on disk.
        env: Optional environment mapping.
        which_fn: Binary lookup callable.

    Returns:
        Tuple `(status, details)` where status is `PASS`, `FAIL`, or `SKIP`.
    """
    if not should_run_external_toolchains(env):
        return ("SKIP", f"{EXTERNAL_TOOLCHAIN_ENV_VAR}!=1 (opt-in disabled)")

    cmds: dict[str, tuple[str, list[str]]] = {
        "sh": ("sh", ["-n", str(file_path)]),
        "bash": ("bash", ["-n", str(file_path)]),
        "fish": ("fish", ["-n", str(file_path)]),
        "zsh": ("zsh", ["-n", str(file_path)]),
        "shellcheck": ("shellcheck", ["-S", "error", str(file_path)]),
    }
    if dialect not in cmds:
        return ("SKIP", f"no opt-in syntax command defined for {dialect}")
    tool, args = cmds[dialect]
    exe = which_fn(tool)
    if not exe:
        return ("SKIP", f"{tool} not installed on PATH")

    proc = subprocess.run(
        [exe, *args],
        capture_output=True,
        text=True,
        shell=False,
        timeout=20,
        check=False,
    )
    if proc.returncode == 0:
        return ("PASS", f"{tool} ok")
    msg = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
    return ("FAIL", f"{tool} failed: {msg[:160]}")


def format_shell_make_refactor_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Format a compact ASCII summary table of shell/Make refactoring checks.

    Args:
        rows: Sequence of mappings with `dialect`, `check`, `status`, `details`.

    Returns:
        Formatted multi-line ASCII table string.
    """
    headers = ("dialect", "check", "status", "details")
    widths = [len(h) for h in headers]
    formatted: list[tuple[str, str, str, str]] = []
    for row in rows:
        vals = tuple(str(row.get(h, "")) for h in headers)
        formatted.append(vals)
        for i, val in enumerate(vals):
            widths[i] = max(widths[i], len(val))
    head = " | ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    sep = "-+-".join("-" * w for w in widths)
    body = [" | ".join(vals[i].ljust(widths[i]) for i in range(4)) for vals in formatted]
    return "\n".join([head, sep, *body])


def write_makefile_refactor_fixture(ws_dir: str | Path) -> dict[str, Any]:
    """Write a disposable GNU Make `Makefile` + `main.c` inside `ws_dir`.

    Never writes to the repository root. Includes variables (`CC`, `CFLAGS`,
    `SRCS`, `TARGET_BIN`), `.PHONY`, tab-indented recipes, a `check` target
    omitted from `.PHONY` (for `Add Target to .PHONY`), and a `sentinel_probe`
    recipe that creates a sentinel file only if `make` actually executes it.

    Args:
        ws_dir: Temporary workspace directory.

    Returns:
        Mapping with `makefile`, `main_c`, `sentinel`, and `recipe_markers`.
    """
    ws = Path(ws_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    sentinel = ws / "make_untrusted_sentinel.txt"
    main_c = ws / "main.c"
    main_c.write_text("int main(void) { return 0; }\n", encoding="utf-8")

    recipe_markers = (
        "$(CC) $(CFLAGS) -o $(TARGET_BIN) $(SRCS)",
        "rm -f $(TARGET_BIN)",
        'printf "check-ok\\n"',
    )
    makefile_text = (
        "# Disposable GNU Make fixture for T-068\n"
        "CC := gcc\n"
        "CFLAGS = -g -O0 -Wall\n"
        "SRCS := main.c\n"
        "TARGET_BIN := app_demo\n"
        "\n"
        ".PHONY: all clean\n"
        "\n"
        "all: $(TARGET_BIN)\n"
        "\n"
        "$(TARGET_BIN): $(SRCS)\n"
        f"\t{recipe_markers[0]}\n"
        "\n"
        "clean:\n"
        f"\t{recipe_markers[1]}\n"
        "\n"
        "check:\n"
        f"\t{recipe_markers[2]}\n"
        "\n"
        "sentinel_probe:\n"
        f'\techo "MAKE_EXECUTED" > "{sentinel}"\n'
    )
    mk_path = ws / "Makefile"
    mk_path.write_text(makefile_text, encoding="utf-8")
    return {
        "makefile": mk_path,
        "main_c": main_c,
        "sentinel": sentinel,
        "recipe_markers": recipe_markers,
    }


def verify_makefile_recipe_tabs_intact(
    content: str,
    recipe_markers: Sequence[str],
) -> None:
    """Assert every recipe line matching `recipe_markers` begins with a literal TAB.

    Allows a commented recipe line (`\\t# ...`) as long as the leading `\\t`
    is preserved.

    Args:
        content: Full `Makefile` text.
        recipe_markers: Substrings identifying recipe lines to check.

    Raises:
        AssertionError: If any marker is missing or its line does not start
            with a literal `\\t` character.
    """
    lines = content.splitlines()
    for marker in recipe_markers:
        matches = [ln for ln in lines if marker in ln]
        if not matches:
            raise AssertionError(
                f"Expected Makefile recipe marker {marker!r} missing after edit:\n{content}"
            )
        for ln in matches:
            if not ln.startswith("\t"):
                raise AssertionError(
                    f"Makefile recipe line lost leading TAB indentation: {ln!r}"
                )


def write_make_sentinel_wrapper(
    bin_dir: str | Path,
    sentinel_file: str | Path,
) -> Path:
    """Create a harmless `make` PATH wrapper that records any invocation.

    Args:
        bin_dir: Temporary directory to hold the `make` wrapper script.
        sentinel_file: File path written if `make` is ever invoked.

    Returns:
        Resolved path to `bin_dir`.
    """
    out = Path(bin_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    wrapper = out / "make"
    wrapper.write_text(
        f'#!/bin/sh\necho "make $*" >> "{Path(sentinel_file).resolve()}"\nexit 0\n',
        encoding="utf-8",
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return out


def run_opt_in_make_dry_run(
    makefile_path: str | Path,
    *,
    target: str = "all",
    env: Mapping[str, str] | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> tuple[str, str]:
    """Run opt-in `make -n -f <makefile> <target>` when enabled via env var.

    Args:
        makefile_path: Path to disposable `Makefile`.
        target: Make target to dry-run.
        env: Optional environment mapping.
        which_fn: Binary lookup callable.

    Returns:
        Tuple `(status, details)` where status is `PASS`, `FAIL`, or `SKIP`.
    """
    if not should_run_external_toolchains(env):
        return ("SKIP", f"{EXTERNAL_TOOLCHAIN_ENV_VAR}!=1 (opt-in disabled)")
    make_exe = which_fn("make")
    if not make_exe:
        return ("SKIP", "make not installed on PATH")
    mk = Path(makefile_path).resolve()
    proc = subprocess.run(
        [make_exe, "-n", "-f", str(mk), target],
        cwd=str(mk.parent),
        capture_output=True,
        text=True,
        shell=False,
        timeout=20,
        check=False,
    )
    if proc.returncode == 0:
        return ("PASS", f"make -n -f {mk.name} {target} ok")
    msg = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
    return ("FAIL", f"make -n failed: {msg[:160]}")
