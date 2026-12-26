"""Live pyatspi GUI E2E tests for Odin, Zig, and Rust multi-threading and toolbar
np MPI linkage.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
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
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_spin_value,
    wait_for,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _read_text_widget,
    _stop_session_if_active,
    HEX_ADDR_RE,
    parse_disasm_address_header,
    verify_call_stack_has_frame,
    verify_registers_populated,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


POLY_MPI_LINE_RE = re.compile(
    r"POLY_MPI\s+lang=(?P<lang>[a-z0-9_]+)\s+rank=(?P<rank>\d+)\s+size=(?P<size>\d+)\s+sum=(?P<sum>-?\d+)"
)
THREAD_ID_RE = re.compile(r"(?:Thread\s*#?\s*(?P<tid>\d+)|LWP\s+(?P<lwp>\d+))", re.IGNORECASE)

LANGUAGES: tuple[str, ...] = ("odin", "zig", "rust")
COMPILER_BINS: dict[str, str] = {
    "odin": "odin",
    "zig": "zig",
    "rust": "rustc",
}
ORPHAN_WATCH_NAMES: tuple[str, ...] = (
    "mpirun",
    "mpiexec",
    "orted",
    "prted",
    "gdb",
    "odin_threads",
    "odin_mpi",
    "zig_threads",
    "zig_mpi",
    "rust_threads",
    "rust_mpi",
)


def discover_parallel_fixtures(
    repo_root: str | Path,
) -> dict[str, dict[str, Path | None]]:
    """Locate compiled Odin, Zig, and Rust threaded and MPI fixtures under
    build/bin/.
    """
    root = Path(repo_root).resolve()
    bin_dir = root / "build" / "bin"
    result: dict[str, dict[str, Path | None]] = {}
    for lang in LANGUAGES:
        t_cand = bin_dir / f"{lang}_threads"
        m_cand = bin_dir / f"{lang}_mpi"
        if not t_cand.is_file() and lang == "rust":
            alt = root / "hpc" / "rust" / "target" / "debug" / "rust_threads"
            if alt.is_file():
                t_cand = alt
        if not m_cand.is_file() and lang == "rust":
            alt = root / "hpc" / "rust" / "target" / "debug" / "rust_mpi"
            if alt.is_file():
                m_cand = alt
        result[lang] = {
            "threaded": t_cand if (t_cand.is_file() and os.access(t_cand, os.X_OK)) else None,
            "mpi": m_cand if (m_cand.is_file() and os.access(m_cand, os.X_OK)) else None,
        }
    return result


def build_session_launch_args(config_dir: str | Path) -> list[str]:
    """Return isolated GridLock CLI args without --ranks so top-toolbar np linkage
    is tested faithfully.
    """
    return ["--config-dir", str(config_dir)]


def configure_toolbar_rank_count(frame: Any, np_value: int) -> int:
    """Set Main Toolbar 'MPI Rank Count' (toolbarRankSpin) via AT-SPI2 Value
    interface and verify readback.
    """
    tb = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if tb is None:
        raise AssertionError("Main Toolbar not found")
    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
    if spin is None:
        raise AssertionError("Main Toolbar 'MPI Rank Count' spin button not found")
    readback = set_spin_value(spin, int(np_value))
    if int(round(readback)) != int(np_value):
        raise AssertionError(
            f"Expected toolbar MPI Rank Count readback {np_value}, got {readback}"
        )
    return int(round(readback))


def parse_poly_mpi_output(
    text: str,
    *,
    expected_lang: str,
    expected_size: int,
) -> dict[str, Any]:
    """Parse POLY_MPI lines and assert every rank 0..expected_size-1 matches
    expected_size and collective sum.
    """
    matches = [
        {
            "lang": m.group("lang"),
            "rank": int(m.group("rank")),
            "size": int(m.group("size")),
            "sum": int(m.group("sum")),
        }
        for m in POLY_MPI_LINE_RE.finditer(text or "")
        if m.group("lang") == expected_lang
    ]
    if not matches:
        raise AssertionError(
            f"No POLY_MPI lines found for lang={expected_lang} (expected size={expected_size})"
        )

    sizes_seen = sorted({m["size"] for m in matches})
    if sizes_seen != [expected_size]:
        raise AssertionError(
            f"Toolbar np linkage mismatch for lang={expected_lang}: expected size={expected_size}, "
            f"observed sizes={sizes_seen} (records={matches})"
        )

    ranks_seen = sorted({m["rank"] for m in matches})
    expected_ranks = list(range(expected_size))
    if ranks_seen != expected_ranks:
        raise AssertionError(
            f"Missing MPI ranks for lang={expected_lang}: expected {expected_ranks}, got {ranks_seen}"
        )

    expected_sum = expected_size * (expected_size + 1) // 2
    sums_seen = sorted({m["sum"] for m in matches})
    if sums_seen != [expected_sum]:
        raise AssertionError(
            f"Unexpected MPI_Allreduce sum for lang={expected_lang} (size={expected_size}): "
            f"expected {expected_sum}, got {sums_seen}"
        )

    return {
        "lang": expected_lang,
        "ranks_seen": ranks_seen,
        "sizes_seen": sizes_seen,
        "sums_seen": sums_seen,
        "records": matches,
    }


def count_observed_threads(labels: Sequence[str]) -> int:
    """Count distinct live threads from Call Stack thread combo items or OS
    Threads table cells.
    """
    tids: set[str] = set()
    lwps: set[str] = set()
    for raw in labels:
        s = str(raw or "").strip()
        if not s:
            continue
        for m in THREAD_ID_RE.finditer(s):
            if m.group("tid"):
                tids.add(m.group("tid"))
            if m.group("lwp"):
                lwps.add(m.group("lwp"))
    if tids:
        return len(tids)
    if lwps:
        return len(lwps)
    # Fallback: count non-idle distinct non-empty entries
    distinct = {str(x).strip() for x in labels if str(x).strip() and "[idle]" not in str(x).lower()}
    return len(distinct)


def snapshot_watched_pids(
    watch_names: Sequence[str] = ORPHAN_WATCH_NAMES,
) -> dict[int, str]:
    """Snapshot currently running /proc PIDs matching watch_names (read-only,
    never touches unrelated apps).
    """
    wanted = {n.lower() for n in watch_names}
    found: dict[int, str] = {}
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return found
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        low = comm.lower()
        if low in wanted or any(low.startswith(w[:15]) for w in wanted if len(w) >= 6):
            found[pid] = comm
    return found


def find_new_orphan_pids(
    before: Mapping[int, str],
    after: Mapping[int, str],
) -> dict[int, str]:
    """Return PIDs present in after that were NOT present in before."""
    return {pid: comm for pid, comm in after.items() if pid not in before}


def format_parallel_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table of all Odin, Zig, and Rust threaded and MPI
    E2E cases.
    """
    cols = ("language", "mode", "fixture", "toolbar_np", "observed", "result", "notes")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _select_bottom_tab(frame: Any, tab_name: str) -> Any:
    tab_lists = [
        tl
        for tl in find_all(frame, role="page tab list", max_depth=6)
        if find_all(tl, role="page tab", max_depth=2)
    ]
    tab_lists.sort(key=lambda tl: len(find_all(tl, role="page tab", max_depth=2)), reverse=True)
    if not tab_lists:
        raise AssertionError("Bottom page tab list not found")
    tab = find_first(tab_lists[0], role="page tab", name=tab_name, max_depth=2)
    if tab is None:
        raise AssertionError(f"Bottom tab '{tab_name}' not found")
    invoke_action(tab, "Press")
    return tab


def _read_program_output(frame: Any) -> str:
    split_root = find_first(frame, role="split pane", max_depth=3) or frame
    chunks: list[str] = []
    for node in find_all(split_root, role="text", max_depth=8):
        txt = _read_text_widget(node, 16000)
        if txt:
            chunks.append(txt)
    return "\n".join(chunks)


def _read_call_stack_thread_labels(frame: Any) -> list[str]:
    cs_panel = find_first(frame, role="panel", name="Call Stack", max_depth=3)
    if cs_panel is None:
        return []
    for combo in find_all(cs_panel, role="combo box", max_depth=6):
        cname = _safe_node_name(combo).strip()
        items = [
            _safe_node_name(it).strip()
            for it in find_all(combo, role="list item", max_depth=4)
            if _safe_node_name(it).strip()
        ]
        if cname.lower().startswith("thread") or any("thread" in it.lower() for it in items):
            return items
    return []


def _count_merged_stack_ranks(frame: Any) -> list[int]:
    cs_panel = find_first(frame, role="panel", name="Call Stack", max_depth=3)
    if cs_panel is None:
        return []
    merged_btn = find_first(cs_panel, role="check box", name="Merged parallel call stack mode", max_depth=6)
    merged_tree = find_first(cs_panel, role="tree", name="Merged parallel call stack tree", max_depth=6)
    if merged_btn is not None and not is_checked(merged_btn):
        invoke_action(merged_btn, "Press")
        time.sleep(0.25)
    if merged_tree is None:
        return []
    ranks: set[int] = set()
    for cell in find_all(merged_tree, role="table cell", max_depth=4):
        txt = _safe_node_name(cell)
        for m in re.finditer(r"\bRank\s+(\d+)\b", txt):
            ranks.add(int(m.group(1)))
        for m in re.finditer(r"\bRanks?\s+(\d+)\s*-\s*(\d+)\b", txt):
            lo, hi = int(m.group(1)), int(m.group(2))
            for r in range(lo, hi + 1):
                ranks.add(r)
        for m in re.finditer(r"\bR(\d+)\b", txt):
            ranks.add(int(m.group(1)))
    return sorted(ranks)


def _assert_no_new_orphans(
    before_pids: Mapping[int, str],
    *,
    wait_timeout: float = 8.0,
) -> None:
    deadline = time.monotonic() + wait_timeout
    leaked: dict[int, str] = {}
    while time.monotonic() <= deadline:
        leaked = find_new_orphan_pids(before_pids, snapshot_watched_pids())
        if not leaked:
            return
        time.sleep(0.15)
    raise AssertionError(f"Orphan processes leaked after session stop: {leaked}")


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
class TestGuiPolyglotParallelLive(unittest.TestCase):
    """Live AT-SPI2 E2E tests for Odin, Zig, and Rust multi-threading and toolbar
    np MPI linkage.
    """

    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._rows:
            print(f"\n[polyglot_parallel] Coverage Summary:\n{format_parallel_report(cls._rows)}\n", flush=True)

    def _run_threaded_case(self, lang: str) -> None:
        compiler = COMPILER_BINS[lang]
        if not shutil.which(compiler):
            self._rows.append(
                {
                    "language": lang,
                    "mode": "Threaded",
                    "fixture": f"build/bin/{lang}_threads",
                    "toolbar_np": "1",
                    "observed": "-",
                    "result": "SKIP",
                    "notes": f"{compiler} missing",
                }
            )
            self.skipTest(f"Compiler '{compiler}' not installed")

        fixtures = discover_parallel_fixtures(REPO_ROOT)
        bin_path = fixtures[lang]["threaded"]
        if bin_path is None:
            self.skipTest(f"Missing threaded fixture build/bin/{lang}_threads")

        before_pids = snapshot_watched_pids()
        with tempfile.TemporaryDirectory(prefix=f"gridlock-{lang}-threads-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            iso_bin = ws_dir / bin_path.name
            shutil.copy2(bin_path, iso_bin)

            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=ws_dir,
                target=iso_bin,
                extra_args=build_session_launch_args(cfg_dir),
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                try:
                    # Set toolbar np=1 explicitly (no CLI --ranks)
                    np_val = configure_toolbar_rank_count(sess.frame, 1)
                    self.assertEqual(np_val, 1)

                    _add_function_breakpoint(sess.frame, "threads_inspect_checkpoint")

                    tb = find_first(sess.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb)
                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                    cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                    self.assertIsNotNone(run_btn)
                    self.assertIsNotNone(step_over)
                    self.assertIsNotNone(cont_btn)

                    invoke_action(run_btn)
                    wait_for(
                        lambda: is_enabled(step_over)
                        and verify_call_stack_has_frame(sess.frame, "threads_inspect_checkpoint"),
                        timeout=18.0,
                        interval=0.25,
                        description=f"{lang} paused at threads_inspect_checkpoint",
                    )

                    dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2)
                    self.assertIsNotNone(dbg_btn)
                    if not is_checked(dbg_btn):
                        invoke_action(dbg_btn, "Press")
                        wait_for(lambda: is_checked(dbg_btn), timeout=3.0, interval=0.05, description="DEBUG active")

                    reg_info = wait_for(
                        lambda: verify_registers_populated(sess.frame),
                        timeout=6.0,
                        interval=0.2,
                        description=f"{lang} Registers populated",
                    )
                    self.assertGreaterEqual(reg_info["hex_count"], 1)
                    addr = parse_disasm_address_header(sess.frame)
                    self.assertRegex(addr, HEX_ADDR_RE)

                    # Verify >= 3 live threads (main + 2 barrier-held workers)
                    # in Call Stack Thread combo
                    thread_labels = wait_for(
                        lambda: (
                            lbls
                            if count_observed_threads(lbls := _read_call_stack_thread_labels(sess.frame)) >= 3
                            else None
                        ),
                        timeout=8.0,
                        interval=0.2,
                        description=f"{lang} >= 3 live threads in Call Stack Thread selector",
                    )
                    thread_count = count_observed_threads(thread_labels)
                    self.assertGreaterEqual(thread_count, 3)

                    # Exercise Step Over without crash or hang
                    invoke_action(step_over)
                    wait_for(
                        lambda: is_enabled(step_over),
                        timeout=8.0,
                        interval=0.2,
                        description=f"{lang} Step Over completed",
                    )

                    # Stop session cleanly while active and verify zero
                    # leftover child binary or gdb processes
                    _stop_session_if_active(sess.frame)
                finally:
                    _stop_session_if_active(sess.frame)

        _assert_no_new_orphans(before_pids)
        self._rows.append(
            {
                "language": lang,
                "mode": "Threaded",
                "fixture": f"build/bin/{bin_path.name}",
                "toolbar_np": "1",
                "observed": f"{thread_count} threads",
                "result": "PASS",
                "notes": f"DISASM={addr}, Step Over & clean Stop (0 orphans)",
            }
        )

    def _run_mpi_toolbar_np_case(self, lang: str) -> None:
        compiler = COMPILER_BINS[lang]
        if not shutil.which(compiler):
            self.skipTest(f"Compiler '{compiler}' not installed")
        if not shutil.which("mpirun"):
            self.skipTest("mpirun not installed")

        fixtures = discover_parallel_fixtures(REPO_ROOT)
        bin_path = fixtures[lang]["mpi"]
        if bin_path is None:
            self.skipTest(f"Missing MPI fixture build/bin/{lang}_mpi")

        second_np = 3 if (os.cpu_count() or 1) >= 3 else 1
        before_pids = snapshot_watched_pids()

        with tempfile.TemporaryDirectory(prefix=f"gridlock-{lang}-mpi-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            iso_bin = ws_dir / bin_path.name
            shutil.copy2(bin_path, iso_bin)

            # Launch WITHOUT --ranks so top-toolbar np linkage is strictly
            # exercised
            with GridLockSession(
                gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                workspace=ws_dir,
                target=iso_bin,
                extra_args=build_session_launch_args(cfg_dir),
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                try:
                    tb = find_first(sess.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb)
                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                    self.assertIsNotNone(run_btn)
                    self.assertIsNotNone(cont_btn)

                    # Pass 1: Set top toolbar MPI Rank Count to 2 via AT-SPI2
                    self.assertEqual(configure_toolbar_rank_count(sess.frame, 2), 2)
                    _add_function_breakpoint(sess.frame, "mpi_inspect_checkpoint")

                    invoke_action(run_btn)
                    wait_for(
                        lambda: verify_call_stack_has_frame(sess.frame, "mpi_inspect_checkpoint"),
                        timeout=20.0,
                        interval=0.25,
                        description=f"{lang} MPI np=2 paused at mpi_inspect_checkpoint",
                    )

                    dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2)
                    self.assertIsNotNone(dbg_btn)
                    if not is_checked(dbg_btn):
                        invoke_action(dbg_btn, "Press")
                        wait_for(lambda: is_checked(dbg_btn), timeout=3.0, interval=0.05, description="DEBUG active")

                    verify_registers_populated(sess.frame)
                    addr = parse_disasm_address_header(sess.frame)
                    self.assertRegex(addr, HEX_ADDR_RE)

                    merged_ranks = wait_for(
                        lambda: (rks if len(rks := _count_merged_stack_ranks(sess.frame)) >= 2 else None),
                        timeout=8.0,
                        interval=0.25,
                        description=f"{lang} Merged Call Stack showing >= 2 MPI ranks",
                    )
                    self.assertIn(0, merged_ranks)
                    self.assertIn(1, merged_ranks)

                    _select_bottom_tab(sess.frame, "Program Output")
                    if is_enabled(cont_btn):
                        invoke_action(cont_btn)

                    pass1_parsed = wait_for(
                        lambda: self._try_parse_mpi_output(_read_program_output(sess.frame), lang, 2),
                        timeout=18.0,
                        interval=0.3,
                        description=f"{lang} Program Output with POLY_MPI size=2 on ranks 0..1",
                    )
                    self.assertEqual(pass1_parsed["ranks_seen"], [0, 1])
                    self.assertEqual(pass1_parsed["sizes_seen"], [2])
                    _stop_session_if_active(sess.frame)

                    # Pass 2: Dynamically update top-toolbar MPI Rank Count
                    # inside the SAME GridLock session
                    prev_out = _read_program_output(sess.frame)
                    self.assertEqual(configure_toolbar_rank_count(sess.frame, second_np), second_np)
                    time.sleep(0.2)

                    invoke_action(run_btn)
                    wait_for(
                        lambda: verify_call_stack_has_frame(sess.frame, "mpi_inspect_checkpoint"),
                        timeout=22.0,
                        interval=0.25,
                        description=f"{lang} MPI dynamic np={second_np} paused at mpi_inspect_checkpoint",
                    )

                    _select_bottom_tab(sess.frame, "Program Output")
                    if is_enabled(cont_btn):
                        invoke_action(cont_btn)

                    def _parse_fresh_pass2() -> dict[str, Any] | None:
                        cur = _read_program_output(sess.frame)
                        fresh = cur[len(prev_out) :] if prev_out and cur.startswith(prev_out) else cur
                        return self._try_parse_mpi_output(fresh, lang, second_np)

                    pass2_parsed = wait_for(
                        _parse_fresh_pass2,
                        timeout=18.0,
                        interval=0.3,
                        description=f"{lang} Program Output with POLY_MPI size={second_np} after dynamic toolbar change",
                    )
                    self.assertEqual(pass2_parsed["ranks_seen"], list(range(second_np)))
                    self.assertEqual(pass2_parsed["sizes_seen"], [second_np])
                finally:
                    _stop_session_if_active(sess.frame)

        _assert_no_new_orphans(before_pids)
        self._rows.append(
            {
                "language": lang,
                "mode": "MPI",
                "fixture": f"build/bin/{bin_path.name}",
                "toolbar_np": f"2 -> {second_np}",
                "observed": f"ranks 0..1 (sum=3), 0..{second_np - 1} (sum={second_np * (second_np + 1) // 2})",
                "result": "PASS",
                "notes": f"MergedStack={merged_ranks}, dynamic toolbar np OK",
            }
        )

    @staticmethod
    def _try_parse_mpi_output(
        output_text: str,
        lang: str,
        expected_size: int,
    ) -> dict[str, Any] | None:
        try:
            return parse_poly_mpi_output(output_text, expected_lang=lang, expected_size=expected_size)
        except AssertionError:
            return None

    def test_01_odin_threads_live_inspection(self) -> None:
        self._run_threaded_case("odin")

    def test_02_zig_threads_live_inspection(self) -> None:
        self._run_threaded_case("zig")

    def test_03_rust_threads_live_inspection(self) -> None:
        self._run_threaded_case("rust")

    def test_04_odin_mpi_toolbar_np_linkage(self) -> None:
        self._run_mpi_toolbar_np_case("odin")

    def test_05_zig_mpi_toolbar_np_linkage(self) -> None:
        self._run_mpi_toolbar_np_case("zig")

    def test_06_rust_mpi_toolbar_np_linkage(self) -> None:
        self._run_mpi_toolbar_np_case("rust")


if __name__ == "__main__":
    unittest.main()
