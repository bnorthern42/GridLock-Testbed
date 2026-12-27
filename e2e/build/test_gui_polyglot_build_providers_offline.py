#!/usr/bin/env python3
"""Offline unit tests for e2e/build/test_gui_polyglot_build_providers.py (`T-062`).

Validates disposable fixture generators (Bazel, Ninja, FPM, Spack, Xmake,
Cargo, Odin, Zig, and `[build.generic]`), sentinel checks, Odin
`.gridlock/settings.toml` persistence verification, and the opt-in
`GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` gate helper without launching GridLock.
"""

from __future__ import annotations

import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.build.test_gui_polyglot_build_providers import (  # noqa: E402
    EXTERNAL_TOOLCHAIN_ENV_VAR,
    format_polyglot_build_report,
    PROVIDER_FIXTURE_KEYS,
    run_opt_in_external_build,
    should_run_external_toolchains,
    verify_odin_settings_toml,
    verify_sentinel_state,
    write_cargo_project,
    write_generic_script_project,
    write_odin_project,
    write_provider_fixture,
    write_provider_stub_bin,
    write_zig_project,
)


class TestGuiPolyglotBuildProvidersOffline(unittest.TestCase):
    """Offline unit tests for polyglot build providers and trust-gate helpers."""

    def test_provider_fixture_generators_create_expected_manifests(self) -> None:
        """Bazel, Ninja, FPM, Spack, and Xmake generators write canonical markers."""
        expected_markers = {
            "bazel": ("MODULE.bazel", "BUILD.bazel"),
            "ninja": ("build.ninja",),
            "fpm": ("fpm.toml", "app/main.f90"),
            "spack": ("spack.yaml",),
            "xmake": ("xmake.lua", "src/main.c"),
        }
        with tempfile.TemporaryDirectory(prefix="gl_pb_off_prov_") as td:
            root = Path(td)
            self.assertEqual(set(PROVIDER_FIXTURE_KEYS), set(expected_markers.keys()))
            for key, rels in expected_markers.items():
                ws = root / f"ws_{key}"
                written = write_provider_fixture(ws, key)
                self.assertIn("manifest", written)
                for rel in rels:
                    self.assertTrue((ws / rel).is_file(), f"Missing {rel} for provider {key}")

    def test_cargo_odin_zig_and_generic_script_fixtures_and_sentinels(self) -> None:
        """Cargo, Odin, Zig, and `[build.generic]` fixtures write valid manifests and sentinels."""
        with tempfile.TemporaryDirectory(prefix="gl_pb_off_coz_") as td:
            root = Path(td)
            cargo_files = write_cargo_project(root / "ws_cargo", pkg_name="unit_rust_pkg")
            self.assertTrue(cargo_files["manifest"].is_file())
            self.assertIn("unit_rust_pkg", cargo_files["manifest"].read_text(encoding="utf-8"))

            odin_files = write_odin_project(root / "ws_odin", include_sentinel_tool=True)
            self.assertTrue((root / "ws_odin" / "ols.json").is_file())
            self.assertTrue((root / "ws_odin" / ".gridlock" / "settings.toml").is_file())
            verify_sentinel_state(odin_files["sentinel"], expect_exists=False)
            odin_files["sentinel"].write_text("TOUCHED\n", encoding="utf-8")
            verify_sentinel_state(odin_files["sentinel"], expect_exists=True)
            with self.assertRaises(AssertionError):
                verify_sentinel_state(odin_files["sentinel"], expect_exists=False)

            zig_files = write_zig_project(root / "ws_zig", pkg_name="unit_zig_pkg")
            self.assertTrue((root / "ws_zig" / "build.zig").is_file())
            self.assertIn("unit_zig_pkg", (root / "ws_zig" / "build.zig.zon").read_text(encoding="utf-8"))

            gen_files = write_generic_script_project(root / "ws_gen")
            ws_toml = tomllib.loads((root / "ws_gen" / ".gridlock" / "workspace.toml").read_text(encoding="utf-8"))
            self.assertEqual(ws_toml["build"]["generic"]["program"], "python3")
            self.assertTrue(gen_files["script"].is_file())
            verify_sentinel_state(gen_files["sentinel"], expect_exists=False)

            stub_dir = write_provider_stub_bin(root / "fake_bin")
            for tool in ("bazel", "ninja", "fpm", "spack", "xmake"):
                self.assertTrue((stub_dir / tool).is_file())

    def test_verify_odin_settings_toml_checks_persisted_keys(self) -> None:
        """verify_odin_settings_toml validates `[toolchain_build]` Odin settings."""
        with tempfile.TemporaryDirectory(prefix="gl_pb_off_odin_") as td:
            ws = Path(td)
            cfg_dir = ws / ".gridlock"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "settings.toml").write_text(
                '[toolchain_build]\nodin_vet = true\nodin_opt_mode = "none"\n',
                encoding="utf-8",
            )
            parsed = verify_odin_settings_toml(ws, expected_vet=True, expected_opt="none")
            self.assertTrue(parsed["odin_vet"])
            with self.assertRaises(AssertionError):
                verify_odin_settings_toml(ws, expected_vet=False, expected_opt="none")

    def test_external_toolchain_env_gate_and_report_formatter(self) -> None:
        """Opt-in external builds stay SKIP unless GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1."""
        self.assertEqual(EXTERNAL_TOOLCHAIN_ENV_VAR, "GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS")
        self.assertFalse(should_run_external_toolchains({}))
        self.assertFalse(should_run_external_toolchains({EXTERNAL_TOOLCHAIN_ENV_VAR: "0"}))
        self.assertTrue(should_run_external_toolchains({EXTERNAL_TOOLCHAIN_ENV_VAR: "1"}))

        with tempfile.TemporaryDirectory(prefix="gl_pb_off_gate_") as td:
            ws = Path(td)
            st_off, det_off = run_opt_in_external_build("cargo", ws, env={})
            self.assertEqual(st_off, "SKIP")
            self.assertIn(EXTERNAL_TOOLCHAIN_ENV_VAR, det_off)

            st_missing, det_missing = run_opt_in_external_build(
                "xmake",
                ws,
                env={EXTERNAL_TOOLCHAIN_ENV_VAR: "1"},
                which_fn=lambda _name: None,
            )
            self.assertEqual(st_missing, "SKIP")
            self.assertIn("xmake", det_missing)

        table = format_polyglot_build_report(
            [{"area": "generic_script", "check": "untrusted_block", "status": "PASS", "details": "sentinel absent"}]
        )
        self.assertIn("generic_script", table)
        self.assertIn("untrusted_block", table)
        self.assertIn("PASS", table)


if __name__ == "__main__":
    unittest.main()
