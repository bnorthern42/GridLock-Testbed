#!/usr/bin/env node
// GridLock CLI QA Orchestrator (qa/qa_runner.mjs)
// Executes Non-GUI (validate, matrix, lua) and GUI (gui) suites non-interactively,
// persists structured test_cases and artifacts into SQLite (qa_results/results.db),
// and prints a concise CLI summary table. Uses Node.js built-in modules only.

import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

import { openQaDb } from "./db.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const FALLBACK_REPO_ROOT = path.resolve(__dirname, "..");

export function resolveWorkspaceRoot() {
    const candidate = path.resolve(process.env.BUILD_WORKSPACE_DIRECTORY || process.cwd());
    if (
        process.env.BUILD_WORKSPACE_DIRECTORY ||
        fs.existsSync(path.join(candidate, "MODULE.bazel")) ||
        fs.existsSync(path.join(candidate, "scripts", "validate_repo.sh"))
    ) {
        return candidate;
    }
    return FALLBACK_REPO_ROOT;
}

export const ALLOWED_SUITES = Object.freeze(["all", "validate", "matrix", "lua", "gui"]);
export const PROFILE_PATTERN = /^[a-zA-Z0-9._-]+$/;

export function detectSiblingGridlockBin(workspaceRoot = resolveWorkspaceRoot()) {
    const candidates = [
        path.resolve(workspaceRoot, "..", "Gridlock", "bazel-bin", "gridlock"),
        path.resolve(workspaceRoot, "..", "GridLock", "bazel-bin", "gridlock"),
    ];
    for (const candidate of candidates) {
        try {
            fs.accessSync(candidate, fs.constants.X_OK);
            return candidate;
        } catch {
            // Try next relative sibling candidate
        }
    }
    return "";
}

export function parseRunnerArgs(argv) {
    const workspaceRoot = resolveWorkspaceRoot();
    const envGridlock = process.env.GRIDLOCK_BIN;
    const defaultGridlock =
        envGridlock !== undefined
            ? envGridlock.trim()
            : detectSiblingGridlockBin(workspaceRoot);

    const opts = {
        repoRoot: workspaceRoot,
        suite: "all",
        profile: "",
        dbPath: path.join(workspaceRoot, "qa_results", "results.db"),
        artifactsDir: path.join(workspaceRoot, "qa_results", "artifacts"),
        gridlockBin: defaultGridlock,
        dryRun: false,
        timeoutSec: 120,
        help: false,
    };

    for (let i = 0; i < argv.length; i += 1) {
        const arg = argv[i];
        if (arg === "--suite") {
            if (i + 1 >= argv.length) throw new Error("--suite requires a value");
            opts.suite = argv[++i];
        } else if (arg === "--profile") {
            if (i + 1 >= argv.length) throw new Error("--profile requires a profile name");
            opts.profile = argv[++i].trim();
        } else if (arg === "--db") {
            if (i + 1 >= argv.length) throw new Error("--db requires a file path");
            opts.dbPath = path.resolve(workspaceRoot, argv[++i]);
        } else if (arg === "--artifacts-dir") {
            if (i + 1 >= argv.length) throw new Error("--artifacts-dir requires a directory path");
            opts.artifactsDir = path.resolve(workspaceRoot, argv[++i]);
        } else if (arg === "--gridlock") {
            if (i + 1 >= argv.length) throw new Error("--gridlock requires a binary path");
            opts.gridlockBin = argv[++i].trim();
        } else if (arg === "--dry-run") {
            opts.dryRun = true;
        } else if (arg === "--timeout") {
            if (i + 1 >= argv.length) throw new Error("--timeout requires seconds");
            const parsed = Number(argv[++i]);
            if (!Number.isFinite(parsed) || parsed <= 0) {
                throw new Error("--timeout must be a positive number");
            }
            opts.timeoutSec = Math.round(parsed);
        } else if (arg === "-h" || arg === "--help") {
            opts.help = true;
        } else {
            throw new Error(`Unknown argument: ${arg}`);
        }
    }

    if (!ALLOWED_SUITES.includes(opts.suite)) {
        throw new Error(
            `Invalid --suite '${opts.suite}'. Allowed values: ${ALLOWED_SUITES.join(", ")}`
        );
    }

    if (opts.profile && !PROFILE_PATTERN.test(opts.profile)) {
        throw new Error(`Invalid --profile '${opts.profile}': must match ${PROFILE_PATTERN}`);
    }

    return opts;
}

function detectGitCommit(repoRoot) {
    const res = spawnSync("git", ["rev-parse", "--short", "HEAD"], {
        cwd: repoRoot,
        env: { ...process.env, GIT_PAGER: "cat" },
        encoding: "utf8",
        shell: false,
    });
    if (res.status === 0 && res.stdout) {
        return res.stdout.trim();
    }
    return "unknown";
}

function execCommand(cmd, args, { cwd, env, timeoutSec }) {
    const t0 = Date.now();
    const res = spawnSync(cmd, args, {
        cwd,
        env: {
            ...process.env,
            CI: "true",
            GIT_PAGER: "cat",
            PYTHONDONTWRITEBYTECODE: "1",
            ...env,
        },
        encoding: "utf8",
        timeout: timeoutSec * 1000,
        shell: false,
    });
    const durationMs = Date.now() - t0;
    const stdout = res.stdout || "";
    let stderr = res.stderr || "";
    if (res.error) {
        stderr = `${stderr}\n${res.error.message}`.trim();
    }
    const status = res.status === null ? 124 : res.status;
    return { status, stdout, stderr, durationMs };
}

function runValidateSuite(db, runId, { repoRoot, timeoutSec }) {
    const script = path.join(repoRoot, "scripts", "validate_repo.sh");
    const res = execCommand(script, ["--fast"], {
        cwd: repoRoot,
        env: {},
        timeoutSec,
    });

    const rowRe = /^([a-z0-9-]+)\s+\|\s+(PASS|FAIL|SKIP)\s+\|\s+(.+)$/;
    const lines = res.stdout.split(/\r?\n/);
    let parsedRows = 0;
    const perCheckMs = Math.max(1, Math.round(res.durationMs / 9));

    for (const line of lines) {
        const m = rowRe.exec(line.trim());
        if (!m) continue;
        parsedRows += 1;
        db.insertTestCase({
            run_id: runId,
            suite: "validate",
            name: m[1],
            profile: "fast",
            status: m[2],
            duration_ms: perCheckMs,
            stdout: `${m[3].trim()}\n\n--- Full validate_repo.sh output ---\n${res.stdout.trim()}`,
            stderr: res.stderr,
        });
    }

    if (parsedRows === 0) {
        db.insertTestCase({
            run_id: runId,
            suite: "validate",
            name: "validate_repo",
            profile: "fast",
            status: res.status === 0 ? "PASS" : "FAIL",
            duration_ms: res.durationMs,
            stdout: res.stdout,
            stderr: res.stderr,
        });
    }
}

function runMatrixSuite(db, runId, { repoRoot, dryRun, gridlockBin, profile, timeoutSec }) {
    const script = path.join(repoRoot, "scripts", "run_matrix.sh");
    const args = ["--timeout", String(timeoutSec)];
    if (profile) {
        args.push("--profile", profile);
    }
    if (dryRun) {
        args.push("--dry-run");
    } else if (gridlockBin) {
        args.push("--gridlock", gridlockBin);
    }

    const res = execCommand(script, args, {
        cwd: repoRoot,
        env: { GRIDLOCK_BIN: gridlockBin || "" },
        timeoutSec: timeoutSec * 2,
    });

    const rowRe = /^([a-z0-9-]+)\s+\|\s+([A-Za-z ]+?)\s+\|\s+(PASS|FAIL|SKIP|READY)\s+\|\s+(.+)$/;
    const lines = res.stdout.split(/\r?\n/);
    let parsedRows = 0;
    const perProfileMs = Math.max(1, Math.round(res.durationMs / 11));

    for (const line of lines) {
        const m = rowRe.exec(line.trim());
        if (!m) continue;
        parsedRows += 1;
        const profileName = m[1];
        const category = m[2].trim();
        const rawStatus = m[3];
        const note = m[4].trim();
        const normalizedStatus = rawStatus === "READY" ? "PASS" : rawStatus;
        const headerLine =
            rawStatus === "READY"
                ? `[dry-run READY] (${category}) ${note}`
                : `(${category}) ${note}`;
        const runLogPath = path.join(repoRoot, "build", "matrix", profileName, "run.log");
        let profileLog = "";
        if (!dryRun && fs.existsSync(runLogPath)) {
            try {
                profileLog = `\n\n--- build/matrix/${profileName}/run.log ---\n${fs.readFileSync(runLogPath, "utf8").trim()}`;
            } catch {
                profileLog = "";
            }
        }
        const fullStdout = `${headerLine}${profileLog}\n\n--- run_matrix.sh stdout ---\n${res.stdout.trim()}`;

        db.insertTestCase({
            run_id: runId,
            suite: "matrix",
            name: profileName,
            profile: dryRun ? `${profileName}:dry-run` : profileName,
            status: normalizedStatus,
            duration_ms: perProfileMs,
            stdout: fullStdout,
            stderr: res.stderr,
        });
    }

    if (parsedRows === 0) {
        db.insertTestCase({
            run_id: runId,
            suite: "matrix",
            name: "run_matrix",
            profile: dryRun ? "dry-run" : "live",
            status: res.status === 0 ? "PASS" : "FAIL",
            duration_ms: res.durationMs,
            stdout: res.stdout,
            stderr: res.stderr,
        });
    }
}

function runLuaSuite(db, runId, { repoRoot, dryRun, gridlockBin, timeoutSec }) {
    const luaScript = path.join(repoRoot, ".gridlock", "batch_smoke.lua");

    if (!gridlockBin) {
        db.insertTestCase({
            run_id: runId,
            suite: "lua",
            name: "batch_smoke.lua",
            profile: dryRun ? "dry-run" : "headless",
            status: "SKIP",
            duration_ms: 0,
            stdout: "Skipped: --gridlock / GRIDLOCK_BIN not set",
            stderr: "",
        });
        return;
    }

    if (dryRun) {
        const t0 = Date.now();
        let canExec = false;
        try {
            fs.accessSync(gridlockBin, fs.constants.X_OK);
            canExec = true;
        } catch {
            canExec = false;
        }
        db.insertTestCase({
            run_id: runId,
            suite: "lua",
            name: "batch_smoke.lua",
            profile: "dry-run",
            status: canExec && fs.existsSync(luaScript) ? "PASS" : "FAIL",
            duration_ms: Date.now() - t0,
            stdout: canExec
                ? `[dry-run] Verified executable ${gridlockBin} and ${luaScript}`
                : "",
            stderr: canExec ? "" : `GridLock binary not executable: ${gridlockBin}`,
        });
        return;
    }

    const res = execCommand(gridlockBin, ["--batch-script", luaScript], {
        cwd: repoRoot,
        env: {},
        timeoutSec,
    });
    const combined = `${res.stdout}\n${res.stderr}`;

    let status = "FAIL";
    if (res.status === 0 && /BATCH_SMOKE_RESULT:\s*PASS/.test(combined)) {
        status = "PASS";
    } else if (/GRIDLOCK_HAS_LUA=0/.test(combined)) {
        status = "SKIP";
    }

    db.insertTestCase({
        run_id: runId,
        suite: "lua",
        name: "batch_smoke.lua",
        profile: "headless",
        status,
        duration_ms: res.durationMs,
        stdout: res.stdout,
        stderr: res.stderr,
    });
}

function normalizeArtifactRelPath(artifactsDir, rawPath, runRelDir) {
    const candidate = path.isAbsolute(rawPath)
        ? rawPath
        : path.resolve(artifactsDir, runRelDir, rawPath);
    const rel = path.relative(artifactsDir, candidate).replace(/\\/g, "/");
    if (rel.startsWith("..") || path.isAbsolute(rel)) {
        return null;
    }
    return rel;
}

function runGuiSuite(db, runId, { repoRoot, dryRun, gridlockBin, artifactsDir, timeoutSec }) {
    const script = path.join(repoRoot, "scripts", "run_gui_e2e.sh");
    const runRelDir = `run_${runId}`;
    const runArtifactDir = path.join(artifactsDir, runRelDir);
    fs.mkdirSync(runArtifactDir, { recursive: true });

    const args = ["--timeout", String(timeoutSec)];
    if (dryRun) {
        args.push("--dry-run");
    }
    if (gridlockBin) {
        args.push("--gridlock", gridlockBin);
    }

    const res = execCommand(script, args, {
        cwd: repoRoot,
        env: {
            GRIDLOCK_ARTIFACT_DIR: runArtifactDir,
        },
        timeoutSec: timeoutSec + 15,
    });

    // Save suite stdout/stderr log artifact
    const logRelPath = `${runRelDir}/gui_e2e.log`;
    fs.writeFileSync(
        path.join(artifactsDir, logRelPath),
        `--- STDOUT ---\n${res.stdout}\n--- STDERR ---\n${res.stderr}\n`,
        "utf8"
    );

    const caseIdByName = new Map();

    if (res.status === 0 && (dryRun || /SKIP live Selenium AT-SPI GUI tests/.test(res.stdout))) {
        const contractId = db.insertTestCase({
            run_id: runId,
            suite: "gui_e2e",
            name: "offline-contract-tests",
            profile: dryRun ? "dry-run" : "offline",
            status: "PASS",
            duration_ms: res.durationMs,
            stdout: res.stdout,
            stderr: res.stderr,
        });
        db.insertArtifact({
            test_case_id: contractId,
            kind: "log",
            file_path: logRelPath,
        });
        caseIdByName.set("offline-contract-tests", contractId);

        db.insertTestCase({
            run_id: runId,
            suite: "gui_e2e",
            name: "live-atspi-smoke",
            profile: dryRun ? "dry-run" : "atspi",
            status: "SKIP",
            duration_ms: 0,
            stdout: dryRun
                ? "Dry-run mode: live Wayland/AT-SPI session skipped"
                : "Skipped: missing live AT-SPI prerequisites",
            stderr: "",
        });
    } else {
        const primaryStatus = res.status === 0 ? "PASS" : "FAIL";
        const smokeId = db.insertTestCase({
            run_id: runId,
            suite: "gui_e2e",
            name: "selenium-atspi-smoke",
            profile: "atspi",
            status: primaryStatus,
            duration_ms: res.durationMs,
            stdout: res.stdout,
            stderr: res.stderr,
        });
        db.insertArtifact({
            test_case_id: smokeId,
            kind: "log",
            file_path: logRelPath,
        });
        caseIdByName.set("selenium-atspi-smoke", smokeId);
    }

    // Ingest manifest.json written by pytest_runtest_makereport hook (screenshots / videos)
    const manifestPath = path.join(runArtifactDir, "manifest.json");
    if (fs.existsSync(manifestPath)) {
        try {
            const entries = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
            if (Array.isArray(entries)) {
                for (const entry of entries) {
                    if (!entry || typeof entry.file_path !== "string") continue;
                    const kind =
                        entry.kind === "video" || entry.kind === "log"
                            ? entry.kind
                            : "screenshot";
                    const testName = String(entry.test_name || "selenium-atspi-smoke");
                    let tcId = caseIdByName.get(testName);
                    if (!tcId) {
                        tcId = db.insertTestCase({
                            run_id: runId,
                            suite: "gui_e2e",
                            name: testName,
                            profile: "atspi",
                            status: "FAIL",
                            duration_ms: 0,
                            stdout: "",
                            stderr: String(entry.error || "Captured failure artifact"),
                        });
                        caseIdByName.set(testName, tcId);
                    }
                    const relFile = normalizeArtifactRelPath(
                        artifactsDir,
                        entry.file_path,
                        runRelDir
                    );
                    if (relFile) {
                        db.insertArtifact({
                            test_case_id: tcId,
                            kind,
                            file_path: relFile,
                        });
                    }
                }
            }
        } catch {
            // Ignore malformed manifest so test results remain recorded
        }
    }
}

export function runQaOrchestrator(rawOptions = {}) {
    const suite = rawOptions.suite || "all";
    if (!ALLOWED_SUITES.includes(suite)) {
        throw new Error(`Invalid suite '${suite}'`);
    }
    const repoRoot = rawOptions.repoRoot || resolveWorkspaceRoot();
    const profile = rawOptions.profile ? String(rawOptions.profile).trim() : "";
    if (profile && !PROFILE_PATTERN.test(profile)) {
        throw new Error(`Invalid profile '${profile}'`);
    }
    const dbPath = path.resolve(
        repoRoot,
        rawOptions.dbPath || path.join("qa_results", "results.db")
    );
    const artifactsDir = path.resolve(
        repoRoot,
        rawOptions.artifactsDir || path.join("qa_results", "artifacts")
    );
    const gridlockBin =
        rawOptions.gridlockBin !== undefined
            ? String(rawOptions.gridlockBin).trim()
            : process.env.GRIDLOCK_BIN !== undefined
              ? process.env.GRIDLOCK_BIN.trim()
              : detectSiblingGridlockBin(repoRoot);
    const dryRun = Boolean(rawOptions.dryRun);
    const timeoutSec = Number(rawOptions.timeoutSec) || 120;

    fs.mkdirSync(artifactsDir, { recursive: true });
    const db = openQaDb(dbPath);
    const t0 = Date.now();

    try {
        const runId = db.createRun({
            timestamp: new Date().toISOString(),
            git_commit: detectGitCommit(repoRoot),
            gridlock_bin: gridlockBin || "(auto/unset)",
            host_os: `${process.platform}-${process.arch}`,
            duration_ms: 0,
        });

        const runAll = suite === "all";
        if (runAll || suite === "validate") {
            runValidateSuite(db, runId, { repoRoot, timeoutSec });
        }
        if (runAll || suite === "matrix") {
            runMatrixSuite(db, runId, { repoRoot, dryRun, gridlockBin, profile, timeoutSec });
        }
        if (runAll || suite === "lua") {
            runLuaSuite(db, runId, { repoRoot, dryRun, gridlockBin, timeoutSec });
        }
        if (runAll || suite === "gui") {
            runGuiSuite(db, runId, {
                repoRoot,
                dryRun,
                gridlockBin,
                artifactsDir,
                timeoutSec,
            });
        }

        const finalized = db.finalizeRun(runId, { duration_ms: Date.now() - t0 });
        return {
            run: finalized,
            dbPath,
            exitCode: finalized.total_failed > 0 ? 1 : 0,
        };
    } finally {
        db.close();
    }
}

function printUsage() {
    console.log(
        [
            "Usage: ./qa/qa_runner.mjs [options]",
            "Options:",
            "  --suite {all,validate,matrix,lua,gui}  Suite to execute (default: all)",
            "  --profile <name>                       Optional matrix profile filter",
            "  --db <path>                            SQLite DB path (default: qa_results/results.db)",
            "  --artifacts-dir <path>                 Artifact root (default: qa_results/artifacts)",
            "  --gridlock <path>                      GridLock binary path (fallback: GRIDLOCK_BIN)",
            "  --dry-run                              Run non-destructive dry-run modes",
            "  --timeout <seconds>                    Per-suite timeout in seconds (default: 120)",
        ].join("\n")
    );
}

function printSummaryTable(run, dbPath, suite, dryRun) {
    console.log("");
    console.log("==============================================================");
    console.log(`GridLock QA Orchestrator Summary (suite=${suite}, dry_run=${dryRun})`);
    console.log("==============================================================");
    console.log(`Run ID    : ${run.id}`);
    console.log(`Commit    : ${run.git_commit}`);
    console.log(`Passed    : ${run.total_passed}`);
    console.log(`Failed    : ${run.total_failed}`);
    console.log(`Skipped   : ${run.total_skipped}`);
    console.log(`Duration  : ${run.duration_ms} ms`);
    console.log(`DB Path   : ${dbPath}`);
    console.log("==============================================================");
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
    try {
        const opts = parseRunnerArgs(process.argv.slice(2));
        if (opts.help) {
            printUsage();
            process.exit(0);
        }
        const result = runQaOrchestrator(opts);
        printSummaryTable(result.run, result.dbPath, opts.suite, opts.dryRun);
        process.exit(result.exitCode);
    } catch (err) {
        console.error(`[qa_runner] Error: ${err.message}`);
        process.exit(2);
    }
}
