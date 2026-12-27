"""Helper utilities for e2e/build/test_gui_make_autotools.py."""

from __future__ import annotations

import os
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


BROKEN_SUB_C_ERROR_LINE: int = 5


def detect_optional_make_tools() -> dict[str, bool]:
    """Return availability flags for Make, Autotools, and compile_commands.json
    CLI tools.
    """
    return {
        "make": shutil.which("make") is not None,
        "cc": (shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")) is not None,
        "autoconf": shutil.which("autoconf") is not None,
        "automake": shutil.which("automake") is not None,
        "autoreconf": shutil.which("autoreconf") is not None,
        "bear": shutil.which("bear") is not None,
        "compiledb": shutil.which("compiledb") is not None,
    }


def write_plain_make_project(
    tmp_dir: str | Path,
    sentinel_path: str | Path,
    *,
    include_shell_canary: bool = True,
) -> dict[str, Path]:
    """Create a disposable recursive PlainMake project strictly inside tmp_dir.

    When include_shell_canary is True, embeds a GNU Make $(shell ...) and '+' recipe
    canary targeting sentinel_path so any unintended make/-n subprocess on an untrusted
    workspace immediately trips sentinel_path.
    """
    ws = Path(tmp_dir).resolve()
    sub = ws / "sub"
    sub.mkdir(parents=True, exist_ok=True)

    esc_sentinel = str(Path(sentinel_path).resolve()).replace("'", "'\\''")
    canary_line = (
        f"UNTRUSTED_CANARY := $(shell touch '{esc_sentinel}')\n"
        if include_shell_canary
        else ""
    )

    root_makefile = (
        "# Disposable PlainMake fixture for GridLock E2E verification\n"
        "CC ?= cc\n"
        "CFLAGS ?= -O0 -g -Wall\n"
        f"{canary_line}\n"
        ".PHONY: all ok_app broken_sub clean sentinel_probe\n\n"
        "all: broken_sub\n\n"
        "ok_app: main.c\n"
        "\t$(CC) $(CFLAGS) -o ok_app main.c\n\n"
        "broken_sub:\n"
        "\t$(MAKE) -C sub broken\n\n"
        "sentinel_probe:\n"
        f"\t+touch '{esc_sentinel}'\n\n"
        "clean:\n"
        "\trm -f ok_app sub/broken.o sub/broken\n"
    )

    sub_makefile = (
        "# Recursive subdirectory Makefile triggering make[1]: Entering directory\n"
        "CC ?= cc\n"
        "CFLAGS ?= -O0 -g -Wall\n\n"
        ".PHONY: broken clean\n\n"
        "broken: broken.c\n"
        "\t$(CC) $(CFLAGS) -c broken.c -o broken.o\n\n"
        "clean:\n"
        "\trm -f broken.o\n"
    )

    ok_c_src = (
        "#include <stdio.h>\n\n"
        "int main(void) {\n"
        '    printf("plainmake ok\\n");\n'
        "    return 0;\n"
        "}\n"
    )

    # Line 5 intentionally references an undeclared identifier for
    # deterministic compiler diagnostics.
    broken_c_src = (
        "/* Recursive Make diagnostic fixture */\n"
        "#include <stdio.h>\n\n"
        "int sub_helper(void) {\n"
        "    return undeclared_make_symbol;\n"
        "}\n"
    )

    mf_path = atomic_write_text(ws / "Makefile", root_makefile)
    sub_mf_path = atomic_write_text(sub / "Makefile", sub_makefile)
    ok_c_path = atomic_write_text(ws / "main.c", ok_c_src)
    broken_c_path = atomic_write_text(sub / "broken.c", broken_c_src)

    return {
        "workspace": ws,
        "makefile": mf_path,
        "sub_makefile": sub_mf_path,
        "ok_c": ok_c_path,
        "broken_c": broken_c_path,
    }


def write_autotools_project(tmp_dir: str | Path) -> dict[str, Path]:
    """Create a minimal disposable GNU Autotools project (configure.ac,
    Makefile.am, main.c).
    """
    ws = Path(tmp_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)

    configure_ac = (
        "AC_PREREQ([2.69])\n"
        "AC_INIT([gridlock_e2e_autotools], [0.1.0], [e2e@example.invalid])\n"
        "AM_INIT_AUTOMAKE([foreign -Wall])\n"
        "AC_PROG_CC\n"
        "AC_CONFIG_FILES([Makefile])\n"
        "AC_OUTPUT\n"
    )
    makefile_am = (
        "bin_PROGRAMS = hello_autotools\n"
        "hello_autotools_SOURCES = main.c\n"
    )
    main_c = (
        "#include <stdio.h>\n\n"
        "int main(void) {\n"
        '    printf("autotools ok\\n");\n'
        "    return 0;\n"
        "}\n"
    )

    return {
        "workspace": ws,
        "configure_ac": atomic_write_text(ws / "configure.ac", configure_ac),
        "makefile_am": atomic_write_text(ws / "Makefile.am", makefile_am),
        "main_c": atomic_write_text(ws / "main.c", main_c),
    }


def verify_make_settings_persisted(
    ws_dir: str | Path,
    *,
    expected: Mapping[str, Any] | None = None,
) -> bool:
    """Parse <ws_dir>/.gridlock/settings.toml and verify the [make_autotools]
    table and optional key expectations.
    """
    settings_path = Path(ws_dir) / ".gridlock" / "settings.toml"
    if not settings_path.is_file():
        return False
    try:
        data = tomllib.loads(settings_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    ma = data.get("make_autotools")
    if not isinstance(ma, dict):
        return False
    if expected:
        for key, want in expected.items():
            if ma.get(key) != want:
                return False
    return True


def format_make_autotools_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table of GNU Make / Autotools E2E results."""
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _open_make_autotools_dialog(session: GridLockSession) -> Any:
    """Open `Tools -> Build & Project Tools -> Make & Autotools Project...`
    and return the unified `Run / Debug Configurations` dialog switched to its
    `Build` tab.
    """
    mb = find_first(session.frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Main menu bar not found")
    tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2)
    if tools_menu is None:
        raise AssertionError("Tools menu not found")
    item = find_first(
        tools_menu,
        role="menu item",
        name_regex=r"Make\s*&\s*Autotools\s+Project",
        max_depth=6,
    )
    if item is None:
        raise AssertionError("Tools -> Build & Project Tools -> Make & Autotools Project... menu item not found")
    invoke_action(item)
    dlg = wait_for(
        lambda: next(
            (
                w
                for w in _safe_children(session.app)
                if _safe_node_role(w).lower() == "dialog"
                and "run / debug configurations" in _safe_node_name(w).lower()
            ),
            None,
        ),
        timeout=8.0,
        interval=0.1,
        description="Unified Run / Debug Configurations dialog (Make & Autotools)",
    )
    build_tab = find_first(dlg, role="page tab", name="Build", max_depth=10)
    if build_tab is not None and "selected" not in get_state_names(build_tab):
        invoke_action(build_tab)
        wait_for(
            lambda: "selected" in get_state_names(build_tab),
            timeout=4.0,
            interval=0.1,
            description="Build tab selected in Run / Debug Configurations",
        )
    return dlg


def _close_make_autotools_dialog(session: GridLockSession, dlg: Any) -> None:
    close_btn = (
        find_first(dlg, role="button", name="Cancel", max_depth=10)
        or find_first(dlg, role="button", name="Close", max_depth=10)
        or find_first(dlg, role="button", name="Save and close Run and Debug Configurations", max_depth=10)
    )
    if close_btn is not None and is_enabled(close_btn):
        try:
            invoke_action(close_btn)
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    wait_for(
        lambda: all(
            "run / debug configurations" not in _safe_node_name(w).lower()
            for w in _safe_children(session.app)
            if _safe_node_role(w).lower() == "dialog"
        ),
        timeout=6.0,
        interval=0.1,
        description="Run / Debug Configurations dialog closed",
    )


def _collect_table_texts(table_node: Any) -> list[str]:
    return [
        _safe_node_name(c).strip()
        for c in find_all(table_node, role="table cell", max_depth=5)
        if _safe_node_name(c).strip()
    ]


def _collect_dialog_labels(dlg: Any, *, showing_only: bool = True) -> list[str]:
    texts: list[str] = []
    for n in find_all(dlg, role="label", max_depth=18):
        if showing_only and "showing" not in get_state_names(n):
            continue
        for candidate in (_safe_node_name(n).strip(), str(getattr(n, "description", "") or "").strip()):
            if candidate and candidate not in texts:
                texts.append(candidate)
        try:
            qt = n.queryText()
            if qt.characterCount > 0:
                txt = qt.getText(0, qt.characterCount).strip()
                if txt and txt not in texts:
                    texts.append(txt)
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    return texts


def _select_build_bottom_tab(frame: Any, timeout: float = 6.0) -> Any:
    """Locate and select the Build bottom tab, tolerating dynamic count badges
    like 'Build (1)'.
    """
    tab = wait_for(
        lambda: find_first(frame, role="page tab", name_regex=r"^Build(\s*\(\d+\))?$", max_depth=10),
        timeout=timeout,
        interval=0.1,
        description="Build bottom dock tab",
    )
    if "selected" not in get_state_names(tab):
        invoke_action(tab)
        wait_for(
            lambda: "selected" in get_state_names(tab),
            timeout=timeout,
            interval=0.1,
            description="Build bottom dock tab selected",
        )
    return tab


def _read_build_raw_log(frame: Any) -> str:
    chunks: list[str] = []
    for node in find_all(frame, role="text", max_depth=14):
        if "showing" not in get_state_names(node):
            continue
        try:
            qt = node.queryText()
            if qt.characterCount > 0:
                txt = qt.getText(0, min(qt.characterCount, 16384))
                if txt and ("make" in txt.lower() or "Entering directory" in txt or "error:" in txt):
                    chunks.append(txt)
        except Exception:
            continue
    return "\n".join(chunks)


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
