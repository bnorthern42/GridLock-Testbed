"""Helper utilities for e2e/profiler/test_gui_caliper_reports.py."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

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
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


EXPECTED_CALIPER_REGIONS: tuple[str, ...] = ("mpi_halo_exchange", "compute_stencil")

DELTA_PCT_RE = re.compile(r"^[+-]\d+(?:\.\d+)?%$")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

DOCKED_CANVAS_MIN_WIDTH = 240

DOCKED_CANVAS_MIN_HEIGHT = 80


def _build_spot_caliper_text(
    main_s: float,
    halo_s: float,
    stencil_s: float,
) -> str:
    """Build a valid LLNL Caliper .cali capture with Spot inclusive duration, MPI
    rank, and time.offset.
    """
    return (
        "__rec=node,id=100,attr=9,data=string\n"
        "__rec=node,id=101,attr=10,data=20,parent=100\n"
        "__rec=node,id=102,attr=8,data=region,parent=101\n"
        "__rec=node,id=103,attr=9,data=double\n"
        "__rec=node,id=104,attr=10,data=1,parent=103\n"
        "__rec=node,id=105,attr=8,data=avg#inclusive#sum#time.duration,parent=104\n"
        "__rec=node,id=106,attr=9,data=int\n"
        "__rec=node,id=107,attr=10,data=1,parent=106\n"
        "__rec=node,id=108,attr=8,data=mpi.rank,parent=107\n"
        "__rec=node,id=109,attr=9,data=double\n"
        "__rec=node,id=110,attr=10,data=1,parent=109\n"
        "__rec=node,id=111,attr=8,data=time.offset,parent=110\n"
        "__rec=node,id=200,attr=102,data=main\n"
        "__rec=node,id=201,attr=102,data=mpi_halo_exchange,parent=200\n"
        "__rec=node,id=202,attr=102,data=compute_stencil,parent=200\n"
        "__rec=node,id=300,attr=108,data=0,parent=200\n"
        "__rec=node,id=301,attr=108,data=0,parent=201\n"
        "__rec=node,id=302,attr=108,data=0,parent=202\n"
        "__rec=node,id=303,attr=108,data=1,parent=200\n"
        "__rec=node,id=304,attr=108,data=1,parent=201\n"
        "__rec=node,id=305,attr=108,data=1,parent=202\n"
        "__rec=node,id=400,attr=111,data=0.000,parent=300\n"
        "__rec=node,id=401,attr=111,data=0.050,parent=301\n"
        f"__rec=node,id=402,attr=111,data={0.050 + halo_s:.3f},parent=302\n"
        "__rec=node,id=403,attr=111,data=0.000,parent=303\n"
        "__rec=node,id=404,attr=111,data=0.060,parent=304\n"
        f"__rec=node,id=405,attr=111,data={0.060 + halo_s:.3f},parent=305\n"
        f"__rec=node,id=500,attr=105,data={main_s:.3f},parent=400\n"
        f"__rec=node,id=501,attr=105,data={halo_s:.3f},parent=401\n"
        f"__rec=node,id=502,attr=105,data={stencil_s:.3f},parent=402\n"
        f"__rec=node,id=503,attr=105,data={main_s + 0.04:.3f},parent=403\n"
        f"__rec=node,id=504,attr=105,data={halo_s + 0.02:.3f},parent=404\n"
        f"__rec=node,id=505,attr=105,data={stencil_s + 0.02:.3f},parent=405\n"
        "__rec=ctx,ref=500\n"
        "__rec=ctx,ref=501\n"
        "__rec=ctx,ref=502\n"
        "__rec=ctx,ref=503\n"
        "__rec=ctx,ref=504\n"
        "__rec=ctx,ref=505\n"
    )


MALFORMED_CALIPER_FIXTURE = (
    "NOT_A_VALID_CALIPER_CAPTURE\n"
    "__rec=corrupt,id=abc,attr=not_an_id,parent=999999\n"
    "__rec=ctx,ref=invalid{{{broken\n"
)


def write_sample_caliper_file(
    tmp_dir: str | Path,
    *,
    valid: bool = True,
    variant: str = "baseline",
) -> Path:
    """Create a synthetic valid (baseline or regression compare) or malformed
    .cali file inside tmp_dir.
    """
    root = Path(tmp_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    if not valid:
        target = root / "malformed_sample.cali"
        target.write_text(MALFORMED_CALIPER_FIXTURE, encoding="utf-8")
        return target
    if variant == "compare":
        target = root / "regression_run.cali"
        target.write_text(_build_spot_caliper_text(3.100, 0.950, 2.150), encoding="utf-8")
        return target
    target = root / "baseline_run.cali"
    target.write_text(_build_spot_caliper_text(2.300, 0.425, 1.875), encoding="utf-8")
    return target


def verify_caliper_tab_populated(
    container: Any,
    expected_regions: Sequence[str],
) -> list[str]:
    """Assert that every expected region name appears in container's table/list
    cells.
    """
    if container is None:
        raise AssertionError("Caliper results container is None")
    nodes = find_all(container, role="table cell", max_depth=6)
    if not nodes:
        nodes = find_all(container, role="list item", max_depth=6)
    texts = [_safe_node_name(n).strip() for n in nodes if _safe_node_name(n).strip()]
    if not texts:
        raise AssertionError("Caliper Report container is empty (0 populated cells)")

    missing = [reg for reg in expected_regions if not any(reg.lower() in t.lower() for t in texts)]
    if missing:
        raise AssertionError(
            f"Caliper Report missing expected region(s): {missing} (sample cells: {texts[:12]})"
        )
    return texts


def verify_caliper_compare_deltas(
    container: Any,
    expected_regions: Sequence[str],
) -> dict[str, list[str]]:
    """Assert that a Caliper Compare table shows expected regions and computed +/-
    delta percentages.
    """
    cells = verify_caliper_tab_populated(container, expected_regions)
    deltas = [c for c in cells if DELTA_PCT_RE.match(c)]
    if not deltas:
        raise AssertionError(
            f"Caliper Compare table missing +/- delta percentage entries (sample cells: {cells[:16]})"
        )
    return {"cells": cells, "deltas": deltas}


def classify_docked_caliper_canvas(
    width: int,
    height: int,
    *,
    min_width: int = DOCKED_CANVAS_MIN_WIDTH,
    min_height: int = DOCKED_CANVAS_MIN_HEIGHT,
) -> dict[str, Any]:
    """Classify docked Caliper canvas dimensions as OK, CRUSHED, or HIDDEN."""
    w, h = int(width), int(height)
    if w <= 0 or h <= 0:
        return {"status": "HIDDEN", "usable": False, "width": w, "height": h}
    if w < int(min_width) or h < int(min_height):
        return {"status": "CRUSHED", "usable": False, "width": w, "height": h}
    return {"status": "OK", "usable": True, "width": w, "height": h}


def verify_exported_caliper_csv(
    csv_path: str | Path,
    expected_regions: Sequence[str],
) -> tuple[bool, str]:
    """Verify exported Caliper CSV exists, has >1 lines, and contains every
    expected region.
    """
    p = Path(csv_path)
    if not p.is_file() or p.stat().st_size == 0:
        return False, f"Exported CSV missing or empty: {p}"
    text = p.read_text(encoding="utf-8", errors="replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return False, f"Exported CSV has fewer than 2 lines: {lines!r}"
    missing = [reg for reg in expected_regions if reg.lower() not in text.lower()]
    if missing:
        return False, f"Exported CSV missing expected region(s): {missing}"
    return True, ""


def verify_exported_png(png_path: str | Path) -> tuple[bool, str]:
    """Verify exported PNG exists, is non-empty, and starts with valid PNG magic
    bytes.
    """
    p = Path(png_path)
    if not p.is_file() or p.stat().st_size <= len(PNG_MAGIC):
        return False, f"Exported PNG missing or too small: {p}"
    header = p.read_bytes()[: len(PNG_MAGIC)]
    if header != PNG_MAGIC:
        return False, f"Exported PNG has invalid magic header: {header!r}"
    return True, ""


def verify_exported_svg(svg_path: str | Path) -> tuple[bool, str]:
    """Verify exported SVG exists, is non-empty, and contains valid SVG markup.

    Args:
        svg_path: Path to the exported ``.svg`` file.

    Returns:
        Tuple ``(ok, reason)`` describing validation outcome.
    """
    p = Path(svg_path)
    if not p.is_file() or p.stat().st_size == 0:
        return False, f"Exported SVG missing or empty: {p}"
    text = p.read_text(encoding="utf-8", errors="replace")
    lower = text.lower()
    if "<svg" not in lower or "</svg>" not in lower:
        return False, f"Exported SVG missing <svg>...</svg> markup: {text[:160]!r}"
    return True, ""


def binary_has_qt_svg(
    gridlock_bin: str | Path,
    *,
    ldd_output: str | None = None,
) -> bool:
    """Return True if ``gridlock_bin`` links ``libQt6Svg.so`` cleanly.

    Args:
        gridlock_bin: Path to the GridLock ELF binary.
        ldd_output: Optional pre-captured ``ldd`` stdout for offline testing.

    Returns:
        True when ``libQt6Svg`` is linked and resolved, False otherwise.
    """
    out = ldd_output
    if out is None:
        ldd_bin = shutil.which("ldd")
        bin_p = Path(gridlock_bin)
        if not ldd_bin or not bin_p.is_file():
            return False
        proc = subprocess.run(
            [ldd_bin, str(bin_p)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=10,
            check=False,
        )
        out = proc.stdout or ""
    for line in out.splitlines():
        low = line.lower()
        if "libqt6svg" in low and "not found" not in low:
            return True
    return False


def _child_at(node: Any, index: int) -> Any | None:
    """Safely fetch child ``index`` from a pyatspi or mock accessible node."""
    try:
        if hasattr(node, "getChildAtIndex"):
            return node.getChildAtIndex(index)
        return node[index]
    except Exception:  # Node may have fewer children or be defunct.
        return None


def find_caliper_inspector_span_cells(root: Any) -> list[str]:
    """Read table cells strictly from CaliperProfilerView's Selected Region table.

    Navigates ``Fit`` button -> ``CaliperProfilerView`` -> ``split pane`` ->
    right child (``m_inspectorPanel``) -> second ``table`` (``m_spanTable``) so
    unrelated Compare or Report tables in ``root`` can never satisfy hover checks.

    Args:
        root: Accessible root containing ``CaliperProfilerView``.

    Returns:
        Non-empty cell strings from ``m_spanTable`` (empty list if not found).
    """
    fit_btn = find_first(root, role="button", name="Fit", max_depth=14) or find_first(
        root, role="push button", name="Fit", max_depth=14
    )
    if fit_btn is None:
        return []
    prof_root = getattr(fit_btn, "parent", None)
    while prof_root is not None and find_first(prof_root, role="split pane", max_depth=4) is None:
        prof_root = getattr(prof_root, "parent", None)
    if prof_root is None:
        return []
    splitter = find_first(prof_root, role="split pane", max_depth=4)
    if splitter is None:
        return []
    try:
        count = int(splitter.childCount)
    except Exception:  # Defunct AT-SPI node.
        return []
    if count < 2:
        return []
    inspector_panel = None
    for idx in range(count - 1, -1, -1):
        child = _child_at(splitter, idx)
        if child is None:
            continue
        if find_first(child, role="label", name="Selected Region", max_depth=4) is not None:
            inspector_panel = child
            break
    if inspector_panel is None:
        return []
    tables = find_all(inspector_panel, role="table", max_depth=6)
    if not tables:
        return []
    # Right pane contains Run Metadata (tables[0]) and Selected Region (tables[-1]).
    span_table = tables[-1] if len(tables) >= 2 else tables[0]
    return [
        _safe_node_name(c).strip()
        for c in find_all(span_table, role="table cell", max_depth=4)
        if _safe_node_name(c).strip()
    ]


def verify_inspector_hover_cells(
    span_cells: Sequence[str],
    expected_regions: Sequence[str],
) -> bool:
    """Verify Selected Region Inspector cells reflect a hovered flamegraph span.

    Args:
        span_cells: Strings extracted exclusively from ``m_spanTable``.
        expected_regions: Known region names in the loaded Caliper capture.

    Returns:
        True when ``span_cells`` includes timing/metric fields and a known region.
    """
    if not span_cells:
        return False
    lower_cells = [c.lower() for c in span_cells]
    has_metric = any(
        tok in cell
        for cell in lower_cells
        for tok in ("inclusive", "% of total", "exclusive", "ms")
    )
    region_tokens = tuple(r.lower() for r in expected_regions) + ("main",)
    has_region = any(
        tok in cell for cell in lower_cells for tok in region_tokens
    )
    return has_metric and has_region


def try_generate_live_caliper_capture(
    binary_path: str | Path,
    out_cali_path: str | Path,
    *,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Attempt to run hpc_c_caliper_matmul under CALI_CONFIG to produce a live
    .cali capture.
    """
    bin_p = Path(binary_path).resolve()
    out_p = Path(out_cali_path).resolve()
    if not bin_p.is_file() or not os.access(bin_p, os.X_OK):
        return {
            "ok": False,
            "path": None,
            "reason": f"Caliper fixture binary not found or not executable: {bin_p}",
        }

    ldd_bin = shutil.which("ldd")
    if ldd_bin:
        try:
            ldd_proc = subprocess.run(
                [ldd_bin, str(bin_p)],
                capture_output=True,
                text=True,
                shell=False,
                timeout=8,
                check=False,
            )
            if "libcaliper" not in (ldd_proc.stdout or "").lower():
                return {
                    "ok": False,
                    "path": None,
                    "reason": f"{bin_p.name} is not linked against libcaliper (compiled without USE_CALIPER)",
                }
        except (OSError, subprocess.TimeoutExpired):
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass

    out_p.parent.mkdir(parents=True, exist_ok=True)
    if out_p.exists():
        out_p.unlink()

    env = {**os.environ, "CALI_CONFIG": f"spot(output={out_p})"}
    try:
        proc = subprocess.run(
            [str(bin_p)],
            cwd=str(out_p.parent),
            env=env,
            capture_output=True,
            text=True,
            shell=False,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "path": None, "reason": f"Failed executing {bin_p.name}: {exc}"}

    if proc.returncode != 0:
        return {
            "ok": False,
            "path": None,
            "reason": f"{bin_p.name} exited with rc={proc.returncode} under CALI_CONFIG",
        }
    if not out_p.is_file() or out_p.stat().st_size == 0:
        return {
            "ok": False,
            "path": None,
            "reason": f"CALI_CONFIG did not produce a .cali file from {bin_p.name}",
        }
    return {"ok": True, "path": out_p, "reason": "ok"}


def _complete_save_file_dialog(
    session: GridLockSession,
    out_path: Path,
    dlg: Any,
) -> None:
    edits = find_all(dlg, role="text", max_depth=8)
    if not edits:
        raise AssertionError("Save Caliper export dialog missing text input")
    fname_edit = next((e for e in edits if "focused" in get_state_names(e)), edits[0])
    set_text(fname_edit, str(out_path))
    save_btn = wait_for(
        lambda: (
            b
            if (b := find_first(dlg, role="button", name="Save", max_depth=8)) is not None and is_enabled(b)
            else None
        ),
        timeout=3.0,
        interval=0.05,
        description="Save button enabled in export dialog",
    )
    invoke_action(save_btn, "Press")
    wait_for(
        lambda: not any(
            find_first(d, role="button", name="Save", max_depth=8) is not None
            for d in _find_visible_dialogs(session.app, session.frame)
        ),
        timeout=5.0,
        interval=0.1,
        description="Save export dialog closed",
    )


def _find_caliper_profiler_root_and_canvas(
    root: Any,
    pyatspi_mod: Any,
) -> tuple[Any | None, Any | None]:
    """Locate the CaliperProfilerView container and its primary
    Flamegraph/Timeline canvas node.
    """
    fit_btn = find_first(root, role="button", name="Fit", max_depth=14)
    if fit_btn is None:
        return None, None
    prof_root = getattr(fit_btn, "parent", None)
    while prof_root is not None and find_first(prof_root, role="split pane", max_depth=4) is None:
        prof_root = getattr(prof_root, "parent", None)
    if prof_root is None:
        return None, None
    splitter = find_first(prof_root, role="split pane", max_depth=4)
    if splitter is None:
        return prof_root, None

    # Left pane of CaliperProfilerView's horizontal splitter holds m_viewStack
    # -> CaliperFlamegraphWidget
    best_canvas: Any | None = None
    try:
        child_count = splitter.childCount
    except Exception:
        child_count = 0
    if child_count > 0:
        try:
            left_pane = splitter.getChildAtIndex(0)
            best_canvas = left_pane
            # Pick the deepest showing child inside m_viewStack with positive
            # area
            best_area = -1
            for cand in find_all(left_pane, max_depth=3):
                if "showing" not in get_state_names(cand):
                    continue
                try:
                    ext = cand.queryComponent().getExtents(pyatspi_mod.DESKTOP_COORDS)
                    area = int(ext.width) * int(ext.height)
                    if int(ext.width) > 40 and int(ext.height) > 20 and area >= best_area:
                        best_area = area
                        best_canvas = cand
                except Exception:
                    continue
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    return prof_root, best_canvas


def _complete_open_file_dialog(
    session: GridLockSession,
    file_path: Path,
    dlg: Any,
) -> None:
    edits = find_all(dlg, role="text", max_depth=8)
    if not edits:
        raise AssertionError("Open Caliper file dialog missing text input")
    fname_edit = next((e for e in edits if "focused" in get_state_names(e)), edits[0])
    set_text(fname_edit, str(file_path))
    open_btn = wait_for(
        lambda: (
            b
            if (b := find_first(dlg, role="button", name="Open", max_depth=8)) is not None and is_enabled(b)
            else None
        ),
        timeout=3.0,
        interval=0.05,
        description="Open button enabled in file dialog",
    )
    invoke_action(open_btn, "Press")
    wait_for(
        lambda: not any(
            find_first(d, role="button", name="Open", max_depth=8) is not None
            for d in _find_visible_dialogs(session.app, session.frame)
        ),
        timeout=5.0,
        interval=0.1,
        description="Open file dialog closed",
    )


def _load_caliper_file_via_menu(
    session: GridLockSession,
    cali_path: Path,
) -> None:
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Tools",
        "Open Caliper Report (.cali)...",
        title_contains="Caliper",
        timeout=6.0,
        retries=2,
    )
    try:
        _complete_open_file_dialog(session, cali_path, dlg)
    finally:
        _finish_helper(helper)


def _click_button_async(
    target_pid: int,
    button_name: str,
) -> subprocess.Popen[str]:
    snippet = "\n".join(
        [
            "import sys, pyatspi",
            "from e2e.pyatspi_smoke import _poll_gridlock_app",
            "from e2e.common.pyatspi_harness import find_first, invoke_action",
            "app = _poll_gridlock_app(pyatspi, 5.0, target_pid=int(sys.argv[1]))",
            "btn = None",
            "for i in range(app.childCount):",
            "    btn = find_first(app.getChildAtIndex(i), role='button', name=sys.argv[2], max_depth=14)",
            "    if btn is not None:",
            "        break",
            "if btn is None:",
            "    sys.exit(3)",
            "invoke_action(btn, 'Press')",
        ]
    )
    return subprocess.Popen(
        [sys.executable, "-c", snippet, str(target_pid), button_name],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
    )


def _find_popout_caliper_root(app: Any) -> Any | None:
    try:
        count = app.childCount
    except Exception:
        return None
    for idx in range(count):
        try:
            child = app.getChildAtIndex(idx)
        except Exception:
            continue
        if "caliper" in _safe_node_name(child).lower():
            return child
    return None


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""
