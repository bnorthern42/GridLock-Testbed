"""Disposable local `tldr` cache fixtures, slow async CLI stub builder, XSS
escaping verification, and ASCII report helpers for
`e2e/profiler/test_gui_tldr_viewer.py` (Prompt 718).
"""

from __future__ import annotations

import stat
from pathlib import Path
from typing import Any, Mapping, Sequence


INVALID_TLDR_QUERIES: tuple[str, ...] = (
    "../etc/passwd",
    "-h",
    "ls;id",
)

EXPECTED_GIT_COMMIT_CLIPBOARD: str = "git stash apply stash@{0} && echo {{foo}}"


def write_fake_tldr_cache(xdg_cache_root: str | Path) -> dict[str, Path]:
    """Populate a fake local `tldr` cache under `xdg_cache_root/tldr/pages/`.

    Creates `pages/linux/tar.md`, `pages/common/tar.md`,
    `pages/common/git-commit.md` (subcommand with nested `{{stash@{0}}}`
    placeholder and escaped `\\{\\{foo\\}\\}` braces), and
    `pages/common/xss-cmd.md` (containing `<script>alert(1)</script>`).

    Args:
        xdg_cache_root: Isolated temporary XDG cache root directory.

    Returns:
        Mapping with `cache_root`, `tldr_root`, `pages_root`, and page paths.
    """
    cache_root = Path(xdg_cache_root).resolve()
    tldr_root = cache_root / "tldr"
    pages_root = tldr_root / "pages"
    linux_dir = pages_root / "linux"
    common_dir = pages_root / "common"
    linux_dir.mkdir(parents=True, exist_ok=True)
    common_dir.mkdir(parents=True, exist_ok=True)

    tar_linux = linux_dir / "tar.md"
    tar_linux.write_text(
        (
            "# tar\n\n"
            "> Archiving utility on Linux.\n"
            "> More information: <https://www.gnu.org/software/tar/>.\n\n"
            "- Create an archive from files:\n\n"
            "`tar cf {{target.tar}} {{file1}} {{file2}}`\n"
        ),
        encoding="utf-8",
    )

    tar_common = common_dir / "tar.md"
    tar_common.write_text(
        (
            "# tar\n\n"
            "> Common tar fallback.\n\n"
            "- List archive contents:\n\n"
            "`tar tf {{archive.tar}}`\n"
        ),
        encoding="utf-8",
    )

    git_commit = common_dir / "git-commit.md"
    git_commit.write_text(
        (
            "# git commit\n\n"
            "> Record changes to the repository.\n\n"
            "- Apply nested brace stash and escaped braces:\n\n"
            "`git stash apply {{stash@{0}}} && echo \\{\\{foo\\}\\}`\n"
        ),
        encoding="utf-8",
    )

    xss_cmd = common_dir / "xss-cmd.md"
    xss_cmd.write_text(
        (
            "# <script>alert(1)</script>\n\n"
            "> Desc <img src=x onerror=alert(1)>\n\n"
            "- Run <b>evil</b>:\n\n"
            "`echo {{<script>x</script>}}`\n"
        ),
        encoding="utf-8",
    )

    return {
        "cache_root": cache_root,
        "tldr_root": tldr_root,
        "pages_root": pages_root,
        "tar_linux": tar_linux,
        "tar_common": tar_common,
        "git_commit": git_commit,
        "xss_cmd": xss_cmd,
    }


def write_slow_tldr_cli_stub(
    bin_dir: str | Path,
    sentinel_file: str | Path,
    *,
    delay_s: float = 0.5,
) -> tuple[Path, Path]:
    """Create a harmless async-test `tldr` executable stub.

    Sleeps briefly (`delay_s`) so AT-SPI2 responsiveness can be verified while
    the CLI fallback runs asynchronously, records its argv to `sentinel_file`,
    and emits a valid CommonMark `tldr` page for `stubdemo`.

    Args:
        bin_dir: Temporary directory for the executable stub.
        sentinel_file: File path appended when the stub is executed.
        delay_s: Sleep duration in seconds inside the stub.

    Returns:
        Tuple `(stub_path, sentinel_path)`.
    """
    bdir = Path(bin_dir).resolve()
    bdir.mkdir(parents=True, exist_ok=True)
    stub = bdir / "tldr"
    sentinel = Path(sentinel_file).resolve()
    stub.write_text(
        (
            "#!/bin/sh\n"
            f'echo "ARGV=$*" >> "{sentinel}"\n'
            f"sleep {delay_s:.2f}\n"
            "cat <<'EOF'\n"
            "# stubdemo\n\n"
            "> Async CLI fallback demo page.\n\n"
            "- Run stub demo command:\n\n"
            "`stubdemo --flag {{value}}`\n"
            "EOF\n"
        ),
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return stub, sentinel


def check_tldr_rendered_safe(
    rendered_text: str,
    *,
    expected_tokens: Sequence[str],
) -> None:
    """Assert rendered `QTextBrowser` plain text contains escaped literal tokens.

    In Qt's `QTextBrowser`, raw unescaped `<script>` or `<b>` tags are parsed
    as HTML and disappear from `toPlainText()`, whereas properly HTML-escaped
    `&lt;script&gt;` text renders literally as `<script>...` in `toPlainText()`.

    Args:
        rendered_text: Plain text extracted from `QTextBrowser` via AT-SPI2.
        expected_tokens: Literal strings that must be visible in `rendered_text`.

    Raises:
        AssertionError: If any expected literal token is missing.
    """
    for tok in expected_tokens:
        if tok not in (rendered_text or ""):
            raise AssertionError(
                f"Expected safely escaped token {tok!r} in rendered tldr text; "
                f"got:\n{rendered_text[:500]!r}"
            )


def format_tldr_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Format a compact ASCII summary table for tldr viewer E2E checks.

    Args:
        rows: Sequence of mappings with `check`, `status`, and `details`.

    Returns:
        Formatted multi-line ASCII table string.
    """
    headers = ("check", "status", "details")
    widths = [len(h) for h in headers]
    formatted: list[tuple[str, str, str]] = []
    for row in rows:
        vals = tuple(str(row.get(h, "")) for h in headers)
        formatted.append(vals)
        for i, val in enumerate(vals):
            widths[i] = max(widths[i], len(val))
    head = " | ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    sep = "-+-".join("-" * w for w in widths)
    body = [" | ".join(vals[i].ljust(widths[i]) for i in range(3)) for vals in formatted]
    return "\n".join([head, sep, *body])
