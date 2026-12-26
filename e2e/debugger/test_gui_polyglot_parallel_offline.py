"""Offline unit tests for e2e/test_gui_polyglot_parallel.py (no display or
GridLock binary required).
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from e2e.debugger.test_gui_polyglot_parallel import (
    build_session_launch_args,
    configure_toolbar_rank_count,
    count_observed_threads,
    discover_parallel_fixtures,
    find_new_orphan_pids,
    format_parallel_report,
    parse_poly_mpi_output,
)


class _FakeValue:
    def __init__(self, initial: float = 8.0) -> None:
        self.currentValue = initial


class _FakeNode:
    def __init__(
        self,
        role: str,
        name: str,
        children: list[_FakeNode] | None = None,
        val: float | None = None,
    ) -> None:
        self._role = role
        self.name = name
        self._children = list(children or [])
        self._val = _FakeValue(val) if val is not None else None

    @property
    def childCount(self) -> int:
        return len(self._children)

    def __len__(self) -> int:
        return len(self._children)

    def __iter__(self) -> Any:
        return iter(self._children)

    def __getitem__(self, idx: int) -> _FakeNode:
        return self._children[idx]

    def getChildAtIndex(self, idx: int) -> _FakeNode:
        return self._children[idx]

    def getRoleName(self) -> str:
        return self._role

    def queryValue(self) -> Any:
        if self._val is None:
            raise NotImplementedError("Value interface unsupported")
        return self._val


class TestGuiPolyglotParallelOffline(unittest.TestCase):
    """Verify fixture discovery, toolbar np linkage args, POLY_MPI parser, thread
    parser, and orphan audit.
    """

    def test_discover_parallel_fixtures_finds_odin_zig_and_rust_bins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "build" / "bin"
            bin_dir.mkdir(parents=True)
            for name in ("odin_threads", "odin_mpi", "zig_threads", "zig_mpi", "rust_threads", "rust_mpi"):
                p = bin_dir / name
                p.write_bytes(b"\x7fELF")
                p.chmod(0o755)
            found = discover_parallel_fixtures(root)
            self.assertEqual(set(found.keys()), {"odin", "zig", "rust"})
            for lang in ("odin", "zig", "rust"):
                self.assertTrue(found[lang]["threaded"].is_file())
                self.assertTrue(found[lang]["mpi"].is_file())

    def test_toolbar_rank_spin_write_readback_and_no_cli_ranks_bypass(self) -> None:
        spin = _FakeNode("spin button", "MPI Rank Count", val=8.0)
        tb = _FakeNode("tool bar", "Main Toolbar", children=[spin])
        frame = _FakeNode("frame", "GridLock", children=[tb])

        observed = configure_toolbar_rank_count(frame, 2)
        self.assertEqual(observed, 2)
        self.assertEqual(spin.queryValue().currentValue, 2.0)

        observed_3 = configure_toolbar_rank_count(frame, 3)
        self.assertEqual(observed_3, 3)
        self.assertEqual(spin.queryValue().currentValue, 3.0)

        # Verify toolbar-linkage launch args NEVER pass --ranks
        args = build_session_launch_args("/tmp/fake_cfg")
        self.assertEqual(args, ["--config-dir", "/tmp/fake_cfg"])
        self.assertNotIn("--ranks", args)

    def test_parse_poly_mpi_output_validates_all_ranks_and_fails_on_size_mismatch(self) -> None:
        good_np2 = (
            "[Rank 0] POLY_MPI lang=rust rank=0 size=2 sum=3\n"
            "[Rank 1] POLY_MPI lang=rust rank=1 size=2 sum=3\n"
        )
        res = parse_poly_mpi_output(good_np2, expected_lang="rust", expected_size=2)
        self.assertEqual(res["ranks_seen"], [0, 1])
        self.assertEqual(res["sizes_seen"], [2])
        self.assertEqual(res["sums_seen"], [3])

        # Must fail loudly if GridLock ignored toolbar np=2 and launched size=1
        bad_size1 = "POLY_MPI lang=rust rank=0 size=1 sum=1\n"
        with self.assertRaises(AssertionError):
            parse_poly_mpi_output(bad_size1, expected_lang="rust", expected_size=2)

        # Must fail loudly if only 1 of 2 ranks reported
        missing_rank = "POLY_MPI lang=odin rank=0 size=2 sum=3\n"
        with self.assertRaises(AssertionError):
            parse_poly_mpi_output(missing_rank, expected_lang="odin", expected_size=2)

    def test_count_observed_threads_parses_distinct_threads(self) -> None:
        items = [
            "Thread 1 (LWP 10101) - threads_inspect_checkpoint",
            "Thread 2 (LWP 10102) - worker_proc",
            "Thread 3 (LWP 10103) - worker_proc",
        ]
        self.assertEqual(count_observed_threads(items), 3)

        table_cells = ["1", "LWP 101", "Stopped", "2", "LWP 102", "Sleeping", "3", "LWP 103", "Sleeping"]
        self.assertGreaterEqual(count_observed_threads(table_cells), 3)

    def test_find_new_orphan_pids_ignores_preexisting_processes(self) -> None:
        before = {1001: "gdb", 1002: "gridlock"}
        after = {1001: "gdb", 1002: "gridlock", 2050: "mpirun", 2051: "odin_mpi"}
        leaked = find_new_orphan_pids(before, after)
        self.assertEqual(leaked, {2050: "mpirun", 2051: "odin_mpi"})
        self.assertEqual(find_new_orphan_pids(before, before), {})

    def test_format_parallel_report_renders_table(self) -> None:
        tbl = format_parallel_report(
            [
                {
                    "language": "odin",
                    "mode": "Threaded",
                    "fixture": "build/bin/odin_threads",
                    "toolbar_np": "1",
                    "observed": "3 threads",
                    "result": "PASS",
                    "notes": "Step Over OK",
                },
                {
                    "language": "odin",
                    "mode": "MPI",
                    "fixture": "build/bin/odin_mpi",
                    "toolbar_np": "2 -> 3",
                    "observed": "ranks 0..1 (np=2), 0..2 (np=3)",
                    "result": "PASS",
                    "notes": "dynamic toolbar np verified",
                },
            ]
        )
        self.assertIn("odin_threads", tbl)
        self.assertIn("2 -> 3", tbl)
        self.assertIn("PASS", tbl)


if __name__ == "__main__":
    unittest.main()
