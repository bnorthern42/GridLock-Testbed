"""Fixtures, parsers, and live E2E cases for opening a GridLock project by
selecting its main build file (`T-066`).

Mixed into `TestGuiBuildSystemsAndWizardLive` in
`e2e/build/test_gui_build_systems_and_wizard.py`.
"""

from __future__ import annotations

import os
import re
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.build.build_wizard_helpers import (  # noqa: E402
    _assert_zero_orphan_pids,
    _invoke_menu_item,
    _wait_build_settled,
    write_cmake_project,
    write_meson_project,
)
from e2e.build.polyglot_build_fixtures import (  # noqa: E402
    write_cargo_project,
    write_provider_fixture,
    write_provider_stub_bin,
    write_zig_project,
)
from e2e.build.test_gui_make_autotools import (  # noqa: E402
    _select_build_bottom_tab,
)
from e2e.chrome.test_gui_all_dialogs import (  # noqa: E402
    _finish_helper,
    _trigger_menu_subprocess,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _snapshot_child_pids,
)
from e2e.debugger.hpc_tools_helpers import (  # noqa: E402
    _find_visible_dialogs,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _find_editor_tab,
    _find_explorer_tree,
    _find_tree_entry_node,
)
from e2e.plugins.test_gui_workspace_trust import (  # noqa: E402
    write_trust_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
)


MAIN_BUILD_FILE_SPECS: tuple[dict[str, str], ...] = (
    {
        "key": "cmake",
        "dir_name": "ws_mbf_cmake",
        "filename": "CMakeLists.txt",
        "provider": "CMake",
        "marker": "marker_cmake.c",
    },
    {
        "key": "meson",
        "dir_name": "ws_mbf_meson",
        "filename": "meson.build",
        "provider": "Meson",
        "marker": "marker_meson.c",
    },
    {
        "key": "bazel",
        "dir_name": "ws_mbf_bazel",
        "filename": "BUILD.bazel",
        "provider": "Bazel",
        "marker": "marker_bazel.c",
    },
    {
        "key": "make",
        "dir_name": "ws_mbf_make",
        "filename": "Makefile",
        "provider": "Make",
        "marker": "marker_make.c",
    },
    {
        "key": "cargo",
        "dir_name": "ws_mbf_cargo",
        "filename": "Cargo.toml",
        "provider": "Cargo",
        "marker": "marker_cargo.rs",
    },
    {
        "key": "fpm",
        "dir_name": "ws_mbf_fpm",
        "filename": "fpm.toml",
        "provider": "FPM",
        "marker": "marker_fpm.f90",
    },
    {
        "key": "zig",
        "dir_name": "ws_mbf_zig",
        "filename": "build.zig",
        "provider": "Zig",
        "marker": "marker_zig.zig",
    },
    {
        "key": "xmake",
        "dir_name": "ws_mbf_xmake",
        "filename": "xmake.lua",
        "provider": "Xmake",
        "marker": "marker_xmake.c",
    },
)

PROBE_SENTINEL_TOOLS: tuple[str, ...] = (
    "cmake",
    "meson",
    "ninja",
    "bazel",
    "bazelisk",
    "make",
    "cargo",
    "fpm",
    "zig",
    "xmake",
)

_OPENED_PROJECT_RE = re.compile(r"Opened project '([^']+)' \(([^)]+)\)")


def write_main_build_file_fixtures(base_dir: str | Path) -> list[dict[str, Any]]:
    """Generate 8 disposable temp project directories with main build files.

    Creates minimal standalone workspaces for `CMakeLists.txt`, `meson.build`,
    `BUILD.bazel`, `Makefile`, `Cargo.toml`, `fpm.toml`, `build.zig`, and
    `xmake.lua`, each with a unique root marker file so Project Explorer root
    switching is unambiguously observable. The `Makefile` fixture embeds a
    `$(shell ...)` sentinel so any accidental `make` invocation in an untrusted
    workspace is caught immediately.

    Args:
        base_dir: Parent temporary directory for the 8 workspaces.

    Returns:
        Ordered list of fixture dictionaries matching `MAIN_BUILD_FILE_SPECS`.
    """
    root = Path(base_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    fixtures: list[dict[str, Any]] = []

    for spec in MAIN_BUILD_FILE_SPECS:
        key = spec["key"]
        ws_dir = root / spec["dir_name"]
        ws_dir.mkdir(parents=True, exist_ok=True)
        marker_file = ws_dir / spec["marker"]
        entry: dict[str, Any] = {
            "key": key,
            "filename": spec["filename"],
            "provider": spec["provider"],
            "workspace": ws_dir,
            "build_file": ws_dir / spec["filename"],
            "marker_file": marker_file,
        }

        if key == "cmake":
            write_cmake_project(ws_dir)
            marker_file.write_text("int marker_cmake(void) { return 1; }\n", encoding="utf-8")
        elif key == "meson":
            write_meson_project(ws_dir)
            marker_file.write_text("int marker_meson(void) { return 2; }\n", encoding="utf-8")
        elif key == "bazel":
            write_provider_fixture(ws_dir, "bazel")
            marker_file.write_text("int marker_bazel(void) { return 3; }\n", encoding="utf-8")
        elif key == "make":
            sentinel = ws_dir / "make_untrusted_sentinel.txt"
            (ws_dir / "Makefile").write_text(
                (
                    f'PROBE := $(shell echo "MAKE_RAN" > "{sentinel}")\n'
                    "CC ?= cc\n"
                    "all: demo_make\n"
                    "demo_make: marker_make.c\n"
                    f'\techo "RECIPE_RAN" >> "{sentinel}"\n'
                    "\t$(CC) -g -O0 -o demo_make marker_make.c\n"
                ),
                encoding="utf-8",
            )
            marker_file.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            entry["make_sentinel"] = sentinel
        elif key == "cargo":
            write_cargo_project(ws_dir, pkg_name="mbf_rust_pkg")
            marker_file.write_text("pub fn marker_cargo() -> i32 { 5 }\n", encoding="utf-8")
        elif key == "fpm":
            write_provider_fixture(ws_dir, "fpm")
            marker_file.write_text("! marker_fpm\n", encoding="utf-8")
        elif key == "zig":
            write_zig_project(ws_dir, pkg_name="mbf_zig_pkg")
            marker_file.write_text("pub const marker_zig: i32 = 7;\n", encoding="utf-8")
        elif key == "xmake":
            write_provider_fixture(ws_dir, "xmake")
            marker_file.write_text("int marker_xmake(void) { return 8; }\n", encoding="utf-8")
        else:
            raise ValueError(f"Unsupported main build file key: {key!r}")

        fixtures.append(entry)
    return fixtures


def write_tool_probe_sentinel_bin(
    bin_dir: str | Path,
    sentinel_dir: str | Path,
) -> Path:
    """Create executable PATH wrappers that record any build-tool invocation.

    Used to prove that opening an untrusted project by selecting a main build
    file never executes `cmake`, `meson`, `bazel`, `make`, `cargo`, `fpm`,
    `zig`, `xmake`, or `ninja` automatically.

    Args:
        bin_dir: Directory to receive executable wrapper scripts.
        sentinel_dir: Directory where `<tool>.ran` files would be written.

    Returns:
        Resolved path to `bin_dir`.
    """
    out = Path(bin_dir).resolve()
    sdir = Path(sentinel_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    sdir.mkdir(parents=True, exist_ok=True)
    for tool in PROBE_SENTINEL_TOOLS:
        wrapper = out / tool
        wrapper.write_text(
            (
                "#!/bin/sh\n"
                f'echo "{tool} $*" >> "{sdir / (tool + ".ran")}"\n'
                "exit 0\n"
            ),
            encoding="utf-8",
        )
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return out


def verify_no_untrusted_probe_sentinels(
    sentinel_dir: str | Path,
    make_sentinel: str | Path | None = None,
) -> None:
    """Assert that zero untrusted tool-probe or Makefile sentinels were created.

    Args:
        sentinel_dir: Directory monitored by `write_tool_probe_sentinel_bin`.
        make_sentinel: Optional sentinel file embedded in the `Makefile` fixture.

    Raises:
        AssertionError: If any sentinel file exists on disk.
    """
    sdir = Path(sentinel_dir)
    if sdir.is_dir():
        fired = sorted(p.name for p in sdir.iterdir() if p.is_file())
        if fired:
            raise AssertionError(
                f"Untrusted build-file open invoked external build tool(s): {fired}"
            )
    if make_sentinel is not None and Path(make_sentinel).exists():
        raise AssertionError(
            f"Untrusted Makefile executed make and created sentinel: {make_sentinel}"
        )


def parse_opened_project_status(
    status_texts: Sequence[str],
) -> tuple[str, str] | None:
    """Parse GridLock's `Opened project '<name>' (<provider>)` status message.

    Args:
        status_texts: Strings read from the main window status bar.

    Returns:
        Tuple `(project_name, provider_display_name)` when found, else `None`.
    """
    for txt in status_texts:
        match = _OPENED_PROJECT_RE.search(txt or "")
        if match:
            return (match.group(1).strip(), match.group(2).strip())
    return None


def _read_status_bar_texts(frame: Any) -> list[str]:
    """Return non-empty strings from the main window status bar and its labels."""
    sb = find_first(frame, role="status bar", max_depth=3)
    if sb is None:
        return []
    out: list[str] = []
    own = _safe_node_name(sb).strip()
    if own:
        out.append(own)
    try:
        ti = sb.queryText()
        sb_txt = str(ti.getText(0, ti.characterCount) or "").strip()
        if sb_txt and sb_txt not in out:
            out.append(sb_txt)
    except Exception:
        # Qt status bars may expose showMessage text via name instead of Text.
        pass
    for lbl in find_all(sb, role="label", max_depth=4):
        nm = _safe_node_name(lbl).strip()
        if nm and nm not in out:
            out.append(nm)
    return out


def _find_open_build_file_menu_label(frame: Any) -> str:
    """Return the exact AT-SPI2 label of `File -> Open Project (Build File)...`."""
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
    if file_menu is None:
        raise AssertionError("File top-level menu not found")
    for candidate in ("Open Project (Build File)...", "Open Project from Build File"):
        if find_first(file_menu, role="menu item", name=candidate, max_depth=5) is not None:
            return candidate
    names = [
        _safe_node_name(it).strip()
        for it in find_all(file_menu, role="menu item", max_depth=4)
        if _safe_node_name(it).strip()
    ]
    raise AssertionError(
        f"File menu missing 'Open Project (Build File)...' action; found: {names}"
    )


def _find_file_trust_menu_label(frame: Any) -> str:
    """Read the current `File -> Project & Config -> Trust Workspace...` label."""
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
    if file_menu is None:
        raise AssertionError("File top-level menu not found")
    for it in find_all(file_menu, role="menu item", max_depth=6):
        nm = _safe_node_name(it).strip()
        if "workspace trust" in nm.lower() or "trust workspace" in nm.lower():
            return nm
    raise AssertionError("Workspace trust action not found under File menu")


def _open_project_via_build_file_dialog(
    session: GridLockSession,
    menu_label: str,
    build_file: Path,
    *,
    check_filter: bool = False,
) -> None:
    """Drive `File -> Open Project (Build File)...` to select `build_file`."""
    assert session.pid is not None
    before_dlgs = {id(d) for d in _find_visible_dialogs(session.app, session.frame)}
    helper = _trigger_menu_subprocess(session.pid, "File", menu_label)
    try:
        dlg = wait_for(
            lambda: next(
                (
                    d
                    for d in _find_visible_dialogs(session.app, session.frame)
                    if id(d) not in before_dlgs
                    and "open project" in _safe_node_name(d).lower()
                ),
                None,
            ),
            timeout=8.0,
            interval=0.1,
            description=f"Open Project (Build File) dialog opened for {build_file.name}",
        )
        if check_filter:
            combos = find_all(dlg, role="combo box", max_depth=10)
            combo_texts = [_safe_node_name(c) for c in combos]
            if not any("all supported build files" in t.lower() for t in combo_texts):
                # Some Qt QFileDialog themes place the filter text on list items.
                opt_names = [
                    _safe_node_name(it)
                    for c in combos
                    for it in find_all(c, role="list item", max_depth=4)
                ]
                if not any(
                    "all supported build files" in t.lower()
                    for t in (*combo_texts, *opt_names)
                ):
                    raise AssertionError(
                        f"Expected 'All Supported Build Files' filter in QFileDialog; got {combo_texts} / {opt_names[:6]}"
                    )

        edits = find_all(dlg, role="text", max_depth=8)
        if not edits:
            raise AssertionError("Open Project QFileDialog missing filename text input")
        fname_edit = next(
            (e for e in edits if "focused" in get_state_names(e)),
            edits[0],
        )
        set_text(fname_edit, str(build_file))
        open_btn = wait_for(
            lambda: (
                b
                if (b := find_first(dlg, role="button", name="Open", max_depth=8)) is not None
                and is_enabled(b)
                else None
            ),
            timeout=5.0,
            interval=0.05,
            description=f"Open button enabled in QFileDialog for {build_file.name}",
        )
        invoke_action(open_btn, "Press")
        wait_for(
            lambda: not any(
                "open project" in _safe_node_name(d).lower()
                for d in _find_visible_dialogs(session.app, session.frame)
            ),
            timeout=8.0,
            interval=0.1,
            description=f"Open Project dialog closed after selecting {build_file.name}",
        )
    finally:
        _finish_helper(helper)


def _assert_workspace_root_and_build_tab(
    test_case: Any,
    frame: Any,
    ws_dir: Path,
    build_file: Path,
    marker_file: Path,
) -> None:
    """Verify window title, Project Explorer root files, and build-file tab."""
    wait_for(
        lambda: ws_dir.name in _safe_node_name(frame),
        timeout=8.0,
        interval=0.1,
        description=f"Main window title updated to {ws_dir.name}",
    )
    wait_for(
        lambda: (
            (tree := _find_explorer_tree(frame)) is not None
            and _find_tree_entry_node(tree, build_file.name) is not None
            and _find_tree_entry_node(tree, marker_file.name) is not None
        ),
        timeout=8.0,
        interval=0.15,
        description=f"Project Explorer rooted at {ws_dir.name} ({build_file.name}, {marker_file.name})",
    )
    tab = wait_for(
        lambda: _find_editor_tab(frame, build_file.name),
        timeout=6.0,
        interval=0.1,
        description=f"Build file {build_file.name} opened in editor tab",
    )
    test_case.assertIsNotNone(tab)


class OpenBuildFileCasesMixin:
    """Live E2E test cases for opening projects from main build files (`T-066`)."""

    def test_07_open_project_from_main_build_files_ui_and_untrusted_guard(self) -> None:
        """T-066: Open all 8 main build files via File -> Open Project (Build File)...
        verifying parent workspace root, BuildSystemRegistry provider detection,
        and zero untrusted build/probe execution.
        """
        before_pids = _snapshot_child_pids()
        prev_path = os.environ.get("PATH", "")
        verified_pairs: list[str] = []
        try:
            with tempfile.TemporaryDirectory(prefix="gl_open_mbf_e2e_") as td:
                root = Path(td).resolve()
                cfg_dir = root / "cfg_untrusted"
                init_ws = root / "init_empty_ws"
                probe_bin = root / "probe_bin"
                sentinel_dir = root / "probe_sentinels"
                cfg_dir.mkdir()
                init_ws.mkdir()

                fixtures = write_main_build_file_fixtures(root / "projects")
                write_tool_probe_sentinel_bin(probe_bin, sentinel_dir)
                make_sentinel = next(
                    f["make_sentinel"] for f in fixtures if f["key"] == "make"
                )

                os.environ["PATH"] = f"{probe_bin}{os.pathsep}{prev_path}"
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=init_ws,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    menu_label = _find_open_build_file_menu_label(session.frame)

                    for idx, fx in enumerate(fixtures):
                        ws_dir: Path = fx["workspace"]
                        build_file: Path = fx["build_file"]
                        marker_file: Path = fx["marker_file"]
                        expected_provider: str = fx["provider"]

                        _open_project_via_build_file_dialog(
                            session,
                            menu_label,
                            build_file,
                            check_filter=(idx == 0),
                        )
                        parsed_status = wait_for(
                            lambda expected_ws=ws_dir.name, expected_prov=expected_provider: (
                                res
                                if (res := parse_opened_project_status(_read_status_bar_texts(session.frame)))
                                == (expected_ws, expected_prov)
                                else None
                            ),
                            timeout=5.0,
                            interval=0.08,
                            description=(
                                f"Status bar confirmed Opened project '{ws_dir.name}' ({expected_provider})"
                            ),
                        )
                        self.assertEqual(parsed_status, (ws_dir.name, expected_provider))
                        _assert_workspace_root_and_build_tab(
                            self,
                            session.frame,
                            ws_dir,
                            build_file,
                            marker_file,
                        )
                        verify_no_untrusted_probe_sentinels(sentinel_dir, make_sentinel)
                        self.assertFalse(
                            (ws_dir / "build").exists() or (ws_dir / "builddir").exists(),
                            f"Untrusted open of {build_file.name} must not create build directory",
                        )
                        verified_pairs.append(f"{build_file.name}->{expected_provider}")

                    # Confirm workspace remains strictly untrusted (zero auto-trust).
                    trust_lbl = _find_file_trust_menu_label(session.frame)
                    self.assertEqual(
                        trust_lbl,
                        "Trust Workspace...",
                        f"Expected untrusted workspace label 'Trust Workspace...', got {trust_lbl!r}",
                    )
                    time.sleep(0.25)
                    verify_no_untrusted_probe_sentinels(sentinel_dir, make_sentinel)
                    _assert_frame_responsive(session.frame)
        finally:
            os.environ["PATH"] = prev_path
            _assert_zero_orphan_pids(before_pids, "test_07_open_project_from_main_build_files")

        self._rows.append(
            {
                "check": "open_main_build_files_ui",
                "details": ", ".join(verified_pairs) + "; untrusted sentinels=0",
                "status": "PASS",
            }
        )

    def test_08_open_build_file_cli_and_trusted_provider_dispatch(self) -> None:
        """T-066: Verify CLI positional build-file launch preserves untrusted
        safety on `Makefile`, and trusted UI build-file open dispatches the
        exact `BuildSystemRegistry` provider on `Tools -> Build Target`.
        """
        before_pids = _snapshot_child_pids()
        prev_path = os.environ.get("PATH", "")
        try:
            with tempfile.TemporaryDirectory(prefix="gl_open_mbf_cli_") as td:
                root = Path(td).resolve()
                cfg_untrusted = root / "cfg_untrusted"
                cfg_trusted = root / "cfg_trusted"
                init_ws = root / "init_ws"
                probe_bin = root / "probe_bin"
                sentinel_dir = root / "probe_sentinels"
                cfg_untrusted.mkdir()
                cfg_trusted.mkdir()
                init_ws.mkdir()

                fixtures = write_main_build_file_fixtures(root / "projects")
                by_key: Mapping[str, dict[str, Any]] = {f["key"]: f for f in fixtures}
                make_fx = by_key["make"]
                bazel_fx = by_key["bazel"]
                xmake_fx = by_key["xmake"]
                write_tool_probe_sentinel_bin(probe_bin, sentinel_dir)

                # Part A: CLI positional path to untrusted Makefile opens its parent
                # directory without executing make or probe wrappers.
                os.environ["PATH"] = f"{probe_bin}{os.pathsep}{prev_path}"
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=init_ws,
                    target=make_fx["build_file"],
                    extra_args=["--config-dir", str(cfg_untrusted)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    _assert_workspace_root_and_build_tab(
                        self,
                        session.frame,
                        make_fx["workspace"],
                        make_fx["build_file"],
                        make_fx["marker_file"],
                    )
                    trust_lbl = _find_file_trust_menu_label(session.frame)
                    self.assertEqual(trust_lbl, "Trust Workspace...")
                    time.sleep(0.3)
                    verify_no_untrusted_probe_sentinels(
                        sentinel_dir,
                        make_fx["make_sentinel"],
                    )

                # Part B: Trusted workspaces opened via BUILD.bazel and xmake.lua
                # dispatch matching BuildSystemRegistry providers on Build Target.
                stub_bin = write_provider_stub_bin(root / "stub_bin")
                write_trust_config(
                    cfg_trusted,
                    trusted_workspaces=[bazel_fx["workspace"], xmake_fx["workspace"]],
                )
                os.environ["PATH"] = f"{stub_bin}{os.pathsep}{prev_path}"
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=init_ws,
                    extra_args=["--config-dir", str(cfg_trusted)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    menu_label = _find_open_build_file_menu_label(session.frame)
                    for fx, cmd_tok, stub_marker in (
                        (bazel_fx, "bazel", "GRIDLOCK_STUB_BAZEL"),
                        (xmake_fx, "xmake", "GRIDLOCK_STUB_XMAKE"),
                    ):
                        _open_project_via_build_file_dialog(
                            session,
                            menu_label,
                            fx["build_file"],
                        )
                        _assert_workspace_root_and_build_tab(
                            self,
                            session.frame,
                            fx["workspace"],
                            fx["build_file"],
                            fx["marker_file"],
                        )
                        _invoke_menu_item(session.frame, "Tools", "Build Target")
                        _select_build_bottom_tab(session.frame, timeout=6.0)
                        _wait_build_settled(
                            session.frame,
                            must_contain=(cmd_tok, stub_marker),
                            expect_success=True,
                            timeout=20.0,
                            description=(
                                f"BuildSystemRegistry dispatched {fx['provider']} after opening {fx['filename']}"
                            ),
                        )
        finally:
            os.environ["PATH"] = prev_path
            _assert_zero_orphan_pids(before_pids, "test_08_open_build_file_cli_and_trusted_provider_dispatch")

        self._rows.append(
            {
                "check": "open_build_file_cli_and_dispatch",
                "details": "CLI Makefile untrusted ok (sentinels=0); BUILD.bazel->bazel + xmake.lua->xmake dispatched",
                "status": "PASS",
            }
        )
