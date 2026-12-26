"""Zero-dependency SQLite storage layer for GridLock QA runs and artifacts."""

from __future__ import annotations

import platform
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    git_commit TEXT NOT NULL,
    gridlock_bin TEXT NOT NULL,
    host_os TEXT NOT NULL,
    total_passed INTEGER NOT NULL DEFAULT 0,
    total_failed INTEGER NOT NULL DEFAULT 0,
    total_skipped INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS test_cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    suite TEXT NOT NULL CHECK(suite IN ('validate', 'matrix', 'lua', 'gui_e2e')),
    name TEXT NOT NULL,
    profile TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK(status IN ('PASS', 'FAIL', 'SKIP')),
    duration_ms INTEGER NOT NULL DEFAULT 0,
    stdout TEXT NOT NULL DEFAULT '',
    stderr TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    test_case_id INTEGER NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('screenshot', 'video', 'log')),
    file_path TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_test_cases_run_id ON test_cases(run_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_test_case_id ON artifacts(test_case_id);
"""


class QaDatabase:
    """Thin sqlite3 wrapper enforcing foreign keys and structured QA run storage."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def __enter__(self) -> QaDatabase:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def create_run(
        self,
        timestamp: str | None = None,
        git_commit: str = "unknown",
        gridlock_bin: str = "",
        host_os: str | None = None,
        duration_ms: int = 0,
    ) -> int:
        """Insert a new QA run row and return its generated ID.

        Args:
            timestamp: Optional UTC ISO-8601 timestamp (defaults to now).
            git_commit: Short Git commit SHA for the tested repository state.
            gridlock_bin: Path or label of the GridLock binary under test.
            host_os: Optional host OS/architecture label.
            duration_ms: Initial run duration in milliseconds.

        Returns:
            Primary key ``id`` of the inserted ``runs`` row.
        """
        ts = timestamp or datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        host = host_os or f"{platform.system().lower()}-{platform.machine()}"
        cur = self.conn.execute(
            """
            INSERT INTO runs (timestamp, git_commit, gridlock_bin, host_os, duration_ms)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                ts,
                str(git_commit),
                str(gridlock_bin),
                host,
                max(0, int(duration_ms)),
            ),
        )
        self.conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def insert_test_case(
        self,
        run_id: int,
        suite: str,
        name: str,
        status: str,
        profile: str = "",
        duration_ms: int = 0,
        stdout: str = "",
        stderr: str = "",
    ) -> int:
        """Record a single test case result under ``run_id``.

        Args:
            run_id: Parent ``runs.id`` foreign key.
            suite: Suite category (``validate``, ``matrix``, ``lua``,
                ``gui_e2e``).
            name: Test case or sub-suite name.
            status: Result status (``PASS``, ``FAIL``, or ``SKIP``).
            profile: Optional runtime or runner profile label.
            duration_ms: Elapsed test case duration in milliseconds.
            stdout: Captured standard output text.
            stderr: Captured standard error text.

        Returns:
            Primary key ``id`` of the inserted ``test_cases`` row.
        """
        cur = self.conn.execute(
            """
            INSERT INTO test_cases (run_id, suite, name, profile, status, duration_ms, stdout, stderr)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(run_id),
                str(suite),
                str(name),
                str(profile),
                str(status),
                max(0, int(duration_ms)),
                str(stdout),
                str(stderr),
            ),
        )
        self.conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def insert_artifact(
        self,
        test_case_id: int,
        kind: str,
        file_path: str,
    ) -> int:
        """Attach an artifact file path to a recorded test case.

        Args:
            test_case_id: Parent ``test_cases.id`` foreign key.
            kind: Artifact kind (``screenshot``, ``video``, or ``log``).
            file_path: Artifact path relative to the artifacts root.

        Returns:
            Primary key ``id`` of the inserted ``artifacts`` row.
        """
        normalized = str(file_path).replace("\\", "/").lstrip("/")
        cur = self.conn.execute(
            """
            INSERT INTO artifacts (test_case_id, kind, file_path)
            VALUES (?, ?, ?)
            """,
            (int(test_case_id), str(kind), normalized),
        )
        self.conn.commit()
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def finalize_run(
        self,
        run_id: int,
        duration_ms: int | None = None,
    ) -> dict[str, Any]:
        """Recompute run pass/fail/skip totals and optionally update duration.

        Args:
            run_id: Target ``runs.id`` to finalize.
            duration_ms: Optional total elapsed duration in milliseconds.

        Returns:
            Finalized ``runs`` row dictionary, or ``{}`` if not found.
        """
        rows = self.conn.execute(
            """
            SELECT status, COUNT(*) AS cnt
            FROM test_cases
            WHERE run_id = ?
            GROUP BY status
            """,
            (int(run_id),),
        ).fetchall()
        passed = 0
        failed = 0
        skipped = 0
        for r in rows:
            if r["status"] == "PASS":
                passed = int(r["cnt"])
            elif r["status"] == "FAIL":
                failed = int(r["cnt"])
            elif r["status"] == "SKIP":
                skipped = int(r["cnt"])

        if duration_ms is not None:
            self.conn.execute(
                """
                UPDATE runs
                SET total_passed = ?, total_failed = ?, total_skipped = ?, duration_ms = ?
                WHERE id = ?
                """,
                (passed, failed, skipped, max(0, int(duration_ms)), int(run_id)),
            )
        else:
            self.conn.execute(
                """
                UPDATE runs
                SET total_passed = ?, total_failed = ?, total_skipped = ?
                WHERE id = ?
                """,
                (passed, failed, skipped, int(run_id)),
            )
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM runs WHERE id = ?", (int(run_id),)).fetchone()
        return dict(row) if row else {}

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        """List recent QA runs ordered newest-first.

        Args:
            limit: Maximum number of run rows to return (minimum 1).

        Returns:
            List of ``runs`` row dictionaries.
        """
        rows = self.conn.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_run_details(self, run_id: int) -> dict[str, Any] | None:
        """Load a run with its ordered test cases and attached artifacts.

        Args:
            run_id: Target ``runs.id`` to query.

        Returns:
            Run dictionary with nested ``test_cases`` and ``artifacts``, or
            ``None`` if no matching run exists.
        """
        run_row = self.conn.execute("SELECT * FROM runs WHERE id = ?", (int(run_id),)).fetchone()
        if run_row is None:
            return None

        tc_rows = self.conn.execute(
            "SELECT * FROM test_cases WHERE run_id = ? ORDER BY id ASC",
            (int(run_id),),
        ).fetchall()
        art_rows = self.conn.execute(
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
        ordered_cases: list[dict[str, Any]] = []
        for tc in tc_rows:
            item = dict(tc)
            item["artifacts"] = []
            by_case[int(item["id"])] = item
            ordered_cases.append(item)

        for art in art_rows:
            parent = by_case.get(int(art["test_case_id"]))
            if parent is not None:
                parent["artifacts"].append(dict(art))

        result = dict(run_row)
        result["test_cases"] = ordered_cases
        return result

    def get_metrics(self) -> dict[str, Any]:
        """Compute aggregate QA pass/fail/skip metrics across all stored runs.

        Returns:
            Summary dictionary with totals, ``pass_rate``, ``avg_duration_ms``,
            per-suite breakdowns, and the 10 slowest test cases.
        """
        agg = self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_runs,
                COALESCE(SUM(total_passed), 0) AS total_passed,
                COALESCE(SUM(total_failed), 0) AS total_failed,
                COALESCE(SUM(total_skipped), 0) AS total_skipped,
                COALESCE(AVG(duration_ms), 0) AS avg_duration_ms
            FROM runs
            """
        ).fetchone()
        total_runs = int(agg["total_runs"]) if agg else 0
        total_passed = int(agg["total_passed"]) if agg else 0
        total_failed = int(agg["total_failed"]) if agg else 0
        total_skipped = int(agg["total_skipped"]) if agg else 0
        executed = total_passed + total_failed
        pass_rate = round((total_passed / executed) * 100.0, 1) if executed > 0 else 0.0

        suite_rows = self.conn.execute(
            """
            SELECT
                suite,
                SUM(CASE WHEN status = 'PASS' THEN 1 ELSE 0 END) AS passed,
                SUM(CASE WHEN status = 'FAIL' THEN 1 ELSE 0 END) AS failed,
                SUM(CASE WHEN status = 'SKIP' THEN 1 ELSE 0 END) AS skipped,
                COUNT(*) AS total
            FROM test_cases
            GROUP BY suite
            ORDER BY suite ASC
            """
        ).fetchall()

        slowest_rows = self.conn.execute(
            """
            SELECT id, run_id, suite, name, profile, status, duration_ms
            FROM test_cases
            ORDER BY duration_ms DESC, id DESC
            LIMIT 10
            """
        ).fetchall()

        return {
            "total_runs": total_runs,
            "total_passed": total_passed,
            "total_failed": total_failed,
            "total_skipped": total_skipped,
            "pass_rate": pass_rate,
            "avg_duration_ms": round(float(agg["avg_duration_ms"])) if agg else 0,
            "suites": [dict(r) for r in suite_rows],
            "slowest_tests": [dict(r) for r in slowest_rows],
        }

    def delete_run(self, run_id: int) -> None:
        """Delete a QA run and cascade-delete its test cases and artifacts.

        Args:
            run_id: Target ``runs.id`` to delete.
        """
        self.conn.execute("DELETE FROM runs WHERE id = ?", (int(run_id),))
        self.conn.commit()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self.conn.close()


def open_qa_db(db_path: str | Path = "qa_results/results.db") -> QaDatabase:
    """Open or initialize a ``QaDatabase`` instance at ``db_path``.

    Args:
        db_path: Target SQLite database file path.

    Returns:
        Initialized ``QaDatabase`` context manager.
    """
    return QaDatabase(db_path)
