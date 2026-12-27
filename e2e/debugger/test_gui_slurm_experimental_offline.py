#!/usr/bin/env python3
"""Offline unit tests for e2e/debugger/test_gui_slurm_experimental.py (T-045).

Validates ``verify_sbatch_script`` directive and target path matching,
disposable ``.sbatch`` fixture and dry-run ``sbatch`` capture stub generation,
and ``debugger.conf`` INI parsing without requiring a display or live SLURM.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.debugger.test_gui_slurm_experimental import (  # noqa: E402
    parse_debugger_conf_value,
    verify_sbatch_script,
    write_capture_sbatch_stub,
    write_disposable_target_binary,
    write_sbatch_template_fixture,
)


class TestGuiSlurmExperimentalOffline(unittest.TestCase):
    """Offline contract tests for experimental SLURM helpers."""

    def test_verify_sbatch_script_accepts_exact_ntasks_nodes_and_target(self) -> None:
        """Accepts a valid staged sbatch script with exact directives and target."""
        script = (
            "#!/bin/bash\n"
            "#SBATCH --job-name=e2e_slurm_probe\n"
            "#SBATCH --partition=batch\n"
            "#SBATCH --nodes=2\n"
            "#SBATCH --ntasks=8\n"
            "#SBATCH --cpus-per-task=1\n"
            "export GRIDLOCK_GDBSERVER_BASE_PORT=2345\n"
            'srun "/tmp/stage/gridlock_gdbserver_wrap.sh" "/tmp/work/slurm_probe_target"\n'
        )
        ok, errors = verify_sbatch_script(
            script, 8, 2, "/tmp/work/slurm_probe_target"
        )
        self.assertTrue(ok, f"Unexpected errors: {errors}")
        self.assertEqual(errors, [])

    def test_verify_sbatch_script_rejects_missing_or_mismatched_directives(self) -> None:
        """Rejects scripts missing --ntasks, --nodes, shebang, or target path."""
        script = (
            "#!/bin/bash\n"
            "#SBATCH --nodes=1\n"
            "#SBATCH --ntasks=4\n"
            'srun "/tmp/work/wrong_binary"\n'
        )
        ok, errors = verify_sbatch_script(
            script, 8, 2, "/tmp/work/slurm_probe_target"
        )
        self.assertFalse(ok)
        joined = "\n".join(errors)
        self.assertIn("--nodes=2", joined)
        self.assertIn("--ntasks=8", joined)
        self.assertIn("/tmp/work/slurm_probe_target", joined)

    def test_verify_sbatch_script_ignores_target_only_in_comments(self) -> None:
        """Requires target binary to appear on a non-comment execution line."""
        script = (
            "#!/bin/bash\n"
            "#SBATCH --nodes=2\n"
            "#SBATCH --ntasks=8\n"
            "# comment mentioning /tmp/work/slurm_probe_target only\n"
            "echo done\n"
        )
        ok, errors = verify_sbatch_script(
            script, 8, 2, "/tmp/work/slurm_probe_target"
        )
        self.assertFalse(ok)
        self.assertTrue(any("target" in err.lower() for err in errors))

    def test_verify_sbatch_script_optional_ntasks_per_node_preview_mode(self) -> None:
        """Allows --ntasks-per-node*nodes==ntasks only when explicitly opted in."""
        template_script = (
            "#!/bin/bash\n"
            "#SBATCH --nodes=2\n"
            "#SBATCH --ntasks-per-node=4\n"
            'srun "{FILE}"\n'
        )
        ok_strict, strict_errors = verify_sbatch_script(
            template_script, 8, 2, "{FILE}"
        )
        self.assertFalse(ok_strict)
        self.assertTrue(any("--ntasks=8" in err for err in strict_errors))

        ok_preview, preview_errors = verify_sbatch_script(
            template_script, 8, 2, "{FILE}", allow_ntasks_per_node=True
        )
        self.assertTrue(ok_preview, f"Unexpected preview errors: {preview_errors}")

    def test_write_fixtures_and_dry_run_capture_sbatch_stub(self) -> None:
        """Generates executable target, sbatch template, and dry-run stub."""
        with tempfile.TemporaryDirectory(prefix="gl_slurm_off_") as td:
            root = Path(td)
            target_bin = write_disposable_target_binary(root)
            self.assertTrue(target_bin.is_file())
            self.assertEqual(target_bin.suffix, "")
            self.assertTrue(os.access(target_bin, os.X_OK))

            tpl_path = write_sbatch_template_fixture(root, ntasks=8, nodes=2)
            tpl_text = tpl_path.read_text(encoding="utf-8")
            ok, errors = verify_sbatch_script(tpl_text, 8, 2, "{FILE}")
            self.assertTrue(ok, f"Template errors: {errors}")

            capture_log = root / "captured_sbatch.txt"
            stub = write_capture_sbatch_stub(root, capture_log)
            self.assertTrue(stub.is_file())
            self.assertTrue(bool(stub.stat().st_mode & stat.S_IXUSR))

            proc = subprocess.run(
                [str(stub), "--parsable", str(tpl_path)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("dry-run", proc.stderr.lower())
            captured = capture_log.read_text(encoding="utf-8")
            self.assertIn(str(tpl_path), captured)
            self.assertIn("#SBATCH --ntasks=8", captured)

    def test_parse_debugger_conf_value_reads_qsettings_ini(self) -> None:
        """Parses QSettings IniFormat keys from isolated debugger.conf."""
        with tempfile.TemporaryDirectory(prefix="gl_slurm_ini_") as td:
            conf = Path(td) / "debugger.conf"
            conf.write_text(
                "[hpc]\n"
                "enable_slurm_menu=true\n"
                "\n"
                "[slurm]\n"
                "nodes=2\n"
                "tasks_per_node=4\n",
                encoding="utf-8",
            )
            self.assertEqual(
                parse_debugger_conf_value(conf, "hpc", "enable_slurm_menu"),
                "true",
            )
            self.assertEqual(
                parse_debugger_conf_value(conf, "slurm", "nodes"),
                "2",
            )
            self.assertIsNone(
                parse_debugger_conf_value(conf, "slurm", "missing_key")
            )


if __name__ == "__main__":
    unittest.main()
