#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for GridLock GNU Make and Autotools workflows:
untrusted static Makefile parsing (no make -rRp -n), trusted introspection,
recursive make -w Entering directory diagnostic click-to-jump, Autotools
detection/autoreconf/configure, bear/compiledb compile_commands.json, and
[make_autotools] persistence in .gridlock/settings.toml."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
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
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _collect_container_item_texts,
)
from e2e.plugins.test_gui_workspace_trust import (  # noqa: E402
    write_trust_config,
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
    """Open modeless Tools -> Make & Autotools Project... and return its dialog
    node.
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
        max_depth=4,
    )
    if item is None:
        raise AssertionError("Tools -> Make & Autotools Project... menu item not found")
    invoke_action(item)
    return wait_for(
        lambda: next(
            (
                w
                for w in _safe_children(session.app)
                if _safe_node_role(w).lower() == "dialog"
                and "Make" in _safe_node_name(w)
                and "Autotools" in _safe_node_name(w)
            ),
            None,
        ),
        timeout=6.0,
        interval=0.1,
        description="GNU Make & Autotools Project dialog",
    )


def _close_make_autotools_dialog(session: GridLockSession, dlg: Any) -> None:
    close_btn = find_first(dlg, role="button", name="Close", max_depth=10)
    if close_btn is not None and is_enabled(close_btn):
        try:
            invoke_action(close_btn)
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    wait_for(
        lambda: all(
            "Autotools" not in _safe_node_name(w)
            for w in _safe_children(session.app)
            if _safe_node_role(w).lower() == "dialog"
        ),
        timeout=5.0,
        interval=0.1,
        description="GNU Make & Autotools Project dialog closed",
    )


def _collect_table_texts(table_node: Any) -> list[str]:
    return [
        _safe_node_name(c).strip()
        for c in find_all(table_node, role="table cell", max_depth=5)
        if _safe_node_name(c).strip()
    ]


def _collect_dialog_labels(dlg: Any, *, showing_only: bool = True) -> list[str]:
    texts: list[str] = []
    for n in find_all(dlg, role="label", max_depth=12):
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


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiMakeAutotoolsLive(unittest.TestCase):
    """Live pyatspi E2E tests for GridLock's GNU Make & Autotools workflows."""

    gridlock_bin: str = ""
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(f"\n[make_autotools] Coverage Summary:\n{format_make_autotools_report(cls._rows)}\n", flush=True)

    def test_01_untrusted_workspace_uses_static_parser_no_make_exec(self) -> None:
        """Untrusted PlainMake workspace must parse targets statically and never
        execute make -rRp -n.
        """
        with tempfile.TemporaryDirectory(prefix="gl_make_untrusted_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            sentinel = root / "untrusted_make_canary.sentinel"
            write_plain_make_project(ws_dir, sentinel, include_shell_canary=True)
            atomic_write_text(cfg_dir / "config.toml", "schema_version = 1\n\n[plugins]\ntrusted_workspaces = []\n")

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=16.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                _assert_frame_responsive(session.frame)
                dlg = _open_make_autotools_dialog(session)
                try:
                    labels = _collect_dialog_labels(dlg, showing_only=True)
                    joined_labels = " | ".join(labels)
                    self.assertIn(
                        "Make and Autotools project mode",
                        joined_labels,
                        f"Expected showing mode badge label, got: {labels}",
                    )
                    self.assertTrue(
                        any("Root:" in lbl and str(ws_dir.resolve()) in lbl for lbl in labels),
                        f"Expected detected PlainMake project root in root label, got: {labels}",
                    )
                    self.assertTrue(
                        any("untrusted" in lbl.lower() for lbl in labels),
                        f"Expected showing untrusted workspace warning banner, got: {labels}",
                    )

                    # Static Makefile parser must still populate targets safely
                    # without running make.
                    targets_tbl = find_first(dlg, role="table", name="Discovered Make targets table", max_depth=10)
                    self.assertIsNotNone(targets_tbl, "Discovered Make targets table not found")
                    cells = _collect_table_texts(targets_tbl)
                    for target_name in ("all", "ok_app", "broken_sub", "clean", "Static"):
                        self.assertIn(
                            target_name,
                            cells,
                            f"Static Makefile parser missing '{target_name}' in targets table: {cells}",
                        )

                    # Subprocess action buttons must be disabled while
                    # untrusted.
                    introspect_btn = find_first(dlg, role="button", name="Introspect Make database", max_depth=10)
                    build_btn = find_first(dlg, role="button", name="Build selected Make goal", max_depth=10)
                    self.assertIsNotNone(introspect_btn)
                    self.assertIsNotNone(build_btn)
                    self.assertFalse(is_enabled(introspect_btn), "Introspect (make -rRp -n) must be disabled when untrusted")
                    self.assertFalse(is_enabled(build_btn), "Build Selected Goal must be disabled when untrusted")

                    time.sleep(0.4)
                    self.assertFalse(
                        sentinel.exists(),
                        f"SECURITY VIOLATION: untrusted Makefile executed subprocess and created {sentinel}!",
                    )
                finally:
                    _close_make_autotools_dialog(session, dlg)
                _assert_frame_responsive(session.frame)

        self._rows.append(
            {
                "check": "untrusted_static_parse_no_exec",
                "details": "Plain Make static targets populated; introspect/build disabled; 0 sentinel",
                "status": "PASS",
            }
        )

    def test_02_trusted_introspection_recursive_make_jump_and_settings(self) -> None:
        """Trusted PlainMake: run make -rRp -n introspection, save
        [make_autotools], run recursive make -w, and jump to sub/broken.c:5.
        """
        tools = detect_optional_make_tools()
        if not tools["make"] or not tools["cc"]:
            self.skipTest("GNU make and a C compiler are required for trusted PlainMake build test")

        import pyatspi  # type: ignore[import-not-found]

        with tempfile.TemporaryDirectory(prefix="gl_make_trusted_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            sentinel = root / "unused.sentinel"
            proj = write_plain_make_project(ws_dir, sentinel, include_shell_canary=False)
            write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                _assert_frame_responsive(session.frame)
                dlg = _open_make_autotools_dialog(session)
                try:
                    # 0. Verify workspace is trusted (trust banner hidden) and
                    # PlainMake mode (autoreconf disabled).
                    labels = _collect_dialog_labels(dlg, showing_only=True)
                    self.assertFalse(
                        any("untrusted" in lbl.lower() for lbl in labels),
                        f"Untrusted banner should be hidden for trusted workspace, got: {labels}",
                    )
                    reconf_btn = find_first(dlg, role="button", name="Run autoreconf install", max_depth=10)
                    if reconf_btn is not None:
                        self.assertFalse(
                            is_enabled(reconf_btn),
                            "Run autoreconf must remain disabled for PlainMake projects",
                        )

                    # 1. Configure jobs=2 and extra_make_vars="V=1" and click
                    # Save -> verify [make_autotools] persisted!
                    jobs_spin = find_first(dlg, role="spin button", name="Parallel make jobs", max_depth=10)
                    vars_edit = find_first(dlg, role="text", name="Make variable overrides", max_depth=10)
                    self.assertIsNotNone(jobs_spin, "Parallel make jobs spin box missing")
                    self.assertIsNotNone(vars_edit, "Make variable overrides text input missing")
                    set_spin_value(jobs_spin, 2)
                    set_text(vars_edit, "V=1")

                    save_btn = find_first(dlg, role="button", name="Save", max_depth=10)
                    self.assertIsNotNone(save_btn, "Dialog Save button missing")
                    invoke_action(save_btn)
                    wait_for(
                        lambda: verify_make_settings_persisted(
                            ws_dir, expected={"jobs": 2, "extra_make_vars": "V=1"}
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="[make_autotools] persisted in <ws>/.gridlock/settings.toml",
                    )

                    # 2. Run trusted make -rRp -n target introspection.
                    introspect_btn = find_first(dlg, role="button", name="Introspect Make database", max_depth=10)
                    self.assertIsNotNone(introspect_btn)
                    self.assertTrue(is_enabled(introspect_btn), "Introspect button must be enabled for trusted workspace")
                    invoke_action(introspect_btn)

                    targets_tbl = find_first(dlg, role="table", name="Discovered Make targets table", max_depth=10)
                    self.assertIsNotNone(targets_tbl)
                    wait_for(
                        lambda: "Introspected" in _collect_table_texts(targets_tbl)
                        and "broken_sub" in _collect_table_texts(targets_tbl),
                        timeout=8.0,
                        interval=0.15,
                        description="make -rRp -n introspected targets populated",
                    )

                    # 3. Trigger make -w build (default goal 'all' -> $(MAKE)
                    # -C sub broken -> error in sub/broken.c:5).
                    build_btn = find_first(dlg, role="button", name="Build selected Make goal", max_depth=10)
                    self.assertIsNotNone(build_btn)
                    self.assertTrue(is_enabled(build_btn))
                    invoke_action(build_btn)
                    time.sleep(0.35)
                finally:
                    _close_make_autotools_dialog(session, dlg)

                # 4. Verify Build bottom dock received make[1]: Entering
                # directory + broken.c:5 diagnostic.
                _select_build_bottom_tab(session.frame, timeout=6.0)
                wait_for(
                    lambda: "Entering directory" in _read_build_raw_log(session.frame)
                    and "broken.c" in _read_build_raw_log(session.frame),
                    timeout=12.0,
                    interval=0.2,
                    description="recursive make -w 'Entering directory' build log with broken.c diagnostic",
                )

                diag_cell = wait_for(
                    lambda: next(
                        (
                            c
                            for c in find_all(session.frame, role="table cell", max_depth=14)
                            if "showing" in get_state_names(c) and "broken.c" in _safe_node_name(c)
                        ),
                        None,
                    ),
                    timeout=8.0,
                    interval=0.15,
                    description="Build diagnostics table row referencing broken.c",
                )
                # Confirm the line column cell ('5') is present in the same
                # diagnostics table.
                all_diag_cells = [
                    _safe_node_name(c).strip()
                    for c in find_all(session.frame, role="table cell", max_depth=14)
                    if "showing" in get_state_names(c) and _safe_node_name(c).strip()
                ]
                self.assertIn(
                    str(BROKEN_SUB_C_ERROR_LINE),
                    all_diag_cells,
                    f"Expected line '{BROKEN_SUB_C_ERROR_LINE}' in Build diagnostics table, got: {all_diag_cells[:25]}",
                )

                # 5. Double-click/activate the broken.c diagnostic row ->
                # verify editor opens sub/broken.c at line 5!
                xdotool = shutil.which("xdotool")
                if xdotool:
                    cbb = diag_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    cx = int(cbb.x + max(8, min(30, cbb.width // 2)))
                    cy = int(cbb.y + max(4, cbb.height // 2))
                    subprocess.run(
                        [xdotool, "mousemove", str(cx), str(cy), "click", "--repeat", "2", "--delay", "60", "1"],
                        shell=False,
                        check=False,
                        timeout=4.0,
                    )
                    # Only press Return if double-click did not already open
                    # broken.c;
                    # sending Return after broken.c receives focus would insert
                    # a newline and shift line 5 -> 6!
                    try:
                        wait_for(
                            lambda: find_first(session.frame, role="page tab", name_regex=r"broken\.c", max_depth=10)
                            is not None,
                            timeout=3.0,
                            interval=0.1,
                            description="broken.c tab opened by double-click",
                        )
                    except TimeoutError:
                        subprocess.run([xdotool, "key", "Return"], shell=False, check=False, timeout=4.0)
                else:
                    invoke_action(diag_cell)

                broken_tab = wait_for(
                    lambda: find_first(session.frame, role="page tab", name_regex=r"broken\.c", max_depth=10),
                    timeout=8.0,
                    interval=0.15,
                    description="editor opened sub/broken.c tab after activating recursive make diagnostic",
                )
                self.assertNotIn(
                    "*",
                    _safe_node_name(broken_tab),
                    f"broken.c tab should be unmodified after diagnostic jump, got: {_safe_node_name(broken_tab)!r}",
                )

                # Verify exact jump line (5) by toggling a line breakpoint
                # (Alt+B) at the landed cursor position
                # and confirming 'broken.c:5' registers in the Breakpoints dock.
                if xdotool:
                    time.sleep(0.25)
                    subprocess.run([xdotool, "key", "alt+b"], shell=False, check=False, timeout=4.0)
                    bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=4)
                    bp_tree = (
                        find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
                        if bp_panel is not None
                        else None
                    )
                    self.assertIsNotNone(bp_tree, "Breakpoints list tree not found for exact-line verification")
                    wait_for(
                        lambda: any(
                            f"broken.c:{BROKEN_SUB_C_ERROR_LINE}" in txt
                            for txt in _collect_container_item_texts(bp_tree)
                        ),
                        timeout=5.0,
                        interval=0.15,
                        description=f"editor cursor jumped to exact line {BROKEN_SUB_C_ERROR_LINE} in broken.c",
                    )
                self.assertTrue(proj["broken_c"].is_file())
                _assert_frame_responsive(session.frame)

        self._rows.append(
            {
                "check": "trusted_make_introspect_build_jump",
                "details": f"make -rRp -n + make -w Entering directory -> jumped to sub/broken.c:{BROKEN_SUB_C_ERROR_LINE} + [make_autotools] saved",
                "status": "PASS",
            }
        )

    def test_03_autotools_detection_and_settings_persistence(self) -> None:
        """Verify Autotools project detection, Autotools tab controls, and
        configure_args persistence.
        """
        with tempfile.TemporaryDirectory(prefix="gl_autotools_det_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws_auto"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            write_autotools_project(ws_dir)
            write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=16.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                _assert_frame_responsive(session.frame)
                dlg = _open_make_autotools_dialog(session)
                try:
                    labels = _collect_dialog_labels(dlg, showing_only=True)
                    self.assertTrue(
                        any("Make and Autotools project mode" in lbl for lbl in labels),
                        f"Expected showing mode badge label, got: {labels}",
                    )
                    self.assertTrue(
                        any(
                            "Root:" in lbl
                            and str(ws_dir.resolve()) in lbl
                            and str((ws_dir / "build").resolve()) in lbl
                            for lbl in labels
                        ),
                        f"Expected detected Autotools VPATH root/build label, got: {labels}",
                    )
                    self.assertFalse(
                        any("untrusted" in lbl.lower() for lbl in labels),
                        f"Untrusted banner should be hidden for trusted Autotools workspace, got: {labels}",
                    )
                    auto_tab = find_first(dlg, role="page tab", name="Autotools", max_depth=10)
                    self.assertIsNotNone(auto_tab, "Autotools tab missing in MakeAutotoolsDialog")
                    invoke_action(auto_tab)
                    time.sleep(0.2)

                    reconf_btn = find_first(dlg, role="button", name="Run autoreconf install", max_depth=10)
                    help_btn = find_first(dlg, role="button", name="Load configure help options", max_depth=10)
                    cfg_btn = find_first(dlg, role="button", name="Run ./configure in selected build directory", max_depth=10)
                    show_cfg_btn = find_first(dlg, role="button", name="Show config.status recorded configure flags", max_depth=10)
                    recheck_btn = find_first(dlg, role="button", name="Run config.status recheck", max_depth=10)
                    cfg_args_edit = find_first(dlg, role="text", name="Extra configure arguments", max_depth=10)
                    self.assertIsNotNone(reconf_btn)
                    self.assertIsNotNone(help_btn)
                    self.assertIsNotNone(cfg_btn)
                    self.assertIsNotNone(show_cfg_btn)
                    self.assertIsNotNone(recheck_btn)
                    self.assertIsNotNone(cfg_args_edit)
                    self.assertTrue(is_enabled(reconf_btn), "Run autoreconf must be enabled on trusted Autotools workspace")
                    self.assertTrue(is_enabled(help_btn), "Load configure help must be enabled on trusted Autotools workspace")
                    self.assertTrue(is_enabled(cfg_btn), "Configure must be enabled on trusted Autotools workspace")
                    self.assertFalse(is_enabled(show_cfg_btn), "Show config.status must be disabled while Autotools is unconfigured")
                    self.assertFalse(is_enabled(recheck_btn), "config.status recheck must be disabled while Autotools is unconfigured")

                    set_text(cfg_args_edit, "--prefix=/tmp/gl_e2e_prefix")
                    save_btn = find_first(dlg, role="button", name="Save", max_depth=10)
                    self.assertIsNotNone(save_btn)
                    invoke_action(save_btn)
                    wait_for(
                        lambda: verify_make_settings_persisted(
                            ws_dir, expected={"configure_args": "--prefix=/tmp/gl_e2e_prefix"}
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="[make_autotools] configure_args persisted in .gridlock/settings.toml",
                    )
                finally:
                    _close_make_autotools_dialog(session, dlg)
                _assert_frame_responsive(session.frame)

        self._rows.append(
            {
                "check": "autotools_detection_and_settings",
                "details": "Mode: Autotools (Unconfigured) + configure_args saved to .gridlock/settings.toml",
                "status": "PASS",
            }
        )

    def test_04_autotools_autoreconf_and_configure_or_skip(self) -> None:
        """Run autoreconf --install + ./configure on a disposable Autotools
        project (skip gracefully if tools missing).
        """
        tools = detect_optional_make_tools()
        missing = [t for t in ("autoconf", "automake", "autoreconf") if not tools[t]]
        if missing:
            msg = f"Missing optional Autotools tool(s) on PATH: {', '.join(missing)}"
            self._rows.append({"check": "autotools_autoreconf_configure", "details": msg, "status": "SKIP"})
            self.skipTest(msg)

        with tempfile.TemporaryDirectory(prefix="gl_autotools_live_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws_auto"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            write_autotools_project(ws_dir)
            write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                dlg = _open_make_autotools_dialog(session)
                try:
                    auto_tab = find_first(dlg, role="page tab", name="Autotools", max_depth=10)
                    self.assertIsNotNone(auto_tab)
                    invoke_action(auto_tab)
                    time.sleep(0.2)

                    reconf_btn = find_first(dlg, role="button", name="Run autoreconf install", max_depth=10)
                    self.assertIsNotNone(reconf_btn)
                    invoke_action(reconf_btn)
                    wait_for(
                        lambda: (ws_dir / "configure").is_file(),
                        timeout=25.0,
                        interval=0.25,
                        description="autoreconf --install generated configure script",
                    )

                    cfg_btn = find_first(dlg, role="button", name="Run ./configure in selected build directory", max_depth=10)
                    self.assertIsNotNone(cfg_btn)
                    invoke_action(cfg_btn)
                    wait_for(
                        lambda: (ws_dir / "build" / "config.status").is_file() or (ws_dir / "config.status").is_file(),
                        timeout=30.0,
                        interval=0.25,
                        description="./configure generated config.status and Makefile",
                    )
                finally:
                    _close_make_autotools_dialog(session, dlg)
                _assert_frame_responsive(session.frame)

        self._rows.append(
            {
                "check": "autotools_autoreconf_configure",
                "details": "autoreconf --install + ./configure generated configure & config.status",
                "status": "PASS",
            }
        )

    def test_05_compile_commands_bear_or_compiledb_or_skip(self) -> None:
        """Generate compile_commands.json via bear or compiledb (skip gracefully
        if both are absent).
        """
        tools = detect_optional_make_tools()
        if not tools["bear"] and not tools["compiledb"]:
            msg = "Neither 'bear' nor 'compiledb' is installed on PATH"
            self._rows.append({"check": "compile_commands_bear_compiledb", "details": msg, "status": "SKIP"})
            self.skipTest(msg)

        with tempfile.TemporaryDirectory(prefix="gl_make_cdb_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws_cdb"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            write_plain_make_project(ws_dir, root / "unused.sentinel", include_shell_canary=False)
            # Point default goal to ok_app so compile_commands.json captures a
            # clean C compile command.
            atomic_write_text(
                ws_dir / ".gridlock" / "settings.toml",
                '[make_autotools]\nactive_goal = "ok_app"\nbuild_directory = "."\n',
            )
            write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=18.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                dlg = _open_make_autotools_dialog(session)
                try:
                    cdb_btn = find_first(dlg, role="button", name="Generate compile_commands.json for clangd", max_depth=10)
                    self.assertIsNotNone(cdb_btn)
                    self.assertTrue(is_enabled(cdb_btn))
                    invoke_action(cdb_btn)
                    cdb_path = ws_dir / "compile_commands.json"
                    wait_for(
                        lambda: cdb_path.is_file() and "main.c" in cdb_path.read_text(encoding="utf-8"),
                        timeout=25.0,
                        interval=0.25,
                        description="compile_commands.json generated with main.c entry",
                    )
                finally:
                    _close_make_autotools_dialog(session, dlg)
                _assert_frame_responsive(session.frame)

        self._rows.append(
            {
                "check": "compile_commands_bear_compiledb",
                "details": "generated compile_commands.json containing main.c",
                "status": "PASS",
            }
        )


if __name__ == "__main__":
    unittest.main()
