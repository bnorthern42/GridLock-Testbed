"""Helpers and SQLite docset fixture builders for Reference Manual E2E tests.

Provides disposable Zeal/Dash SQLite ``.docset`` creation and verification
helpers, Qt6::Sql binary probing, isolated ``HOME``/XDG environment setup, and
AT-SPI2 lookup helpers shared by ``e2e/profiler/docs_reference_cases.py``.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import time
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
    invoke_action,
    is_checked,
    wait_for,
)
from e2e.profiler.docs_theme_import_helpers import _is_showing  # noqa: E402
from e2e.pyatspi_smoke import _safe_children, _safe_node_name  # noqa: E402
from e2e.vcs.test_gui_git_vcs import _read_text_node  # noqa: E402


BUNDLED_REFERENCE_GUIDES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ref:c", ("c11", "translation phases")),
    ("ref:cpp", ("c++23", "raii")),
    ("ref:mpi", ("message passing interface", "mpi_comm_world")),
    ("ref:gdb", ("gdb", "gdb/mi")),
    ("ref:slurm", ("slurm workload manager", "sbatch")),
)

DEFAULT_DOCSET_SYMBOLS: tuple[tuple[str, str, str, str], ...] = (
    (
        "GridlockE2eSolverInit",
        "Function",
        "gl_e2e_solver.html",
        (
            "<!DOCTYPE html><html><head><title>GridlockE2eSolverInit</title>"
            "</head><body><h1>GridlockE2eSolverInit</h1>"
            "<p>GRIDLOCK_E2E_DOCSET_SOLVER_BODY_TOKEN_42 initializes the "
            "disposable offline stencil solver.</p></body></html>"
        ),
    ),
    (
        "GridlockE2eMeshPartition",
        "Function",
        "gl_e2e_mesh.html",
        (
            "<!DOCTYPE html><html><head><title>GridlockE2eMeshPartition</title>"
            "</head><body><h1>GridlockE2eMeshPartition</h1>"
            "<p>GRIDLOCK_E2E_DOCSET_MESH_BODY_TOKEN_99 partitions a 3D halo "
            "domain across ranks.</p></body></html>"
        ),
    ),
)


def create_disposable_sqlite_docset(
    parent_dir: str | Path,
    *,
    bundle_name: str = "GridLockE2e",
    symbols: Sequence[tuple[str, str, str, str]] = DEFAULT_DOCSET_SYMBOLS,
) -> Path:
    """Create a minimal Dash/Zeal SQLite ``.docset`` bundle on disk.

    Args:
        parent_dir: Directory where ``<bundle_name>.docset`` will be created.
        bundle_name: Base bundle name (without ``.docset`` suffix).
        symbols: Sequence of ``(symbol_name, entry_type, rel_html_path, html)``
            tuples to insert into ``searchIndex`` and write under
            ``Contents/Resources/Documents/``.

    Returns:
        Path to the created ``<bundle_name>.docset`` directory.

    Raises:
        ValueError: If ``bundle_name`` is invalid or ``symbols`` is empty.
    """
    clean_name = bundle_name.strip()
    if not clean_name or "/" in clean_name or "\\" in clean_name:
        raise ValueError(f"Invalid docset bundle_name: {bundle_name!r}")
    if not symbols:
        raise ValueError("symbols must contain at least one docset entry")

    docset_dir = Path(parent_dir).resolve() / f"{clean_name}.docset"
    contents_dir = docset_dir / "Contents"
    resources_dir = contents_dir / "Resources"
    docs_dir = resources_dir / "Documents"
    docs_dir.mkdir(parents=True, exist_ok=True)

    plist_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        "<dict>\n"
        "  <key>CFBundleIdentifier</key>\n"
        f"  <string>{clean_name.lower()}</string>\n"
        "  <key>CFBundleName</key>\n"
        f"  <string>{clean_name}</string>\n"
        "  <key>DocSetPlatformFamily</key>\n"
        f"  <string>{clean_name.lower()}</string>\n"
        "  <key>isDashDocset</key>\n"
        "  <true/>\n"
        "</dict>\n"
        "</plist>\n"
    )
    (contents_dir / "Info.plist").write_text(plist_xml, encoding="utf-8")

    db_path = resources_dir / "docSet.dsidx"
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "CREATE TABLE searchIndex("
            "id INTEGER PRIMARY KEY, name TEXT, type TEXT, path TEXT);"
        )
        conn.execute(
            "CREATE UNIQUE INDEX anchor ON searchIndex (name, type, path);"
        )
        for sym_name, sym_type, rel_path, html in symbols:
            html_file = docs_dir / rel_path
            html_file.parent.mkdir(parents=True, exist_ok=True)
            html_file.write_text(html, encoding="utf-8")
            conn.execute(
                "INSERT INTO searchIndex(name, type, path) VALUES (?, ?, ?);",
                (sym_name, sym_type, rel_path),
            )
        conn.commit()
    finally:
        conn.close()

    return docset_dir


def verify_sqlite_docset_bundle(docset_dir: str | Path) -> list[tuple[str, str, str]]:
    """Validate a Dash/Zeal ``.docset`` SQLite index and referenced HTML pages.

    Args:
        docset_dir: Path to ``*.docset`` directory.

    Returns:
        List of ``(name, type, path)`` rows from ``searchIndex``.

    Raises:
        AssertionError: If ``docSet.dsidx``, ``searchIndex``, or any referenced
            HTML file is missing or unreadable.
    """
    root = Path(docset_dir)
    db_path = root / "Contents" / "Resources" / "docSet.dsidx"
    docs_dir = root / "Contents" / "Resources" / "Documents"
    if not db_path.is_file():
        raise AssertionError(f"Missing SQLite index: {db_path}")
    if not (root / "Contents" / "Info.plist").is_file():
        raise AssertionError(f"Missing Info.plist in docset: {root}")

    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT name, type, path FROM searchIndex ORDER BY id ASC;"
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        raise AssertionError(f"Invalid searchIndex table in {db_path}: {exc}") from exc
    finally:
        conn.close()

    if not rows:
        raise AssertionError(f"searchIndex table is empty in {db_path}")

    parsed: list[tuple[str, str, str]] = []
    for name, typ, rel_path in rows:
        clean_rel = str(rel_path).split("#", 1)[0].split("?", 1)[0]
        target = docs_dir / clean_rel
        if not target.is_file():
            raise AssertionError(f"Docset HTML missing for {name!r}: {target}")
        parsed.append((str(name), str(typ), str(rel_path)))
    return parsed


def binary_supports_qt_sql(gridlock_bin: str | Path) -> bool:
    """Return True if ``gridlock_bin`` dynamically links Qt6::Sql.

    Args:
        gridlock_bin: Path to the GridLock executable.

    Returns:
        True when ``ldd`` reports ``Qt6Sql`` linkage, False otherwise.
    """
    bin_path = Path(gridlock_bin)
    if not bin_path.is_file():
        return False
    ldd = shutil.which("ldd")
    if not ldd:
        return True
    proc = subprocess.run(
        [ldd, str(bin_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
        check=False,
        timeout=10.0,
    )
    return "Qt6Sql" in proc.stdout or "libQt6Sql" in proc.stdout


def build_isolated_docset_env(
    fake_home: str | Path,
    xdg_data_home: str | Path,
    *,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build environment overrides isolating HOME and XDG paths for docset tests.

    Preserves ``XAUTHORITY`` (resolving from ``base_env`` or real home if
    present) so X11/XWayland connections succeed when ``HOME`` points to a
    temporary directory.

    Args:
        fake_home: Temporary home directory inside ``tempfile.TemporaryDirectory``.
        xdg_data_home: Temporary ``XDG_DATA_HOME`` path.
        base_env: Optional source environment mapping (defaults to ``os.environ``).

    Returns:
        Dict of environment keys to patch into ``os.environ``.
    """
    src = base_env if base_env is not None else os.environ
    home_path = Path(fake_home).resolve()
    data_path = Path(xdg_data_home).resolve()
    overrides: dict[str, str] = {
        "HOME": str(home_path),
        "XDG_DATA_HOME": str(data_path),
        "XDG_CONFIG_HOME": str(home_path / ".config"),
        "XDG_STATE_HOME": str(home_path / ".local" / "state"),
        "XDG_CACHE_HOME": str(home_path / ".cache"),
    }
    xauth = src.get("XAUTHORITY", "").strip()
    if xauth:
        overrides["XAUTHORITY"] = xauth
    else:
        real_home = src.get("HOME", "").strip()
        if real_home:
            candidate = Path(real_home) / ".Xauthority"
            if candidate.is_file():
                overrides["XAUTHORITY"] = str(candidate)
    return overrides


def open_reference_manual_pane(frame: Any) -> Any:
    """Ensure the bottom Docs category and Reference Manual tab are active.

    Args:
        frame: GridLock main frame AT-SPI2 node.

    Returns:
        AT-SPI2 container node scoping the active ReferenceManualWidget.
    """
    docs_chk = find_first(frame, role="check box", name="Docs", max_depth=8)
    if docs_chk is None:
        raise AssertionError("Bottom category strip missing 'Docs' checkbox")
    if not is_checked(docs_chk):
        invoke_action(docs_chk, "Press")
        time.sleep(0.25)

    ref_tab_list = None
    ref_tab = None
    for tl in find_all(frame, role="page tab list", max_depth=10):
        tab = find_first(tl, role="page tab", name="Reference Manual", max_depth=2)
        if tab is not None:
            ref_tab_list = tl
            ref_tab = tab
            break
    if ref_tab is None:
        raise AssertionError("Bottom tab strip missing 'Reference Manual' tab")
    try:
        invoke_action(ref_tab, "Press")
    except Exception:
        # Some Qt6 tab styles expose Click rather than Press.
        invoke_action(ref_tab)
    time.sleep(0.3)

    parent = getattr(ref_tab_list, "parent", frame) or frame
    layered = find_first(parent, role="layered pane", max_depth=2)
    scope = (
        next((ch for ch in _safe_children(layered) if _is_showing(ch)), parent)
        if layered is not None
        else parent
    )
    wait_for(
        lambda: find_first(
            scope,
            role="check box",
            name="Show offline docsets and built-in guides",
            max_depth=10,
        ),
        timeout=5.0,
        interval=0.1,
        description="Reference Manual DOCSETS mode button",
    )
    return scope


def find_combo_containing_item(scope: Any, item_substring: str) -> Any:
    """Locate a QComboBox inside ``scope`` whose dropdown contains ``item_substring``.

    Args:
        scope: AT-SPI2 container node for ReferenceManualWidget.
        item_substring: Case-insensitive substring expected in one of the combo items.

    Returns:
        Matching combo box AT-SPI2 node, or None if not found.
    """
    needle = item_substring.lower()
    for combo in find_all(scope, role="combo box", max_depth=10):
        items = find_all(combo, role="list item", max_depth=4)
        if not items:
            items = find_all(combo, role="menu item", max_depth=4)
        for item in items:
            if needle in _safe_node_name(item).lower():
                return combo
    return None


def find_showing_button(scope: Any, name: str) -> Any:
    """Locate a showing push button by exact accessible name inside ``scope``.

    Args:
        scope: AT-SPI2 container node.
        name: Exact AT-SPI2 button name.

    Returns:
        Showing button node, or None if not found.
    """
    for btn in find_all(scope, role="button", name=name, max_depth=14):
        if _is_showing(btn):
            return btn
    return None


def find_showing_doc_browser(scope: Any) -> Any:
    """Locate the currently showing read-only QTextBrowser inside Reference Manual.

    Qt6 exposes read-only ``QTextBrowser`` with AT-SPI2 role ``"label"`` and
    state ``"focusable"`` (plus child scroll bars).

    Args:
        scope: AT-SPI2 container node for ReferenceManualWidget.

    Returns:
        Showing read-only QTextBrowser node, or None if not found.
    """
    candidates = []
    for role in ("label", "text"):
        for node in find_all(scope, role=role, max_depth=14):
            if not _is_showing(node):
                continue
            states = get_state_names(node)
            if "editable" in states or "focusable" not in states:
                continue
            candidates.append(node)
    if not candidates:
        return None
    best = None
    best_score = -1
    for node in candidates:
        try:
            comp = node.queryComponent()
            ext = comp.getExtents(0)
            score = int(ext.width) * int(ext.height)
        except Exception:
            # Fallback to text length if component extents are unavailable.
            score = len(_read_text_node(node))
        if score > best_score:
            best_score = score
            best = node
    return best


def browser_char_height(browser_node: Any) -> int:
    """Measure rendered character height of the first character in QTextBrowser.

    Args:
        browser_node: QTextBrowser AT-SPI2 node.

    Returns:
        Character bounding box height in pixels, or 0 if unavailable.
    """
    try:
        ti = browser_node.queryText()
        if ti.characterCount <= 0:
            return 0
        _x, _y, _w, h = ti.getCharacterExtents(0, 0)
        return int(h)
    except Exception:
        # AT-SPI2 text extents may be unavailable on transient repaints.
        return 0


def activate_gridlock_window(pid: int | None) -> str | None:
    """Activate GridLock's visible X11 window for ``pid`` before xdotool keys.

    Args:
        pid: GridLock process ID.

    Returns:
        Matched X11 window ID string, or None if unavailable.
    """
    xdo = shutil.which("xdotool")
    if not xdo or not pid:
        return None
    proc = subprocess.run(
        [xdo, "search", "--onlyvisible", "--pid", str(pid)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
        check=False,
        timeout=5.0,
    )
    wids = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not wids:
        return None
    wid = wids[-1]
    subprocess.run(
        [xdo, "windowactivate", "--sync", wid],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
        check=False,
        timeout=5.0,
    )
    time.sleep(0.1)
    return wid


def activate_combo_exact_item(
    combo: Any,
    target_text: str,
    *,
    pid: int | None = None,
) -> str:
    """Select an exact item inside a Qt6 QComboBox so activated(int) fires.

    Args:
        combo: QComboBox AT-SPI2 node.
        target_text: Exact item text to select (case-insensitive).
        pid: Optional GridLock PID to ensure window activation before xdotool keys.

    Returns:
        The matched item text.
    """
    items = find_all(combo, role="menu item", max_depth=4)
    if not items:
        items = find_all(combo, role="list item", max_depth=4)
    target_idx = -1
    matched_text = ""
    for idx, item in enumerate(items):
        txt = _safe_node_name(item).strip()
        if txt.lower() == target_text.lower():
            target_idx = idx
            matched_text = txt
            break
    if target_idx < 0:
        seen = [_safe_node_name(it).strip() for it in items]
        raise AssertionError(
            f"Combo box {_safe_node_name(combo)!r} missing exact item "
            f"{target_text!r} (seen: {seen})"
        )

    xdo = shutil.which("xdotool")
    if xdo:
        activate_gridlock_window(pid)
        invoke_action(combo)
        time.sleep(0.2)
        keys = ["Home"] + (["Down"] * target_idx) + ["Return"]
        subprocess.run(
            [xdo, "key", "--delay", "25", *keys],
            shell=False,
            check=False,
            timeout=10.0,
        )
        time.sleep(0.25)
        return matched_text

    invoke_action(items[target_idx])
    time.sleep(0.25)
    return matched_text


def click_node_center(node: Any) -> None:
    """Click the center of an AT-SPI2 node via xdotool (or grabFocus fallback).

    Args:
        node: Target AT-SPI2 node.
    """
    xdo = shutil.which("xdotool")
    if xdo:
        try:
            ext = node.queryComponent().getExtents(0)
            cx = int(ext.x + ext.width // 2)
            cy = int(ext.y + ext.height // 2)
            if cx > 0 and cy > 0:
                subprocess.run(
                    [xdo, "mousemove", "--sync", str(cx), str(cy), "click", "1"],
                    shell=False,
                    check=False,
                    timeout=5.0,
                )
                time.sleep(0.15)
                return
        except Exception:
            # Fall back to AT-SPI2 grabFocus below.
            pass
    try:
        node.queryComponent().grabFocus()
    except Exception:
        # Best-effort focus acquisition when Component is unavailable.
        pass
