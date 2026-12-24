// GridLock QA Orchestrator & Web Dashboard Behavioral Test Suite (Gate 1 TDD)
// Tests SQLite schema/FK persistence, CLI dry-run orchestration, and Web Dashboard
// HTTP contracts (metrics, run detail, artifact serving, path-traversal defense,
// and strict suite allowlist enforcement) using Node.js built-in modules only.

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import { openQaDb } from "./db.mjs";
import { createDashboardServer } from "./web_dashboard.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, "..");
const RUNNER_PATH = path.join(__dirname, "qa_runner.mjs");

function makeTempWorkspace() {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "gridlock-qa-test-"));
    const dbPath = path.join(dir, "results.db");
    const artifactsDir = path.join(dir, "artifacts");
    fs.mkdirSync(artifactsDir, { recursive: true });
    return { dir, dbPath, artifactsDir };
}

function cleanupTempWorkspace(dir) {
    fs.rmSync(dir, { recursive: true, force: true });
}

function httpRequest(port, method, rawPath, bodyObj = null) {
    return new Promise((resolve, reject) => {
        const payload = bodyObj !== null ? Buffer.from(JSON.stringify(bodyObj), "utf8") : null;
        const headers = {};
        if (payload) {
            headers["Content-Type"] = "application/json";
            headers["Content-Length"] = String(payload.length);
        }
        const req = http.request(
            {
                hostname: "127.0.0.1",
                port,
                method,
                path: rawPath,
                headers,
            },
            (res) => {
                const chunks = [];
                res.on("data", (c) => chunks.push(c));
                res.on("end", () => {
                    const buffer = Buffer.concat(chunks);
                    resolve({
                        statusCode: res.statusCode,
                        headers: res.headers,
                        bodyBuffer: buffer,
                        bodyText: buffer.toString("utf8"),
                    });
                });
            }
        );
        req.on("error", reject);
        if (payload) {
            req.write(payload);
        }
        req.end();
    });
}

test("SQLite schema persists runs, test_cases, artifacts, aggregates counts, and enforces foreign keys", () => {
    const { dir, dbPath } = makeTempWorkspace();
    try {
        const db = openQaDb(dbPath);
        try {
            const runId = db.createRun({
                timestamp: "2026-12-23T23:00:00Z",
                git_commit: "deadbeef",
                gridlock_bin: "../Gridlock/bazel-bin/gridlock",
                host_os: "linux-x86_64",
                duration_ms: 0,
            });
            assert.equal(typeof runId, "number");
            assert.ok(runId > 0);

            const passTcId = db.insertTestCase({
                run_id: runId,
                suite: "validate",
                name: "zero-em-dashes",
                profile: "fast",
                status: "PASS",
                duration_ms: 18,
                stdout: "PASS: 0 em-dashes",
                stderr: "",
            });
            const failTcId = db.insertTestCase({
                run_id: runId,
                suite: "gui_e2e",
                name: "test_server_rack_dock",
                profile: "atspi",
                status: "FAIL",
                duration_ms: 420,
                stdout: "",
                stderr: "NoSuchElementError: serverRackDock",
            });
            db.insertTestCase({
                run_id: runId,
                suite: "matrix",
                name: "mpich-hydra",
                profile: "mpich-hydra",
                status: "SKIP",
                duration_ms: 2,
                stdout: "MPICH not installed",
                stderr: "",
            });

            db.insertArtifact({
                test_case_id: failTcId,
                kind: "screenshot",
                file_path: "run_1/test_server_rack_dock.png",
            });
            db.insertArtifact({
                test_case_id: failTcId,
                kind: "video",
                file_path: "run_1/session.webm",
            });
            db.insertArtifact({
                test_case_id: passTcId,
                kind: "log",
                file_path: "run_1/validate.log",
            });

            // Foreign-key constraint must reject orphan test_cases and orphan artifacts
            assert.throws(() => {
                db.insertTestCase({
                    run_id: 999999,
                    suite: "validate",
                    name: "orphan-case",
                    profile: "",
                    status: "PASS",
                    duration_ms: 1,
                    stdout: "",
                    stderr: "",
                });
            });
            assert.throws(() => {
                db.insertArtifact({
                    test_case_id: 999999,
                    kind: "screenshot",
                    file_path: "orphan.png",
                });
            });

            const finalized = db.finalizeRun(runId, { duration_ms: 440 });
            assert.equal(finalized.total_passed, 1);
            assert.equal(finalized.total_failed, 1);
            assert.equal(finalized.total_skipped, 1);
            assert.equal(finalized.duration_ms, 440);

            const detail = db.getRunDetails(runId);
            assert.ok(detail);
            assert.equal(detail.test_cases.length, 3);
            const failedCase = detail.test_cases.find((tc) => tc.id === failTcId);
            assert.ok(failedCase);
            assert.equal(failedCase.artifacts.length, 2);
            assert.deepEqual(
                failedCase.artifacts.map((a) => a.kind).sort(),
                ["screenshot", "video"]
            );

            const metrics = db.getMetrics();
            assert.equal(metrics.total_runs, 1);
            assert.equal(metrics.total_passed, 1);
            assert.equal(metrics.total_failed, 1);
            assert.equal(metrics.total_skipped, 1);
            assert.equal(metrics.pass_rate, 50);

            // Cascade delete removes dependent test_cases and artifacts
            db.deleteRun(runId);
            assert.equal(db.getRunDetails(runId), null);
            assert.equal(db.listRuns().length, 0);
        } finally {
            db.close();
        }
    } finally {
        cleanupTempWorkspace(dir);
    }
});

test("CLI qa_runner.mjs --dry-run executes suites and persists run and test_cases to SQLite", () => {
    const { dir, dbPath, artifactsDir } = makeTempWorkspace();
    try {
        const proc = spawnSync(
            process.execPath,
            [
                RUNNER_PATH,
                "--suite",
                "all",
                "--dry-run",
                "--db",
                dbPath,
                "--artifacts-dir",
                artifactsDir,
                "--timeout",
                "60",
            ],
            {
                cwd: REPO_ROOT,
                env: { ...process.env, CI: "true", GIT_PAGER: "cat", GRIDLOCK_BIN: "" },
                encoding: "utf8",
            }
        );

        assert.equal(
            proc.status,
            0,
            `Expected qa_runner.mjs --dry-run exit 0, got ${proc.status}\nstdout:\n${proc.stdout}\nstderr:\n${proc.stderr}`
        );

        const db = openQaDb(dbPath);
        try {
            const runs = db.listRuns();
            assert.equal(runs.length, 1);
            const detail = db.getRunDetails(runs[0].id);
            assert.ok(detail);
            assert.equal(detail.total_failed, 0);
            assert.ok(detail.test_cases.length >= 4, "Expected rows across validate, matrix, lua, and gui_e2e");

            const recordedSuites = new Set(detail.test_cases.map((tc) => tc.suite));
            assert.ok(recordedSuites.has("validate"), "Missing validate suite rows");
            assert.ok(recordedSuites.has("matrix"), "Missing matrix suite rows");
            assert.ok(recordedSuites.has("lua"), "Missing lua suite rows");
            assert.ok(recordedSuites.has("gui_e2e"), "Missing gui_e2e suite rows");
        } finally {
            db.close();
        }
    } finally {
        cleanupTempWorkspace(dir);
    }
});

test("Web Dashboard serves HTML, run APIs, confined static artifacts, and rejects traversal and invalid suites", async () => {
    const { dir, dbPath, artifactsDir } = makeTempWorkspace();
    try {
        // Seed a sample PNG artifact and a populated SQLite run
        const runArtifactDir = path.join(artifactsDir, "run_1");
        fs.mkdirSync(runArtifactDir, { recursive: true });
        const pngHeader = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
        fs.writeFileSync(path.join(runArtifactDir, "failure_shot.png"), pngHeader);

        // Also place a secret file outside artifactsDir to test traversal confinement
        fs.writeFileSync(path.join(dir, "outside_secret.txt"), "top-secret");

        const db = openQaDb(dbPath);
        let seededRunId = 0;
        try {
            seededRunId = db.createRun({
                timestamp: "2026-12-23T23:10:00Z",
                git_commit: "8e130ea",
                gridlock_bin: "../Gridlock/bazel-bin/gridlock",
                host_os: "linux-x86_64",
                duration_ms: 0,
            });
            db.insertTestCase({
                run_id: seededRunId,
                suite: "validate",
                name: "root-agent-files-sync",
                profile: "fast",
                status: "PASS",
                duration_ms: 12,
                stdout: "PASS",
                stderr: "",
            });
            const failedId = db.insertTestCase({
                run_id: seededRunId,
                suite: "gui_e2e",
                name: "test_git_dock",
                profile: "atspi",
                status: "FAIL",
                duration_ms: 350,
                stdout: "",
                stderr: "Element gitWorkbenchDock not visible",
            });
            db.insertArtifact({
                test_case_id: failedId,
                kind: "screenshot",
                file_path: "run_1/failure_shot.png",
            });
            db.finalizeRun(seededRunId, { duration_ms: 362 });
        } finally {
            db.close();
        }

        const server = createDashboardServer({ dbPath, artifactsDir, runnerPath: RUNNER_PATH });
        await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
        const address = server.address();
        const port = typeof address === "object" && address ? address.port : 0;
        assert.ok(port > 0);

        try {
            // 1. GET / returns 200 HTML with dashboard sections and no external CDN scripts
            const htmlRes = await httpRequest(port, "GET", "/");
            assert.equal(htmlRes.statusCode, 200);
            assert.match(String(htmlRes.headers["content-type"]), /text\/html/);
            assert.match(htmlRes.bodyText, /GridLock QA Dashboard/);
            assert.match(htmlRes.bodyText, /Run History/i);
            assert.doesNotMatch(htmlRes.bodyText, /https?:\/\/cdn\./i);

            // 2. GET /api/runs returns accurate run counts and pass/fail totals
            const runsRes = await httpRequest(port, "GET", "/api/runs");
            assert.equal(runsRes.statusCode, 200);
            const runsJson = JSON.parse(runsRes.bodyText);
            assert.equal(runsJson.runs.length, 1);
            assert.equal(runsJson.runs[0].total_passed, 1);
            assert.equal(runsJson.runs[0].total_failed, 1);
            assert.equal(runsJson.metrics.total_runs, 1);

            // 3. GET /api/runs/<id> returns test_cases and nested artifacts
            const detailRes = await httpRequest(port, "GET", `/api/runs/${seededRunId}`);
            assert.equal(detailRes.statusCode, 200);
            const detailJson = JSON.parse(detailRes.bodyText);
            assert.equal(detailJson.id, seededRunId);
            assert.equal(detailJson.test_cases.length, 2);
            const failCase = detailJson.test_cases.find((tc) => tc.status === "FAIL");
            assert.ok(failCase);
            assert.equal(failCase.artifacts.length, 1);
            assert.equal(failCase.artifacts[0].file_path, "run_1/failure_shot.png");

            // 4. GET /artifacts/<relpath> serves valid file and blocks path traversal
            const artRes = await httpRequest(port, "GET", "/artifacts/run_1/failure_shot.png");
            assert.equal(artRes.statusCode, 200);
            assert.deepEqual(artRes.bodyBuffer, pngHeader);

            const travRaw = await httpRequest(port, "GET", "/artifacts/../outside_secret.txt");
            assert.ok(
                travRaw.statusCode === 400 || travRaw.statusCode === 403,
                `Expected 400 or 403 for raw '../' traversal, got ${travRaw.statusCode}`
            );

            const travEnc = await httpRequest(port, "GET", "/artifacts/..%2Foutside_secret.txt");
            assert.ok(
                travEnc.statusCode === 400 || travEnc.statusCode === 403,
                `Expected 400 or 403 for encoded '..%2F' traversal, got ${travEnc.statusCode}`
            );

            // 5. POST /api/run rejects unknown or injection-bearing suite names with 400
            const badSuite = await httpRequest(port, "POST", "/api/run", {
                suite: "validate; rm -rf /",
                dryRun: true,
            });
            assert.equal(badSuite.statusCode, 400);

            const unlistedSuite = await httpRequest(port, "POST", "/api/run", {
                suite: "unknown_suite",
                dryRun: true,
            });
            assert.equal(unlistedSuite.statusCode, 400);
        } finally {
            await new Promise((resolve) => server.close(resolve));
        }
    } finally {
        cleanupTempWorkspace(dir);
    }
});

test("Web Dashboard POST /api/run validates profile, accepts gridlock_bin, and returns stdout, stderr, run_id, and exit_code", async () => {
    const { dir, dbPath, artifactsDir } = makeTempWorkspace();
    try {
        const server = createDashboardServer({ dbPath, artifactsDir, runnerPath: RUNNER_PATH });
        await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
        const address = server.address();
        const port = typeof address === "object" && address ? address.port : 0;
        assert.ok(port > 0);

        try {
            // Reject unsafe profile names (shell metacharacters and path traversal) with 400
            for (const badProfile of ["ompi5-pmix; id", "../evil", "foo/bar", "a b"]) {
                const badRes = await httpRequest(port, "POST", "/api/run", {
                    suite: "matrix",
                    profile: badProfile,
                    dry_run: true,
                });
                assert.equal(
                    badRes.statusCode,
                    400,
                    `Expected 400 for unsafe profile '${badProfile}', got ${badRes.statusCode}`
                );
            }

            // Valid matrix dry-run with profile + gridlock_bin returns structured stdout/stderr/run_id/exit_code
            const okRes = await httpRequest(port, "POST", "/api/run", {
                suite: "matrix",
                profile: "ompi5-pmix",
                gridlock_bin: "",
                dry_run: true,
            });
            assert.equal(okRes.statusCode, 200);
            const payload = JSON.parse(okRes.bodyText);
            assert.equal(payload.ok, true);
            assert.equal(payload.exit_code, 0);
            assert.equal(typeof payload.run_id, "number");
            assert.ok(payload.run_id > 0);
            assert.equal(typeof payload.stdout, "string");
            assert.equal(typeof payload.stderr, "string");
            assert.match(payload.stdout, /GridLock QA Orchestrator Summary/);

            // Verify only the requested profile was persisted in SQLite
            const detailRes = await httpRequest(port, "GET", `/api/runs/${payload.run_id}`);
            assert.equal(detailRes.statusCode, 200);
            const detail = JSON.parse(detailRes.bodyText);
            assert.equal(detail.test_cases.length, 1);
            assert.equal(detail.test_cases[0].name, "ompi5-pmix");
        } finally {
            await new Promise((resolve) => server.close(resolve));
        }
    } finally {
        cleanupTempWorkspace(dir);
    }
});

test("Web Dashboard GET / and GET /api/config expose GRIDLOCK_BIN input, profile selector, and full stdout/stderr inspector", async () => {
    const { dir, dbPath, artifactsDir } = makeTempWorkspace();
    try {
        const server = createDashboardServer({ dbPath, artifactsDir, runnerPath: RUNNER_PATH });
        await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
        const address = server.address();
        const port = typeof address === "object" && address ? address.port : 0;
        assert.ok(port > 0);

        try {
            const cfgRes = await httpRequest(port, "GET", "/api/config");
            assert.equal(cfgRes.statusCode, 200);
            const cfg = JSON.parse(cfgRes.bodyText);
            assert.equal(typeof cfg.default_gridlock_bin, "string");
            assert.ok(Array.isArray(cfg.allowed_suites));

            const htmlRes = await httpRequest(port, "GET", "/");
            assert.equal(htmlRes.statusCode, 200);
            assert.match(htmlRes.bodyText, /id="gridlockBinInput"/);
            assert.match(htmlRes.bodyText, /id="suiteSelect"/);
            assert.match(htmlRes.bodyText, /id="profileSelect"/);
            assert.match(htmlRes.bodyText, /id="dryRunCheck"/);
            assert.match(htmlRes.bodyText, /id="liveRunOutput"/);
            assert.match(htmlRes.bodyText, /STDOUT/);
            assert.match(htmlRes.bodyText, /STDERR/);
        } finally {
            await new Promise((resolve) => server.close(resolve));
        }
    } finally {
        cleanupTempWorkspace(dir);
    }
});

test("Web Dashboard GET /api/run/stream rejects invalid suite/profile, streams SSE start/log/done events, and wires EventSource + Stop Run in HTML", async () => {
    const { dir, dbPath, artifactsDir } = makeTempWorkspace();
    try {
        const server = createDashboardServer({ dbPath, artifactsDir, runnerPath: RUNNER_PATH });
        await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
        const address = server.address();
        const port = typeof address === "object" && address ? address.port : 0;
        assert.ok(port > 0);

        try {
            // 1. Validation guards
            const badSuiteRes = await httpRequest(port, "GET", "/api/run/stream?suite=invalid");
            assert.equal(badSuiteRes.statusCode, 400);

            const badProfileRes = await httpRequest(
                port,
                "GET",
                `/api/run/stream?suite=matrix&profile=${encodeURIComponent("../bad;id")}`
            );
            assert.equal(badProfileRes.statusCode, 400);

            // 2. Live SSE streaming on fastest non-destructive suite (validate + dry_run=1)
            const sseRes = await httpRequest(
                port,
                "GET",
                "/api/run/stream?suite=validate&dry_run=1"
            );
            assert.equal(sseRes.statusCode, 200);
            assert.match(String(sseRes.headers["content-type"]), /text\/event-stream/);

            const blocks = sseRes.bodyText
                .split(/\r?\n\r?\n/)
                .map((b) => b.trim())
                .filter(Boolean);
            const events = [];
            for (const block of blocks) {
                let evName = "message";
                const dataLines = [];
                for (const line of block.split(/\r?\n/)) {
                    if (line.startsWith("event:")) evName = line.slice(6).trim();
                    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
                }
                if (dataLines.length > 0) {
                    events.push({ event: evName, data: JSON.parse(dataLines.join("\n")) });
                }
            }

            const startEv = events.find((e) => e.event === "start");
            assert.ok(startEv, "Expected SSE 'start' event");
            assert.equal(startEv.data.suite, "validate");

            const logEvents = events.filter((e) => e.event === "log");
            assert.ok(logEvents.length >= 1, "Expected at least one SSE 'log' event");
            for (const le of logEvents) {
                assert.ok(le.data.stream === "stdout" || le.data.stream === "stderr");
                assert.equal(typeof le.data.chunk, "string");
            }

            const doneEv = events.find((e) => e.event === "done");
            assert.ok(doneEv, "Expected SSE 'done' event");
            assert.equal(doneEv.data.ok, true);
            assert.equal(doneEv.data.exit_code, 0);
            assert.equal(typeof doneEv.data.run_id, "number");
            assert.ok(doneEv.data.run_id > 0);

            // 3. UI wiring check for EventSource, status badge, and Stop Run button
            const htmlRes = await httpRequest(port, "GET", "/");
            assert.equal(htmlRes.statusCode, 200);
            assert.match(htmlRes.bodyText, /new EventSource\(/);
            assert.match(htmlRes.bodyText, /id="runStatus"/);
            assert.match(htmlRes.bodyText, /id="stopBtn"/);
            assert.match(htmlRes.bodyText, /Stop Run/);
        } finally {
            await new Promise((resolve) => server.close(resolve));
        }
    } finally {
        cleanupTempWorkspace(dir);
    }
});
