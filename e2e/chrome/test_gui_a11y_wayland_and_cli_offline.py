#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_a11y_wayland_and_cli.py.

Verifies unnamed interactive AT-SPI2 node auditing and CLI flag contract checks
without requiring a live display server.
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

from e2e.chrome.test_gui_a11y_wayland_and_cli import (  # noqa: E402
    DEFAULT_MAX_UNNAMED_NODES,
    PACKAGED_ARTIFACT_ENV_VARS,
    audit_unnamed_interactive_nodes,
    binary_has_host_lua,
    check_cli_matrix_result,
    check_verify_plugin_rejection,
    resolve_packaged_artifact_env,
    verify_perf_log_csv,
    verify_png_magic,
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

    def test_packaged_artifact_helpers_validate_env_png_and_verify_plugin(self) -> None:
        self.assertEqual(
            PACKAGED_ARTIFACT_ENV_VARS,
            ("GRIDLOCK_APPIMAGE", "GRIDLOCK_DEB_BIN", "GRIDLOCK_NIX_BIN"),
        )
        with tempfile.TemporaryDirectory(prefix="gl_pkg_offline_") as td:
            root = Path(td)
            fake_bin = root / "gridlock.AppImage"
            fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_bin.chmod(0o755)

            path_unset, reason_unset = resolve_packaged_artifact_env("GRIDLOCK_APPIMAGE", env={})
            self.assertIsNone(path_unset)
            self.assertIn("GRIDLOCK_APPIMAGE", reason_unset)

            path_missing, reason_missing = resolve_packaged_artifact_env(
                "GRIDLOCK_DEB_BIN", env={"GRIDLOCK_DEB_BIN": str(root / "missing")}
            )
            self.assertIsNone(path_missing)
            self.assertIn("GRIDLOCK_DEB_BIN", reason_missing)

            path_ok, reason_ok = resolve_packaged_artifact_env(
                "GRIDLOCK_NIX_BIN", env={"GRIDLOCK_NIX_BIN": str(fake_bin)}
            )
            self.assertEqual(path_ok, fake_bin.resolve())
            self.assertEqual(reason_ok, "")

            valid_png = root / "snap.png"
            valid_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
            self.assertTrue(verify_png_magic(valid_png)[0])

            bad_png = root / "bad.png"
            bad_png.write_bytes(b"NOT_A_PNG")
            self.assertFalse(verify_png_magic(bad_png)[0])
            self.assertFalse(verify_png_magic(root / "absent.png")[0])

            self.assertTrue(
                check_verify_plugin_rejection(1, "[FAIL] missing.so\n  error: does not exist", "")["ok"]
            )
            self.assertFalse(check_verify_plugin_rejection(0, "ok", "")["ok"])
            self.assertFalse(check_verify_plugin_rejection(-11, "", "")["ok"])

            perf_csv = root / "perf.csv"
            perf_csv.write_text("timestamp_ms,frame_ms,paint_ms,backend\n100,4.2,1.1,xcb\n", encoding="utf-8")
            self.assertTrue(verify_perf_log_csv(perf_csv)[0])
            bad_csv = root / "bad_perf.csv"
            bad_csv.write_text("col1,col2\n1,2\n", encoding="utf-8")
            self.assertFalse(verify_perf_log_csv(bad_csv)[0])
            self.assertFalse(verify_perf_log_csv(root / "missing.csv")[0])

            self.assertTrue(
                binary_has_host_lua(
                    "/nonexistent",
                    ldd_output="\tlibluajit-5.1.so.2 => /lib64/libluajit-5.1.so.2 (0x1)\n",
                )
            )
            self.assertFalse(
                binary_has_host_lua(
                    "/nonexistent",
                    ldd_output="\tlibluajit-5.1.so.2 => not found\n",
                )
            )


if __name__ == "__main__":
    unittest.main()
