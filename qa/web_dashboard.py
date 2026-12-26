#!/usr/bin/env python3
"""GridLock Local QA Web Dashboard (qa/web_dashboard.py).

Zero-dependency Python 3 stdlib HTTP server (ThreadingHTTPServer) serving a
responsive dark-mode dashboard, SQLite run metrics, real-time SSE log streaming
(GET /api/run/stream), Stop Run cancellation, and a full stdout/stderr + visual
artifact inspector. Zero pip packages, zero CDN links.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.db import open_qa_db  # noqa: E402
from qa.qa_runner import (  # noqa: E402
    ALLOWED_SUITES,
    MATRIX_PROFILES,
    PROFILE_PATTERN,
    detect_sibling_gridlock_bin,
    resolve_workspace_root,
)
from qa.report_gen import (  # noqa: E402
    build_run_metrics,
    generate_csv_report,
    generate_gnuplot_script,
    generate_html_report,
    generate_json_report,
    generate_junit_xml,
    generate_markdown_report,
    render_gnuplot_png_bytes,
    render_svg_donut,
    render_svg_duration_bars,
    render_svg_trend_line,
)

MAX_OUTPUT_BYTES = 512 * 1024

MIME_OVERRIDES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webm": "video/webm",
    ".mp4": "video/mp4",
    ".log": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}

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


def _truncate_output(text: str) -> str:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= MAX_OUTPUT_BYTES:
        return text
    return raw[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace") + "\n[truncated output exceeding 512 KB]"


def _validate_suite_and_profile(suite: str, profile: str) -> str | None:
    if suite not in ALLOWED_SUITES:
        return f"Invalid suite '{suite}'. Allowed suites: {', '.join(ALLOWED_SUITES)}"
    if profile and (not PROFILE_PATTERN.match(profile) or ".." in profile):
        return "Invalid profile: must match ^[a-zA-Z0-9._-]+$ without '..'"
    return None


def _resolve_confined_artifact(
    artifacts_root: Path,
    raw_path: str,
) -> tuple[int, Path | None]:
    prefix = "/artifacts/"
    if not raw_path.startswith(prefix):
        return 404, None
    remainder = raw_path[len(prefix) :]
    if not remainder:
        return 400, None

    decoded = unquote(remainder)
    if "\x00" in decoded or "\\" in decoded:
        return 403, None
    if ".." in decoded.split("/"):
        return 403, None

    root_resolved = artifacts_root.resolve()
    candidate = (root_resolved / decoded.lstrip("/")).resolve()
    if not candidate.is_relative_to(root_resolved):
        return 403, None
    if not candidate.exists():
        return 404, None
    if not candidate.is_file():
        return 403, None
    return 200, candidate


class _DashboardServer(ThreadingHTTPServer):
    """Threaded local HTTP server backing the offline QA dashboard."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        *,
        db_path: Path,
        artifacts_dir: Path,
        workspace_root: Path,
        runner_path: Path,
    ) -> None:
        self.db_path = db_path
        self.artifacts_dir = artifacts_dir
        self.workspace_root = workspace_root
        self.runner_path = runner_path
        super().__init__(server_address, handler_cls)


class _DashboardHandler(BaseHTTPRequestHandler):
    """HTTP request handler serving dashboard assets, JSON APIs, and SSE."""

    server: _DashboardServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress default stderr HTTP access logs during automated runs."""
        return

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_sse(self, event_name: str, payload: dict[str, Any]) -> bool:
        frame = f"event: {event_name}\ndata: {json.dumps(payload)}\n\n".encode("utf-8")
        try:
            self.wfile.write(frame)
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    def do_GET(self) -> None:
        """Serve the dashboard HTML, JSON query endpoints, and artifacts."""
        raw_url = self.path or "/"
        raw_path = raw_url.split("?", 1)[0]

        if raw_path == "/artifacts" or raw_path.startswith("/artifacts/"):
            status, target = _resolve_confined_artifact(self.server.artifacts_dir, raw_path)
            if status != 200 or target is None:
                self._send_json(status, {"error": "Artifact access denied or not found"})
                return
            ext = target.suffix.lower()
            ctype = MIME_OVERRIDES.get(ext) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
            return

        if raw_path == "/":
            body = DASHBOARD_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if raw_path == "/api/config":
            detected = (
                os.environ.get("GRIDLOCK_BIN", "").strip()
                or detect_sibling_gridlock_bin(self.server.workspace_root)
            )
            self._send_json(
                200,
                {
                    "workspace_root": str(self.server.workspace_root),
                    "detected_gridlock_bin": detected,
                    "suites": list(ALLOWED_SUITES),
                    "profiles": list(MATRIX_PROFILES),
                },
            )
            return

        if raw_path == "/api/runs":
            with open_qa_db(self.server.db_path) as db:
                self._send_json(
                    200,
                    {
                        "runs": db.list_runs(50),
                        "metrics": db.get_metrics(),
                    },
                )
            return

        run_match = re.match(r"^/api/runs/([0-9]+)$", raw_path)
        if run_match:
            run_id = int(run_match.group(1))
            with open_qa_db(self.server.db_path) as db:
                detail = db.get_run_details(run_id)
            if detail is None:
                self._send_json(404, {"error": f"Run {run_id} not found"})
                return
            self._send_json(200, detail)
            return

        if raw_path == "/api/metrics":
            self._handle_metrics(raw_url)
            return

        report_match = re.match(r"^/api/report/([0-9]+)$", raw_path)
        if report_match:
            self._handle_report(int(report_match.group(1)), raw_url)
            return

        if raw_path == "/api/run/stream":
            self._handle_sse_stream(raw_url)
            return

        self._send_json(404, {"error": "Not found"})

    def _handle_metrics(self, raw_url: str) -> None:
        qs = parse_qs(urlparse(raw_url).query, keep_blank_values=True)
        suite = (qs.get("suite", [""])[0] or "").strip() or None
        limit_raw = (qs.get("limit", ["20"])[0] or "20").strip()
        run_id_raw = (qs.get("run_id", [""])[0] or "").strip()

        try:
            limit = max(1, min(200, int(limit_raw)))
        except ValueError:
            self._send_json(400, {"error": "Invalid limit parameter"})
            return

        run_id: int | None = None
        if run_id_raw:
            try:
                run_id = int(run_id_raw)
            except ValueError:
                self._send_json(400, {"error": "Invalid run_id parameter"})
                return

        with open_qa_db(self.server.db_path) as db:
            try:
                metrics = build_run_metrics(db.conn, run_id, suite=suite, trend_limit=limit)
            except LookupError as exc:
                self._send_json(404, {"error": str(exc)})
                return

        svgs = {
            "donut": render_svg_donut(
                metrics["pass_count"], metrics["fail_count"], metrics["skip_count"]
            ),
            "duration_bars": render_svg_duration_bars(metrics["test_cases"]),
            "trend_line": render_svg_trend_line(
                metrics["trend"],
                excluded_dry_runs=int(metrics.get("excluded_dry_runs", 0) or 0),
            ),
        }
        self._send_json(
            200,
            {
                "metrics": metrics,
                "svgs": svgs,
                "gnuplot_available": bool(shutil.which("gnuplot")),
            },
        )

    def _handle_report(self, run_id: int, raw_url: str) -> None:
        qs = parse_qs(urlparse(raw_url).query, keep_blank_values=True)
        fmt = (qs.get("format", ["html"])[0] or "html").strip().lower()
        download_raw = (qs.get("download", [""])[0] or "").strip().lower()
        disposition = "attachment" if download_raw in ("1", "true") else "inline"

        if fmt not in ("html", "json", "csv", "md", "junit", "gnuplot", "gnuplot_png"):
            self._send_json(
                400,
                {
                    "error": (
                        f"Invalid format '{fmt}'. Expected html, json, csv, md, junit, "
                        "gnuplot, or gnuplot_png"
                    )
                },
            )
            return

        with open_qa_db(self.server.db_path) as db:
            try:
                metrics = build_run_metrics(db.conn, run_id)
            except LookupError as exc:
                self._send_json(404, {"error": str(exc)})
                return

        if fmt == "html":
            body = generate_html_report(metrics).encode("utf-8")
            ctype = "text/html; charset=utf-8"
            fname = f"report_run_{run_id}.html"
        elif fmt == "json":
            body = generate_json_report(metrics).encode("utf-8")
            ctype = "application/json; charset=utf-8"
            fname = f"report_run_{run_id}.json"
        elif fmt == "csv":
            body = generate_csv_report(metrics).encode("utf-8")
            ctype = "text/csv; charset=utf-8"
            fname = f"report_run_{run_id}.csv"
        elif fmt == "md":
            body = generate_markdown_report(metrics).encode("utf-8")
            ctype = "text/markdown; charset=utf-8"
            fname = f"report_run_{run_id}.md"
        elif fmt == "junit":
            body = generate_junit_xml(metrics).encode("utf-8")
            ctype = "application/xml; charset=utf-8"
            fname = f"report_run_{run_id}.xml"
        elif fmt == "gnuplot":
            body = generate_gnuplot_script(metrics, output_prefix=f"report_run_{run_id}").encode(
                "utf-8"
            )
            ctype = "text/plain; charset=utf-8"
            fname = f"report_run_{run_id}.gp"
        else:
            png_data = render_gnuplot_png_bytes(metrics)
            if png_data is None:
                self._send_json(503, {"error": "gnuplot is not installed or failed to render PNG"})
                return
            body = png_data
            ctype = "image/png"
            fname = f"report_run_{run_id}_gnuplot.png"

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition", f'{disposition}; filename="{fname}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        """Handle ``POST /api/run`` requests and stream live SSE progress."""
        raw_path = (self.path or "/").split("?", 1)[0]
        if raw_path != "/api/run":
            self._send_json(404, {"error": "Not found"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 32768:
                self._send_json(413, {"error": "Request body too large"})
                return
            raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            body = json.loads(raw_body or "{}")
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
        except Exception:
            self._send_json(400, {"error": "Invalid JSON request body"})
            return

        suite = str(body.get("suite") or "").strip()
        profile = str(body.get("profile") or "").strip()
        err = _validate_suite_and_profile(suite, profile)
        if err:
            self._send_json(400, {"error": err})
            return

        dry_run = bool(body.get("dry_run", body.get("dryRun", False)))
        gl_provided = "gridlock_bin" in body or "gridlockBin" in body
        gridlock_bin = str(body.get("gridlock_bin", body.get("gridlockBin", "")) or "").strip()

        cmd = [
            sys.executable,
            str(self.server.runner_path),
            "--suite",
            suite,
            "--db",
            str(self.server.db_path),
            "--artifacts-dir",
            str(self.server.artifacts_dir),
        ]
        if profile:
            cmd.extend(["--profile", profile])
        if gridlock_bin:
            cmd.extend(["--gridlock", gridlock_bin])
        if dry_run:
            cmd.append("--dry-run")

        env = {
            **os.environ,
            "CI": "true",
            "GIT_PAGER": "cat",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if gl_provided:
            env["GRIDLOCK_BIN"] = gridlock_bin

        proc = subprocess.run(
            cmd,
            cwd=str(self.server.workspace_root),
            env=env,
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        )

        with open_qa_db(self.server.db_path) as db:
            latest = db.list_runs(1)
        run_id = latest[0]["id"] if latest else None

        self._send_json(
            200,
            {
                "ok": proc.returncode == 0,
                "exit_code": proc.returncode,
                "run_id": run_id,
                "stdout": _truncate_output(proc.stdout or ""),
                "stderr": _truncate_output(proc.stderr or ""),
            },
        )

    def _handle_sse_stream(self, raw_url: str) -> None:
        parsed = urlparse(raw_url)
        qs = parse_qs(parsed.query, keep_blank_values=True)
        suite = (qs.get("suite", [""])[0] or "").strip()
        profile = (qs.get("profile", [""])[0] or "").strip()
        err = _validate_suite_and_profile(suite, profile)
        if err:
            self._send_json(400, {"error": err})
            return

        gridlock_bin = (qs.get("gridlock_bin", [""])[0] or "").strip()
        dry_run_raw = (qs.get("dry_run", [""])[0] or "").strip().lower()
        dry_run = dry_run_raw in ("1", "true")

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        if not self._send_sse(
            "start",
            {
                "suite": suite,
                "profile": profile,
                "dry_run": dry_run,
                "gridlock_bin": gridlock_bin,
            },
        ):
            return

        cmd = [
            sys.executable,
            "-u",
            str(self.server.runner_path),
            "--suite",
            suite,
            "--db",
            str(self.server.db_path),
            "--artifacts-dir",
            str(self.server.artifacts_dir),
        ]
        if profile:
            cmd.extend(["--profile", profile])
        if gridlock_bin:
            cmd.extend(["--gridlock", gridlock_bin])
        if dry_run:
            cmd.append("--dry-run")

        env = {
            **os.environ,
            "CI": "true",
            "GIT_PAGER": "cat",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if "gridlock_bin" in qs:
            env["GRIDLOCK_BIN"] = gridlock_bin

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.server.workspace_root),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                shell=False,
            )
        except OSError as exc:
            self._send_sse("error", {"message": str(exc)})
            return

        q: queue.Queue[tuple[str, str | None]] = queue.Queue()

        def _reader(stream_name: str, pipe: Any) -> None:
            try:
                for line in iter(pipe.readline, ""):
                    q.put((stream_name, line))
            finally:
                pipe.close()
                q.put((stream_name, None))

        t_out = threading.Thread(target=_reader, args=("stdout", proc.stdout), daemon=True)
        t_err = threading.Thread(target=_reader, args=("stderr", proc.stderr), daemon=True)
        t_out.start()
        t_err.start()

        stdout_acc: list[str] = []
        eof_count = 0
        disconnected = False

        while eof_count < 2:
            try:
                stream_name, chunk = q.get(timeout=0.5)
            except queue.Empty:
                if proc.poll() is not None and not t_out.is_alive() and not t_err.is_alive():
                    break
                continue

            if chunk is None:
                eof_count += 1
                continue

            if stream_name == "stdout":
                stdout_acc.append(chunk)
            if not self._send_sse("log", {"stream": stream_name, "chunk": chunk}):
                disconnected = True
                break

        if disconnected:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            return

        rc = proc.wait()
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)

        run_id: int | None = None
        m = re.search(r"Run ID:\s*([0-9]+)", "".join(stdout_acc))
        if m:
            run_id = int(m.group(1))

        self._send_sse(
            "done",
            {
                "ok": rc == 0,
                "exit_code": rc,
                "run_id": run_id,
            },
        )


def create_dashboard_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    db_path: str | Path | None = None,
    artifacts_dir: str | Path | None = None,
    workspace_root: str | Path | None = None,
) -> _DashboardServer:
    """Create a configured local QA dashboard server bound to ``host:port``.

    Args:
        host: Bind address (defaults to ``127.0.0.1`` loopback).
        port: TCP port (``0`` allocates an ephemeral port).
        db_path: Optional SQLite results database path.
        artifacts_dir: Optional QA artifacts root directory.
        workspace_root: Optional repository root directory.

    Returns:
        Bound ``_DashboardServer`` instance ready to call ``serve_forever()``.
    """
    root = Path(workspace_root).resolve() if workspace_root else resolve_workspace_root()
    resolved_db = (root / db_path).resolve() if db_path is not None else (root / "qa_results" / "results.db")
    resolved_art = (
        (root / artifacts_dir).resolve()
        if artifacts_dir is not None
        else (root / "qa_results" / "artifacts")
    )
    resolved_art.mkdir(parents=True, exist_ok=True)
    runner_path = QA_DIR / "qa_runner.py"
    return _DashboardServer(
        (host, int(port)),
        _DashboardHandler,
        db_path=resolved_db,
        artifacts_dir=resolved_art,
        workspace_root=root,
        runner_path=runner_path,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint launching the local GridLock QA web dashboard.

    Args:
        argv: Optional CLI argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Exit code ``0`` after clean server shutdown.
    """
    parser = argparse.ArgumentParser(description="GridLock Local QA Web Dashboard (Python 3 stdlib)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", default=None, help="SQLite DB path (default: qa_results/results.db)")
    parser.add_argument(
        "--artifacts-dir", default=None, help="Artifacts root (default: qa_results/artifacts)"
    )
    args = parser.parse_args(argv)

    server = create_dashboard_server(
        host=args.host,
        port=args.port,
        db_path=args.db,
        artifacts_dir=args.artifacts_dir,
    )
    actual_host, actual_port = server.server_address
    print(f"[web_dashboard] Listening on http://{actual_host}:{actual_port}", flush=True)
    print(f"[web_dashboard] SQLite DB    : {server.db_path}", flush=True)
    print(f"[web_dashboard] Artifacts Dir: {server.artifacts_dir}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        # Graceful Ctrl+C shutdown.
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
