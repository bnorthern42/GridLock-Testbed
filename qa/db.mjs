// GridLock QA Storage Layer (qa/db.mjs)
// Uses built-in node:sqlite (DatabaseSync) with PRAGMA foreign_keys = ON,
// falling back cleanly to the sqlite3 CLI via execFileSync if node:sqlite
// is unavailable on an older Node.js runtime. Zero external npm dependencies.

import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";

const requireBuiltin = createRequire(import.meta.url);

let NativeDatabaseSync = null;
try {
    // Suppress experimental warning noise while probing built-in node:sqlite
    const sqliteMod = requireBuiltin("node:sqlite");
    if (sqliteMod && typeof sqliteMod.DatabaseSync === "function") {
        NativeDatabaseSync = sqliteMod.DatabaseSync;
    }
} catch {
    NativeDatabaseSync = null;
}

const SCHEMA_SQL = `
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
`;

function sqlLiteral(val) {
    if (val === null || val === undefined) {
        return "NULL";
    }
    if (typeof val === "number") {
        if (!Number.isFinite(val)) {
            throw new TypeError("Non-finite number in SQL parameter");
        }
        return String(val);
    }
    if (typeof val === "boolean") {
        return val ? "1" : "0";
    }
    return `'${String(val).replace(/'/g, "''")}'`;
}

function bindSql(sql, params = []) {
    let idx = 0;
    return sql.replace(/\?/g, () => {
        if (idx >= params.length) {
            throw new Error("Missing SQL parameter binding");
        }
        const rendered = sqlLiteral(params[idx]);
        idx += 1;
        return rendered;
    });
}

class NativeSqliteBackend {
    constructor(dbPath) {
        this.db = new NativeDatabaseSync(dbPath);
        this.db.exec(SCHEMA_SQL);
    }

    run(sql, params = []) {
        const stmt = this.db.prepare(sql);
        const res = stmt.run(...params);
        return {
            lastInsertRowid: Number(res.lastInsertRowid ?? 0),
            changes: Number(res.changes ?? 0),
        };
    }

    all(sql, params = []) {
        const stmt = this.db.prepare(sql);
        return stmt.all(...params).map((row) => ({ ...row }));
    }

    get(sql, params = []) {
        const stmt = this.db.prepare(sql);
        const row = stmt.get(...params);
        return row ? { ...row } : null;
    }

    close() {
        this.db.close();
    }
}

class CliSqliteBackend {
    constructor(dbPath) {
        this.dbPath = dbPath;
        this._execRaw(SCHEMA_SQL);
    }

    _execRaw(sql, jsonMode = false) {
        const args = [];
        if (jsonMode) {
            args.push("-json");
        }
        args.push(this.dbPath);
        const fullInput = `PRAGMA foreign_keys = ON;\n${sql}\n`;
        const out = execFileSync("sqlite3", args, {
            input: fullInput,
            encoding: "utf8",
        });
        return out;
    }

    run(sql, params = []) {
        const bound = bindSql(sql, params);
        const out = this._execRaw(
            `${bound};\nSELECT last_insert_rowid() AS last_id, changes() AS changes;`,
            true
        ).trim();
        const parsed = out ? JSON.parse(out) : [];
        const row = parsed[parsed.length - 1] || { last_id: 0, changes: 0 };
        return {
            lastInsertRowid: Number(row.last_id ?? 0),
            changes: Number(row.changes ?? 0),
        };
    }

    all(sql, params = []) {
        const bound = bindSql(sql, params);
        const out = this._execRaw(`${bound};`, true).trim();
        return out ? JSON.parse(out) : [];
    }

    get(sql, params = []) {
        const rows = this.all(sql, params);
        return rows.length > 0 ? rows[0] : null;
    }

    close() {
        // CLI invocations are stateless per query.
    }
}

export class QaDatabase {
    constructor(dbPath) {
        this.dbPath = path.resolve(dbPath);
        fs.mkdirSync(path.dirname(this.dbPath), { recursive: true });
        this.backend = NativeDatabaseSync
            ? new NativeSqliteBackend(this.dbPath)
            : new CliSqliteBackend(this.dbPath);
    }

    createRun({
        timestamp = new Date().toISOString(),
        git_commit = "unknown",
        gridlock_bin = "",
        host_os = `${process.platform}-${process.arch}`,
        duration_ms = 0,
    } = {}) {
        const res = this.backend.run(
            `INSERT INTO runs (timestamp, git_commit, gridlock_bin, host_os, duration_ms)
             VALUES (?, ?, ?, ?, ?)`,
            [
                String(timestamp),
                String(git_commit),
                String(gridlock_bin),
                String(host_os),
                Math.max(0, Math.round(Number(duration_ms) || 0)),
            ]
        );
        return res.lastInsertRowid;
    }

    insertTestCase({
        run_id,
        suite,
        name,
        profile = "",
        status,
        duration_ms = 0,
        stdout = "",
        stderr = "",
    }) {
        const res = this.backend.run(
            `INSERT INTO test_cases (run_id, suite, name, profile, status, duration_ms, stdout, stderr)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
            [
                Number(run_id),
                String(suite),
                String(name),
                String(profile),
                String(status),
                Math.max(0, Math.round(Number(duration_ms) || 0)),
                String(stdout),
                String(stderr),
            ]
        );
        return res.lastInsertRowid;
    }

    insertArtifact({ test_case_id, kind, file_path }) {
        const normalizedRel = String(file_path).replace(/\\/g, "/").replace(/^\/+/, "");
        const res = this.backend.run(
            `INSERT INTO artifacts (test_case_id, kind, file_path)
             VALUES (?, ?, ?)`,
            [Number(test_case_id), String(kind), normalizedRel]
        );
        return res.lastInsertRowid;
    }

    finalizeRun(runId, { duration_ms } = {}) {
        const counts = this.backend.all(
            `SELECT status, COUNT(*) AS cnt
             FROM test_cases
             WHERE run_id = ?
             GROUP BY status`,
            [Number(runId)]
        );
        let passed = 0;
        let failed = 0;
        let skipped = 0;
        for (const row of counts) {
            if (row.status === "PASS") passed = Number(row.cnt);
            else if (row.status === "FAIL") failed = Number(row.cnt);
            else if (row.status === "SKIP") skipped = Number(row.cnt);
        }

        if (duration_ms !== undefined) {
            this.backend.run(
                `UPDATE runs
                 SET total_passed = ?, total_failed = ?, total_skipped = ?, duration_ms = ?
                 WHERE id = ?`,
                [
                    passed,
                    failed,
                    skipped,
                    Math.max(0, Math.round(Number(duration_ms) || 0)),
                    Number(runId),
                ]
            );
        } else {
            this.backend.run(
                `UPDATE runs
                 SET total_passed = ?, total_failed = ?, total_skipped = ?
                 WHERE id = ?`,
                [passed, failed, skipped, Number(runId)]
            );
        }

        return this.backend.get(`SELECT * FROM runs WHERE id = ?`, [Number(runId)]);
    }

    listRuns(limit = 50) {
        return this.backend.all(
            `SELECT * FROM runs ORDER BY id DESC LIMIT ?`,
            [Math.max(1, Math.round(Number(limit) || 50))]
        );
    }

    getRunDetails(runId) {
        const run = this.backend.get(`SELECT * FROM runs WHERE id = ?`, [Number(runId)]);
        if (!run) {
            return null;
        }
        const cases = this.backend.all(
            `SELECT * FROM test_cases WHERE run_id = ? ORDER BY id ASC`,
            [Number(runId)]
        );
        const artifacts = this.backend.all(
            `SELECT a.*
             FROM artifacts a
             JOIN test_cases tc ON tc.id = a.test_case_id
             WHERE tc.run_id = ?
             ORDER BY a.id ASC`,
            [Number(runId)]
        );

        const byCase = new Map();
        for (const tc of cases) {
            byCase.set(tc.id, { ...tc, artifacts: [] });
        }
        for (const art of artifacts) {
            const parent = byCase.get(art.test_case_id);
            if (parent) {
                parent.artifacts.push(art);
            }
        }

        return {
            ...run,
            test_cases: Array.from(byCase.values()),
        };
    }

    getMetrics() {
        const agg = this.backend.get(
            `SELECT
                COUNT(*) AS total_runs,
                COALESCE(SUM(total_passed), 0) AS total_passed,
                COALESCE(SUM(total_failed), 0) AS total_failed,
                COALESCE(SUM(total_skipped), 0) AS total_skipped,
                COALESCE(AVG(duration_ms), 0) AS avg_duration_ms
             FROM runs`
        ) || {
            total_runs: 0,
            total_passed: 0,
            total_failed: 0,
            total_skipped: 0,
            avg_duration_ms: 0,
        };

        const totalRuns = Number(agg.total_runs) || 0;
        const totalPassed = Number(agg.total_passed) || 0;
        const totalFailed = Number(agg.total_failed) || 0;
        const totalSkipped = Number(agg.total_skipped) || 0;
        const executed = totalPassed + totalFailed;
        const passRate =
            executed > 0
                ? Math.round((totalPassed / executed) * 1000) / 10
                : 0;

        const suites = this.backend.all(
            `SELECT
                suite,
                SUM(CASE WHEN status = 'PASS' THEN 1 ELSE 0 END) AS passed,
                SUM(CASE WHEN status = 'FAIL' THEN 1 ELSE 0 END) AS failed,
                SUM(CASE WHEN status = 'SKIP' THEN 1 ELSE 0 END) AS skipped,
                COUNT(*) AS total
             FROM test_cases
             GROUP BY suite
             ORDER BY suite ASC`
        );

        const slowestTests = this.backend.all(
            `SELECT id, run_id, suite, name, profile, status, duration_ms
             FROM test_cases
             ORDER BY duration_ms DESC, id DESC
             LIMIT 10`
        );

        return {
            total_runs: totalRuns,
            total_passed: totalPassed,
            total_failed: totalFailed,
            total_skipped: totalSkipped,
            pass_rate: passRate,
            avg_duration_ms: Math.round(Number(agg.avg_duration_ms) || 0),
            suites,
            slowest_tests: slowestTests,
        };
    }

    deleteRun(runId) {
        return this.backend.run(`DELETE FROM runs WHERE id = ?`, [Number(runId)]);
    }

    close() {
        this.backend.close();
    }
}

export function openQaDb(dbPath = "qa_results/results.db") {
    return new QaDatabase(dbPath);
}
