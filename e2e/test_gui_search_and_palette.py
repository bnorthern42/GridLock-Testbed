"""Live pyatspi GUI tests for GridLock Find in Files and Command Palette."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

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
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.test_gui_tabs_and_views import select_bottom_tab  # noqa: E402

DESTRUCTIVE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("exit", "exits application"),
    ("restart", "restarts application"),
    ("hot-reload", "reloads runtime"),
    ("clean", "destructive clean operation"),
    ("rebuild", "long/destructive rebuild operation"),
    ("reconfigure", "mutates build directory"),
    ("revert all", "destructive revert operation"),
    ("push", "remote git push"),
    ("pull", "remote git pull"),
    ("fetch", "network git fetch"),
    ("delete", "destructive delete operation"),
    ("remove", "destructive remove operation"),
    ("clear recent", "clears recent sessions"),
    ("stash", "mutates git working tree"),
    ("garbage collection", "mutates git objects"),
    ("init git", "mutates git repository"),
    ("init repository", "mutates git repository"),
    ("clone ", "network/filesystem clone"),
    ("save", "writes files to disk"),
    ("format", "mutates source files"),
    ("cut", "mutates editor buffer"),
    ("paste", "mutates editor buffer"),
    ("undo", "mutates editor buffer"),
    ("redo", "mutates editor buffer"),
    ("toggle comment", "mutates editor buffer"),
    ("reset", "resets layout/toolbars"),
    ("documentation (", "opens external web browser"),
    ("enable localhost mcp", "starts network server"),
    ("recent sessions:", "switches workspace"),
    ("open workspace", "opens native portal file dialog"),
    ("open source file", "opens native portal file dialog"),
    ("load session", "opens native portal file dialog"),
    ("open caliper", "opens native portal file dialog"),
    ("export sanitized", "opens native portal file dialog"),
    ("refactor:", "mutates source files"),
    ("generate:", "mutates source files"),
    ("replace in files", "mutates workspace files"),
    ("run target", "launches debug session"),
    ("run without debugger", "launches target process"),
    ("run tests", "launches test process"),
    ("build target", "launches build process"),
    ("bisect", "mutates git state"),
)

# Visible non-modal menu actions; note Tools -> UI Control Showcase is hidden in MainWindow
# (setVisible(false)) and is verified via Command Palette Return execution below.
SAFE_NONMODAL_MENU_PATHS: tuple[tuple[str, str, str, str], ...] = (
    ("View", "Command Palette...", "dialog", "Search Everywhere"),
    ("View", "Git Panel", "bottom_tab", "Git"),
    ("Tools", "Programmer's Calculator...", "dialog", "Programmer's Calculator"),
    ("Tools", "Struct Layout & Cache-Line Inspector...", "dialog", "Struct & Cache-Line Layout Inspector"),
)

# Curated safe palette commands executed via Return with concrete, observable UI side effects.
CURATED_PALETTE_EXECUTIONS: tuple[tuple[str, str, str], ...] = (
    ("View: Git Panel", "bottom_tab", "Git"),
    ("View: Memory View", "bottom_tab", "Memory View"),
    ("View: Breakpoints", "dock_toggle", "Breakpoints"),
    ("View: Switch to Binary Perspective", "perspective", "BINARY"),
    ("View: Switch to Source Perspective", "perspective", "SOURCE"),
    ("View: Switch to Debug Perspective", "perspective", "DEBUG"),
    ("Tools: Programmer's Calculator...", "dialog", "Programmer's Calculator"),
    ("Tools: UI Control Showcase", "dialog", "UI Control Showcase"),
)


TMP_SAFE_PALETTE_PREFIXES: tuple[str, ...] = (
    "edit: replace in files",
    "file: save",
    "view: reset default window layout",
    "edit: toggle comment",
)


def classify_tmp_safe_palette_command(name: str) -> bool:
    """Return True for destructive-in-real-repo commands that are safe inside an isolated /tmp workspace."""
    low = str(name or "").strip().lower()
    if not low:
        return False
    for forbidden in ("exit", "restart", "hot-reload", "push", "pull", "fetch", "clone ", "delete"):
        if forbidden in low:
            return False
    return any(low.startswith(pref) for pref in TMP_SAFE_PALETTE_PREFIXES)


def verify_workspace_replacement(files: Sequence[str | Path], old_token: str, new_token: str) -> None:
    """Assert every file contains new_token and zero occurrences of old_token after Replace in Files."""
    for f in files:
        p = Path(f)
        content = p.read_text(encoding="utf-8", errors="replace")
        if old_token in content:
            raise AssertionError(f"Expected '{old_token}' replaced in {p.name}, still present")
        if new_token not in content:
            raise AssertionError(f"Expected '{new_token}' written into {p.name}, not found")


def classify_palette_command(name: str) -> tuple[bool, str]:
    """Return (is_safe, skip_reason) for a Command Palette entry."""
    lowered = name.strip().lower()
    if not lowered:
        return False, "empty command name"
    for needle, reason in DESTRUCTIVE_PATTERNS:
        if needle in lowered:
            return False, reason
    return True, ""


def verify_search_results(container: Any, *, expect_matches: bool = True) -> list[str]:
    """Verify a Find in Files results tree/list has matches (or is empty when expect_matches=False)."""
    if container is None:
        raise AssertionError("Search results container is None")
    nodes = find_all(container, role="table cell", max_depth=4)
    if not nodes:
        nodes = find_all(container, role="list item", max_depth=4)
    hits = [_safe_node_name(n).strip() for n in nodes if _safe_node_name(n).strip()]

    if expect_matches and not hits:
        raise AssertionError("Expected non-zero search results, but results container is empty")
    if not expect_matches and hits:
        raise AssertionError(f"Expected zero search results, but found {len(hits)} entries (sample: {hits[:5]})")
    return hits


def filter_palette_items(items: list[str], query: str) -> list[str]:
    """Case-insensitive substring filter over Command Palette command labels."""
    q = query.strip().lower()
    if not q:
        return list(items)
    return [item for item in items if q in item.lower()]


def read_node_text(node: Any) -> str:
    """Read current text contents of an AT-SPI2 text node via queryText()."""
    if node is None:
        return ""
    try:
        ti = node.queryText()
        count = int(ti.characterCount)
        if count <= 0:
            return ""
        return str(ti.getText(0, count) or "")
    except Exception:
        return ""


def submit_find_in_files_query(
    query_edit: Any,
    find_btn: Any,
    query: str,
    *,
    timeout: float = 3.0,
    interval: float = 0.05,
) -> str:
    """Commit query into Find in Files input, confirm via queryText(), then press Find."""
    wait_for(
        lambda: "showing" in get_state_names(query_edit)
        and "showing" in get_state_names(find_btn)
        and is_enabled(find_btn),
        timeout=timeout,
        interval=interval,
        description="Find in Files input and Find button showing and enabled",
    )

    def _commit_text() -> bool:
        if read_node_text(query_edit) == query:
            return True
        set_text(query_edit, query)
        return read_node_text(query_edit) == query

    wait_for(
        _commit_text,
        timeout=timeout,
        interval=interval,
        description=f"Find in Files query committed ({query!r})",
    )
    committed = read_node_text(query_edit)
    invoke_action(find_btn, "Press")
    return committed


def _find_in_files_container(frame: Any) -> dict[str, Any]:
    # Ensure Find in Files tab is genuinely selected (retries across Qt6 QTabBar category/scroll switches)
    select_bottom_tab(frame, "Find in Files", timeout=5.0, interval=0.05, press_interval=0.25)

    def _locate_showing_controls() -> dict[str, Any] | None:
        find_btn = find_first(frame, role="button", name="Find", max_depth=8)
        if find_btn is None or "showing" not in get_state_names(find_btn):
            return None
        root = getattr(find_btn, "parent", None)
        while root is not None and find_first(root, role="tree", max_depth=4) is None:
            root = getattr(root, "parent", None)
        if root is None:
            return None
        texts = find_all(root, role="text", max_depth=4)
        tree = find_first(root, role="tree", max_depth=4)
        if not texts or tree is None:
            return None
        query_edit = texts[0]
        if "showing" not in get_state_names(query_edit) or "showing" not in get_state_names(tree):
            return None
        return {
            "root": root,
            "query_edit": query_edit,
            "find_btn": find_btn,
            "match_case": find_first(root, role="check box", name="Match Case", max_depth=4),
            "whole_word": find_first(root, role="check box", name="Match Whole Word", max_depth=4),
            "regex": find_first(root, role="check box", name="Use Regular Expression", max_depth=4),
            "tree": tree,
        }

    return wait_for(
        _locate_showing_controls,
        timeout=5.0,
        interval=0.1,
        description="Find in Files visible controls (query_edit, Find button, results tree)",
    )


DIALOG_ROLES: tuple[str, ...] = ("dialog", "alert", "frame", "window")


def _dismiss_extra_dialogs(app_node: Any, main_frame: Any) -> int:
    """Close any open secondary dialogs cleanly using Close/Cancel/OK/ESC buttons."""
    closed = 0
    for child in list(_safe_children(app_node)):
        if child == main_frame:
            continue
        role = _safe_node_role(child).lower()
        name = _safe_node_name(child)
        if role not in DIALOG_ROLES or not name:
            continue
        dismissed = False
        for btn_name in ("Cancel", "Close", "ESC", "OK"):
            btn = find_first(child, role="button", name=btn_name, max_depth=8)
            if btn is not None and is_enabled(btn):
                try:
                    invoke_action(btn)
                    dismissed = True
                    closed += 1
                    break
                except Exception:
                    pass
        if not dismissed:
            close_btn = find_first(child, role="button", name_regex=r"^(Close|Cancel|OK|ESC)$", max_depth=8)
            if close_btn is not None and is_enabled(close_btn):
                try:
                    invoke_action(close_btn)
                    closed += 1
                except Exception:
                    pass
    return closed


def _find_showing_secondary_dialog(
    app_node: Any,
    main_frame: Any,
    title_substr: str,
) -> Any | None:
    """Find a visible secondary window/dialog whose accessible title contains title_substr."""
    needle = title_substr.strip().lower()
    for child in list(_safe_children(app_node)):
        if child == main_frame:
            continue
        role = _safe_node_role(child).lower()
        name = _safe_node_name(child).strip()
        if role not in DIALOG_ROLES or not name:
            continue
        if needle in name.lower() and "showing" in get_state_names(child):
            return child
    return None


def _is_bottom_tab_selected(frame: Any, tab_name: str) -> bool:
    """Return True when the bottom tab matching tab_name is selected."""
    target = " ".join(tab_name.split()).lower()
    tab_lists = [
        tl
        for tl in find_all(frame, role="page tab list", max_depth=6)
        if find_all(tl, role="page tab", max_depth=2)
    ]
    if not tab_lists:
        return False
    tab_lists.sort(key=lambda tl: len(find_all(tl, role="page tab", max_depth=2)), reverse=True)
    tl = tab_lists[0]
    if " ".join(_safe_node_name(tl).split()).lower() == target:
        return True
    for tab in find_all(tl, role="page tab", max_depth=2):
        if " ".join(_safe_node_name(tab).split()).lower() == target:
            if "selected" in get_state_names(tab):
                return True
    return False


def _dismiss_dialog_node(app_node: Any, main_frame: Any, dlg: Any, title_substr: str, *, timeout: float = 5.0) -> None:
    """Close a specific secondary dialog cleanly and assert it disappears."""
    clicked = False
    for btn_name in ("Cancel", "Close", "ESC", "OK"):
        btn = find_first(dlg, role="button", name=btn_name, max_depth=8)
        if btn is not None and is_enabled(btn):
            invoke_action(btn)
            clicked = True
            break
    if not clicked:
        close_btn = find_first(dlg, role="button", name_regex=r"^(Close|Cancel|OK|ESC)$", max_depth=8)
        if close_btn is not None and is_enabled(close_btn):
            invoke_action(close_btn)
            clicked = True
    if not clicked and os.environ.get("DISPLAY") and shutil.which("xdotool"):
        xdo = shutil.which("xdotool")
        assert xdo is not None
        subprocess.run([xdo, "key", "Escape"], capture_output=True, text=True, shell=False, timeout=5, check=False)
    wait_for(
        lambda: _find_showing_secondary_dialog(app_node, main_frame, title_substr) is None,
        timeout=timeout,
        interval=0.08,
        description=f"dialog '{title_substr}' dismissed",
    )


def _activate_search_everywhere_window(pid: int | None, filter_edit: Any) -> None:
    """Focus Search Everywhere dialog and its input box so Return/Escape keys route reliably."""
    xdo = shutil.which("xdotool")
    if xdo and os.environ.get("DISPLAY") and pid:
        wproc = subprocess.run(
            [xdo, "search", "--onlyvisible", "--pid", str(pid)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=4.0,
            check=False,
        )
        wids = [w.strip() for w in (wproc.stdout or "").splitlines() if w.strip().isdigit()]
        target_wid: str | None = None
        for wid in wids:
            wn = subprocess.run(
                [xdo, "getwindowname", wid],
                capture_output=True,
                text=True,
                shell=False,
                timeout=3.0,
                check=False,
            )
            if "search everywhere" in (wn.stdout or "").lower():
                target_wid = wid
                break
        if target_wid is None and wids:
            target_wid = wids[-1]
        if target_wid:
            subprocess.run(
                [xdo, "windowactivate", "--sync", target_wid],
                capture_output=True,
                text=True,
                shell=False,
                timeout=4.0,
                check=False,
            )
            time.sleep(0.06)
    try:
        filter_edit.queryComponent().grabFocus()
    except Exception:
        pass
    time.sleep(0.06)


def _trigger_and_dismiss_menu_action(
    app_node: Any,
    main_frame: Any,
    action_item: Any,
    *,
    expect_kind: str,
    expect_target: str,
    timeout: float = 5.0,
) -> bool:
    """Invoke a menu action, strictly assert the expected window/panel opened, and dismiss dialogs."""
    if action_item is None:
        raise AssertionError(f"Menu action item for {expect_kind}='{expect_target}' is missing (None)")

    if expect_kind == "bottom_tab" and _is_bottom_tab_selected(main_frame, expect_target):
        # Switch away first so the menu action must genuinely activate expect_target.
        fallback_tab = "Build" if expect_target.strip().lower() != "build" else "Find in Files"
        select_bottom_tab(main_frame, fallback_tab, timeout=4.0, interval=0.05, press_interval=0.2)

    invoke_action(action_item)

    if expect_kind == "dialog":
        dlg = wait_for(
            lambda: _find_showing_secondary_dialog(app_node, main_frame, expect_target),
            timeout=timeout,
            interval=0.08,
            description=f"dialog '{expect_target}' opened by menu action",
        )
        _dismiss_dialog_node(app_node, main_frame, dlg, expect_target, timeout=timeout)
        return True

    if expect_kind == "bottom_tab":
        wait_for(
            lambda: _is_bottom_tab_selected(main_frame, expect_target),
            timeout=timeout,
            interval=0.08,
            description=f"bottom tab '{expect_target}' opened by menu action",
        )
        return True

    if expect_kind == "dock":
        wait_for(
            lambda: (
                (p := find_first(main_frame, role="panel", name=expect_target, max_depth=4)) is not None
                and "showing" in get_state_names(p)
            ),
            timeout=timeout,
            interval=0.08,
            description=f"dock '{expect_target}' showing after menu action",
        )
        return True

    raise AssertionError(f"Unsupported expect_kind: {expect_kind!r}")


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiSearchAndPaletteLive(unittest.TestCase):
    """Live AT-SPI2 tests for Find in Files search and Command Palette coverage."""

    session: GridLockSession
    _cfg_tmp: tempfile.TemporaryDirectory[str]
    _prev_qpa: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._cfg_tmp = tempfile.TemporaryDirectory(prefix="gridlock-search-cfg-")
        cls.session = GridLockSession(
            gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
            workspace=REPO_ROOT,
            extra_args=["--config-dir", cls._cfg_tmp.name],
            timeout=15.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        )
        try:
            cls.session.__enter__()
        except Exception:
            cls._cfg_tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            if hasattr(cls, "session"):
                cls.session.__exit__(None, None, None)
        finally:
            if hasattr(cls, "_cfg_tmp"):
                cls._cfg_tmp.cleanup()
            if cls._prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa

    def test_01_find_in_files_literal_regex_and_no_match(self) -> None:
        fif = _find_in_files_container(self.session.frame)
        query_edit = fif["query_edit"]
        find_btn = fif["find_btn"]
        regex_chk = fif["regex"]
        tree = fif["tree"]

        self.assertIsNotNone(fif["match_case"])
        self.assertIsNotNone(fif["whole_word"])
        self.assertIsNotNone(regex_chk)

        # Ensure search filter toggles start unchecked so literal query is deterministic
        for opt_label, opt_chk in (
            ("Match Case", fif["match_case"]),
            ("Match Whole Word", fif["whole_word"]),
            ("Use Regular Expression", regex_chk),
        ):
            if is_checked(opt_chk):
                invoke_action(opt_chk, "Press")
                wait_for(
                    lambda c=opt_chk: not is_checked(c),
                    timeout=2.0,
                    interval=0.05,
                    description=f"Find in Files '{opt_label}' unchecked",
                )

        # 1. Literal query: MPI_Init
        committed = submit_find_in_files_query(query_edit, find_btn, "MPI_Init")
        self.assertEqual(committed, "MPI_Init")
        literal_hits = wait_for(
            lambda: verify_search_results(tree, expect_matches=True),
            timeout=10.0,
            interval=0.15,
            description="Find in Files literal MPI_Init matches",
        )
        self.assertTrue(
            any("MPI_Init" in h or "mpi_halo" in h for h in literal_hits),
            f"Expected MPI_Init match in Find in Files results (sample: {literal_hits[:6]})",
        )

        # 2. Regex query: int\s+main
        invoke_action(regex_chk, "Press")
        wait_for(lambda: is_checked(regex_chk), timeout=2.0, interval=0.05, description="Regex toggle checked")
        try:
            committed_re = submit_find_in_files_query(query_edit, find_btn, r"int\s+main")
            self.assertEqual(committed_re, r"int\s+main")
            regex_hits = wait_for(
                lambda: verify_search_results(tree, expect_matches=True),
                timeout=10.0,
                interval=0.15,
                description="Find in Files regex int\\s+main matches",
            )
            self.assertGreater(len(regex_hits), 0)
        finally:
            if is_checked(regex_chk):
                invoke_action(regex_chk, "Press")
                wait_for(
                    lambda: not is_checked(regex_chk),
                    timeout=2.0,
                    interval=0.05,
                    description="Regex toggle restored",
                )

        # 3. No-match query (constructed dynamically so this test file never self-matches)
        no_match_query = "__gl_absent_" + f"{os.getpid()}_" + "z9x8y7__"
        submit_find_in_files_query(query_edit, find_btn, no_match_query)
        wait_for(
            lambda: len(find_all(tree, role="table cell", max_depth=4)) == 0,
            timeout=8.0,
            interval=0.15,
            description="Find in Files zero matches",
        )
        verify_search_results(tree, expect_matches=False)

        # 4. Clear query
        set_text(query_edit, "")

    def test_02_command_palette_capture_filter_and_exercise_safe_commands(self) -> None:
        mb = find_first(self.session.frame, role="menu bar", max_depth=3)
        self.assertIsNotNone(mb)
        view_menu = find_first(mb, role="menu item", name="View", max_depth=2)
        cp_item = find_first(view_menu, role="menu item", name="Command Palette...", max_depth=4)
        self.assertIsNotNone(cp_item)

        invoke_action(cp_item)
        dlg = wait_for(
            lambda: next(
                (
                    w
                    for w in _safe_children(self.session.app)
                    if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Search Everywhere"
                ),
                None,
            ),
            timeout=5.0,
            interval=0.1,
            description="Command Palette (Search Everywhere) dialog",
        )

        filter_edit = next(
            (t for t in find_all(dlg, role="text", max_depth=6) if len(_safe_children(t)) <= 1),
            None,
        )
        palette_list = find_first(dlg, role="list", max_depth=6)
        esc_btn = find_first(dlg, role="button", name="ESC", max_depth=6)
        self.assertIsNotNone(filter_edit)
        self.assertIsNotNone(palette_list)
        self.assertIsNotNone(esc_btn)

        raw_items = find_all(palette_list, role="list item", max_depth=2)
        all_names = sorted(_safe_node_name(it) for it in raw_items if _safe_node_name(it))
        self.assertGreaterEqual(len(all_names), 50, f"Expected >= 50 palette commands, found {len(all_names)}")

        # Filter by 'Breakpoint' and verify narrowing
        expected_sub = filter_palette_items(all_names, "Breakpoint")
        self.assertGreater(len(expected_sub), 0)
        set_text(filter_edit, "Breakpoint")
        narrowed = wait_for(
            lambda: (
                names
                if 0 < len(names := [_safe_node_name(i) for i in find_all(palette_list, role="list item", max_depth=2)]) < len(all_names)
                else None
            ),
            timeout=4.0,
            interval=0.1,
            description="Command Palette filtered by Breakpoint",
        )
        self.assertIn("View: Breakpoints", narrowed)

        # Clear filter and wait for full list restoration
        set_text(filter_edit, "")
        wait_for(
            lambda: len(find_all(palette_list, role="list item", max_depth=2)) >= len(all_names),
            timeout=4.0,
            interval=0.1,
            description="Command Palette full list restored",
        )

        # Classify all discovered palette commands (safe vs destructive/skipped)
        current_items = find_all(palette_list, role="list item", max_depth=2)
        safe_palette: list[str] = []
        skipped_palette: list[tuple[str, str]] = []
        for item in current_items:
            cmd_name = _safe_node_name(item)
            is_safe, reason = classify_palette_command(cmd_name)
            if is_safe:
                safe_palette.append(cmd_name)
            else:
                skipped_palette.append((cmd_name, reason))

        self.assertGreater(len(safe_palette), 0)
        self.assertGreater(len(skipped_palette), 0)

        # Dismiss discovery pass cleanly before executing curated commands via Return
        invoke_action(esc_btn)
        wait_for(
            lambda: _find_showing_secondary_dialog(self.session.app, self.session.frame, "Search Everywhere") is None,
            timeout=4.0,
            interval=0.1,
            description="Command Palette dismissed after discovery",
        )

        # Execute curated safe palette commands (perspectives, docks, dialogs) via real Return
        # and strictly assert each command's observable UI side effect.
        xdo = shutil.which("xdotool")
        self.assertIsNotNone(xdo, "xdotool is required to execute Command Palette items via Return")
        assert xdo is not None
        self.assertTrue(
            bool(os.environ.get("DISPLAY")),
            "DISPLAY is required to execute Command Palette items via Return",
        )

        tb = find_first(self.session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
        self.assertIsNotNone(tb, "Main Toolbar not found")

        def _open_palette_and_execute(cmd_name: str) -> None:
            invoke_action(cp_item)
            pdlg = wait_for(
                lambda: _find_showing_secondary_dialog(self.session.app, self.session.frame, "Search Everywhere"),
                timeout=5.0,
                interval=0.08,
                description=f"Command Palette opened for '{cmd_name}'",
            )
            fedit = next(
                (t for t in find_all(pdlg, role="text", max_depth=6) if len(_safe_children(t)) <= 1),
                None,
            )
            plist = find_first(pdlg, role="list", max_depth=6)
            self.assertIsNotNone(fedit, f"Palette filter input missing for '{cmd_name}'")
            self.assertIsNotNone(plist, f"Palette list missing for '{cmd_name}'")
            set_text(fedit, cmd_name)
            match_idx = wait_for(
                lambda: next(
                    (
                        i
                        for i, it in enumerate(find_all(plist, role="list item", max_depth=2))
                        if _safe_node_name(it).strip().lower() == cmd_name.strip().lower()
                    ),
                    None,
                ),
                timeout=5.0,
                interval=0.08,
                description=f"Command Palette exact match for '{cmd_name}'",
            )
            plist.querySelection().selectChild(match_idx)
            _activate_search_everywhere_window(self.session.pid, fedit)
            subprocess.run([xdo, "key", "Return"], capture_output=True, text=True, shell=False, timeout=5, check=False)
            wait_for(
                lambda: _find_showing_secondary_dialog(self.session.app, self.session.frame, "Search Everywhere")
                is None,
                timeout=5.0,
                interval=0.08,
                description=f"Command Palette closed after Return on '{cmd_name}'",
            )

        executed_palette: list[str] = []
        for cmd_name, effect_kind, effect_target in CURATED_PALETTE_EXECUTIONS:
            is_safe, reason = classify_palette_command(cmd_name)
            self.assertTrue(is_safe, f"Curated palette command '{cmd_name}' unexpectedly classified unsafe: {reason}")

            if effect_kind == "bottom_tab" and _is_bottom_tab_selected(self.session.frame, effect_target):
                other_tab = "Build" if effect_target.strip().lower() != "build" else "Find in Files"
                select_bottom_tab(self.session.frame, other_tab, timeout=4.0, interval=0.05, press_interval=0.2)

            before_dock_showing = False
            if effect_kind == "dock_toggle":
                bp_before = find_first(self.session.frame, role="panel", name=effect_target, max_depth=4)
                before_dock_showing = bool(bp_before is not None and "showing" in get_state_names(bp_before))

            _open_palette_and_execute(cmd_name)

            if effect_kind == "perspective":
                mode_btn = find_first(tb, role="check box", name=effect_target, max_depth=2)
                self.assertIsNotNone(mode_btn, f"Toolbar perspective checkbox '{effect_target}' not found")
                wait_for(
                    lambda b=mode_btn: is_checked(b),
                    timeout=5.0,
                    interval=0.08,
                    description=f"Perspective '{effect_target}' checked after palette Return '{cmd_name}'",
                )
            elif effect_kind == "bottom_tab":
                wait_for(
                    lambda t=effect_target: _is_bottom_tab_selected(self.session.frame, t),
                    timeout=5.0,
                    interval=0.08,
                    description=f"Bottom tab '{effect_target}' selected after palette Return '{cmd_name}'",
                )
            elif effect_kind == "dock_toggle":
                want_showing = not before_dock_showing
                wait_for(
                    lambda d=effect_target, want=want_showing: (
                        bool(
                            (p := find_first(self.session.frame, role="panel", name=d, max_depth=4)) is not None
                            and "showing" in get_state_names(p)
                        )
                        == want
                    ),
                    timeout=5.0,
                    interval=0.08,
                    description=f"Dock '{effect_target}' showing={want_showing} after palette Return '{cmd_name}'",
                )
            elif effect_kind == "dialog":
                opened_dlg = wait_for(
                    lambda t=effect_target: _find_showing_secondary_dialog(self.session.app, self.session.frame, t),
                    timeout=5.0,
                    interval=0.08,
                    description=f"Dialog '{effect_target}' opened after palette Return '{cmd_name}'",
                )
                _dismiss_dialog_node(self.session.app, self.session.frame, opened_dlg, effect_target, timeout=5.0)
            else:
                self.fail(f"Unknown curated effect kind: {effect_kind!r}")

            executed_palette.append(cmd_name)

        self.assertEqual(len(executed_palette), len(CURATED_PALETTE_EXECUTIONS))

        # Exercise non-modal menu actions directly: strictly fail if any menu item is missing
        # or fails to open its expected window/panel.
        exercised_dialogs: list[str] = []
        for menu_name, item_name, expect_kind, expect_target in SAFE_NONMODAL_MENU_PATHS:
            top_menu = find_first(mb, role="menu item", name=menu_name, max_depth=2)
            self.assertIsNotNone(top_menu, f"Required top-level menu '{menu_name}' is missing")
            action_item = find_first(top_menu, role="menu item", name=item_name, max_depth=4)
            self.assertIsNotNone(
                action_item,
                f"Required menu item '{menu_name} -> {item_name}' is missing",
            )
            ok_dialog = _trigger_and_dismiss_menu_action(
                self.session.app,
                self.session.frame,
                action_item,
                expect_kind=expect_kind,
                expect_target=expect_target,
            )
            self.assertTrue(ok_dialog, f"Failed to exercise non-modal menu action '{menu_name}: {item_name}'")
            exercised_dialogs.append(f"{menu_name}: {item_name}")

        # Verify main window remains completely responsive
        toolbar = find_first(self.session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
        self.assertIsNotNone(toolbar)

        print(
            f"\n[Command Palette Coverage] discovered={len(all_names)} "
            f"safe={len(safe_palette)} "
            f"executed_via_return={len(executed_palette)} "
            f"exercised_menus={len(exercised_dialogs)} "
            f"skipped={len(skipped_palette)}",
            flush=True,
        )

    def test_03_find_filters_click_jump_replace_in_files_and_tmp_palette(self) -> None:
        """Verify Match Case, Whole Word, glob filter, click-to-jump, Replace All, and tmp-safe palette actions."""
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required for click-to-jump and non-blocking Replace All click")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.test_gui_chrome_and_menus import _find_x11_window_id

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_search_tmp_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir()
                cfg.mkdir()

                alpha_c = ws / "alpha.c"
                beta_h = ws / "beta.h"
                notes_txt = ws / "notes.txt"
                alpha_c.write_text(
                    "/* alpha */\n"
                    "int AlphaToken = 1;\n"
                    "int alphaToken = 2; /* OLD_REPLACE_ME */\n"
                    "int AlphaTokenExtra = 3;\n",
                    encoding="utf-8",
                )
                beta_h.write_text(
                    "/* header */\n"
                    "#define HDR_VAL AlphaToken /* OLD_REPLACE_ME */\n",
                    encoding="utf-8",
                )
                notes_txt.write_text(
                    "AlphaToken note with OLD_REPLACE_ME\n",
                    encoding="utf-8",
                )

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    wid = _find_x11_window_id(s.pid or 0)
                    if wid:
                        subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
                        time.sleep(0.15)

                    fif = _find_in_files_container(s.frame)
                    fif_root = fif["root"]
                    query_edit = fif["query_edit"]
                    find_btn = fif["find_btn"]
                    match_case = fif["match_case"]
                    whole_word = fif["whole_word"]
                    regex_chk = fif["regex"]
                    tree = fif["tree"]

                    # Locate Replace input (text[1]) and Include globs input (text[2]) inside Find in Files root
                    all_edits = [e for e in find_all(fif_root, role="text", max_depth=5) if "editable" in get_state_names(e)]
                    self.assertGreaterEqual(len(all_edits), 3, f"Expected query, replace, and glob inputs, got {len(all_edits)}")
                    replace_edit = all_edits[1]
                    glob_edit = all_edits[2]
                    replace_all_btn = find_first(fif_root, role="button", name="Replace All", max_depth=5)
                    self.assertIsNotNone(replace_all_btn, "Replace All button missing in Find in Files")

                    def _set_opt(chk: Any, want: bool, desc: str) -> None:
                        if is_checked(chk) != want:
                            invoke_action(chk, "Press")
                            wait_for(lambda: is_checked(chk) == want, timeout=2.0, interval=0.05, description=desc)

                    _set_opt(regex_chk, False, "regex off")

                    # 1. Match Case ON: 'AlphaToken' matches AlphaToken and excludes lowercase 'alphaToken'
                    _set_opt(match_case, True, "Match Case ON")
                    _set_opt(whole_word, False, "Whole Word OFF")
                    set_text(glob_edit, "")
                    submit_find_in_files_query(query_edit, find_btn, "AlphaToken")
                    case_hits = wait_for(
                        lambda: verify_search_results(tree, expect_matches=True),
                        timeout=8.0,
                        interval=0.15,
                        description="Match Case AlphaToken hits",
                    )
                    self.assertFalse(
                        any("alphaToken" in h for h in case_hits),
                        f"Match Case ON should exclude 'alphaToken', got: {case_hits}",
                    )

                    # 2. Match Whole Word ON: 'AlphaToken' excludes 'AlphaTokenExtra'
                    _set_opt(whole_word, True, "Whole Word ON")
                    submit_find_in_files_query(query_edit, find_btn, "AlphaToken")
                    word_hits = wait_for(
                        lambda: (
                            h
                            if (h := verify_search_results(tree, expect_matches=True))
                            and not any("AlphaTokenExtra" in x for x in h)
                            else None
                        ),
                        timeout=8.0,
                        interval=0.15,
                        description="Match Whole Word excludes AlphaTokenExtra",
                    )
                    self.assertTrue(any("AlphaToken" in h for h in word_hits))

                    # 3. Glob filter '*.c': matches ONLY alpha.c (excludes beta.h and notes.txt)
                    set_text(glob_edit, "*.c")
                    submit_find_in_files_query(query_edit, find_btn, "AlphaToken")
                    glob_hits = wait_for(
                        lambda: (
                            h
                            if (h := verify_search_results(tree, expect_matches=True))
                            and any("alpha.c" in x for x in h)
                            and not any("beta.h" in x or "notes.txt" in x for x in h)
                            else None
                        ),
                        timeout=8.0,
                        interval=0.15,
                        description="Glob filter *.c matches only alpha.c",
                    )
                    self.assertTrue(any("alpha.c" in h for h in glob_hits))

                    # 4. Click/activate a search match row in alpha.c -> verify editor opens alpha.c!
                    match_cell = next(
                        (
                            c
                            for c in find_all(tree, role="table cell", max_depth=4)
                            if "AlphaToken" in _safe_node_name(c) and "showing" in get_state_names(c)
                        ),
                        None,
                    )
                    self.assertIsNotNone(match_cell, "Showing match cell in Find in Files tree not found")
                    cbb = match_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    tbb = tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    cx = int(cbb.x + min(40, max(10, cbb.width // 3)))
                    cy = int(max(tbb.y + 32, cbb.y + cbb.height // 2))
                    subprocess.run(["xdotool", "mousemove", str(cx), str(cy), "click", "--repeat", "2", "--delay", "50", "1"], check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "key", "Return"], check=False)

                    wait_for(
                        lambda: any(
                            "alpha.c" in _safe_node_name(tab)
                            for tab in find_all(s.frame, role="page tab", max_depth=8)
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Editor opened alpha.c after clicking Find in Files match",
                    )

                    # 5. Replace in Files (Replace All) across all 3 temp workspace files
                    set_text(glob_edit, "")
                    _set_opt(match_case, False, "Match Case OFF")
                    _set_opt(whole_word, False, "Whole Word OFF")
                    set_text(replace_edit, "NEW_REPLACED_OK")
                    submit_find_in_files_query(query_edit, find_btn, "OLD_REPLACE_ME")
                    wait_for(
                        lambda: is_enabled(replace_all_btn)
                        and any("OLD_REPLACE_ME" in h for h in verify_search_results(tree, expect_matches=True))
                        and any("notes.txt" in h for h in verify_search_results(tree, expect_matches=True)),
                        timeout=8.0,
                        interval=0.15,
                        description="OLD_REPLACE_ME matches across all 3 files ready for Replace All",
                    )
                    rbb = replace_all_btn.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    subprocess.run(
                        ["xdotool", "mousemove", str(int(rbb.x + rbb.width // 2)), str(int(rbb.y + rbb.height // 2)), "click", "1"],
                        check=False,
                    )
                    confirm_dlg = wait_for(
                        lambda: next(
                            (
                                w
                                for w in _safe_children(s.app)
                                if _safe_node_role(w).lower() in ("dialog", "alert")
                                and "replace" in _safe_node_name(w).lower()
                            ),
                            None,
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Confirm Replace All dialog",
                    )
                    yes_btn = find_first(confirm_dlg, role="button", name="Yes", max_depth=6)
                    self.assertIsNotNone(yes_btn, "Yes button missing in Confirm Replace All dialog")
                    invoke_action(yes_btn, "Press")

                    wait_for(
                        lambda: all(
                            "NEW_REPLACED_OK" in p.read_text(encoding="utf-8", errors="replace")
                            and "OLD_REPLACE_ME" not in p.read_text(encoding="utf-8", errors="replace")
                            for p in (alpha_c, beta_h, notes_txt)
                        ),
                        timeout=8.0,
                        interval=0.15,
                        description="Replace All updated alpha.c, beta.h, and notes.txt on disk",
                    )
                    verify_workspace_replacement([alpha_c, beta_h, notes_txt], "OLD_REPLACE_ME", "NEW_REPLACED_OK")

                    # 6. Exercise safe-in-/tmp Command Palette actions in this isolated temp workspace
                    mb = find_first(s.frame, role="menu bar", max_depth=3)
                    view_menu = find_first(mb, role="menu item", name="View", max_depth=2)
                    cp_item = find_first(view_menu, role="menu item", name="Command Palette...", max_depth=4)
                    self.assertIsNotNone(cp_item)

                    exercised_tmp: list[str] = []
                    for cmd_query in ("Edit: Replace in Files...", "View: Reset Default Window Layout"):
                        self.assertTrue(classify_tmp_safe_palette_command(cmd_query))
                        invoke_action(cp_item)
                        dlg = wait_for(
                            lambda: next(
                                (
                                    w
                                    for w in _safe_children(s.app)
                                    if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Search Everywhere"
                                ),
                                None,
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description=f"Command Palette for {cmd_query}",
                        )
                        fedit = next((t for t in find_all(dlg, role="text", max_depth=6) if len(_safe_children(t)) <= 1), None)
                        plist = find_first(dlg, role="list", max_depth=6)
                        self.assertIsNotNone(fedit)
                        self.assertIsNotNone(plist)
                        set_text(fedit, cmd_query)
                        wait_for(
                            lambda q=cmd_query: any(
                                q.lower() in _safe_node_name(it).lower()
                                for it in find_all(plist, role="list item", max_depth=2)
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description=f"Palette narrowed to {cmd_query}",
                        )
                        fedit.queryComponent().grabFocus()
                        time.sleep(0.08)
                        subprocess.run(["xdotool", "key", "Return"], check=False)
                        time.sleep(0.25)
                        _dismiss_extra_dialogs(s.app, s.frame)
                        exercised_tmp.append(cmd_query)

                    self.assertEqual(len(exercised_tmp), 2)
                    self.assertIsNotNone(find_first(s.frame, role="tool bar", name="Main Toolbar", max_depth=3))
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa


if __name__ == "__main__":
    unittest.main()
