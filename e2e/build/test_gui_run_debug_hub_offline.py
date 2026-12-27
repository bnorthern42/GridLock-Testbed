#!/usr/bin/env python3
"""Offline unit tests for e2e/build/test_gui_run_debug_hub.py (Prompt 118).

Validates legacy `Default Target` fixture generation, `Before Launch` TOML
ordering assertions, execution-target sentinel stubs, plaintext-password
prohibition checks, and the `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` gate helper.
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

from e2e.build.test_gui_run_debug_hub import (  # noqa: E402
    assert_zero_sentinels_tripped,
    EXEC_TARGET_STUB_TOOLS,
    EXPECTED_HUB_TEMPLATES,
    EXTERNAL_TOOLCHAIN_ENV_VAR,
    format_run_debug_hub_report,
    run_opt_in_container_lxd_probe,
    should_run_external_toolchains,
    verify_before_launch_steps_persisted,
    verify_execution_target_persisted,
    verify_no_plaintext_passwords_in_settings,
    write_exec_target_sentinel_stubs,
    write_legacy_default_target_workspace,
)


class TestGuiRunDebugHubOffline(unittest.TestCase):
    """Offline contract tests for Run/Debug Hub & Execution Target helpers."""

    def test_legacy_default_target_and_sentinel_stubs(self) -> None:
        """Legacy Default Target fixture and stub sentinels initialize cleanly."""
        with tempfile.TemporaryDirectory(prefix="gl_hub_off_") as td:
            root = Path(td)
            legacy = write_legacy_default_target_workspace(root / "ws")
            self.assertTrue(legacy["settings"].is_file())
            self.assertIn("--legacy-flag 7", legacy["settings"].read_text(encoding="utf-8"))

            sentinels = write_exec_target_sentinel_stubs(root / "bin", root / "sent")
            self.assertEqual(set(sentinels.keys()), set(EXEC_TARGET_STUB_TOOLS))
            assert_zero_sentinels_tripped(sentinels, context="initial")

            sentinels["ssh"].write_text("INVOKED ssh -oProxyCommand=x\n", encoding="utf-8")
            with self.assertRaises(AssertionError):
                assert_zero_sentinels_tripped(sentinels, context="tripped")

    def test_before_launch_and_execution_target_toml_validators(self) -> None:
        """TOML validators verify before_launch ordering, execution_target, and zero passwords."""
        with tempfile.TemporaryDirectory(prefix="gl_hub_toml_") as td:
            ws = Path(td)
            (ws / ".gridlock").mkdir()
            settings = ws / ".gridlock" / "settings.toml"
            settings.write_text(
                (
                    "[[launch_config]]\n"
                    'name = "Remote Profile"\n'
                    'execution_target = "remote"\n\n'
                    "[launch_config.execution_target_options]\n"
                    'host = "hpc-node.example.invalid"\n'
                    'auth_method = "ssh_agent"\n\n'
                    "[[launch_config.before_launch]]\n"
                    'kind = "check"\nlabel = "Check"\n\n'
                    "[[launch_config.before_launch]]\n"
                    'kind = "build"\nlabel = "Build"\n'
                ),
                encoding="utf-8",
            )
            steps = verify_before_launch_steps_persisted(ws, expected_kinds=("check", "build"))
            self.assertEqual(len(steps), 2)
            with self.assertRaises(AssertionError):
                verify_before_launch_steps_persisted(ws, expected_kinds=("build", "check"))

            matched = verify_execution_target_persisted(
                ws,
                expected_target="remote",
                expected_opts={"host": "hpc-node.example.invalid", "auth_method": "ssh_agent"},
            )
            self.assertEqual(matched["name"], "Remote Profile")
            verify_no_plaintext_passwords_in_settings(ws)

            settings.write_text(
                '[[launch_config]]\nname = "Bad"\n[launch_config.execution_target_options]\npassword = "leak"\n',
                encoding="utf-8",
            )
            with self.assertRaises(AssertionError):
                verify_no_plaintext_passwords_in_settings(ws)

    def test_external_toolchain_gate_and_report_formatting(self) -> None:
        """Opt-in container/LXD probes stay SKIP unless GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1."""
        self.assertIn("Rust (Cargo)", EXPECTED_HUB_TEMPLATES)
        self.assertIn("Custom Build Script", EXPECTED_HUB_TEMPLATES)
        self.assertFalse(should_run_external_toolchains({}))
        self.assertTrue(should_run_external_toolchains({EXTERNAL_TOOLCHAIN_ENV_VAR: "1"}))

        st_off, det_off = run_opt_in_container_lxd_probe("docker", env={})
        self.assertEqual(st_off, "SKIP")
        self.assertIn(EXTERNAL_TOOLCHAIN_ENV_VAR, det_off)

        st_miss, det_miss = run_opt_in_container_lxd_probe(
            "podman",
            env={EXTERNAL_TOOLCHAIN_ENV_VAR: "1"},
            which_fn=lambda _name: None,
        )
        self.assertEqual(st_miss, "SKIP")
        self.assertIn("podman", det_miss)

        tbl = format_run_debug_hub_report(
            [{"area": "RunOn", "check": "flag_injection", "status": "PASS", "details": "-oProxyCommand=x rejected"}]
        )
        self.assertIn("flag_injection", tbl)
        self.assertIn("PASS", tbl)


if __name__ == "__main__":
    unittest.main()
