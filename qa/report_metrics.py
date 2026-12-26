"""SQLite run metric aggregation and regression diff builders for QA reports."""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Sequence


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.db import QaDatabase  # noqa: E402
from qa.report_triage import (  # noqa: E402
    _case_key,
    build_repro_command,
    cluster_failures,
    collect_environment_metadata,
    compute_duration_deltas,
    compute_test_stability,
    extract_skip_reason,
)


def _as_connection(
    conn_or_db: sqlite3.Connection | QaDatabase,
) -> sqlite3.Connection:
    if isinstance(conn_or_db, QaDatabase):
        conn = conn_or_db.conn
    else:
        conn = conn_or_db
    conn.row_factory = sqlite3.Row
    return conn


def _parse_pipe_tables(
    test_cases: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Extract structured polyglot and dialog summary tables from test stdout when
    present.
    """
    polyglot_rows: list[dict[str, str]] = []
    dialog_rows: list[dict[str, str]] = []

    for tc in test_cases:
        stdout = str(tc.get("stdout") or "")
        if "|" not in stdout:
            continue
        lines = [ln.strip() for ln in stdout.splitlines()]
        mode: str | None = None
        headers: list[str] = []

        for line in lines:
            if not line or "|" not in line:
                mode = None
                headers = []
                continue
            parts = [p.strip() for p in line.strip("|").split("|")]
            if all(re.fullmatch(r"[-:\s]+", p or "-") for p in parts):
                continue
            lower_parts = [p.lower() for p in parts]

            if {"language", "target", "status"}.issubset(set(lower_parts)):
                mode = "polyglot"
                headers = lower_parts
                continue
            if ("dialog_name" in lower_parts or "dialog" in lower_parts) and {
                "opened",
                "controls",
                "closed",
            }.issubset(set(lower_parts)):
                mode = "dialog"
                headers = ["dialog_name" if h == "dialog" else h for h in lower_parts]
                continue

            if mode == "polyglot" and len(parts) >= len(headers):
                row = {headers[i]: parts[i] for i in range(len(headers))}
                polyglot_rows.append(row)
            elif mode == "dialog" and len(parts) >= len(headers):
                row = {headers[i]: parts[i] for i in range(len(headers))}
                dialog_rows.append(row)

    return polyglot_rows, dialog_rows


def compute_regression_diff(
    prev_cases: Sequence[dict[str, Any]],
    curr_cases: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Compare previous and current test cases for regressions and fixes.

    Args:
        prev_cases: Test cases from the previous comparable run.
        curr_cases: Test cases from the current run.

    Returns:
        Dictionary classifying ``new_failures``, ``fixed``,
        ``persistent_failures``, and ``duration_deltas``.
    """
    prev_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    for tc in prev_cases:
        key = (str(tc.get("suite", "")), str(tc.get("name", "")), str(tc.get("profile", "")))
        prev_map[key] = dict(tc)

    regressions: list[dict[str, Any]] = []
    fixed: list[dict[str, Any]] = []
    new_cases: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    unchanged_count = 0
    seen_keys: set[tuple[str, str, str]] = set()
    total_duration_delta_ms = 0

    for tc in curr_cases:
        key = (str(tc.get("suite", "")), str(tc.get("name", "")), str(tc.get("profile", "")))
        seen_keys.add(key)
        curr_status = str(tc.get("status", ""))
        curr_ms = int(tc.get("duration_ms", 0) or 0)
        prev = prev_map.get(key)

        if prev is None:
            entry = {
                "suite": key[0],
                "name": key[1],
                "profile": key[2],
                "prev_status": None,
                "curr_status": curr_status,
                "classification": "NEW",
                "duration_delta_ms": None,
            }
            new_cases.append(entry)
            entries.append(entry)
            continue

        prev_status = str(prev.get("status", ""))
        prev_ms = int(prev.get("duration_ms", 0) or 0)
        delta_ms = curr_ms - prev_ms
        total_duration_delta_ms += delta_ms

        if prev_status == "PASS" and curr_status == "FAIL":
            classification = "REGRESSION"
        elif prev_status == "FAIL" and curr_status == "PASS":
            classification = "FIXED"
        elif prev_status == curr_status:
            classification = "UNCHANGED"
            unchanged_count += 1
        else:
            classification = "CHANGED"

        entry = {
            "suite": key[0],
            "name": key[1],
            "profile": key[2],
            "prev_status": prev_status,
            "curr_status": curr_status,
            "classification": classification,
            "duration_delta_ms": delta_ms,
        }
        entries.append(entry)
        if classification == "REGRESSION":
            regressions.append(entry)
        elif classification == "FIXED":
            fixed.append(entry)
        elif classification == "CHANGED":
            changed.append(entry)

    removed_cases: list[dict[str, Any]] = []
    for key, prev in prev_map.items():
        if key not in seen_keys:
            removed_cases.append(
                {
                    "suite": key[0],
                    "name": key[1],
                    "profile": key[2],
                    "prev_status": str(prev.get("status", "")),
                    "curr_status": None,
                    "classification": "REMOVED",
                    "duration_delta_ms": None,
                }
            )

    return {
        "regressions": regressions,
        "fixed": fixed,
        "changed": changed,
        "new_cases": new_cases,
        "removed_cases": removed_cases,
        "unchanged_count": unchanged_count,
        "total_duration_delta_ms": total_duration_delta_ms,
        "entries": entries,
    }


def _fetch_cases_with_artifacts(
    conn: sqlite3.Connection,
    run_id: int,
    suite: str | None = None,
) -> list[dict[str, Any]]:
    if suite:
        tc_rows = conn.execute(
            "SELECT * FROM test_cases WHERE run_id = ? AND suite = ? ORDER BY id ASC",
            (int(run_id), suite),
        ).fetchall()
    else:
        tc_rows = conn.execute(
            "SELECT * FROM test_cases WHERE run_id = ? ORDER BY id ASC",
            (int(run_id),),
        ).fetchall()

    art_rows = conn.execute(
        """
        SELECT a.*
        FROM artifacts a
        JOIN test_cases tc ON tc.id = a.test_case_id
        WHERE tc.run_id = ?
        ORDER BY a.id ASC
        """,
        (int(run_id),),
    ).fetchall()

    by_case: dict[int, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for row in tc_rows:
        item = dict(row)
        item["artifacts"] = []
        by_case[int(item["id"])] = item
        ordered.append(item)

    for art in art_rows:
        parent = by_case.get(int(art["test_case_id"]))
        if parent is not None:
            parent["artifacts"].append(dict(art))

    return ordered


def _find_previous_run_id(
    conn: sqlite3.Connection,
    run_id: int,
    curr_suites: set[str],
    suite_filter: str | None = None,
) -> int | None:
    prev_rows = conn.execute(
        "SELECT id FROM runs WHERE id < ? ORDER BY id DESC LIMIT 30",
        (int(run_id),),
    ).fetchall()
    if not prev_rows:
        return None

    if suite_filter:
        for row in prev_rows:
            pid = int(row["id"])
            cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM test_cases WHERE run_id = ? AND suite = ?",
                (pid, suite_filter),
            ).fetchone()
            if cnt and int(cnt["c"]) > 0:
                return pid
        return None

    if curr_suites:
        for row in prev_rows:
            pid = int(row["id"])
            s_rows = conn.execute(
                "SELECT DISTINCT suite FROM test_cases WHERE run_id = ?",
                (pid,),
            ).fetchall()
            prev_suites = {str(r["suite"]) for r in s_rows}
            if prev_suites == curr_suites or (prev_suites & curr_suites):
                return pid

    return int(prev_rows[0]["id"])


def build_run_metrics(
    conn: sqlite3.Connection | QaDatabase,
    run_id: int | None = None,
    *,
    suite: str | None = None,
    trend_limit: int = 20,
) -> dict[str, Any]:
    """Compute run metrics, trend series, regression diff, and parsed tables.

    Args:
        conn: Open ``sqlite3.Connection`` or ``QaDatabase`` instance.
        run_id: Optional target run ID (defaults to latest run).
        suite: Optional suite filter name.
        trend_limit: Maximum number of historical runs in trend charts.

    Returns:
        Comprehensive metrics dictionary consumed by all report renderers.

    Raises:
        LookupError: If the requested run (or any run) does not exist.
    """
    db_conn = _as_connection(conn)
    suite_filter = (suite or "").strip() or None
    clamped_limit = max(1, min(200, int(trend_limit)))

    if run_id is None:
        latest = db_conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        if latest is None:
            return {
                "run_id": None,
                "run": None,
                "previous_run_id": None,
                "suite_filter": suite_filter,
                "suite_label": suite_filter or "all",
                "pass_count": 0,
                "fail_count": 0,
                "skip_count": 0,
                "total_count": 0,
                "total_duration_ms": 0,
                "pass_rate": 0.0,
                "excluded_dry_runs": 0,
                "environment": collect_environment_metadata(),
                "failure_clusters": [],
                "stability": {},
                "flaky_tests": [],
                "duration_deltas": {},
                "slowdowns": [],
                "skipped_details": [],
                "test_cases": [],
                "trend": [],
                "regression_diff": compute_regression_diff([], []),
                "polyglot_summary": [],
                "dialog_summary": [],
            }
        run_row = dict(latest)
        resolved_id = int(run_row["id"])
    else:
        found = db_conn.execute("SELECT * FROM runs WHERE id = ?", (int(run_id),)).fetchone()
        if found is None:
            raise LookupError(f"Run {run_id} not found")
        run_row = dict(found)
        resolved_id = int(run_row["id"])

    curr_cases = _fetch_cases_with_artifacts(db_conn, resolved_id, suite=suite_filter)
    pass_count = sum(1 for tc in curr_cases if tc["status"] == "PASS")
    fail_count = sum(1 for tc in curr_cases if tc["status"] == "FAIL")
    skip_count = sum(1 for tc in curr_cases if tc["status"] == "SKIP")
    total_count = len(curr_cases)

    executed = pass_count + fail_count
    if executed > 0:
        pass_rate: float | None = round((pass_count / executed) * 100.0, 1)
    elif skip_count > 0:
        pass_rate = None
    else:
        pass_rate = 0.0

    case_duration_sum = sum(int(tc.get("duration_ms", 0) or 0) for tc in curr_cases)
    if suite_filter is not None:
        total_duration_ms = case_duration_sum
    else:
        run_dur = int(run_row.get("duration_ms", 0) or 0)
        total_duration_ms = run_dur if run_dur > 0 else case_duration_sum

    curr_suites = {str(tc["suite"]) for tc in curr_cases}
    if suite_filter:
        suite_label = suite_filter
    elif len(curr_suites) == 1:
        suite_label = next(iter(curr_suites))
    elif curr_suites:
        suite_label = ", ".join(sorted(curr_suites))
    else:
        suite_label = "all"

    prev_run_id = _find_previous_run_id(db_conn, resolved_id, curr_suites, suite_filter=suite_filter)
    prev_cases = (
        _fetch_cases_with_artifacts(db_conn, prev_run_id, suite=suite_filter)
        if prev_run_id is not None
        else []
    )
    reg_diff = compute_regression_diff(prev_cases, curr_cases)

    # Annotate test cases with regression classification for table/CSV
    # convenience
    diff_lookup = {
        (e["suite"], e["name"], e["profile"]): e for e in reg_diff["entries"]
    }
    for tc in curr_cases:
        d_entry = diff_lookup.get((str(tc["suite"]), str(tc["name"]), str(tc["profile"])))
        tc["regression_status"] = d_entry["classification"] if d_entry else "NEW"
        tc["duration_delta_ms"] = d_entry["duration_delta_ms"] if d_entry else None

    # Historical trend across last N executed runs (oldest -> newest),
    # excluding SKIP-only dry-runs
    fetch_window = max(clamped_limit * 4, 80)
    if suite_filter:
        trend_rows = db_conn.execute(
            """
            SELECT
                r.id AS run_id,
                r.timestamp,
                r.git_commit,
                SUM(CASE WHEN tc.status = 'PASS' THEN 1 ELSE 0 END) AS pass_count,
                SUM(CASE WHEN tc.status = 'FAIL' THEN 1 ELSE 0 END) AS fail_count,
                SUM(CASE WHEN tc.status = 'SKIP' THEN 1 ELSE 0 END) AS skip_count,
                COALESCE(SUM(tc.duration_ms), 0) AS duration_ms
            FROM runs r
            JOIN test_cases tc ON tc.run_id = r.id
            WHERE tc.suite = ?
            GROUP BY r.id
            ORDER BY r.id DESC
            LIMIT ?
            """,
            (suite_filter, fetch_window),
        ).fetchall()
    else:
        trend_rows = db_conn.execute(
            """
            SELECT
                id AS run_id,
                timestamp,
                git_commit,
                total_passed AS pass_count,
                total_failed AS fail_count,
                total_skipped AS skip_count,
                duration_ms
            FROM runs
            ORDER BY id DESC
            LIMIT ?
            """,
            (fetch_window,),
        ).fetchall()

    executed_trend_desc: list[dict[str, Any]] = []
    excluded_dry_runs = 0
    for row in trend_rows:
        p_cnt = int(row["pass_count"] or 0)
        f_cnt = int(row["fail_count"] or 0)
        s_cnt = int(row["skip_count"] or 0)
        ex = p_cnt + f_cnt
        if ex == 0:
            if s_cnt > 0:
                excluded_dry_runs += 1
            continue
        if len(executed_trend_desc) < clamped_limit:
            rate = round((p_cnt / ex) * 100.0, 1)
            executed_trend_desc.append(
                {
                    "run_id": int(row["run_id"]),
                    "timestamp": str(row["timestamp"]),
                    "git_commit": str(row["git_commit"]),
                    "pass_count": p_cnt,
                    "fail_count": f_cnt,
                    "skip_count": s_cnt,
                    "pass_rate": rate,
                    "duration_ms": int(row["duration_ms"] or 0),
                }
            )

    trend = list(reversed(executed_trend_desc))
    polyglot_summary, dialog_summary = _parse_pipe_tables(curr_cases)

    # Fetch historical test cases for stability/flakiness & duration
    # moving-average baselines
    hist_run_ids = [int(r["run_id"]) for r in trend_rows]
    if resolved_id not in hist_run_ids:
        hist_run_ids.append(resolved_id)
    history_rows: list[dict[str, Any]] = []
    if hist_run_ids:
        placeholders = ",".join("?" for _ in hist_run_ids)
        if suite_filter:
            h_rows = db_conn.execute(
                f"SELECT run_id, suite, name, profile, status, duration_ms FROM test_cases "
                f"WHERE run_id IN ({placeholders}) AND suite = ? ORDER BY run_id ASC, id ASC",
                (*hist_run_ids, suite_filter),
            ).fetchall()
        else:
            h_rows = db_conn.execute(
                f"SELECT run_id, suite, name, profile, status, duration_ms FROM test_cases "
                f"WHERE run_id IN ({placeholders}) ORDER BY run_id ASC, id ASC",
                tuple(hist_run_ids),
            ).fetchall()
        history_rows = [dict(r) for r in h_rows]

    recorded_gl_bin = str(run_row.get("gridlock_bin") or "")
    env_meta = collect_environment_metadata(gridlock_bin=recorded_gl_bin)
    if run_row.get("git_commit") and str(run_row["git_commit"]) != "unknown":
        env_meta["testbed_commit"] = str(run_row["git_commit"])

    failure_clusters = cluster_failures(curr_cases, gridlock_bin=recorded_gl_bin)
    stability = compute_test_stability(history_rows)
    flaky_tests = sorted(
        (v for v in stability.values() if v["is_flaky"]),
        key=lambda v: (-float(v["flake_rate"]), -int(v["flip_count"]), str(v["key"])),
    )
    duration_deltas = compute_duration_deltas(curr_cases, history_rows, window=10)
    slowdowns = sorted(
        (v for v in duration_deltas.values() if v["is_slowdown"]),
        key=lambda v: (-int(v["delta_ms"] or 0), str(v["key"])),
    )

    skipped_details: list[dict[str, Any]] = []
    for tc in curr_cases:
        key = _case_key(tc)
        repro = build_repro_command(
            str(tc.get("suite", "")),
            str(tc.get("name", "")),
            recorded_gl_bin,
            profile=str(tc.get("profile", "")),
        )
        tc["repro_command"] = repro
        st_info = stability.get(key)
        tc["is_flaky"] = bool(st_info["is_flaky"]) if st_info else False
        tc["flake_rate"] = float(st_info["flake_rate"]) if st_info else 0.0
        tc["flip_count"] = int(st_info["flip_count"]) if st_info else 0

        d_info = duration_deltas.get(key)
        tc["baseline_avg_ms"] = d_info["baseline_avg_ms"] if d_info else None
        tc["baseline_delta_ms"] = d_info["delta_ms"] if d_info else None
        tc["baseline_delta_pct"] = d_info["delta_pct"] if d_info else None
        tc["is_slowdown"] = bool(d_info["is_slowdown"]) if d_info else False

        if str(tc.get("status", "")) == "SKIP":
            reason = extract_skip_reason(tc)
            tc["skip_reason"] = reason
            skipped_details.append(
                {
                    "suite": str(tc.get("suite", "")),
                    "name": str(tc.get("name", "")),
                    "profile": str(tc.get("profile", "")),
                    "reason": reason,
                    "repro_command": repro,
                }
            )
        else:
            tc["skip_reason"] = ""

    return {
        "run_id": resolved_id,
        "run": run_row,
        "previous_run_id": prev_run_id,
        "suite_filter": suite_filter,
        "suite_label": suite_label,
        "pass_count": pass_count,
        "fail_count": fail_count,
        "skip_count": skip_count,
        "total_count": total_count,
        "total_duration_ms": total_duration_ms,
        "pass_rate": pass_rate,
        "excluded_dry_runs": excluded_dry_runs,
        "environment": env_meta,
        "failure_clusters": failure_clusters,
        "stability": stability,
        "flaky_tests": flaky_tests,
        "duration_deltas": duration_deltas,
        "slowdowns": slowdowns,
        "skipped_details": skipped_details,
        "test_cases": curr_cases,
        "trend": trend,
        "regression_diff": reg_diff,
        "polyglot_summary": polyglot_summary,
        "dialog_summary": dialog_summary,
    }
