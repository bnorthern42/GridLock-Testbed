"""Offline unit tests for e2e/test_gui_sessions_and_resilience.py (no live display required)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    detect_child_orphans,
    prepare_corrupt_config_dir,
    verify_session_file_created,
)


class TestGuiSessionsAndResilienceOffline(unittest.TestCase):
    """Covers corrupt config fixture setup, session file validation, and orphan PID diffing."""

    def test_prepare_corrupt_config_dir_writes_malformed_settings_toml(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-corrupt-cfg-") as tmp:
            cfg_dir = prepare_corrupt_config_dir(Path(tmp) / "broken_cfg")
            self.assertTrue(cfg_dir.is_dir())
            settings_path = cfg_dir / "settings.toml"
            self.assertTrue(settings_path.is_file())
            content = settings_path.read_text(encoding="utf-8")
            self.assertIn("[broken = {{{", content)

    def test_verify_session_file_created_checks_existence_and_non_empty(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-sess-chk-") as tmp:
            root = Path(tmp)
            missing = root / "missing.toml"
            empty = root / "empty.toml"
            valid = root / "valid.toml"

            empty.write_text("", encoding="utf-8")
            valid.write_text('[session]\nwatched = ["argc"]\n', encoding="utf-8")

            self.assertFalse(verify_session_file_created(missing))
            self.assertFalse(verify_session_file_created(empty))
            self.assertTrue(verify_session_file_created(valid))

    def test_detect_child_orphans_identifies_newly_leaked_pids(self) -> None:
        before = {101: "gdb", 202: "orted"}
        after_clean = {101: "gdb", 202: "orted"}
        after_leaked = {101: "gdb", 202: "orted", 303: "mpirun", 404: "prted"}

        self.assertEqual(detect_child_orphans(before, after_clean), [])
        leaked = detect_child_orphans(before, after_leaked)
        self.assertEqual(sorted(leaked), [(303, "mpirun"), (404, "prted")])


if __name__ == "__main__":
    unittest.main()
