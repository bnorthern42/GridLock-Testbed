"""Live E2E mixin for CsvTablePreviewWidget and BufferRecoveryJournal crash recovery.

Mixed into ``TestGuiExplorerAndEditorSafetyLive`` in
``e2e/editor/test_gui_explorer_and_editor_safety.py`` to keep every module
under the 700-line headroom target.
"""

from __future__ import annotations

import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _find_visible_dialogs,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _find_editor_tab,
    _focus_editor_for_tab,
    _read_active_editor_buffer,
    _xdo,
    is_dirty_tab_label,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)

CSV_BANNER_RE = re.compile(
    r"Virtualized\s+(CSV|TSV)\s+Preview\s*\|\s*[^|]+\|\s*([\d,]+)\s+rows\s*\|\s*([\d,]+)\s+columns",
    re.IGNORECASE,
)


def generate_large_csv_file(
    dest_dir: Path,
    *,
    min_bytes: int = 280 * 1024,
    filename: str = "telemetry_large.csv",
) -> tuple[Path, int, int]:
    """Generate a deterministic CSV file exceeding ``min_bytes`` (>= 256 KB).

    Args:
        dest_dir: Directory where the CSV file will be written.
        min_bytes: Minimum byte size (defaults to 280 KiB to clear the 256 KiB
            CsvTablePreviewWidget threshold).
        filename: Output CSV file name.

    Returns:
        Tuple of ``(csv_path, data_row_count, column_count)``.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / filename
    header = "rank,step,time_ms,residual,energy_j,status_note\n"
    cols = 6
    chunks = [header]
    total_bytes = len(header.encode("utf-8"))
    row_idx = 0
    while total_bytes < min_bytes:
        row = (
            f"{row_idx % 16},{row_idx},{row_idx * 0.125:.3f},"
            f"{1.0 / (row_idx + 1):.8e},{42.5 + (row_idx % 97):.2f},"
            f"SAMPLE_ROW_{row_idx:06d}_TELEMETRY_OK\n"
        )
        chunks.append(row)
        total_bytes += len(row.encode("utf-8"))
        row_idx += 1
    out_path.write_text("".join(chunks), encoding="utf-8")
    return out_path, row_idx, cols


def parse_csv_preview_banner(banner_text: str) -> tuple[str, int, int] | None:
    """Parse kind, row count, and column count from a CsvTablePreviewWidget banner.

    Args:
        banner_text: Accessible text of ``csvPreviewBanner``.

    Returns:
        ``(kind, rows, cols)`` when matched, otherwise ``None``.
    """
    m = CSV_BANNER_RE.search(banner_text or "")
    if not m:
        return None
    kind = m.group(1).upper()
    rows = int(m.group(2).replace(",", ""))
    cols = int(m.group(3).replace(",", ""))
    return kind, rows, cols


def find_descendant_process_names(root_pid: int) -> list[str]:
    """Return process names of all live Linux ``/proc`` descendants of ``root_pid``.

    Args:
        root_pid: Parent PID whose process subtree should be inspected.

    Returns:
        Sorted list of lowercase executable basenames for all descendants.
    """
    if root_pid <= 0:
        return []
    children_by_ppid: dict[int, list[int]] = {}
    names_by_pid: dict[int, str] = {}
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            stat_text = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            rparen = stat_text.rfind(")")
            if rparen < 0:
                continue
            comm = stat_text[stat_text.find("(") + 1 : rparen].strip().lower()
            fields = stat_text[rparen + 2 :].split()
            if len(fields) < 2:
                continue
            ppid = int(fields[1])
            children_by_ppid.setdefault(ppid, []).append(pid)
            names_by_pid[pid] = comm
        except OSError:
            # Process may exit mid-scan; skip transient /proc entries.
            continue

    descendants: list[str] = []
    stack = list(children_by_ppid.get(root_pid, []))
    visited: set[int] = {root_pid}
    while stack:
        cur = stack.pop()
        if cur in visited:
            continue
        visited.add(cur)
        if cur in names_by_pid:
            descendants.append(names_by_pid[cur])
        stack.extend(children_by_ppid.get(cur, []))
    return sorted(descendants)


def write_trusted_workspace_config(cfg_dir: Path, workspace_dir: Path) -> Path:
    """Write a canonical schema_version=1 config.toml trusting ``workspace_dir``."""
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = cfg_dir / "config.toml"
    ws_escaped = str(workspace_dir.resolve()).replace("\\", "\\\\").replace('"', '\\"')
    cfg_path.write_text(
        "schema_version = 1\n\n"
        "[plugins]\n"
        f'trusted_workspaces = ["{ws_escaped}"]\n',
        encoding="utf-8",
    )
    return cfg_path


def find_recovery_snapshot_containing(
    xdg_data_home: Path,
    needle: str,
) -> tuple[Path, int] | None:
    """Find a BufferRecoveryJournal JSON snapshot under ``xdg_data_home`` with ``needle``.

    Args:
        xdg_data_home: Isolated ``XDG_DATA_HOME`` root directory.
        needle: Substring expected inside the snapshot's ``utf8Content``.

    Returns:
        Tuple ``(snapshot_path, posix_mode_bits)`` if found, else ``None``.
    """
    if not xdg_data_home.is_dir():
        return None
    for candidate in xdg_data_home.rglob("*.json"):
        if "recovery" not in candidate.parts:
            continue
        try:
            raw = candidate.read_text(encoding="utf-8", errors="replace")
            payload = json.loads(raw)
        except (OSError, ValueError):
            continue
        content = str(payload.get("utf8Content", "")) if isinstance(payload, dict) else ""
        if needle in content:
            mode = stat.S_IMODE(candidate.stat().st_mode)
            return candidate, mode
    return None


class ExplorerSafetyEngineCasesMixin:
    """Mixin adding CsvTablePreviewWidget and BufferRecoveryJournal live tests."""

    def test_05_large_csv_preview_renders_without_launching_clangd(self: Any) -> None:
        """Open a >= 256 KB CSV in a trusted temp workspace; assert
        CsvTablePreviewWidget renders and clangd is NOT launched.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-csv-preview-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            # Trust workspace so clangd absence is due to CSV routing, not trust gate.
            write_trusted_workspace_config(cfg_dir, ws_dir)
            csv_path, expected_rows, expected_cols = generate_large_csv_file(
                ws_dir,
                min_bytes=280 * 1024,
                filename="telemetry_large.csv",
            )
            self.assertGreaterEqual(csv_path.stat().st_size, 256 * 1024)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                target=str(csv_path),
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                assert sess.pid is not None
                banner_info = wait_for(
                    lambda: next(
                        (
                            parsed
                            for lbl in find_all(sess.frame, role="label", max_depth=14)
                            if (parsed := parse_csv_preview_banner(_safe_node_name(lbl))) is not None
                        ),
                        None,
                    ),
                    timeout=8.0,
                    interval=0.15,
                    description="CsvTablePreviewWidget banner with row/column counts",
                )
                self.assertEqual(banner_info[0], "CSV")
                # CsvVirtualTableModel may count header + data rows or data rows only.
                self.assertGreaterEqual(banner_info[1], expected_rows)
                self.assertEqual(banner_info[2], expected_cols)

                raw_btn = find_first(
                    sess.frame,
                    role="button",
                    name="View Raw Text (First 2 MB)",
                    max_depth=14,
                )
                self.assertIsNotNone(raw_btn, "CsvTablePreviewWidget missing 'View Raw Text (First 2 MB)' button")
                self.assertTrue(is_enabled(raw_btn))

                table_view = wait_for(
                    lambda: next(
                        (
                            t
                            for t in find_all(sess.frame, role="table", max_depth=14)
                            if "showing" in get_state_names(t)
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="CsvTablePreviewWidget showing QTableView",
                )
                self.assertIsNotNone(table_view)

                # Give background startup timers a brief settle window, then assert
                # zero clangd child processes exist under GridLock.
                time.sleep(1.0)
                descendants = find_descendant_process_names(sess.pid)
                self.assertFalse(
                    any("clangd" in proc for proc in descendants),
                    f"clangd must NOT launch for large CSV preview; descendants={descendants!r}",
                )
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "area": "CsvTablePreviewWidget",
                        "details": f"{banner_info[1]} rows x {banner_info[2]} cols rendered; clangd absent",
                        "status": "PASS",
                    }
                )

    def test_06_crash_recovery_journal_restores_unsaved_edits_after_sigkill(self: Any) -> None:
        """Edit a temp file, wait > 1s for BufferRecoveryJournal snapshot, SIGKILL
        GridLock, relaunch with the same isolated config/data dirs, and assert
        unsaved edits are restored cleanly.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        sentinel = "CRASH_RECOVERY_SENTINEL_122"
        prev_xdg_data = os.environ.get("XDG_DATA_HOME")

        with tempfile.TemporaryDirectory(prefix="gridlock-recovery-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            data_dir = tmp_path / "xdg_data"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            write_trusted_workspace_config(cfg_dir, ws_dir)

            target_file = ws_dir / "recover_target.c"
            original_text = "int recover_val(void) {\n    return 10;\n}\n"
            target_file.write_text(original_text, encoding="utf-8")

            os.environ["XDG_DATA_HOME"] = str(data_dir)
            try:
                # Phase 1: launch, make unsaved edit, verify 0600 journal snapshot, SIGKILL.
                sess1 = GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=str(target_file),
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                )
                sess1.__enter__()
                try:
                    assert sess1.pid is not None
                    wid = _find_x11_window_id(sess1.pid)
                    self.assertIsNotNone(wid)
                    assert wid is not None
                    _resize_x11_window(wid, 1440, 900)
                    wait_for(
                        lambda: _find_editor_tab(sess1.frame, target_file.name) is not None,
                        timeout=8.0,
                        interval=0.1,
                        description="recover_target.c tab mounted",
                    )
                    _focus_editor_for_tab(sess1, wid, target_file.name)
                    _xdo("key", "ctrl+Home")
                    time.sleep(0.1)
                    _xdo("type", "--delay", "15", f"// {sentinel}\n")
                    wait_for(
                        lambda: (
                            (t := _find_editor_tab(sess1.frame, target_file.name)) is not None
                            and is_dirty_tab_label(_safe_node_name(t))
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="recover_target.c marked dirty before SIGKILL",
                    )
                    # Wait > 1s (debounce timer is 800 ms) for 0600 journal snapshot on disk.
                    snap_path, snap_mode = wait_for(
                        lambda: find_recovery_snapshot_containing(data_dir, sentinel),
                        timeout=6.0,
                        interval=0.15,
                        description="0600 BufferRecoveryJournal snapshot written to XDG_DATA_HOME",
                    )
                    self.assertTrue(snap_path.is_file())
                    self.assertEqual(snap_mode, 0o600, f"Expected 0600 recovery snapshot mode, got {oct(snap_mode)}")
                    self.assertNotIn(sentinel, target_file.read_text(encoding="utf-8"))

                    # Simulate hard crash via SIGKILL and reap process cleanly.
                    os.kill(sess1.pid, signal.SIGKILL)
                    if sess1.proc is not None:
                        sess1.proc.wait(timeout=5.0)
                finally:
                    sess1.__exit__(None, None, None)

                # Phase 2: relaunch with identical isolated --config-dir and XDG_DATA_HOME.
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=str(target_file),
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess2:
                    assert sess2.pid is not None
                    time.sleep(0.5)
                    # Accept any crash-recovery confirmation dialog if GridLock prompts.
                    for dlg in _find_visible_dialogs(sess2.app, sess2.frame):
                        for accept_name in ("Recover", "Restore", "Yes", "OK"):
                            btn = find_first(dlg, role="button", name=accept_name, max_depth=8)
                            if btn is not None and is_enabled(btn):
                                invoke_action(btn, "Press")
                                time.sleep(0.3)
                                break

                    wid2 = _find_x11_window_id(sess2.pid)
                    self.assertIsNotNone(wid2)
                    assert wid2 is not None
                    wait_for(
                        lambda: _find_editor_tab(sess2.frame, target_file.name) is not None,
                        timeout=8.0,
                        interval=0.1,
                        description="recover_target.c reopened after crash",
                    )
                    buf_text = _read_active_editor_buffer(sess2, wid2, target_file.name)
                    self.assertIn(
                        sentinel,
                        buf_text,
                        "Unsaved edits written to BufferRecoveryJournal were NOT restored after SIGKILL relaunch "
                        "(BufferRecoveryJournal::pendingSnapshots() is not wired into MainWindow startup)",
                    )
                    _assert_frame_responsive(sess2.frame)
                    self._rows.append(
                        {
                            "area": "BufferRecoveryJournal",
                            "details": "0600 snapshot written + unsaved edit restored after SIGKILL",
                            "status": "PASS",
                        }
                    )
            finally:
                if prev_xdg_data is None:
                    os.environ.pop("XDG_DATA_HOME", None)
                else:
                    os.environ["XDG_DATA_HOME"] = prev_xdg_data
