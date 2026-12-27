#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_a11y_wayland_and_cli.py.

Verifies unnamed interactive AT-SPI2 node auditing and CLI flag contract checks
without requiring a live display server.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_a11y_wayland_and_cli import (  # noqa: E402
    DEFAULT_MAX_UNNAMED_NODES,
    audit_unnamed_interactive_nodes,
    check_cli_matrix_result,
)


class A11yWaylandAndCliOfflineTests(unittest.TestCase):
    def test_audit_unnamed_interactive_nodes_counts_and_enforces_ceiling(self) -> None:
        nodes = [
            {"role": "push button", "name": "Run", "accessible": ""},
            {"role": "text", "name": "", "accessible": "Filter files"},
            {"role": "check box", "name": "", "accessible": ""},  # unnamed interactive #1
            {"role": "spin button", "name": "   ", "accessible": ""},  # unnamed interactive #2
            {"role": "filler", "name": "", "accessible": ""},  # non-interactive container (ignored)
            {"role": "separator", "name": "", "accessible": ""},  # non-interactive (ignored)
            {"role": "combo box", "name": "Default Config", "accessible": ""},
        ]
        res = audit_unnamed_interactive_nodes(nodes, max_unnamed=3)
        self.assertEqual(res["total_interactive"], 5)
        self.assertEqual(res["unnamed_count"], 2)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["unnamed_samples"]), 2)

        res_fail = audit_unnamed_interactive_nodes(nodes, max_unnamed=1)
        self.assertFalse(res_fail["ok"])
        self.assertEqual(res_fail["unnamed_count"], 2)

        # Default ceiling must stay tightened at <= 10 (T-041).
        self.assertLessEqual(DEFAULT_MAX_UNNAMED_NODES, 10)
        eleven_unnamed = [{"role": "push button", "name": "", "accessible": ""} for _ in range(11)]
        default_res = audit_unnamed_interactive_nodes(eleven_unnamed)
        self.assertFalse(default_res["ok"])
        self.assertLessEqual(default_res["max_unnamed"], 10)

    def test_check_cli_matrix_result_validates_help_version_and_unknown_flags(self) -> None:
        # --help valid vs invalid
        self.assertTrue(check_cli_matrix_result("--help", 0, "Usage: gridlock [options]\nOptions:\n  --help", "")["ok"])
        self.assertFalse(check_cli_matrix_result("--help", 1, "Usage: gridlock", "err")["ok"])
        self.assertFalse(check_cli_matrix_result("--help", 0, "", "")["ok"])

        # --version valid vs invalid
        self.assertTrue(check_cli_matrix_result("--version", 0, "gridlock 0.18.1\n", "")["ok"])
        self.assertFalse(check_cli_matrix_result("--version", 0, "no version here", "")["ok"])
        self.assertFalse(check_cli_matrix_result("--version", 2, "gridlock 0.18.1", "err")["ok"])

        # unknown flag valid (non-zero + stderr) vs invalid (rc=0 or empty
        # stderr)
        self.assertTrue(
            check_cli_matrix_result("--unknown-xyz", 1, "", "gridlock: Unknown option 'unknown-xyz'.\n")["ok"]
        )
        self.assertFalse(check_cli_matrix_result("--unknown-xyz", 0, "", "")["ok"])
        self.assertFalse(check_cli_matrix_result("--unknown-xyz", 1, "", "")["ok"])


if __name__ == "__main__":
    unittest.main()
