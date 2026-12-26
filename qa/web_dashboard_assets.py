"""Static HTML, CSS, and JavaScript assets for the local QA web dashboard."""

from __future__ import annotations


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GridLock QA Dashboard</title>
<style>
  :root {
    --bg: #0b1120;
    --surface: #111827;
    --surface-2: #1e293b;
    --surface-hover: #243247;
    --border: #2c3a4f;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --pass: #22c55e;
    --fail: #ef4444;
    --skip: #f59e0b;
    --accent: #38bdf8;
    --danger: #dc2626;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }
  header {
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 1rem 1.5rem;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
  }
  .brand { display: flex; align-items: center; gap: 0.75rem; }
  .brand h1 { margin: 0; font-size: 1.2rem; font-weight: 700; letter-spacing: -0.01em; }
  .pill {
    display: inline-flex;
    align-items: center;
    padding: 0.18rem 0.65rem;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 700;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--muted);
  }
  .pill.running { border-color: #0284c7; color: var(--accent); background: rgba(56, 189, 248, 0.12); }
  .pill.passed { border-color: rgba(34, 197, 94, 0.4); color: var(--pass); background: rgba(34, 197, 94, 0.14); }
  .pill.failed { border-color: rgba(239, 68, 68, 0.45); color: var(--fail); background: rgba(239, 68, 68, 0.15); }
  .pill.stopped { border-color: rgba(245, 158, 11, 0.45); color: var(--skip); background: rgba(245, 158, 11, 0.15); }
  main {
    max-width: 1480px;
    margin: 0 auto;
    padding: 1.25rem 1.5rem 2rem;
    display: grid;
    gap: 1.25rem;
  }
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 1rem;
  }
  .kpi {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 1rem 1.15rem;
  }
  .kpi .label { color: var(--muted); font-size: 0.82rem; text-transform: uppercase; letter-spacing: 0.04em; }
  .kpi .val { font-size: 1.75rem; font-weight: 700; margin-top: 0.25rem; }
  .panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 1rem 1.15rem;
  }
  .panel h2 {
    margin: 0 0 0.85rem 0;
    font-size: 1rem;
    font-weight: 600;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .run-form {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
    gap: 0.75rem;
    align-items: end;
  }
  .field { display: flex; flex-direction: column; gap: 0.3rem; }
  .field.wide { grid-column: span 2; }
  @media (max-width: 820px) { .field.wide { grid-column: span 1; } }
  .field label { font-size: 0.8rem; color: var(--muted); font-weight: 600; }
  select, input[type="text"], button {
    font: inherit;
    font-size: 0.9rem;
    border-radius: 7px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--text);
    padding: 0.45rem 0.7rem;
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.6rem;
  }
  .chk { display: inline-flex; align-items: center; gap: 0.4rem; font-size: 0.88rem; color: var(--text); cursor: pointer; }
  button.btn-primary {
    background: #0284c7;
    border-color: #0369a1;
    font-weight: 600;
    cursor: pointer;
  }
  button.btn-primary:hover:not(:disabled) { background: #0369a1; }
  button.btn-danger {
    background: var(--danger);
    border-color: #991b1b;
    font-weight: 600;
    cursor: pointer;
  }
  button.btn-danger:hover:not(:disabled) { background: #b91c1c; }
  button:disabled { opacity: 0.45; cursor: not-allowed; }
  .split {
    display: grid;
    grid-template-columns: 1fr 1.35fr;
    gap: 1.25rem;
  }
  @media (max-width: 1024px) { .split { grid-template-columns: 1fr; } }
  .table-wrap { overflow-x: auto; max-height: 360px; overflow-y: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 0.87rem; }
  th {
    position: sticky;
    top: 0;
    background: var(--surface-2);
    color: var(--muted);
    font-weight: 600;
    text-align: left;
    padding: 0.5rem 0.6rem;
    border-bottom: 1px solid var(--border);
  }
  td {
    padding: 0.5rem 0.6rem;
    border-bottom: 1px solid var(--border);
    vertical-align: middle;
  }
  tr.row-click { cursor: pointer; }
  tr.row-click:hover, tr.row-click.selected { background: var(--surface-hover); }
  .badge {
    display: inline-block;
    padding: 0.12rem 0.52rem;
    border-radius: 999px;
    font-size: 0.75rem;
    font-weight: 700;
  }
  .badge.PASS { background: rgba(34, 197, 94, 0.18); color: var(--pass); }
  .badge.FAIL { background: rgba(239, 68, 68, 0.2); color: var(--fail); }
  .badge.SKIP { background: rgba(245, 158, 11, 0.2); color: var(--skip); }
  pre.console {
    margin: 0;
    background: #050a14;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 0.8rem;
    font-family: var(--mono);
    font-size: 0.81rem;
    line-height: 1.45;
    max-height: 290px;
    overflow: auto;
    white-space: pre-wrap;
    word-break: break-word;
  }
  .stderr-line { color: #fca5a5; }
  .meta-line { color: var(--muted); font-size: 0.84rem; margin-bottom: 0.6rem; }
  .log-pair {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 0.9rem;
    margin-top: 0.75rem;
  }
  @media (max-width: 900px) { .log-pair { grid-template-columns: 1fr; } }
  .log-pair h3 { margin: 0 0 0.35rem 0; font-size: 0.82rem; color: var(--muted); letter-spacing: 0.04em; }
  .media-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
    gap: 0.9rem;
    margin-top: 0.75rem;
  }
  .media-card {
    background: #050a14;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 0.6rem;
  }
  .media-card img, .media-card video { width: 100%; border-radius: 5px; display: block; margin-top: 0.4rem; }
  a.art-link { color: var(--accent); text-decoration: none; }
  a.art-link:hover { text-decoration: underline; }
  .export-bar { display: flex; flex-wrap: wrap; gap: 0.45rem; align-items: center; }
  a.export-btn {
    display: inline-flex;
    align-items: center;
    padding: 0.25rem 0.65rem;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--accent);
    text-decoration: none;
    font-size: 0.78rem;
    font-weight: 600;
  }
  a.export-btn:hover { background: var(--surface-hover); }
  a.export-btn.disabled { opacity: 0.45; pointer-events: none; }
  .charts-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
    gap: 1rem;
    margin-bottom: 0.9rem;
  }
  .chart-box {
    background: #0b1222;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 0.5rem;
  }
  .diff-strip {
    background: #0b1222;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 0.65rem 0.85rem;
    font-size: 0.85rem;
  }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>GridLock QA Dashboard</h1>
    <span class="pill" id="runStatus">Idle</span>
  </div>
  <div class="meta-line" id="workspaceMeta" style="margin:0;"></div>
</header>

<main>
  <section class="kpi-grid">
    <div class="kpi"><div class="label">Total Runs</div><div class="val" id="mRuns">0</div></div>
    <div class="kpi"><div class="label">Pass Rate</div><div class="val" id="mPassRate">0%</div></div>
    <div class="kpi"><div class="label">Total Failures</div><div class="val" id="mFailures">0</div></div>
    <div class="kpi"><div class="label">Avg Duration</div><div class="val" id="mDuration">0 ms</div></div>
  </section>

  <section class="panel">
    <h2>Run Suite</h2>
    <div class="run-form">
      <div class="field">
        <label for="suiteSelect">Suite</label>
        <select id="suiteSelect">
          <option value="all">all</option>
          <option value="validate">validate</option>
          <option value="matrix">matrix</option>
          <option value="lua">lua</option>
          <option value="gui">gui</option>
          <option value="pyatspi">pyatspi</option>
          <option value="pyatspi-full">pyatspi-full</option>
          <option value="pyatspi-exhaustive">pyatspi-exhaustive</option>
        </select>
      </div>
      <div class="field">
        <label for="profileSelect">Matrix Profile</label>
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
      </div>
      <div class="field wide">
        <label for="gridlockBinInput">GRIDLOCK_BIN</label>
        <input id="gridlockBinInput" type="text" placeholder="Auto-detected or path to gridlock binary">
      </div>
      <div class="actions">
        <label class="chk"><input type="checkbox" id="dryRunCheck"> Dry Run</label>
        <button class="btn-primary" id="runBtn" type="button">Run Suite</button>
        <button class="btn-danger" id="stopBtn" type="button" disabled>Stop Run</button>
      </div>
    </div>
  </section>

  <section class="panel">
    <h2>Live Log Stream <span class="meta-line" id="streamMeta" style="margin:0;"></span></h2>
    <pre class="console" id="liveLogPre">(Click "Run Suite" to stream real-time stdout and stderr via SSE.)</pre>
  </section>

  <div class="split">
    <section class="panel">
      <h2>Run History</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>ID</th><th>Timestamp</th><th>Commit</th><th>Pass</th><th>Fail</th><th>Skip</th><th>Duration</th></tr>
          </thead>
          <tbody id="runsBody"></tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2 id="casesHeading">Test Cases</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Suite</th><th>Name</th><th>Profile</th><th>Status</th><th>Time</th><th>Artifacts</th></tr>
          </thead>
          <tbody id="casesBody"></tbody>
        </table>
      </div>
    </section>
  </div>

  <section class="panel">
    <h2>
      <span>Reports &amp; Charts</span>
      <span class="export-bar" id="exportLinks">
        <a class="export-btn disabled" id="dlHtml" href="#" target="_blank">Download HTML</a>
        <a class="export-btn disabled" id="dlMd" href="#" target="_blank">Download MD</a>
        <a class="export-btn disabled" id="dlJunit" href="#" target="_blank">Download JUnit XML</a>
        <a class="export-btn disabled" id="dlJson" href="#" target="_blank">Download JSON</a>
        <a class="export-btn disabled" id="dlCsv" href="#" target="_blank">Download CSV</a>
        <a class="export-btn disabled" id="dlGnuplot" href="#" target="_blank">Download Gnuplot (.gp)</a>
        <a class="export-btn disabled" id="dlGnuplotPng" href="#" target="_blank">Gnuplot PNG</a>
      </span>
    </h2>
    <div class="charts-grid">
      <div class="chart-box" id="chartDonut"></div>
      <div class="chart-box" id="chartTrend"></div>
    </div>
    <div class="chart-box" id="chartDurations" style="margin-bottom:0.9rem;"></div>
    <div class="diff-strip" id="regressionSummary">Select a run to view run-over-run regression diffs and exportable reports.</div>
  </section>

  <section class="panel">
    <h2>Test Case &amp; Visual Failure Inspector (STDOUT / STDERR)</h2>
    <div id="inspectorContent">Select any test case above (PASS, FAIL, or SKIP) to inspect full STDOUT, STDERR, screenshots, and WebM recordings.</div>
  </section>
</main>

<script>
  let activeRunId = null;
  let activeCaseId = null;
  let activeES = null;

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setStatus(text, cls) {
    const el = document.getElementById("runStatus");
    el.textContent = text;
    el.className = "pill" + (cls ? " " + cls : "");
  }

  function setBusy(busy) {
    document.getElementById("runBtn").disabled = busy;
    document.getElementById("stopBtn").disabled = !busy;
  }

  function appendStreamChunk(stream, chunk) {
    const pre = document.getElementById("liveLogPre");
    const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 24;
    const span = document.createElement("span");
    if (stream === "stderr") span.className = "stderr-line";
    span.textContent = chunk;
    pre.appendChild(span);
    if (atBottom) pre.scrollTop = pre.scrollHeight;
  }

  async function loadConfig() {
    try {
      const res = await fetch("/api/config");
      if (!res.ok) return;
      const cfg = await res.json();
      const input = document.getElementById("gridlockBinInput");
      if (cfg.detected_gridlock_bin && !input.value) {
        input.value = cfg.detected_gridlock_bin;
      }
      document.getElementById("workspaceMeta").textContent = "Workspace: " + (cfg.workspace_root || "");
    } catch {
      // Ignore transient config errors
    }
  }

  async function loadRuns(selectLatest = false) {
    const res = await fetch("/api/runs");
    if (!res.ok) return;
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
      tr.className = "row-click" + (r.id === activeRunId ? " selected" : "");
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
    } else if (runs.length === 0) {
      await loadRunMetrics(null);
    }
  }

  function updateExportLinks(runId, gnuplotAvailable) {
    const links = [
      ["dlHtml", runId ? "/api/report/" + runId + "?format=html&download=1" : "#"],
      ["dlMd", runId ? "/api/report/" + runId + "?format=md&download=1" : "#"],
      ["dlJunit", runId ? "/api/report/" + runId + "?format=junit&download=1" : "#"],
      ["dlJson", runId ? "/api/report/" + runId + "?format=json&download=1" : "#"],
      ["dlCsv", runId ? "/api/report/" + runId + "?format=csv&download=1" : "#"],
      ["dlGnuplot", runId ? "/api/report/" + runId + "?format=gnuplot&download=1" : "#"],
      ["dlGnuplotPng", runId && gnuplotAvailable ? "/api/report/" + runId + "?format=gnuplot_png" : "#"],
    ];
    for (const [id, href] of links) {
      const el = document.getElementById(id);
      if (!el) continue;
      el.href = href;
      if (href === "#") el.classList.add("disabled");
      else el.classList.remove("disabled");
    }
  }

  async function loadRunMetrics(runId) {
    try {
      const qs = runId ? "?run_id=" + encodeURIComponent(runId) : "";
      const res = await fetch("/api/metrics" + qs);
      if (!res.ok) return;
      const data = await res.json();
      const svgs = data.svgs || {};
      const m = data.metrics || {};
      document.getElementById("chartDonut").innerHTML = svgs.donut || "";
      document.getElementById("chartTrend").innerHTML = svgs.trend_line || "";
      document.getElementById("chartDurations").innerHTML = svgs.duration_bars || "";
      updateExportLinks(m.run_id, Boolean(data.gnuplot_available));

      const diff = m.regression_diff || {};
      const regs = diff.regressions || [];
      const fixed = diff.fixed || [];
      const flaky = m.flaky_tests || [];
      const clusters = m.failure_clusters || [];
      const slowdowns = m.slowdowns || [];
      const prevId = m.previous_run_id;
      const regBox = document.getElementById("regressionSummary");
      if (!m.run_id) {
        regBox.textContent = "No runs recorded yet.";
      } else {
        const cmpLabel = prevId
          ? "<strong>Run #" + esc(m.run_id) + " vs Run #" + esc(prevId) + ":</strong> "
          : "<strong>Run #" + esc(m.run_id) + " Triage:</strong> ";
        let html = cmpLabel +
          "<span class='badge FAIL'>" + regs.length + " REGRESSION</span> " +
          "<span class='badge SKIP'>" + flaky.length + " FLAKY</span> " +
          "<span class='badge SKIP'>" + slowdowns.length + " SLOWDOWN</span> " +
          "<span class='badge PASS'>" + fixed.length + " FIXED</span> " +
          "<span class='meta-line'>(" + esc(diff.unchanged_count ?? 0) + " unchanged)</span>";
        if (clusters.length > 0) {
          html += "<div style='margin-top:0.4rem;'><strong>Failure Clusters (" + clusters.length + "):</strong> " +
            clusters.map(c => "<span class='badge FAIL'>" + esc(c.count) + "x</span> <code>" + esc(c.signature) + "</code>").join(" | ") +
            "</div>";
        }
        if (flaky.length > 0) {
          html += "<div style='margin-top:0.3rem;'>Flaky: " +
            flaky.slice(0, 6).map(f => "<code>" + esc(f.suite + "/" + f.name) + "</code> (" + esc(f.flake_rate) + "%)").join(", ") + "</div>";
        }
        if (regs.length > 0) {
          html += "<div style='margin-top:0.3rem;'>Regressions: " +
            regs.map(r => "<code>" + esc(r.suite + "/" + r.name) + "</code>").join(", ") + "</div>";
        }
        if (fixed.length > 0) {
          html += "<div style='margin-top:0.25rem;'>Fixed: " +
            fixed.map(f => "<code>" + esc(f.suite + "/" + f.name) + "</code>").join(", ") + "</div>";
        }
        regBox.innerHTML = html;
      }
    } catch {
      // Ignore transient chart errors
    }
  }

  async function selectRun(runId) {
    activeRunId = runId;
    document.getElementById("casesHeading").textContent = "Test Cases (Run #" + runId + ")";
    loadRunMetrics(runId);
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
      tr.className = "row-click" + (tc.id === activeCaseId ? " selected" : "");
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

    if (firstFail) renderInspector(firstFail);
    else if (cases.length > 0) renderInspector(cases[0]);
  }

  function renderInspector(tc) {
    activeCaseId = tc.id;
    const container = document.getElementById("inspectorContent");
    const arts = tc.artifacts || [];
    let mediaHtml = "";
    for (const a of arts) {
      const url = "/artifacts/" + encodeURI(a.file_path);
      if (a.kind === "screenshot") {
        mediaHtml += "<div class='media-card'><div>Screenshot: <code>" + esc(a.file_path) +
          "</code></div><img src='" + url + "' alt='Failure screenshot'></div>";
      } else if (a.kind === "video") {
        mediaHtml += "<div class='media-card'><div>Video: <code>" + esc(a.file_path) +
          "</code></div><video controls src='" + url + "'></video></div>";
      } else {
        mediaHtml += "<div class='media-card'><div>Log Artifact: <a class='art-link' href='" +
          url + "' target='_blank'>" + esc(a.file_path) + "</a></div></div>";
      }
    }

    container.innerHTML =
      "<div><strong>" + esc(tc.suite) + " / " + esc(tc.name) + "</strong> " +
      "<span class='badge " + esc(tc.status) + "'>" + esc(tc.status) + "</span></div>" +
      "<div class='meta-line'>Profile: <code>" + esc(tc.profile || "(default)") +
      "</code> | Duration: " + esc(tc.duration_ms) + " ms</div>" +
      (mediaHtml ? "<div class='media-grid'>" + mediaHtml + "</div>" : "") +
      "<div class='log-pair'>" +
      "<div><h3>STDOUT</h3><pre class='console'>" + esc(tc.stdout || "(empty)") + "</pre></div>" +
      "<div><h3>STDERR</h3><pre class='console stderr-line'>" + esc(tc.stderr || "(empty)") + "</pre></div>" +
      "</div>";
  }

  document.getElementById("stopBtn").addEventListener("click", () => {
    if (activeES) {
      activeES.close();
      activeES = null;
    }
    setStatus("Stopped", "stopped");
    setBusy(false);
  });

  document.getElementById("runBtn").addEventListener("click", () => {
    const suite = document.getElementById("suiteSelect").value;
    const profile = document.getElementById("profileSelect").value;
    const gridlockBin = document.getElementById("gridlockBinInput").value.trim();
    const dryRun = document.getElementById("dryRunCheck").checked;

    if (activeES) {
      activeES.close();
      activeES = null;
    }

    const pre = document.getElementById("liveLogPre");
    pre.textContent = "";
    document.getElementById("streamMeta").textContent =
      "Suite: " + suite + (profile ? " | Profile: " + profile : "") + (dryRun ? " | dry-run" : " | live");
    setStatus("Running...", "running");
    setBusy(true);

    const params = new URLSearchParams();
    params.set("suite", suite);
    if (profile) params.set("profile", profile);
    if (gridlockBin) params.set("gridlock_bin", gridlockBin);
    if (dryRun) params.set("dry_run", "1");

    const es = new EventSource("/api/run/stream?" + params.toString());
    activeES = es;

    es.addEventListener("log", (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        appendStreamChunk(msg.stream, msg.chunk || "");
      } catch {
        appendStreamChunk("stdout", ev.data || "");
      }
    });

    es.addEventListener("done", async (ev) => {
      es.close();
      if (activeES === es) activeES = null;
      setBusy(false);
      try {
        const done = JSON.parse(ev.data);
        if (done.ok) setStatus("Passed (exit 0)", "passed");
        else setStatus("Failed (exit " + done.exit_code + ")", "failed");
        await loadRuns(true);
        if (done.run_id) await selectRun(done.run_id);
      } catch {
        setStatus("Passed", "passed");
        await loadRuns(true);
      }
    });

    es.addEventListener("error", (ev) => {
      if (ev && ev.data) {
        try {
          const err = JSON.parse(ev.data);
          appendStreamChunk("stderr", "\\n[error] " + (err.message || "stream error") + "\\n");
        } catch {
          // Ignore
        }
      }
      if (activeES === es) {
        es.close();
        activeES = null;
        setBusy(false);
        setStatus("Stopped", "stopped");
      }
    });
  });

  loadConfig();
  loadRuns(true);
</script>
</body>
</html>
"""
