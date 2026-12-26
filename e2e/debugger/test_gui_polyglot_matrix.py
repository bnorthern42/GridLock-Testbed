"""Live pyatspi GUI polyglot matrix test across C, C++, Fortran, ASM, Odin, Zig,
and Rust.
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
from typing import Any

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
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


HEX_ADDR_RE = re.compile(r"0x[0-9a-fA-F]+")

REPRESENTATIVE_CANDIDATES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("c", ("build/bin/c17_demo", "build/bin/c11_demo", "build/bin/c99_demo", "build/bin/c23_demo")),
    ("cpp", ("build/bin/cpp23_demo", "build/bin/cpp20_demo", "build/bin/cpp17_demo", "build/bin/cpp11_demo")),
    ("fortran", ("build/bin/fortran_demo",)),
    ("asm", ("build/bin/asm_host_demo", "build/bin/hpc_asm_parallel")),
    ("odin", ("build/bin/odin_demo",)),
    ("zig", ("build/bin/zig_demo",)),
    ("rust", ("build/bin/rust_demo", "rust/target/debug/rust_demo")),
)


def _is_executable_file(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _infer_language(binary_name: str) -> str:
    low = binary_name.lower()
    if "fortran" in low or low.endswith("_f90"):
        return "fortran"
    if "asm" in low:
        return "asm"
    if "odin" in low:
        return "odin"
    if "zig" in low:
        return "zig"
    if "rust" in low:
        return "rust"
    if "cpp" in low or "refactor" in low:
        return "cpp"
    return "c"


def _default_breakpoint_symbol(language: str, binary_name: str) -> str:
    if language == "zig" and binary_name == "zig_demo":
        return "_start"
    return "main"


def classify_target_args(target_path: str | Path) -> list[str]:
    """Return ['--ranks', '2'] for MPI/hybrid targets and [] for serial/threaded
    targets.
    """
    low = Path(target_path).name.lower()
    if "mpi" in low or "hybrid" in low:
        return ["--ranks", "2"]
    return []


def discover_polyglot_targets(
    repo_root: str | Path,
    *,
    full_matrix: bool = False,
) -> list[dict[str, Any]]:
    """Discover compiled polyglot demo binaries (1 per language family by default,
    or all when full_matrix=True).
    """
    root = Path(repo_root).resolve()
    discovered: list[dict[str, Any]] = []

    if not full_matrix:
        for lang, candidates in REPRESENTATIVE_CANDIDATES:
            for rel in candidates:
                abs_path = root / rel
                if _is_executable_file(abs_path):
                    discovered.append(
                        {
                            "language": lang,
                            "target": rel,
                            "breakpoint": _default_breakpoint_symbol(lang, abs_path.name),
                            "extra_args": classify_target_args(rel),
                        }
                    )
                    break
        return discovered

    seen_names: set[str] = set()
    search_dirs = [root / "build" / "bin", root / "rust" / "target" / "debug"]
    for directory in search_dirs:
        if not directory.is_dir():
            continue
        for entry in sorted(directory.iterdir()):
            if not _is_executable_file(entry):
                continue
            if entry.suffix in (".d", ".o", ".a", ".so"):
                continue
            if entry.name in seen_names:
                continue
            seen_names.add(entry.name)
            rel = entry.relative_to(root).as_posix()
            lang = _infer_language(entry.name)
            discovered.append(
                {
                    "language": lang,
                    "target": rel,
                    "breakpoint": _default_breakpoint_symbol(lang, entry.name),
                    "extra_args": classify_target_args(rel),
                }
            )
    return discovered


def format_polyglot_report(rows: list[dict[str, Any]]) -> str:
    """Format a concise per-language polyglot debug smoke table."""
    header = (
        f"{'language':<8} | {'target':<30} | {'stopped':<7} | {'disasm':<12} | {'registers':>9} | {'status':<6}"
    )
    sep = f"{'-' * 8}-+-{'-' * 30}-+-{'-' * 7}-+-{'-' * 12}-+-{'-' * 9}-+-{'-' * 6}"
    lines = [header, sep]
    for r in rows:
        lines.append(
            f"{str(r.get('language', '')):<8} | "
            f"{str(r.get('target', '')):<30} | "
            f"{('YES' if r.get('stopped') else 'NO'):<7} | "
            f"{str(r.get('disasm', '-')):<12} | "
            f"{int(r.get('registers', 0)):>9} | "
            f"{str(r.get('status', 'FAIL')):<6}"
        )
    return "\n".join(lines)


def _find_disasm_hex(frame: Any) -> str | None:
    for lbl in find_all(frame, role="label", max_depth=8):
        text = _safe_node_name(lbl)
        if text and ("@" in text or ".text" in text or "PC/SEEK:" in text):
            m = HEX_ADDR_RE.search(text)
            if m:
                return m.group(0)
    return None


def _count_register_hex_cells(frame: Any) -> int:
    reg_panel = find_first(frame, role="panel", name="Registers", max_depth=3)
    if reg_panel is None:
        return 0
    cells = [_safe_node_name(c) for c in find_all(reg_panel, role="table cell", max_depth=6)]
    return sum(1 for c in cells if HEX_ADDR_RE.search(c))


def _call_stack_non_empty(frame: Any) -> bool:
    cs_panel = find_first(frame, role="panel", name="Call Stack", max_depth=3)
    if cs_panel is None:
        return False
    cs_table = find_first(cs_panel, role="table", name="Call stack frames", max_depth=6)
    if cs_table is None:
        return False
    cells = [_safe_node_name(c).strip() for c in find_all(cs_table, role="table cell", max_depth=4)]
    return any(bool(c) for c in cells)


def _stop_if_active(frame: Any) -> None:
    tb = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if tb is None:
        return
    stop_btn = find_first(tb, role="button", name="Stop Session", max_depth=2)
    if stop_btn is not None and is_enabled(stop_btn):
        try:
            invoke_action(stop_btn)
            wait_for(lambda: not is_enabled(stop_btn), timeout=6.0, interval=0.1, description="Stop Session")
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    targets = discover_polyglot_targets(REPO_ROOT, full_matrix=False)
    if not targets:
        return False, "No compiled polyglot binaries found under build/bin/ or rust/target/debug/"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiPolyglotMatrixLive(unittest.TestCase):
    """Live AT-SPI2 debug smoke pass across every discovered language family in
    gridlock-testbed.
    """

    def test_polyglot_debug_smoke_matrix(self) -> None:
        full_matrix = os.environ.get("GRIDLOCK_FULL_MATRIX", "").strip() in ("1", "true", "TRUE", "yes")
        targets = discover_polyglot_targets(REPO_ROOT, full_matrix=full_matrix)
        self.assertGreater(len(targets), 0)

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        rows: list[dict[str, Any]] = []

        with tempfile.TemporaryDirectory(prefix="gridlock-polyglot-cfg-") as tmp:
            for idx, spec in enumerate(targets):
                cfg_dir = Path(tmp) / f"cfg_{idx}"
                ws_dir = Path(tmp) / f"ws_{idx}"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                extra_args = [*spec["extra_args"], "--config-dir", str(cfg_dir)]
                src_target = (REPO_ROOT / spec["target"]).resolve()
                iso_target = ws_dir / src_target.name
                shutil.copy2(src_target, iso_target)
                row = {
                    "language": spec["language"],
                    "target": spec["target"],
                    "stopped": False,
                    "disasm": "-",
                    "registers": 0,
                    "status": "FAIL",
                }

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=iso_target,
                    extra_args=extra_args,
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb)

                        if not spec["extra_args"]:
                            spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                            if spin is not None:
                                set_spin_value(spin, 1)

                        # Add entry breakpoint and wait until Breakpoints list
                        # reflects it before Run
                        bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                        bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                        bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                        bp_tree = find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
                        self.assertIsNotNone(bp_edit)
                        self.assertIsNotNone(bp_add)
                        self.assertIsNotNone(bp_tree)
                        set_text(bp_edit, spec["breakpoint"])
                        invoke_action(bp_add, "Press")
                        wait_for(
                            lambda sym=spec["breakpoint"]: any(
                                sym in _safe_node_name(c)
                                for c in find_all(bp_tree, role="table cell", max_depth=4)
                            ),
                            timeout=5.0,
                            interval=0.05,
                            description=f"breakpoint '{spec['breakpoint']}' committed in Breakpoints list",
                        )
                        time.sleep(0.15)

                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(step_over)
                        invoke_action(run_btn)

                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=15.0,
                            interval=0.2,
                            description=f"{spec['target']} stopped with call stack",
                        )
                        row["stopped"] = True

                        # Switch to DEBUG perspective to verify DISASM +
                        # Registers
                        dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2)
                        self.assertIsNotNone(dbg_btn)
                        invoke_action(dbg_btn, "Press")
                        wait_for(lambda: is_checked(dbg_btn), timeout=3.0, interval=0.05, description="DEBUG active")

                        disasm_addr = wait_for(
                            lambda: _find_disasm_hex(session.frame),
                            timeout=5.0,
                            interval=0.15,
                            description=f"DISASM hex address for {spec['target']}",
                        )
                        row["disasm"] = disasm_addr

                        reg_hex_count = wait_for(
                            lambda: (c if (c := _count_register_hex_cells(session.frame)) > 0 else None),
                            timeout=6.0,
                            interval=0.2,
                            description=f"Registers hex values for {spec['target']}",
                        )
                        row["registers"] = reg_hex_count

                        # Step once cleanly
                        invoke_action(step_over)
                        time.sleep(0.25)
                        row["status"] = "PASS"
                    finally:
                        _stop_if_active(session.frame)

                rows.append(row)

        report = format_polyglot_report(rows)
        print(f"\n{report}\n", flush=True)
        for r in rows:
            self.assertEqual(r["status"], "PASS", f"Polyglot smoke failed for {r}")


if __name__ == "__main__":
    unittest.main()
