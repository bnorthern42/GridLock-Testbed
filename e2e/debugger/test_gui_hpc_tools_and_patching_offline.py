"""Offline unit tests for e2e/test_gui_hpc_tools_and_patching.py (no live display
required).
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.debugger.test_gui_hpc_tools_and_patching import (  # noqa: E402
    check_decluttered_register_columns,
    check_trace_sanitized,
    check_trace_secrets_redacted,
    check_widget_bounds_no_clip_or_overlap,
    find_caliper_fixtures,
    parse_gdb_hex_bytes,
    parse_mem_diff_has_divergence,
    verify_evaluator_output,
)


class TestGuiHpcToolsAndPatchingOffline(unittest.TestCase):
    """Covers Caliper fixture discovery, trace sanitization checks, and evaluator
    token verification.
    """

    def test_find_caliper_fixtures_empty_and_populated(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-cali-disc-") as tmp:
            root = Path(tmp)
            self.assertEqual(find_caliper_fixtures(root), [])

            nested = root / "hpc" / "caliper"
            nested.mkdir(parents=True, exist_ok=True)
            (nested / "matmul.cali").write_text("cali_version=2\n", encoding="utf-8")
            (nested / "notes.txt").write_text("ignore me\n", encoding="utf-8")
            (root / "top_level.cali").write_text("cali_version=2\n", encoding="utf-8")

            found = find_caliper_fixtures(root)
            rels = [p.relative_to(root).as_posix() for p in found]
            self.assertEqual(rels, ["hpc/caliper/matmul.cali", "top_level.cali"])

    def test_check_trace_sanitized_flags_user_home_and_accepts_redacted_trace(self) -> None:
        leaked_path = "/".join(["", "home", "alice", "Projects", "secret", "main.c"])
        dirty_trace = f'~"#0 main () at {leaked_path}:12\\n"\n'
        ok_dirty, leaks = check_trace_sanitized(dirty_trace)
        self.assertFalse(ok_dirty)
        self.assertGreaterEqual(len(leaks), 1)
        self.assertIn("alice", leaks[0])

        clean_trace = (
            "# GridLock Sanitized GDB/MI Trace\n"
            '~"#0 main () at <HOME>/Projects/gridlock-testbed/hpc/c/mpi_halo.c:42\\n"\n'
            '100^done,value="3"\n'
        )
        ok_clean, leaks_clean = check_trace_sanitized(clean_trace)
        self.assertTrue(ok_clean)
        self.assertEqual(leaks_clean, [])

    def test_verify_evaluator_output_matches_expected_tokens(self) -> None:
        self.assertTrue(verify_evaluator_output("1 + 2\n  => $1 = 3\n", "3"))
        self.assertTrue(verify_evaluator_output("Rank 0: argc = 1 (int)", "1"))
        self.assertFalse(verify_evaluator_output("1 + 2\n  => 42\n", "3"))
        self.assertFalse(verify_evaluator_output("", "3"))

    def test_check_trace_secrets_redacted_and_patch_diff_parsers(self) -> None:
        dirty = '-> 42-gdb-set environment API_KEY=super_secret_token_98765\n'
        ok_dirty, leaked = check_trace_secrets_redacted(dirty, ["super_secret_token_98765"])
        self.assertFalse(ok_dirty)
        self.assertEqual(leaked, ["super_secret_token_98765"])

        clean = '-> 42-gdb-set environment API_KEY=<REDACTED>\n'
        ok_clean, leaked_clean = check_trace_secrets_redacted(clean, ["super_secret_token_98765"])
        self.assertTrue(ok_clean)
        self.assertEqual(leaked_clean, [])

        self.assertEqual(
            parse_gdb_hex_bytes("0x400503 <main>:\t0x55\t0x48\t0x89\t0xe5\n"),
            ["0x55", "0x48", "0x89", "0xe5"],
        )
        self.assertTrue(parse_mem_diff_has_divergence("Diff Rank 0 vs Rank 1: 4 differing byte(s)\n0x00 != 0x01"))
        self.assertTrue(parse_mem_diff_has_divergence("Rank 1 (4 diffs)"))
        self.assertTrue(
            parse_mem_diff_has_divergence(
                "Rank 1 @ 0x7fffffffd840 (16 bytes)\n"
                "OFFSET       BASELINE (Int32)            TARGET (Int32)\n"
                "+0x0000  0                        1\n"
                "+0x0004  2                        2\n"
            )
        )
        self.assertTrue(
            parse_mem_diff_has_divergence(
                "Rank 1 @ 0x7fffffffd840 (8 bytes)\n"
                "OFFSET       BASELINE (8B)              | TARGET (8B)\n"
                "+0x0000  00 00 00 00 02 00 00 00  | 01 00 00 00 02 00 00 00\n"
            )
        )
        self.assertFalse(parse_mem_diff_has_divergence("0 differing bytes (identical)"))
        self.assertFalse(parse_mem_diff_has_divergence("Rank 1 (identical)"))
        self.assertFalse(parse_mem_diff_has_divergence("0x7fffffffd840: 00 01 02 03 04 05 06 07"))
        self.assertFalse(
            parse_mem_diff_has_divergence(
                "Rank 1 @ 0x7fffffffd840 (16 bytes)\n"
                "OFFSET       BASELINE (Int32)            TARGET (Int32)\n"
                "+0x0000  2                        2\n"
                "+0x0004  10                       10\n"
            )
        )
        self.assertFalse(
            parse_mem_diff_has_divergence(
                "Rank 1 @ 0x7fffffffd840 (8 bytes)\n"
                "OFFSET       BASELINE (8B)              | TARGET (8B)\n"
                "+0x0000  00 00 00 00 02 00 00 00  | 00 00 00 00 02 00 00 00\n"
            )
        )

    def test_decluttered_register_columns_and_bounds_overlap_checks(self) -> None:
        """T-069: Verify clean 2-column SIMD headers and zero clip/overlap geometry."""
        check_decluttered_register_columns(["REGISTER / LANE", "VALUE / DECODED"])
        with self.assertRaises(AssertionError):
            check_decluttered_register_columns(["REGISTER / LANE"])
        with self.assertRaises(AssertionError):
            check_decluttered_register_columns(
                ["REGISTER / LANE", "VALUE / DECODED", "EXTRA_CLUTTER"]
            )

        parent = (100, 50, 320, 300)
        clean_children = [
            ("filter", (104, 54, 140, 24)),
            ("lane_combo", (250, 54, 90, 24)),
            ("tree", (104, 86, 312, 240)),
        ]
        issues = check_widget_bounds_no_clip_or_overlap(parent, clean_children)
        self.assertEqual(issues, [])

        clipped_children = [
            ("filter", (104, 54, 340, 24)),
        ]
        clip_issues = check_widget_bounds_no_clip_or_overlap(parent, clipped_children)
        self.assertTrue(any("clip" in msg.lower() for msg in clip_issues))

        overlapping_children = [
            ("btn_a", (104, 54, 100, 24)),
            ("btn_b", (150, 58, 100, 24)),
        ]
        ov_issues = check_widget_bounds_no_clip_or_overlap(parent, overlapping_children)
        self.assertTrue(any("overlap" in msg.lower() for msg in ov_issues))

        collapsed_children = [("empty_ctrl", (104, 54, 0, 24))]
        col_issues = check_widget_bounds_no_clip_or_overlap(parent, collapsed_children)
        self.assertTrue(any("collapsed" in msg.lower() for msg in col_issues))


if __name__ == "__main__":
    unittest.main()
