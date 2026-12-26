"""Failure clustering, error normalization, stability, and environment triage
helpers.
"""

from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.report_coverage import (  # noqa: E402
    ERROR_LINE_RE,
    HEX_ADDR_RE,
    ISO_TS_RE,
    PID_KV_RE,
    PID_SPACE_RE,
    TMP_PATH_RE,
    USER_HOME_RE,
    _strip_user_home_paths,
)


def normalize_error_signature(text: str) -> str:
    """Extract and normalize a root error signature for failure clustering.

    Args:
        text: Combined error stdout/stderr text.

    Returns:
        Normalized error signature with PIDs, hex addresses, and timestamps
        stripped.
    """
    raw = str(text or "").strip()
    if not raw:
        return "(no error output)"

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    chosen = ""
    for line in reversed(lines):
        if ERROR_LINE_RE.search(line):
            chosen = line
            break
    if not chosen:
        for line in reversed(lines):
            if not set(line) <= set("-= _"):
                chosen = line
                break
    if not chosen:
        chosen = lines[-1]

    sig = ISO_TS_RE.sub("<TS>", chosen)
    sig = HEX_ADDR_RE.sub("<HEX>", sig)
    sig = PID_KV_RE.sub(r"\1<PID>", sig)
    sig = PID_SPACE_RE.sub(r"\1<PID>", sig)
    sig = TMP_PATH_RE.sub("/tmp/<TMP>", sig)
    sig = USER_HOME_RE.sub("<HOME>", sig)
    sig = re.sub(r"\s+", " ", sig).strip()
    if len(sig) > 180:
        sig = sig[:177] + "..."
    return sig


def build_repro_command(
    suite: str,
    case_name: str,
    gridlock_bin: str = "",
    *,
    profile: str = "",
) -> str:
    """Build a portable copy-pasteable shell repro command.

    Args:
        suite: Suite identifier (``gui_e2e``, ``validate``, ``matrix``,
            ``lua``).
        case_name: Specific test case or suite filename stem.
        gridlock_bin: GridLock binary path recorded in the run.
        profile: Optional matrix profile name.

    Returns:
        Portable shell command string free of user-home paths.
    """
    raw_gl = str(gridlock_bin or "").strip()
    if (
        not raw_gl
        or raw_gl == "(auto/unset)"
        or USER_HOME_RE.search(raw_gl)
        or ".cache/bazel" in raw_gl
    ):
        gl_ref = "../Gridlock/bazel-bin/gridlock"
    else:
        gl_ref = raw_gl

    s = str(suite or "").strip()
    name = str(case_name or "").strip()
    prof = str(profile or "").strip()

    if s == "gui_e2e":
        if re.fullmatch(r"test_gui_[A-Za-z0-9_]+", name):
            rel_path = f"e2e/{name}.py"
            try:
                from e2e.run_all_gui_tests import EXHAUSTIVE_GUI_SUITES

                rel_path = dict(EXHAUSTIVE_GUI_SUITES).get(name, rel_path)
            except ImportError:
                # Fall back to flat path if e2e runner module is unavailable.
                pass
            return f"CI=true GRIDLOCK_BIN={gl_ref} python3 -m unittest -v {rel_path}"
        if name == "pyatspi_smoke":
            return f"CI=true GRIDLOCK_BIN={gl_ref} ./e2e/pyatspi_smoke.py"
        return f"CI=true GRIDLOCK_BIN={gl_ref} ./scripts/run_gui_e2e.sh"
    if s == "validate":
        return "CI=true ./scripts/validate_repo.sh"
    if s == "matrix":
        if prof and re.fullmatch(r"[A-Za-z0-9._-]+", prof):
            return f"CI=true GRIDLOCK_BIN={gl_ref} ./scripts/run_matrix.sh --profile {prof}"
        return f"CI=true GRIDLOCK_BIN={gl_ref} ./scripts/run_matrix.sh"
    if s == "lua":
        return f"CI=true GRIDLOCK_BIN={gl_ref} python3 qa/qa_runner.py --suite lua"
    return f"CI=true GRIDLOCK_BIN={gl_ref} python3 qa/qa_runner.py --suite {s or 'all'}"


def extract_skip_reason(tc: dict[str, Any]) -> str:
    """Extract a concise human-readable skip reason from a skipped test case.

    Args:
        tc: Test case record dictionary with ``profile``, ``stdout``, and
            ``stderr``.

    Returns:
        Concise human-readable skip reason string.
    """
    prof = str(tc.get("profile") or "")
    combined = f"{tc.get('stdout') or ''}\n{tc.get('stderr') or ''}"
    if "dry-run" in prof.lower() or "dry-run" in combined.lower():
        return "dry-run mode"
    m = re.search(r"SKIP\s*\(([^)\n]{1,100})\)", combined)
    if m:
        return _strip_user_home_paths(m.group(1).strip())
    for line in combined.splitlines():
        clean = line.strip()
        if not clean:
            continue
        low = clean.lower()
        if any(
            kw in low
            for kw in ("not installed", "not built", "not found", "missing", "skip", "unavailable", "hidden")
        ):
            out = _strip_user_home_paths(clean)
            return out[:117] + "..." if len(out) > 120 else out
    return "skipped (no explicit reason logged)"


def cluster_failures(
    test_cases: Sequence[dict[str, Any]],
    *,
    gridlock_bin: str = "",
) -> list[dict[str, Any]]:
    """Group failing test cases sharing the same normalized error signature.

    Args:
        test_cases: Sequence of test case dictionaries for a run.
        gridlock_bin: GridLock binary path used for repro commands.

    Returns:
        List of failure-cluster dictionaries sorted by frequency descending.
    """
    buckets: dict[str, list[dict[str, Any]]] = {}
    for tc in test_cases:
        if str(tc.get("status", "")) != "FAIL":
            continue
        source_err = str(tc.get("stderr") or "").strip() or str(tc.get("stdout") or "").strip()
        sig = normalize_error_signature(source_err or str(tc.get("name", "")))
        buckets.setdefault(sig, []).append(dict(tc))

    clusters: list[dict[str, Any]] = []
    for sig, items in buckets.items():
        names = [str(it.get("name", "")) for it in items]
        suites = sorted({str(it.get("suite", "")) for it in items if it.get("suite")})
        repros = [
            build_repro_command(
                str(it.get("suite", "")),
                str(it.get("name", "")),
                gridlock_bin,
                profile=str(it.get("profile", "")),
            )
            for it in items
        ]
        sample = items[0]
        snippet = _strip_user_home_paths(
            (str(sample.get("stderr") or "") or str(sample.get("stdout") or ""))[-600:]
        ).strip()
        clusters.append(
            {
                "signature": sig,
                "count": len(items),
                "cases": names,
                "suites": suites,
                "sample_case": str(sample.get("name", "")),
                "repro_command": repros[0] if repros else "",
                "repro_commands": repros,
                "snippet": snippet,
            }
        )

    clusters.sort(key=lambda c: (-int(c["count"]), str(c["signature"])))
    return clusters


def _identify_dry_run_ids(history_rows: Sequence[dict[str, Any]]) -> set[int]:
    by_run: dict[int, list[str]] = {}
    for row in history_rows:
        rid = int(row.get("run_id", 0) or 0)
        by_run.setdefault(rid, []).append(str(row.get("status", "")))
    dry_ids: set[int] = set()
    for rid, statuses in by_run.items():
        if statuses and all(s == "SKIP" for s in statuses):
            dry_ids.add(rid)
    return dry_ids


def _case_key(tc: dict[str, Any]) -> str:
    suite = str(tc.get("suite", "")).strip()
    name = str(tc.get("name", "")).strip()
    return f"{suite}:{name}" if suite else name


def compute_test_stability(
    history_rows: Sequence[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Compute per-test stability and flake metrics across executed runs.

    Args:
        history_rows: Historical test case rows ordered chronologically.

    Returns:
        Mapping from ``(suite, name, profile)`` key string to pass/fail/flip
        counts and flake rate.
    """
    dry_run_ids = _identify_dry_run_ids(history_rows)
    per_key: dict[str, list[tuple[int, str, str, str]]] = {}
    for row in history_rows:
        rid = int(row.get("run_id", 0) or 0)
        if rid in dry_run_ids:
            continue
        st = str(row.get("status", ""))
        if st not in ("PASS", "FAIL"):
            continue
        key = _case_key(row)
        per_key.setdefault(key, []).append((rid, st, str(row.get("suite", "")), str(row.get("name", ""))))

    result: dict[str, dict[str, Any]] = {}
    for key, entries in per_key.items():
        entries.sort(key=lambda item: item[0])
        statuses = [e[1] for e in entries]
        pass_cnt = sum(1 for s in statuses if s == "PASS")
        fail_cnt = sum(1 for s in statuses if s == "FAIL")
        flips = sum(1 for i in range(1, len(statuses)) if statuses[i] != statuses[i - 1])
        transitions = max(1, len(statuses) - 1)
        flake_rate = round((flips / transitions) * 100.0, 1) if len(statuses) >= 2 else 0.0
        is_flaky = flips > 0
        result[key] = {
            "key": key,
            "suite": entries[-1][2],
            "name": entries[-1][3],
            "pass_count": pass_cnt,
            "fail_count": fail_cnt,
            "executed_runs": len(statuses),
            "flip_count": flips,
            "flake_rate": flake_rate,
            "is_flaky": is_flaky,
            "badge": "FLAKY" if is_flaky else "STABLE",
        }
    return result


def compute_duration_deltas(
    curr_cases: Sequence[dict[str, Any]],
    history_rows: Sequence[dict[str, Any]],
    *,
    window: int = 10,
) -> dict[str, dict[str, Any]]:
    """Compare each current test case duration against its moving average.

    Args:
        curr_cases: Test cases from the current run.
        history_rows: Historical test case rows across prior runs.
        window: Maximum number of recent prior durations per case.

    Returns:
        Mapping from case key to baseline average, delta, and regression flag.
    """
    dry_run_ids = _identify_dry_run_ids(history_rows)
    curr_run_ids = {int(tc["run_id"]) for tc in curr_cases if tc.get("run_id") is not None}

    hist_by_key: dict[str, list[tuple[int, int]]] = {}
    for row in history_rows:
        rid = int(row.get("run_id", 0) or 0)
        if rid in dry_run_ids or rid in curr_run_ids:
            continue
        if str(row.get("status", "")) not in ("PASS", "FAIL"):
            continue
        key = _case_key(row)
        hist_by_key.setdefault(key, []).append((rid, max(0, int(row.get("duration_ms", 0) or 0))))

    out: dict[str, dict[str, Any]] = {}
    for tc in curr_cases:
        key = _case_key(tc)
        curr_ms = max(0, int(tc.get("duration_ms", 0) or 0))
        samples = sorted(hist_by_key.get(key, []), key=lambda item: item[0])[-max(1, int(window)) :]
        if not samples:
            out[key] = {
                "key": key,
                "suite": str(tc.get("suite", "")),
                "name": str(tc.get("name", "")),
                "curr_ms": curr_ms,
                "baseline_avg_ms": None,
                "sample_count": 0,
                "delta_ms": None,
                "delta_pct": None,
                "is_slowdown": False,
            }
            continue
        avg_ms = round(sum(d for _, d in samples) / len(samples))
        delta_ms = curr_ms - avg_ms
        delta_pct = round((delta_ms / avg_ms) * 100.0, 1) if avg_ms > 0 else 0.0
        is_slowdown = bool(
            str(tc.get("status", "")) in ("PASS", "FAIL")
            and avg_ms > 0
            and delta_ms > 1000
            and delta_pct > 50.0
        )
        out[key] = {
            "key": key,
            "suite": str(tc.get("suite", "")),
            "name": str(tc.get("name", "")),
            "curr_ms": curr_ms,
            "baseline_avg_ms": avg_ms,
            "sample_count": len(samples),
            "delta_ms": delta_ms,
            "delta_pct": delta_pct,
            "is_slowdown": is_slowdown,
        }
    return out


def _git_cmd(repo_dir: Path, args: list[str]) -> str | None:
    if not repo_dir.is_dir():
        return None
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo_dir),
            env={**os.environ, "GIT_PAGER": "cat"},
            capture_output=True,
            text=True,
            shell=False,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode == 0:
        val = (proc.stdout or "").strip()
        return val or None
    return None


def collect_environment_metadata(
    repo_root: Path | None = None,
    gridlock_bin: str = "",
) -> dict[str, str]:
    """Collect build and host environment metadata using ``shell=False``.

    Args:
        repo_root: Optional repository root directory.
        gridlock_bin: Optional GridLock binary path for sibling SHA lookup.

    Returns:
        Dictionary of sanitized host OS, Python, Qt, and Git commit metadata.
    """
    root = repo_root or resolve_workspace_root()
    tb_commit = _git_cmd(root, ["rev-parse", "--short", "HEAD"]) or "unknown"
    tb_branch = _git_cmd(root, ["rev-parse", "--abbrev-ref", "HEAD"]) or "unknown"

    gl_commit = "unknown"
    candidates: list[Path] = [root.parent / "Gridlock", root.parent / "GridLock"]
    if gridlock_bin:
        gb_path = Path(gridlock_bin)
        if not gb_path.is_absolute():
            gb_path = (root / gb_path).resolve()
        for parent in gb_path.parents:
            if (parent / ".git").exists():
                candidates.insert(0, parent)
                break
    for cand in candidates:
        sha = _git_cmd(cand, ["rev-parse", "--short", "HEAD"])
        if sha:
            gl_commit = sha
            break

    compositor = (
        os.environ.get("XDG_CURRENT_DESKTOP", "").strip()
        or os.environ.get("WAYLAND_DISPLAY", "").strip()
        or os.environ.get("DISPLAY", "").strip()
        or "headless"
    )
    return {
        "testbed_commit": tb_commit,
        "testbed_branch": tb_branch,
        "gridlock_commit": gl_commit,
        "os_info": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python_version": platform.python_version(),
        "qt_qpa_platform": os.environ.get("QT_QPA_PLATFORM", "").strip() or "(default)",
        "compositor": compositor,
    }


def resolve_workspace_root() -> Path:
    """Resolve the repository root path for report generation.

    Returns:
        Resolved workspace ``Path`` honoring ``BUILD_WORKSPACE_DIRECTORY``.
    """
    ws = os.environ.get("BUILD_WORKSPACE_DIRECTORY", "").strip()
    if ws:
        return Path(ws).resolve()
    return FALLBACK_REPO_ROOT.resolve()
