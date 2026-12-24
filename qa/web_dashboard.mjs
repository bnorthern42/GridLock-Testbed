#!/usr/bin/env node
// GridLock Local QA Web Dashboard (qa/web_dashboard.mjs)
// Self-contained Node.js HTTP server (zero external npm packages, zero CDN links)
// displaying SQLite pass/fail metrics, run history, GRIDLOCK_BIN / matrix profile
// controls, live run output, and a full stdout/stderr + visual failure inspector.

import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { spawn, spawnSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

import { openQaDb } from "./db.mjs";
import {
    ALLOWED_SUITES,
    PROFILE_PATTERN,
    detectSiblingGridlockBin,
    resolveWorkspaceRoot,
} from "./qa_runner.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const MAX_OUTPUT_BYTES = 512 * 1024;
const MATRIX_PROFILES = Object.freeze([
    "ompi5-pmix",
    "ompi-ofi-local",
    "ompi-ucx-local",
    "omp-libgomp",
    "omp-libomp",
    "mpich-hydra",
    "intel-mpi",
    "omp-libiomp",
]);

const MIME_TYPES = Object.freeze({
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webm": "video/webm",
    ".mp4": "video/mp4",
    ".log": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".json": "application/json; charset=utf-8",
});

function truncateOutput(text) {
    const str = String(text || "");
    if (Buffer.byteLength(str, "utf8") <= MAX_OUTPUT_BYTES) {
        return str;
    }
    return `${str.slice(0, MAX_OUTPUT_BYTES)}\n[truncated output exceeding 512 KB]`;
}

const DASHBOARD_HTML = `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GridLock QA Dashboard</title>
<style>
  :root {
    --bg: #0f172a;
    --panel: #1e293b;
    --panel-alt: #273549;
    --border: #334155;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --pass: #22c55e;
    --fail: #ef4444;
    --skip: #eab308;
    --accent: #38bdf8;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: system-ui, -apple-system, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
  }
  header {
    padding: 1rem 1.5rem;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
  }
  header h1 { margin: 0; font-size: 1.25rem; }
  .controls {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.6rem;
  }
  select, button, input[type="text"], input[type="checkbox"] {
    font: inherit;
  }
  select, button, input[type="text"] {
    padding: 0.38rem 0.65rem;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--panel-alt);
    color: var(--text);
  }
  input[type="text"] { min-width: 260px; }
  button.primary {
    background: #0284c7;
    border-color: #0369a1;
    cursor: pointer;
    font-weight: 600;
  }
  button.primary:disabled { opacity: 0.6; cursor: wait; }
  button.danger {
    background: #b91c1c;
    border-color: #991b1b;
    cursor: pointer;
    font-weight: 600;
  }
  button.danger:disabled { opacity: 0.45; cursor: not-allowed; }
  .stderr-chunk { color: #fca5a5; }
  main {
    padding: 1.25rem 1.5rem;
    max-width: 1440px;
    margin: 0 auto;
    display: grid;
    gap: 1.25rem;
  }
  .cards {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
    gap: 1rem;
  }
  .card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem;
  }
  .card .label { color: var(--muted); font-size: 0.85rem; }
  .card .value { font-size: 1.6rem; font-weight: 700; margin-top: 0.25rem; }
  .grid-two {
    display: grid;
    grid-template-columns: 1fr 1.35fr;
    gap: 1.25rem;
  }
  @media (max-width: 980px) {
    .grid-two { grid-template-columns: 1fr; }
  }
  section.panel {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem;
    overflow-x: auto;
  }
  section.panel h2 {
    margin: 0 0 0.75rem 0;
    font-size: 1.05rem;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.9rem;
  }
  th, td {
    text-align: left;
    padding: 0.5rem 0.6rem;
    border-bottom: 1px solid var(--border);
  }
  tr.clickable { cursor: pointer; }
  tr.clickable:hover, tr.selected { background: var(--panel-alt); }
  .badge {
    display: inline-block;
    padding: 0.12rem 0.5rem;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 700;
  }
  .badge.PASS { background: rgba(34, 197, 94, 0.2); color: var(--pass); }
  .badge.FAIL { background: rgba(239, 68, 68, 0.2); color: var(--fail); }
  .badge.SKIP { background: rgba(234, 179, 8, 0.2); color: var(--skip); }
  pre {
    background: #0b1120;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0.75rem;
    overflow-x: auto;
    font-size: 0.82rem;
    max-height: 320px;
    white-space: pre-wrap;
  }
  .meta-bar {
    color: var(--muted);
    font-size: 0.86rem;
    margin: 0.35rem 0 0.65rem 0;
  }
  .media-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
    gap: 0.9rem;
    margin-top: 0.75rem;
  }
  .media-box {
    background: #0b1120;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0.6rem;
  }
  .media-box img, .media-box video {
    width: 100%;
    border-radius: 4px;
    display: block;
  }
  .status-msg { color: var(--accent); font-size: 0.88rem; }
</style>
</head>
<body>
<header>
  <h1>GridLock QA Dashboard</h1>
  <div class="controls">
    <label for="suiteSelect">Suite:</label>
    <select id="suiteSelect">
      <option value="all">all</option>
      <option value="validate">validate</option>
      <option value="matrix">matrix</option>
      <option value="lua">lua</option>
      <option value="gui">gui</option>
    </select>

    <label for="profileSelect">Matrix Profile:</label>
    <select id="profileSelect">
      <option value="">(all profiles)</option>
      <option value="ompi5-pmix">ompi5-pmix</option>
      <option value="ompi-ofi-local">ompi-ofi-local</option>
      <option value="ompi-ucx-local">ompi-ucx-local</option>
      <option value="omp-libgomp">omp-libgomp</option>
      <option value="omp-libomp">omp-libomp</option>
      <option value="mpich-hydra">mpich-hydra</option>
      <option value="intel-mpi">intel-mpi</option>
      <option value="omp-libiomp">omp-libiomp</option>
    </select>

    <label for="gridlockBinInput">GRIDLOCK_BIN:</label>
    <input id="gridlockBinInput" type="text" placeholder="Auto-detected or path to gridlock binary">

    <label><input type="checkbox" id="dryRunCheck"> Dry Run</label>
    <button class="primary" id="runBtn" type="button">Run Suite</button>
    <button class="danger" id="stopBtn" type="button" disabled>Stop Run</button>
    <span class="status-msg" id="runStatus"></span>
  </div>
</header>
<main>
  <div class="cards">
    <div class="card"><div class="label">Total Runs</div><div class="value" id="mRuns">0</div></div>
    <div class="card"><div class="label">Pass Rate</div><div class="value" id="mPassRate">0%</div></div>
    <div class="card"><div class="label">Total Failures</div><div class="value" id="mFailures">0</div></div>
    <div class="card"><div class="label">Avg Duration</div><div class="value" id="mDuration">0 ms</div></div>
  </div>

  <section class="panel" id="liveRunPanel" style="display:none;">
    <h2>Latest Triggered Run Output</h2>
    <div id="liveRunOutput"></div>
  </section>

  <div class="grid-two">
    <section class="panel">
      <h2>Run History</h2>
      <table>
        <thead>
          <tr><th>ID</th><th>Timestamp</th><th>Commit</th><th>Pass</th><th>Fail</th><th>Skip</th><th>Duration</th></tr>
        </thead>
        <tbody id="runsBody"></tbody>
      </table>
    </section>

    <section class="panel">
      <h2 id="casesHeading">Test Cases</h2>
      <table>
        <thead>
          <tr><th>Suite</th><th>Name</th><th>Profile</th><th>Status</th><th>Time</th><th>Artifacts</th></tr>
        </thead>
        <tbody id="casesBody"></tbody>
      </table>
    </section>
  </div>

  <section class="panel">
    <h2>Test Case &amp; Visual Failure Inspector (STDOUT / STDERR)</h2>
    <div id="inspectorContent">Select any test case above (PASS, FAIL, or SKIP) to inspect full STDOUT, STDERR, screenshots, and WebM recordings.</div>
  </section>
</main>
<script>
  let activeRunId = null;
  let activeCaseId = null;
  let activeEventSource = null;

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function loadConfig() {
    try {
      const res = await fetch("/api/config");
      if (!res.ok) return;
      const cfg = await res.json();
      const input = document.getElementById("gridlockBinInput");
      if (cfg.default_gridlock_bin && !input.value) {
        input.value = cfg.default_gridlock_bin;
      }
    } catch {
      // Ignore config fetch errors
    }
  }

  async function loadRuns(selectLatest = false) {
    const res = await fetch("/api/runs");
    const data = await res.json();
    const m = data.metrics || {};
    document.getElementById("mRuns").textContent = m.total_runs ?? 0;
    document.getElementById("mPassRate").textContent = (m.pass_rate ?? 0) + "%";
    document.getElementById("mFailures").textContent = m.total_failed ?? 0;
    document.getElementById("mDuration").textContent = (m.avg_duration_ms ?? 0) + " ms";

    const tbody = document.getElementById("runsBody");
    tbody.innerHTML = "";
    const runs = data.runs || [];
    for (const r of runs) {
      const tr = document.createElement("tr");
      tr.className = "clickable" + (r.id === activeRunId ? " selected" : "");
      tr.innerHTML =
        "<td>#" + r.id + "</td>" +
        "<td>" + esc(r.timestamp) + "</td>" +
        "<td><code>" + esc(r.git_commit) + "</code></td>" +
        "<td>" + r.total_passed + "</td>" +
        "<td>" + r.total_failed + "</td>" +
        "<td>" + r.total_skipped + "</td>" +
        "<td>" + r.duration_ms + " ms</td>";
      tr.addEventListener("click", () => selectRun(r.id));
      tbody.appendChild(tr);
    }

    if ((selectLatest || activeRunId === null) && runs.length > 0) {
      await selectRun(runs[0].id);
    }
  }

  async function selectRun(runId) {
    activeRunId = runId;
    document.getElementById("casesHeading").textContent = "Test Cases (Run #" + runId + ")";
    const res = await fetch("/api/runs/" + runId);
    if (!res.ok) return;
    const detail = await res.json();
    const tbody = document.getElementById("casesBody");
    tbody.innerHTML = "";
    const cases = detail.test_cases || [];
    let firstFail = null;

    for (const tc of cases) {
      if (!firstFail && tc.status === "FAIL") firstFail = tc;
      const tr = document.createElement("tr");
      tr.className = "clickable" + (tc.id === activeCaseId ? " selected" : "");
      const artCount = (tc.artifacts || []).length;
      tr.innerHTML =
        "<td>" + esc(tc.suite) + "</td>" +
        "<td>" + esc(tc.name) + "</td>" +
        "<td>" + esc(tc.profile) + "</td>" +
        "<td><span class='badge " + esc(tc.status) + "'>" + esc(tc.status) + "</span></td>" +
        "<td>" + tc.duration_ms + " ms</td>" +
        "<td>" + artCount + "</td>";
      tr.addEventListener("click", () => {
        for (const row of tbody.querySelectorAll("tr")) row.classList.remove("selected");
        tr.classList.add("selected");
        renderInspector(tc);
      });
      tbody.appendChild(tr);
    }

    if (firstFail) {
      renderInspector(firstFail);
    } else if (cases.length > 0) {
      renderInspector(cases[0]);
    }
  }

  function renderInspector(tc) {
    activeCaseId = tc.id;
    const container = document.getElementById("inspectorContent");
    const arts = tc.artifacts || [];
    let mediaHtml = "";
    for (const a of arts) {
      const url = "/artifacts/" + encodeURI(a.file_path);
      if (a.kind === "screenshot") {
        mediaHtml += "<div class='media-box'><div>Screenshot: <code>" + esc(a.file_path) +
          "</code></div><img src='" + url + "' alt='Failure screenshot'></div>";
      } else if (a.kind === "video") {
        mediaHtml += "<div class='media-box'><div>Video: <code>" + esc(a.file_path) +
          "</code></div><video controls src='" + url + "'></video></div>";
      } else {
        mediaHtml += "<div class='media-box'><div>Log Artifact: <a style='color:#38bdf8' href='" +
          url + "' target='_blank'>" + esc(a.file_path) + "</a></div></div>";
      }
    }

    container.innerHTML =
      "<div><strong>" + esc(tc.suite) + " / " + esc(tc.name) + "</strong> " +
      "<span class='badge " + esc(tc.status) + "'>" + esc(tc.status) + "</span></div>" +
      "<div class='meta-bar'>Profile: <code>" + esc(tc.profile || "(default)") +
      "</code> | Duration: " + esc(tc.duration_ms) + " ms</div>" +
      (mediaHtml ? "<div class='media-grid'>" + mediaHtml + "</div>" : "") +
      "<h3>STDOUT</h3><pre>" + esc(tc.stdout || "(empty)") + "</pre>" +
      "<h3>STDERR</h3><pre>" + esc(tc.stderr || "(empty)") + "</pre>";
  }

  function setRunControlsBusy(busy) {
    document.getElementById("runBtn").disabled = busy;
    document.getElementById("stopBtn").disabled = !busy;
  }

  function appendLiveChunk(stream, chunk) {
    const pre = document.getElementById("liveLogPre");
    if (!pre) return;
    const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 24;
    const span = document.createElement("span");
    if (stream === "stderr") {
      span.className = "stderr-chunk";
    }
    span.textContent = chunk;
    pre.appendChild(span);
    if (atBottom) {
      pre.scrollTop = pre.scrollHeight;
    }
  }

  document.getElementById("stopBtn").addEventListener("click", () => {
    if (activeEventSource) {
      activeEventSource.close();
      activeEventSource = null;
    }
    document.getElementById("runStatus").textContent = "Stopped";
    setRunControlsBusy(false);
  });

  document.getElementById("runBtn").addEventListener("click", () => {
    const statusEl = document.getElementById("runStatus");
    const suite = document.getElementById("suiteSelect").value;
    const profile = document.getElementById("profileSelect").value;
    const gridlockBin = document.getElementById("gridlockBinInput").value.trim();
    const dryRun = document.getElementById("dryRunCheck").checked;

    if (activeEventSource) {
      activeEventSource.close();
      activeEventSource = null;
    }

    const livePanel = document.getElementById("liveRunPanel");
    const liveOut = document.getElementById("liveRunOutput");
    livePanel.style.display = "block";
    liveOut.innerHTML =
      "<div class='meta-bar' id='liveRunMeta'>Streaming " + esc(suite) +
      (profile ? " (" + esc(profile) + ")" : "") + "...</div>" +
      "<pre id='liveLogPre'></pre>";

    setRunControlsBusy(true);
    statusEl.textContent = "Running...";

    const params = new URLSearchParams();
    params.set("suite", suite);
    if (profile) params.set("profile", profile);
    if (gridlockBin) params.set("gridlock_bin", gridlockBin);
    if (dryRun) params.set("dry_run", "1");

    const es = new EventSource("/api/run/stream?" + params.toString());
    activeEventSource = es;

    es.addEventListener("start", (ev) => {
      try {
        const info = JSON.parse(ev.data);
        const meta = document.getElementById("liveRunMeta");
        if (meta) {
          meta.textContent =
            "Suite: " + info.suite +
            (info.profile ? " | Profile: " + info.profile : "") +
            (info.dry_run ? " | Mode: dry-run" : " | Mode: live");
        }
      } catch {
        // Ignore parse error
      }
    });

    es.addEventListener("log", (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        appendLiveChunk(msg.stream, msg.chunk || "");
      } catch {
        appendLiveChunk("stdout", ev.data || "");
      }
    });

    es.addEventListener("done", async (ev) => {
      es.close();
      if (activeEventSource === es) activeEventSource = null;
      setRunControlsBusy(false);
      try {
        const done = JSON.parse(ev.data);
        statusEl.textContent = done.ok
          ? "Passed (exit 0)"
          : "Failed (exit " + done.exit_code + ")";
        await loadRuns(true);
        if (done.run_id) {
          await selectRun(done.run_id);
        }
      } catch {
        statusEl.textContent = "Completed";
        await loadRuns(true);
      }
    });

    es.addEventListener("error", (ev) => {
      if (ev && ev.data) {
        try {
          const err = JSON.parse(ev.data);
          appendLiveChunk("stderr", "\n[error] " + (err.message || "stream error") + "\n");
        } catch {
          // Ignore
        }
      }
      if (activeEventSource === es) {
        es.close();
        activeEventSource = null;
        setRunControlsBusy(false);
        if (statusEl.textContent === "Running...") {
          statusEl.textContent = "Stream disconnected";
        }
      }
    });
  });

  loadConfig();
  loadRuns(true);
</script>
</body>
</html>
`;

function sendJson(res, statusCode, payload) {
    const body = Buffer.from(JSON.stringify(payload), "utf8");
    res.writeHead(statusCode, {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Length": String(body.length),
        "Cache-Control": "no-store",
    });
    res.end(body);
}

function readJsonBody(req, maxBytes = 16384) {
    return new Promise((resolve, reject) => {
        const chunks = [];
        let total = 0;
        req.on("data", (chunk) => {
            total += chunk.length;
            if (total > maxBytes) {
                reject(new Error("Request body too large"));
                req.destroy();
                return;
            }
            chunks.push(chunk);
        });
        req.on("end", () => {
            const raw = Buffer.concat(chunks).toString("utf8").trim();
            if (!raw) {
                resolve({});
                return;
            }
            try {
                resolve(JSON.parse(raw));
            } catch (err) {
                reject(err);
            }
        });
        req.on("error", reject);
    });
}

function resolveConfinedArtifact(artifactsRoot, rawUrlPath) {
    const prefix = "/artifacts/";
    if (!rawUrlPath.startsWith(prefix)) {
        return { errorStatus: 404 };
    }
    const rawRemainder = rawUrlPath.slice(prefix.length);
    if (!rawRemainder) {
        return { errorStatus: 400 };
    }

    let decoded;
    try {
        decoded = decodeURIComponent(rawRemainder);
    } catch {
        return { errorStatus: 400 };
    }

    if (decoded.includes("\0") || decoded.includes("\\")) {
        return { errorStatus: 403 };
    }

    const segments = decoded.split("/");
    if (segments.includes("..")) {
        return { errorStatus: 403 };
    }

    const rootResolved = path.resolve(artifactsRoot);
    const candidate = path.resolve(rootResolved, decoded.replace(/^\/+/, ""));
    if (candidate !== rootResolved && !candidate.startsWith(rootResolved + path.sep)) {
        return { errorStatus: 403 };
    }

    if (!fs.existsSync(candidate)) {
        return { errorStatus: 404 };
    }

    const realRoot = fs.realpathSync(rootResolved);
    const realCandidate = fs.realpathSync(candidate);
    if (realCandidate !== realRoot && !realCandidate.startsWith(realRoot + path.sep)) {
        return { errorStatus: 403 };
    }

    const stat = fs.statSync(realCandidate);
    if (!stat.isFile()) {
        return { errorStatus: 403 };
    }

    return { filePath: realCandidate, size: stat.size };
}

export function createDashboardServer(options = {}) {
    const workspaceRoot = options.repoRoot || resolveWorkspaceRoot();
    const dbPath = path.resolve(
        workspaceRoot,
        options.dbPath || path.join("qa_results", "results.db")
    );
    const artifactsDir = path.resolve(
        workspaceRoot,
        options.artifactsDir || path.join("qa_results", "artifacts")
    );
    const runnerPath = path.resolve(
        options.runnerPath || path.join(__dirname, "qa_runner.mjs")
    );

    fs.mkdirSync(artifactsDir, { recursive: true });

    const server = http.createServer(async (req, res) => {
        const method = req.method || "GET";
        const rawUrl = req.url || "/";
        const qIndex = rawUrl.indexOf("?");
        const rawPathOnly = qIndex >= 0 ? rawUrl.slice(0, qIndex) : rawUrl;

        try {
            // Check raw /artifacts/ path BEFORE URL normalization collapses '../'
            if (method === "GET" && (rawPathOnly === "/artifacts" || rawPathOnly.startsWith("/artifacts/"))) {
                const check = resolveConfinedArtifact(artifactsDir, rawPathOnly);
                if (check.errorStatus) {
                    sendJson(res, check.errorStatus, { error: "Artifact access denied or not found" });
                    return;
                }
                const ext = path.extname(check.filePath).toLowerCase();
                const contentType = MIME_TYPES[ext] || "application/octet-stream";
                res.writeHead(200, {
                    "Content-Type": contentType,
                    "Content-Length": String(check.size),
                    "X-Content-Type-Options": "nosniff",
                });
                fs.createReadStream(check.filePath).pipe(res);
                return;
            }

            if (method === "GET" && rawPathOnly === "/") {
                const htmlBuf = Buffer.from(DASHBOARD_HTML, "utf8");
                res.writeHead(200, {
                    "Content-Type": "text/html; charset=utf-8",
                    "Content-Length": String(htmlBuf.length),
                });
                res.end(htmlBuf);
                return;
            }

            if (method === "GET" && rawPathOnly === "/api/config") {
                const detected =
                    (process.env.GRIDLOCK_BIN && process.env.GRIDLOCK_BIN.trim()) ||
                    detectSiblingGridlockBin(workspaceRoot);
                sendJson(res, 200, {
                    default_gridlock_bin: detected,
                    allowed_suites: ALLOWED_SUITES,
                    matrix_profiles: MATRIX_PROFILES,
                });
                return;
            }

            if (method === "GET" && rawPathOnly === "/api/runs") {
                const db = openQaDb(dbPath);
                try {
                    sendJson(res, 200, {
                        runs: db.listRuns(50),
                        metrics: db.getMetrics(),
                    });
                } finally {
                    db.close();
                }
                return;
            }

            const runDetailMatch = /^\/api\/runs\/([0-9]+)$/.exec(rawPathOnly);
            if (method === "GET" && runDetailMatch) {
                const runId = Number(runDetailMatch[1]);
                const db = openQaDb(dbPath);
                try {
                    const detail = db.getRunDetails(runId);
                    if (!detail) {
                        sendJson(res, 404, { error: `Run ${runId} not found` });
                        return;
                    }
                    sendJson(res, 200, detail);
                } finally {
                    db.close();
                }
                return;
            }

            if (method === "GET" && rawPathOnly === "/api/run/stream") {
                const rawQuery = qIndex >= 0 ? rawUrl.slice(qIndex + 1) : "";
                const params = new URLSearchParams(rawQuery);
                const suite = (params.get("suite") || "").trim();
                if (!ALLOWED_SUITES.includes(suite)) {
                    sendJson(res, 400, {
                        error: `Invalid suite. Allowed suites: ${ALLOWED_SUITES.join(", ")}`,
                    });
                    return;
                }

                const rawProfile = (params.get("profile") || "").trim();
                if (rawProfile && (!PROFILE_PATTERN.test(rawProfile) || rawProfile.includes(".."))) {
                    sendJson(res, 400, {
                        error: "Invalid profile: must contain only [a-zA-Z0-9._-] without '..'",
                    });
                    return;
                }

                const gridlockBin = (params.get("gridlock_bin") || "").trim();
                const dryRunRaw = (params.get("dry_run") || "").trim().toLowerCase();
                const dryRun = dryRunRaw === "1" || dryRunRaw === "true";

                res.writeHead(200, {
                    "Content-Type": "text/event-stream; charset=utf-8",
                    "Cache-Control": "no-cache, no-transform",
                    Connection: "keep-alive",
                    "X-Accel-Buffering": "no",
                });

                let closed = false;
                let childExited = false;
                let killTimer = null;
                let stdoutBuf = "";

                const sendSse = (eventName, dataObj) => {
                    if (closed || res.writableEnded) return;
                    res.write(`event: ${eventName}\ndata: ${JSON.stringify(dataObj)}\n\n`);
                };

                const endStream = () => {
                    if (closed) return;
                    closed = true;
                    if (!res.writableEnded) {
                        res.end();
                    }
                };

                sendSse("start", {
                    suite,
                    profile: rawProfile,
                    dry_run: dryRun,
                    gridlock_bin: gridlockBin,
                });

                const args = [
                    runnerPath,
                    "--suite",
                    suite,
                    "--db",
                    dbPath,
                    "--artifacts-dir",
                    artifactsDir,
                ];
                if (rawProfile) {
                    args.push("--profile", rawProfile);
                }
                if (gridlockBin) {
                    args.push("--gridlock", gridlockBin);
                }
                if (dryRun) {
                    args.push("--dry-run");
                }

                const childEnv = { ...process.env, CI: "true", GIT_PAGER: "cat" };
                if (params.has("gridlock_bin")) {
                    childEnv.GRIDLOCK_BIN = gridlockBin;
                }

                const child = spawn(process.execPath, args, {
                    cwd: workspaceRoot,
                    env: childEnv,
                    shell: false,
                });

                const clearKillTimer = () => {
                    if (killTimer) {
                        clearTimeout(killTimer);
                        killTimer = null;
                    }
                };

                child.stdout.on("data", (buf) => {
                    const text = buf.toString("utf8");
                    stdoutBuf += text;
                    sendSse("log", { stream: "stdout", chunk: text });
                });

                child.stderr.on("data", (buf) => {
                    const text = buf.toString("utf8");
                    sendSse("log", { stream: "stderr", chunk: text });
                });

                child.on("error", (err) => {
                    childExited = true;
                    clearKillTimer();
                    sendSse("error", { message: err.message });
                    endStream();
                });

                child.on("close", (code, signal) => {
                    childExited = true;
                    clearKillTimer();
                    let runId = null;
                    const idMatch = /Run ID\s*:\s*([0-9]+)/.exec(stdoutBuf);
                    if (idMatch) {
                        runId = Number(idMatch[1]);
                    }
                    sendSse("done", {
                        ok: code === 0,
                        exit_code: code,
                        signal: signal || null,
                        run_id: runId,
                    });
                    endStream();
                });

                res.on("close", () => {
                    closed = true;
                    if (!childExited) {
                        try {
                            child.kill("SIGTERM");
                        } catch {
                            // Ignore if already exited
                        }
                        killTimer = setTimeout(() => {
                            if (!childExited) {
                                try {
                                    child.kill("SIGKILL");
                                } catch {
                                    // Ignore if already exited
                                }
                            }
                        }, 2000);
                        killTimer.unref();
                    }
                });
                return;
            }

            if (method === "POST" && rawPathOnly === "/api/run") {
                let body;
                try {
                    body = await readJsonBody(req);
                } catch {
                    sendJson(res, 400, { error: "Invalid JSON request body" });
                    return;
                }

                const suite = typeof body.suite === "string" ? body.suite : "";
                if (!ALLOWED_SUITES.includes(suite)) {
                    sendJson(res, 400, {
                        error: `Invalid suite. Allowed suites: ${ALLOWED_SUITES.join(", ")}`,
                    });
                    return;
                }

                const rawProfile = typeof body.profile === "string" ? body.profile.trim() : "";
                if (rawProfile && (!PROFILE_PATTERN.test(rawProfile) || rawProfile.includes(".."))) {
                    sendJson(res, 400, {
                        error: "Invalid profile: must contain only [a-zA-Z0-9._-] without '..'",
                    });
                    return;
                }

                const dryRun = Boolean(body.dry_run ?? body.dryRun);
                const gridlockBin =
                    typeof body.gridlock_bin === "string"
                        ? body.gridlock_bin.trim()
                        : typeof body.gridlockBin === "string"
                          ? body.gridlockBin.trim()
                          : "";

                const args = [
                    runnerPath,
                    "--suite",
                    suite,
                    "--db",
                    dbPath,
                    "--artifacts-dir",
                    artifactsDir,
                ];
                if (rawProfile) {
                    args.push("--profile", rawProfile);
                }
                if (gridlockBin) {
                    args.push("--gridlock", gridlockBin);
                }
                if (dryRun) {
                    args.push("--dry-run");
                }

                const childEnv = { ...process.env, CI: "true", GIT_PAGER: "cat" };
                if (body.gridlock_bin !== undefined || body.gridlockBin !== undefined) {
                    childEnv.GRIDLOCK_BIN = gridlockBin;
                }

                const proc = spawnSync(process.execPath, args, {
                    cwd: workspaceRoot,
                    env: childEnv,
                    encoding: "utf8",
                    shell: false,
                });

                const db = openQaDb(dbPath);
                try {
                    const latestRuns = db.listRuns(1);
                    const latestRun = latestRuns[0] || null;
                    const exitCode = proc.status ?? 1;
                    sendJson(res, 200, {
                        ok: exitCode === 0,
                        exit_code: exitCode,
                        exitCode,
                        run_id: latestRun ? latestRun.id : null,
                        run: latestRun,
                        stdout: truncateOutput(proc.stdout),
                        stderr: truncateOutput(proc.stderr),
                    });
                } finally {
                    db.close();
                }
                return;
            }

            sendJson(res, 404, { error: "Not found" });
        } catch (err) {
            sendJson(res, 500, { error: err.message });
        }
    });

    return server;
}

function parseDashboardArgs(argv) {
    const workspaceRoot = resolveWorkspaceRoot();
    const opts = {
        repoRoot: workspaceRoot,
        host: "127.0.0.1",
        port: 8080,
        dbPath: path.join(workspaceRoot, "qa_results", "results.db"),
        artifactsDir: path.join(workspaceRoot, "qa_results", "artifacts"),
        help: false,
    };

    for (let i = 0; i < argv.length; i += 1) {
        const arg = argv[i];
        if (arg === "--host") {
            if (i + 1 >= argv.length) throw new Error("--host requires an address");
            opts.host = argv[++i];
        } else if (arg === "--port") {
            if (i + 1 >= argv.length) throw new Error("--port requires a port number");
            const p = Number(argv[++i]);
            if (!Number.isInteger(p) || p < 0 || p > 65535) {
                throw new Error("--port must be an integer between 0 and 65535");
            }
            opts.port = p;
        } else if (arg === "--db") {
            if (i + 1 >= argv.length) throw new Error("--db requires a path");
            opts.dbPath = path.resolve(workspaceRoot, argv[++i]);
        } else if (arg === "--artifacts-dir") {
            if (i + 1 >= argv.length) throw new Error("--artifacts-dir requires a path");
            opts.artifactsDir = path.resolve(workspaceRoot, argv[++i]);
        } else if (arg === "-h" || arg === "--help") {
            opts.help = true;
        } else {
            throw new Error(`Unknown argument: ${arg}`);
        }
    }

    return opts;
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
    try {
        const opts = parseDashboardArgs(process.argv.slice(2));
        if (opts.help) {
            console.log(
                "Usage: ./qa/web_dashboard.mjs [--host 127.0.0.1] [--port 8080] [--db qa_results/results.db] [--artifacts-dir qa_results/artifacts]"
            );
            process.exit(0);
        }
        const server = createDashboardServer(opts);
        server.listen(opts.port, opts.host, () => {
            const addr = server.address();
            const actualPort = typeof addr === "object" && addr ? addr.port : opts.port;
            console.log(`[web_dashboard] Listening on http://${opts.host}:${actualPort}`);
            console.log(`[web_dashboard] SQLite DB    : ${opts.dbPath}`);
            console.log(`[web_dashboard] Artifacts Dir: ${opts.artifactsDir}`);
        });
    } catch (err) {
        console.error(`[web_dashboard] Error: ${err.message}`);
        process.exit(2);
    }
}
