"""Helpers for experimental SLURM E2E verification (T-045).

Provides pure ``sbatch`` script validation, disposable executable/template
fixtures, a dry-run ``sbatch`` capture interceptor (never contacting a real
SLURM controller), ``debugger.conf`` INI parsing, and bounded AT-SPI2 lookup
helpers for ``Preferences -> HPC / Cluster`` and ``HPC Integration``.
"""

from __future__ import annotations

import configparser
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.all_dialogs_helpers import _is_showing  # noqa: E402
from e2e.common.atspi_primitives import _safe_node_name  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
)
from e2e.config.test_gui_sessions_and_resilience import find_visible_dialog  # noqa: E402
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


_SBATCH_DIRECTIVE_RE = re.compile(
    r"^\s*#SBATCH\s+--([a-zA-Z0-9_-]+)(?:=|\s+)(\S+)\s*$"
)


def verify_sbatch_script(
    text: str,
    ntasks: int,
    nodes: int,
    target: str,
    *,
    allow_ntasks_per_node: bool = False,
) -> tuple[bool, list[str]]:
    """Validate a generated SLURM ``sbatch`` script for required directives.

    Args:
        text: Full ``sbatch`` script content to inspect.
        ntasks: Expected total MPI task count (``#SBATCH --ntasks=<N>``).
        nodes: Expected compute node count (``#SBATCH --nodes=<M>``).
        target: Expected target binary path (or ``"{FILE}"`` placeholder) that
            must appear on a non-comment execution line.
        allow_ntasks_per_node: When ``True``, accept
            ``#SBATCH --ntasks-per-node=<K>`` when ``nodes * K == ntasks`` as
            an alternative to explicit ``#SBATCH --ntasks=<N>``.

    Returns:
        Tuple ``(ok, errors)`` where ``ok`` is ``True`` iff ``errors`` is empty.
    """
    errors: list[str] = []
    lines = text.splitlines()
    if not lines or not lines[0].strip().startswith("#!"):
        errors.append("Missing shell shebang (expected '#!/bin/bash' on line 1)")

    found_nodes: list[str] = []
    found_ntasks: list[str] = []
    found_ntasks_per_node: list[str] = []
    exec_lines: list[str] = []

    for raw in lines:
        stripped = raw.strip()
        match = _SBATCH_DIRECTIVE_RE.match(stripped)
        if match:
            key = match.group(1).lower()
            val = match.group(2)
            if key == "nodes":
                found_nodes.append(val)
            elif key == "ntasks":
                found_ntasks.append(val)
            elif key == "ntasks-per-node":
                found_ntasks_per_node.append(val)
            continue
        if stripped and not stripped.startswith("#"):
            exec_lines.append(stripped)

    if str(nodes) not in found_nodes:
        errors.append(
            f"Missing exact '#SBATCH --nodes={nodes}' directive "
            f"(found nodes={found_nodes!r})"
        )

    ntasks_ok = str(ntasks) in found_ntasks
    if not ntasks_ok and allow_ntasks_per_node and nodes > 0:
        for raw_tpn in found_ntasks_per_node:
            if raw_tpn.isdigit() and int(raw_tpn) * nodes == ntasks:
                ntasks_ok = True
                break
    if not ntasks_ok:
        errors.append(
            f"Missing exact '#SBATCH --ntasks={ntasks}' directive "
            f"(found ntasks={found_ntasks!r}, "
            f"ntasks-per-node={found_ntasks_per_node!r})"
        )

    if not target or not any(target in line for line in exec_lines):
        errors.append(
            f"Missing target binary {target!r} on any non-comment execution line"
        )

    return (len(errors) == 0, errors)


def write_disposable_target_binary(
    directory: Path, name: str = "slurm_probe_target"
) -> Path:
    """Create a tiny executable target file inside a temporary directory.

    Args:
        directory: Temporary directory where the executable is created.
        name: Extensionless filename (GridLock rejects source/script suffixes).

    Returns:
        Absolute path to the created executable file.
    """
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    target.chmod(
        stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP
    )
    return target.resolve()


def write_sbatch_template_fixture(
    directory: Path,
    *,
    ntasks: int,
    nodes: int,
    job_name: str = "e2e_slurm_probe",
) -> Path:
    """Write a disposable ``.sbatch`` template with explicit directives.

    Args:
        directory: Directory to write the template into.
        ntasks: Explicit ``--ntasks`` value.
        nodes: Explicit ``--nodes`` value.
        job_name: SLURM job name directive value.

    Returns:
        Absolute path to the generated ``.sbatch`` file.
    """
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "gridlock_probe_template.sbatch"
    path.write_text(
        "#!/bin/bash\n"
        f"#SBATCH --job-name={job_name}\n"
        "#SBATCH --partition=batch\n"
        f"#SBATCH --nodes={nodes}\n"
        f"#SBATCH --ntasks={ntasks}\n"
        "#SBATCH --cpus-per-task=1\n"
        "\n"
        'srun "{FILE}"\n',
        encoding="utf-8",
    )
    return path.resolve()


def write_capture_sbatch_stub(directory: Path, capture_file: Path) -> Path:
    """Write a harmless dry-run ``sbatch`` interceptor that never submits jobs.

    The stub records the staged ``.sbatch`` path and full contents to
    ``capture_file`` and exits non-zero so ``LocalSlurmBackend`` aborts cleanly
    with ``m_activeJobId = -1``.

    Args:
        directory: Temporary directory for the stub executable.
        capture_file: Output file path written when GridLock invokes the stub.

    Returns:
        Absolute path to the executable dry-run ``sbatch`` stub.
    """
    directory.mkdir(parents=True, exist_ok=True)
    stub = directory / "dry_run_sbatch"
    script = (
        "#!/bin/sh\n"
        f'CAPTURE_FILE="{capture_file}"\n'
        'SCRIPT_PATH=""\n'
        'for arg in "$@"; do\n'
        '  case "$arg" in\n'
        '    -*) ;;\n'
        '    *) SCRIPT_PATH="$arg" ;;\n'
        "  esac\n"
        "done\n"
        "{\n"
        '  printf "ARGS=%s\\n" "$*"\n'
        '  printf "SCRIPT_PATH=%s\\n" "$SCRIPT_PATH"\n'
        '  printf -- "---BEGIN-SCRIPT---\\n"\n'
        '  if [ -n "$SCRIPT_PATH" ] && [ -f "$SCRIPT_PATH" ]; then\n'
        '    cat "$SCRIPT_PATH"\n'
        "  fi\n"
        '  printf -- "---END-SCRIPT---\\n"\n'
        '} > "$CAPTURE_FILE"\n'
        'printf "gridlock e2e dry-run capture: no SLURM controller contacted\\n" >&2\n'
        "exit 1\n"
    )
    stub.write_text(script, encoding="utf-8")
    stub.chmod(
        stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP
    )
    return stub.resolve()


def parse_debugger_conf_value(
    conf_path: Path, section: str, key: str
) -> str | None:
    """Read a key from GridLock's ``QSettings::IniFormat`` ``debugger.conf``.

    Args:
        conf_path: Path to ``<config_dir>/debugger.conf``.
        section: INI section name (e.g. ``"hpc"`` or ``"slurm"``).
        key: Key name inside the section (e.g. ``"enable_slurm_menu"``).

    Returns:
        Raw string value if present, otherwise ``None``.
    """
    if not conf_path.is_file():
        return None
    parser = configparser.RawConfigParser()
    parser.optionxform = str  # preserve exact key case
    parser.read(conf_path, encoding="utf-8")
    if not parser.has_option(section, key):
        return None
    return parser.get(section, key)


def live_prereqs() -> tuple[bool, str]:
    """Return ``(ready, reason)`` for running live AT-SPI2 GUI SLURM tests."""
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return False, "No DISPLAY or WAYLAND_DISPLAY available for live GUI run"
    try:
        import pyatspi  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"
    binary = resolve_gridlock_bin(
        os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
    )
    if binary is None:
        return False, "GridLock binary not found (set GRIDLOCK_BIN)"
    return True, ""


def find_attach_launch_submenu(frame: Any) -> Any:
    """Locate ``Debug -> Attach & Launch`` submenu item in the main menu bar."""
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Main window menu bar not found")
    debug_menu = find_first(mb, role="menu item", name="Debug", max_depth=2)
    if debug_menu is None:
        raise AssertionError("Top-level 'Debug' menu item not found")
    attach_menu = find_first(
        debug_menu, role="menu item", name="Attach & Launch", max_depth=4
    )
    if attach_menu is None:
        raise AssertionError("'Debug -> Attach & Launch' submenu not found")
    return attach_menu


def find_submit_slurm_menu_item(frame: Any) -> Any | None:
    """Return the ``Submit Slurm Job...`` menu item if exposed in AT-SPI2."""
    attach_menu = find_attach_launch_submenu(frame)
    return find_first(
        attach_menu,
        role="menu item",
        name_regex=r"Submit Slurm Job",
        max_depth=4,
    )


def is_submit_slurm_menu_available(frame: Any) -> bool:
    """Return True iff ``Submit Slurm Job...`` is present and enabled/visible."""
    item = find_submit_slurm_menu_item(frame)
    if item is None:
        return False
    states = get_state_names(item)
    if "enabled" not in states:
        return False
    return "visible" in states or "sensitive" in states


def read_plain_text(node: Any) -> str:
    """Read text content from an AT-SPI2 editable/plain text node."""
    try:
        ti = node.queryText()
        count = ti.characterCount
        if count > 0:
            return str(ti.getText(0, count))
    except Exception:  # noqa: BLE001 - AT-SPI2 node may lack Text interface
        pass
    return ""


def select_preferences_category(dlg: Any, label: str) -> None:
    """Select a category entry in ``PreferencesDialog``'s left sidebar tree."""
    import pyatspi

    cat_tree = find_first(
        dlg, role="tree", name="Preferences categories", max_depth=6
    )
    if cat_tree is None:
        raise AssertionError("Preferences categories tree not found")
    cell = next(
        (
            c
            for c in find_all(cat_tree, role="table cell", max_depth=4)
            if label in _safe_node_name(c)
        ),
        None,
    )
    if cell is None:
        raise AssertionError(f"Preferences category {label!r} not found")
    cbb = cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    tbb = cat_tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    cx = max(24, int(cbb.x + min(48, max(12, cbb.width // 2))))
    cy = max(24, int(max(tbb.y + 8, cbb.y + cbb.height // 2)))
    if shutil.which("xdotool"):
        subprocess.run(
            ["xdotool", "mousemove", str(cx), str(cy), "click", "1"],
            check=False,
        )
    else:
        invoke_action(cell)
    time.sleep(0.2)


def find_dialog_button(
    dlg: Any,
    *,
    name: str | None = None,
    name_regex: str | None = None,
    max_depth: int = 12,
) -> Any | None:
    """Locate a dialog button by exact name or regex across Qt6 AT-SPI roles."""
    for role in ("push button", "button"):
        btn = find_first(
            dlg,
            role=role,
            name=name,
            name_regex=name_regex,
            max_depth=max_depth,
        )
        if btn is not None:
            return btn
    return None


def find_slurm_spinboxes(dlg: Any) -> tuple[Any, Any]:
    """Locate ``Nodes`` and ``Tasks / Node`` spinboxes on HPC Integration."""
    spins = [
        n
        for n in find_all(dlg, role="spin button", max_depth=14)
        if _is_showing(n) and is_enabled(n)
    ]
    nodes_spin: Any | None = None
    tasks_spin: Any | None = None
    for sp in spins:
        low_name = _safe_node_name(sp).lower()
        if "node" in low_name and "task" not in low_name and nodes_spin is None:
            nodes_spin = sp
        elif "task" in low_name and tasks_spin is None:
            tasks_spin = sp
    if nodes_spin is None or tasks_spin is None:
        if len(spins) < 2:
            raise AssertionError(
                f"Expected >= 2 showing spinboxes on HPC Integration, found {len(spins)}"
            )
        nodes_spin = nodes_spin or spins[0]
        tasks_spin = tasks_spin or spins[1]
    return nodes_spin, tasks_spin


def find_script_template_editor(dlg: Any) -> Any:
    """Locate the multiline ``sbatch`` ``QPlainTextEdit`` on HPC Integration."""
    candidates = [
        n
        for n in find_all(dlg, role="text", max_depth=14)
        if _is_showing(n) and is_enabled(n)
    ]
    for cand in candidates:
        txt = read_plain_text(cand)
        if "#!/bin/bash" in txt or "#SBATCH" in txt:
            return cand
    multiline = [
        cand for cand in candidates if "multi-line" in get_state_names(cand)
    ]
    if multiline:
        return multiline[0]
    raise AssertionError(
        f"HPC Integration script template editor not found among {len(candidates)} text widgets"
    )


def dismiss_all_dialogs(app: Any, frame: Any) -> None:
    """Close any open modal dialogs cleanly via Cancel/Close buttons."""
    for _ in range(3):
        dlg = find_visible_dialog(app, frame)
        if dlg is None:
            return
        btn = (
            find_dialog_button(dlg, name="Cancel")
            or find_dialog_button(dlg, name="Close")
            or find_dialog_button(dlg, name="OK")
        )
        if btn is not None:
            try:
                invoke_action(btn)
            except Exception:  # noqa: BLE001 - dialog may already be closing
                pass
        time.sleep(0.15)


def read_captured_script(capture_file: Path) -> str:
    """Extract the captured staged ``sbatch`` script body from capture log."""
    raw = capture_file.read_text(encoding="utf-8")
    start_marker = "---BEGIN-SCRIPT---\n"
    end_marker = "---END-SCRIPT---"
    start = raw.find(start_marker)
    end = raw.find(end_marker)
    if start < 0 or end < 0 or end <= start:
        raise AssertionError(f"Malformed sbatch capture output: {raw!r}")
    return raw[start + len(start_marker) : end]
