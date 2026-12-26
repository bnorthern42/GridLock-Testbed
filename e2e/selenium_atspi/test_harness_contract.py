"""Offline behavioral contract tests for the Selenium AT-SPI harness.

Runnable via `python3 -m unittest` or `pytest` with zero live GUI dependencies.
"""

from __future__ import annotations

import importlib.util
import re
import unittest
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parent
REPO_ROOT = HARNESS_DIR.parents[1]


_SPEC = importlib.util.spec_from_file_location(
    "gridlock_atspi_selectors", HARNESS_DIR / "selectors.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_SELECTORS_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_SELECTORS_MOD)

ALL_SELECTORS = _SELECTORS_MOD.ALL_SELECTORS
resolve_fixture_path = _SELECTORS_MOD.resolve_fixture_path


class TestHarnessContract(unittest.TestCase):
    """Validates selector invariants, upstream GridLock objectName alignment, and
    fixture paths.
    """

    def test_all_selectors_are_valid_object_names(self) -> None:
        ident_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
        seen_ids: dict[str, str] = {}

        self.assertGreater(len(ALL_SELECTORS), 0, "ALL_SELECTORS must not be empty")
        for group_name, group in ALL_SELECTORS.items():
            self.assertGreater(len(group), 0, f"Selector group '{group_name}' must not be empty")
            for key, object_name in group.items():
                self.assertIsInstance(object_name, str)
                self.assertTrue(
                    bool(ident_re.match(object_name)),
                    f"Selector {group_name}.{key}='{object_name}' must be a valid whitespace-free Qt objectName",
                )
                qualified = f"{group_name}.{key}"
                self.assertNotIn(
                    object_name,
                    seen_ids,
                    f"Duplicate objectName '{object_name}' shared by {qualified} and {seen_ids.get(object_name)}",
                )
                seen_ids[object_name] = qualified

    def test_all_selectors_exist_in_sibling_gridlock_ui_source(self) -> None:
        """Cross-check every registered objectName against sibling
        ../Gridlock/src/ui/ to prevent selector drift.
        """
        sibling_ui: Path | None = None
        for sibling_name in ("Gridlock", "GridLock"):
            cand = (REPO_ROOT.parent / sibling_name / "src" / "ui").resolve()
            if cand.is_dir():
                sibling_ui = cand
                break
        if sibling_ui is None:
            self.skipTest("Sibling GridLock source tree not present; skipping upstream objectName cross-check")

        obj_name_re = re.compile(
            r'(?:setObjectName\s*\(\s*(?:QStringLiteral\s*\(\s*)?|'
            r'addLazyBottomTab\s*\(\s*QStringLiteral\s*\(\s*|'
            r'wrapIconToolBtn\s*\([^,]+,\s*QStringLiteral\s*\(\s*)'
            r'"([A-Za-z_][A-Za-z0-9_]*)"'
        )
        known_object_names: set[str] = set()
        for src_file in sibling_ui.rglob("*"):
            if src_file.suffix not in (".cpp", ".hpp", ".h"):
                continue
            try:
                text = src_file.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            known_object_names.update(obj_name_re.findall(text))

        self.assertGreater(
            len(known_object_names),
            50,
            f"Expected >50 discovered Qt objectNames in {sibling_ui}, found {len(known_object_names)}",
        )
        stale: list[str] = []
        for group_name, group in ALL_SELECTORS.items():
            for key, object_name in group.items():
                if object_name not in known_object_names:
                    stale.append(f"{group_name}.{key}='{object_name}'")
        self.assertEqual(
            stale,
            [],
            f"Stale selenium_atspi selectors not found in {sibling_ui}: {stale}",
        )

    def test_smoke_gui_selector_lookups_match_registry_keys(self) -> None:
        """Ensure every GROUP['key'] reference in test_smoke_gui.py resolves in
        selectors.py.
        """
        smoke_src = (HARNESS_DIR / "test_smoke_gui.py").read_text(encoding="utf-8")
        group_map = {
            "MAIN_WINDOW": _SELECTORS_MOD.MAIN_WINDOW,
            "RUN_DEBUG_CONTROLS": _SELECTORS_MOD.RUN_DEBUG_CONTROLS,
            "SERVER_RACK": _SELECTORS_MOD.SERVER_RACK,
            "INSPECTOR_DOCKS": _SELECTORS_MOD.INSPECTOR_DOCKS,
            "GIT_DOCK": _SELECTORS_MOD.GIT_DOCK,
            "COMMAND_PALETTE": _SELECTORS_MOD.COMMAND_PALETTE,
        }
        lookup_re = re.compile(
            r'\b(MAIN_WINDOW|RUN_DEBUG_CONTROLS|SERVER_RACK|INSPECTOR_DOCKS|GIT_DOCK|COMMAND_PALETTE)\["([^"]+)"\]'
        )
        matches = lookup_re.findall(smoke_src)
        self.assertGreater(len(matches), 0, "Expected selector lookups in test_smoke_gui.py")
        missing = [f"{grp}[{key!r}]" for grp, key in matches if key not in group_map[grp]]
        self.assertEqual(missing, [], f"Broken selector lookups in test_smoke_gui.py: {missing}")

    def test_resolve_fixture_path_accepts_real_testbed_fixtures(self) -> None:
        expected_fixtures = [
            "c/c17/main.c",
            "hpc/c/mpi_halo.c",
            "hpc/c/omp_parallel.c",
            ".gridlock/project.toml",
        ]
        for rel in expected_fixtures:
            resolved = resolve_fixture_path(REPO_ROOT, rel)
            self.assertTrue(resolved.is_file(), f"Expected fixture file to exist: {resolved}")
            self.assertEqual(resolved.relative_to(REPO_ROOT).as_posix(), rel)

    def test_resolve_fixture_path_rejects_missing_and_traversal_paths(self) -> None:
        with self.assertRaises(FileNotFoundError):
            resolve_fixture_path(REPO_ROOT, "c/c17/nonexistent_fixture.c")

        for bad_path in ("", "   ", "../etc/passwd", "c/../../etc/passwd", "/etc/passwd"):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for '{bad_path}'"):
                resolve_fixture_path(REPO_ROOT, bad_path)


if __name__ == "__main__":
    unittest.main()
