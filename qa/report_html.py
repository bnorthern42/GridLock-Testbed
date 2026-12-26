"""Standalone dark-mode HTML report renderer for GridLock QA runs."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Sequence


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.report_charts import (  # noqa: E402
    render_svg_donut,
    render_svg_duration_bars,
    render_svg_trend_line,
)
from qa.report_coverage import (  # noqa: E402
    KNOWN_COVERAGE_GAPS,
    _safe_esc,
    extract_subtests,
    get_suite_coverage_info,
)


def _render_summary_table_html(
    title: str,
    rows: Sequence[dict[str, str]],
) -> str:
    if not rows:
        return ""
    cols = list(rows[0].keys())
    head = "".join(f"<th>{_safe_esc(c)}</th>" for c in cols)
    body_rows = []
    for row in rows:
        cells = "".join(f"<td>{_safe_esc(row.get(c, ''))}</td>" for c in cols)
        body_rows.append(f"<tr>{cells}</tr>")
    return (
        f'<section class="panel"><h2>{_safe_esc(title)}</h2>'
        f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead>'
        f'<tbody>{"".join(body_rows)}</tbody></table></div></section>'
    )


def generate_html_report(metrics: dict[str, Any]) -> str:
    """Generate a standalone, offline-safe dark-mode HTML QA report.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.

    Returns:
        Complete HTML document string with embedded SVG charts.
    """
    run_id = metrics.get("run_id")
    run_info = metrics.get("run") or {}
    env_meta = metrics.get("environment") or {}
    run_title = f"Run #{run_id}" if run_id is not None else "No Runs"
    pass_cnt = int(metrics.get("pass_count", 0) or 0)
    fail_cnt = int(metrics.get("fail_count", 0) or 0)
    skip_cnt = int(metrics.get("skip_count", 0) or 0)
    raw_pass_rate = metrics.get("pass_rate")
    pass_rate_display = "N/A (dry-run)" if raw_pass_rate is None else f"{float(raw_pass_rate):.1f}%"
    dur_ms = int(metrics.get("total_duration_ms", 0) or 0)
    excluded_dry = int(metrics.get("excluded_dry_runs", 0) or 0)

    donut_svg = render_svg_donut(pass_cnt, fail_cnt, skip_cnt)
    bars_svg = render_svg_duration_bars(metrics.get("test_cases") or [])
    trend_svg = render_svg_trend_line(
        metrics.get("trend") or [],
        excluded_dry_runs=excluded_dry,
    )

    reg_diff = metrics.get("regression_diff") or {}
    regressions = reg_diff.get("regressions") or []
    fixed = reg_diff.get("fixed") or []
    flaky_tests = metrics.get("flaky_tests") or []
    slowdowns = metrics.get("slowdowns") or []
    clusters = metrics.get("failure_clusters") or []
    skipped_details = metrics.get("skipped_details") or []
    prev_id = metrics.get("previous_run_id")

    alert_items: list[str] = []
    for item in regressions:
        delta = item.get("duration_delta_ms")
        delta_txt = f" ({delta:+d} ms)" if isinstance(delta, int) else ""
        alert_items.append(
            f'<li><span class="badge FAIL">REGRESSION</span> '
            f'<strong>{_safe_esc(item.get("suite"))} / {_safe_esc(item.get("name"))}</strong>'
            f'{_safe_esc(delta_txt)}</li>'
        )
    for item in flaky_tests:
        alert_items.append(
            f'<li><span class="badge SKIP">FLAKY</span> '
            f'<strong>{_safe_esc(item.get("suite"))} / {_safe_esc(item.get("name"))}</strong> '
            f'<span class="muted">({int(item.get("flip_count", 0))} flips, '
            f'{float(item.get("flake_rate", 0.0)):.1f}% flake rate across '
            f'{int(item.get("executed_runs", 0))} runs)</span></li>'
        )
    for item in slowdowns:
        alert_items.append(
            f'<li><span class="badge SKIP">SLOWDOWN</span> '
            f'<strong>{_safe_esc(item.get("suite"))} / {_safe_esc(item.get("name"))}</strong> '
            f'<span class="muted">({int(item.get("curr_ms", 0)) / 1000.0:.2f}s vs '
            f'{int(item.get("baseline_avg_ms") or 0) / 1000.0:.2f}s avg, '
            f'+{float(item.get("delta_pct") or 0.0):.1f}%)</span></li>'
        )
    for item in fixed:
        delta = item.get("duration_delta_ms")
        delta_txt = f" ({delta:+d} ms)" if isinstance(delta, int) else ""
        alert_items.append(
            f'<li><span class="badge PASS">FIXED</span> '
            f'<strong>{_safe_esc(item.get("suite"))} / {_safe_esc(item.get("name"))}</strong>'
            f'{_safe_esc(delta_txt)}</li>'
        )

    if prev_id is None and not alert_items:
        triage_alerts_html = '<p class="muted">No regressions, flakes, or slowdowns detected.</p>'
    elif not alert_items:
        triage_alerts_html = (
            f'<p class="muted">Compared against Run #{_safe_esc(prev_id)}: '
            f'0 regressions, 0 flaky tests, 0 slowdowns, {int(reg_diff.get("unchanged_count", 0))} unchanged.</p>'
        )
    else:
        cmp_prefix = f"Compared against Run #{_safe_esc(prev_id)}: " if prev_id is not None else ""
        triage_alerts_html = (
            f'<p class="muted">{cmp_prefix}{len(regressions)} regression(s), '
            f'{len(flaky_tests)} flaky, {len(slowdowns)} slowdown(s), {len(fixed)} fixed.</p>'
            f'<ul class="diff-list">{"".join(alert_items)}</ul>'
        )

    # Failure Signature Clusters section (triage-first!)
    cluster_cards: list[str] = []
    for cl in clusters:
        affected = ", ".join(f"<code>{_safe_esc(c)}</code>" for c in (cl.get("cases") or []))
        repro = _safe_esc(cl.get("repro_command", ""))
        cluster_cards.append(
            '<div class="triage-card">'
            f'<div><span class="badge FAIL">{int(cl.get("count", 0))} failure(s)</span> '
            f'<code>{_safe_esc(cl.get("signature", ""))}</code></div>'
            f'<div class="muted" style="margin-top:0.35rem;">Affected: {affected}</div>'
            f'<div class="repro-box"><span>Repro:</span> <code>{repro}</code></div>'
            "</div>"
        )
    clusters_html = (
        '<section class="panel"><h2>Failure Signature Clusters</h2>'
        + ("".join(cluster_cards) if cluster_cards else '<p class="muted">Zero failures in this run.</p>')
        + "</section>"
    )

    # Failing Test Cards (inline logs + repro commands, placed before passing
    # table)
    fail_cards: list[str] = []
    for tc in metrics.get("test_cases") or []:
        if str(tc.get("status", "")) != "FAIL":
            continue
        arts = tc.get("artifacts") or []
        art_html = (
            " | Artifacts: " + ", ".join(f"<code>{_safe_esc(a.get('file_path', ''))}</code>" for a in arts)
            if arts
            else ""
        )
        fail_cards.append(
            '<div class="triage-card fail-card">'
            f'<div><span class="badge FAIL">FAIL</span> '
            f'<strong>{_safe_esc(tc.get("suite", ""))} / {_safe_esc(tc.get("name", ""))}</strong> '
            f'<span class="muted">({int(tc.get("duration_ms", 0) or 0) / 1000.0:.2f}s){art_html}</span></div>'
            f'<div class="repro-box"><span>Repro:</span> <code>{_safe_esc(tc.get("repro_command", ""))}</code></div>'
            f'<div class="log-label">STDERR</div><pre class="console stderr">{_safe_esc(tc.get("stderr") or "(empty)")}</pre>'
            f'<div class="log-label">STDOUT</div><pre class="console">{_safe_esc(tc.get("stdout") or "(empty)")}</pre>'
            "</div>"
        )
    failing_section_html = (
        f'<section class="panel"><h2>Failing Test Details ({len(fail_cards)})</h2>{"".join(fail_cards)}</section>'
        if fail_cards
        else ""
    )

    # Explicit Skip Reasons section
    skip_section_html = ""
    if skipped_details:
        skip_rows = "".join(
            "<tr>"
            f"<td>{_safe_esc(s['suite'])}</td>"
            f"<td><code>{_safe_esc(s['name'])}</code></td>"
            f"<td>{_safe_esc(s['reason'])}</td>"
            f"<td><code>{_safe_esc(s['repro_command'])}</code></td>"
            "</tr>"
            for s in skipped_details
        )
        skip_section_html = (
            f'<section class="panel"><h2>Explicit Skip Reasons ({len(skipped_details)})</h2>'
            '<div class="table-wrap"><table><thead>'
            '<tr><th>Suite</th><th>Test Case</th><th>Reason</th><th>Repro</th></tr>'
            f"</thead><tbody>{skip_rows}</tbody></table></div></section>"
        )

    polyglot_html = _render_summary_table_html(
        "Polyglot Language Summary", metrics.get("polyglot_summary") or []
    )
    dialog_html = _render_summary_table_html(
        "Dialog Audit Summary", metrics.get("dialog_summary") or []
    )

    # Test Coverage Breakdown section (per-suite summary, assertions, and
    # parsed unittest sub-tests)
    cov_rows_html: list[str] = []
    seen_categories: set[str] = set()
    for tc in metrics.get("test_cases") or []:
        tc_name = str(tc.get("name", ""))
        tc_suite = str(tc.get("suite", ""))
        st = str(tc.get("status", ""))
        secs = (int(tc.get("duration_ms", 0) or 0)) / 1000.0
        cov = get_suite_coverage_info(tc_name)
        cat = str(cov["category"])
        seen_categories.add(cat)
        subtests = extract_subtests(str(tc.get("stderr") or ""))

        assertions_li = "".join(
            f"<li>{_safe_esc(a)}</li>" for a in (cov.get("assertions") or [])
        )
        assertions_block = (
            f'<div class="cov-subhead">Key Verified Behaviors</div><ul class="cov-list">{assertions_li}</ul>'
            if assertions_li
            else ""
        )

        if subtests:
            sub_li = "".join(
                f'<li><span class="badge {_safe_esc("PASS" if s["status"] == "ok" else ("FAIL" if s["status"] in ("FAIL", "ERROR") else "SKIP"))}">'
                f'{_safe_esc(s["status"])}</span> <code>{_safe_esc(s["name"])}</code></li>'
                for s in subtests
            )
            sub_block = (
                f'<div class="cov-subhead">Parsed Sub-Tests ({len(subtests)})</div>'
                f'<ul class="cov-subtests">{sub_li}</ul>'
            )
            details_label = f"Details ({len(cov.get('assertions') or [])} checks, {len(subtests)} sub-test(s))"
        else:
            sub_block = '<div class="muted" style="margin-top:0.35rem;">No unittest -v sub-tests detected in stderr.</div>'
            details_label = f"Details ({len(cov.get('assertions') or [])} checks)"

        search_blob = " ".join(
            [tc_suite, tc_name, cat, str(cov["summary"])] + [s["name"] for s in subtests]
        ).lower()
        cov_rows_html.append(
            f'<tr class="cov-row" data-category="{_safe_esc(cat)}" data-search="{_safe_esc(search_blob)}">'
            f'<td><code>{_safe_esc(tc_name)}</code><div class="muted">{_safe_esc(tc_suite)}</div></td>'
            f'<td><span class="cat-badge">{_safe_esc(cat)}</span></td>'
            f'<td><span class="badge {_safe_esc(st)}">{_safe_esc(st)}</span></td>'
            f"<td>{secs:.2f}s</td>"
            f'<td><div>{_safe_esc(cov["summary"])}</div>'
            f'<details style="margin-top:0.35rem;"><summary>{_safe_esc(details_label)}</summary>'
            f"{assertions_block}{sub_block}</details></td>"
            "</tr>"
        )

    if not cov_rows_html:
        cov_rows_html.append('<tr><td colspan="5" class="muted">No test cases recorded.</td></tr>')

    cat_options = "".join(
        f'<option value="{_safe_esc(c)}">{_safe_esc(c)}</option>' for c in sorted(seen_categories)
    )
    gaps_li = "".join(
        f'<li><strong>{_safe_esc(g["area"])}:</strong> <span class="muted">{_safe_esc(g["detail"])}</span></li>'
        for g in KNOWN_COVERAGE_GAPS
    )
    coverage_section_html = (
        '<section class="panel">'
        f'<h2>Test Coverage Breakdown ({len(metrics.get("test_cases") or [])} suites)</h2>'
        '<div class="cov-controls">'
        '<input id="covSearch" type="search" placeholder="Filter suites, descriptions, or sub-tests..." aria-label="Filter coverage breakdown">'
        f'<select id="covCat" aria-label="Filter by category"><option value="">All Categories</option>{cat_options}</select>'
        "</div>"
        '<div class="table-wrap"><table id="covTable"><thead>'
        '<tr><th>Suite</th><th>Category</th><th>Status</th><th>Duration</th><th>What It Tests &amp; Sub-Tests</th></tr>'
        f'</thead><tbody>{"".join(cov_rows_html)}</tbody></table></div>'
        '<div class="gaps-box"><h3>Known Coverage Gaps</h3>'
        f'<ul class="cov-list">{gaps_li}</ul></div>'
        "</section>"
    )

    tc_rows_html: list[str] = []
    for tc in metrics.get("test_cases") or []:
        st = str(tc.get("status", ""))
        badges = [f'<span class="badge {_safe_esc(st)}">{_safe_esc(st)}</span>']
        reg_st = str(tc.get("regression_status", ""))
        if reg_st == "REGRESSION":
            badges.append('<span class="badge FAIL">REGRESSION</span>')
        elif reg_st == "FIXED":
            badges.append('<span class="badge PASS">FIXED</span>')
        if tc.get("is_flaky"):
            badges.append('<span class="badge SKIP">FLAKY</span>')
        if tc.get("is_slowdown"):
            badges.append('<span class="badge SKIP">SLOWDOWN</span>')

        arts = tc.get("artifacts") or []
        art_links = (
            ", ".join(f"<code>{_safe_esc(a.get('file_path', ''))}</code>" for a in arts)
            if arts
            else "-"
        )
        secs = (int(tc.get("duration_ms", 0) or 0)) / 1000.0
        base_avg = tc.get("baseline_avg_ms")
        delta_pct = tc.get("baseline_delta_pct")
        dur_sub = (
            f'<div class="muted">avg {base_avg / 1000.0:.2f}s ({delta_pct:+.0f}%)</div>'
            if base_avg is not None and delta_pct is not None
            else ""
        )
        stdout_esc = _safe_esc(tc.get("stdout") or "(empty)")
        stderr_esc = _safe_esc(tc.get("stderr") or "(empty)")
        repro_esc = _safe_esc(tc.get("repro_command") or "")

        tc_rows_html.append(
            "<tr>"
            f"<td>{' '.join(badges)}</td>"
            f"<td>{_safe_esc(tc.get('suite', ''))}</td>"
            f"<td><strong>{_safe_esc(tc.get('name', ''))}</strong>"
            f"<div class=\"muted\">{_safe_esc(tc.get('profile', ''))}</div></td>"
            f"<td>{secs:.2f}s{dur_sub}</td>"
            f"<td>{art_links}</td>"
            "<td>"
            "<details><summary>Inspect Repro / STDOUT / STDERR</summary>"
            f'<div class="repro-box"><span>Repro:</span> <code>{repro_esc}</code></div>'
            f"<div class=\"log-label\">STDOUT</div><pre class=\"console\">{stdout_esc}</pre>"
            f"<div class=\"log-label\">STDERR</div><pre class=\"console stderr\">{stderr_esc}</pre>"
            "</details>"
            "</td>"
            "</tr>"
        )

    if not tc_rows_html:
        tc_rows_html.append('<tr><td colspan="6" class="muted">No test cases recorded.</td></tr>')

    meta_line = (
        f"Suite: {_safe_esc(metrics.get('suite_label', 'all'))} | "
        f"Testbed: {_safe_esc(env_meta.get('testbed_commit', run_info.get('git_commit', 'unknown')))} "
        f"({_safe_esc(env_meta.get('testbed_branch', 'unknown'))}) | "
        f"GridLock: {_safe_esc(env_meta.get('gridlock_commit', 'unknown'))} | "
        f"OS: {_safe_esc(env_meta.get('os_info', run_info.get('host_os', '-')))} | "
        f"Python: {_safe_esc(env_meta.get('python_version', '-'))} | "
        f"QT_QPA_PLATFORM: {_safe_esc(env_meta.get('qt_qpa_platform', '(default)'))} | "
        f"Compositor: {_safe_esc(env_meta.get('compositor', '-'))} | "
        f"Timestamp: {_safe_esc(run_info.get('timestamp', '-'))} | "
        f"Dry-Runs Excluded: {excluded_dry}"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GridLock QA Report - {_safe_esc(run_title)}</title>
<style>
  :root {{
    --bg: #0b1120; --surface: #111827; --surface-2: #1e293b; --border: #2c3a4f;
    --text: #f1f5f9; --muted: #94a3b8; --pass: #22c55e; --fail: #ef4444; --skip: #f59e0b;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }}
  header {{ background: var(--surface); border-bottom: 1px solid var(--border); padding: 1.1rem 1.5rem; }}
  header h1 {{ margin: 0 0 0.25rem 0; font-size: 1.25rem; }}
  main {{ max-width: 1440px; margin: 0 auto; padding: 1.25rem 1.5rem 2.5rem; display: grid; gap: 1.2rem; }}
  .muted {{ color: var(--muted); font-size: 0.85rem; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 0.9rem; }}
  .kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 0.9rem 1.1rem; }}
  .kpi .label {{ color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; }}
  .kpi .val {{ font-size: 1.55rem; font-weight: 700; margin-top: 0.2rem; }}
  .charts-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 1rem; }}
  .panel {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 1rem 1.15rem; }}
  .panel h2 {{ margin: 0 0 0.75rem 0; font-size: 1rem; }}
  .triage-card {{ background: #0d1526; border: 1px solid var(--border); border-left: 4px solid var(--fail); border-radius: 8px; padding: 0.75rem 0.9rem; margin-bottom: 0.75rem; }}
  .repro-box {{ margin-top: 0.45rem; background: #050a14; border: 1px solid var(--border); border-radius: 6px; padding: 0.45rem 0.65rem; font-family: var(--mono); font-size: 0.78rem; overflow-x: auto; }}
  .repro-box span {{ color: var(--muted); font-weight: 700; margin-right: 0.35rem; }}
  .table-wrap {{ overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.87rem; }}
  th, td {{ text-align: left; padding: 0.55rem 0.65rem; border-bottom: 1px solid var(--border); vertical-align: top; }}
  th {{ background: var(--surface-2); color: var(--muted); font-weight: 600; }}
  .badge {{ display: inline-block; padding: 0.1rem 0.5rem; border-radius: 999px; font-size: 0.74rem; font-weight: 700; }}
  .badge.PASS {{ background: rgba(34, 197, 94, 0.18); color: var(--pass); }}
  .badge.FAIL {{ background: rgba(239, 68, 68, 0.2); color: var(--fail); }}
  .badge.SKIP {{ background: rgba(245, 158, 11, 0.2); color: var(--skip); }}
  .cat-badge {{ display: inline-block; padding: 0.12rem 0.5rem; border-radius: 6px; font-size: 0.75rem; font-weight: 600; background: rgba(56, 189, 248, 0.14); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.25); white-space: nowrap; }}
  .cov-controls {{ display: flex; flex-wrap: wrap; gap: 0.65rem; margin-bottom: 0.75rem; }}
  .cov-controls input, .cov-controls select {{ background: #050a14; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 0.42rem 0.65rem; font-size: 0.85rem; }}
  .cov-controls input {{ flex: 1 1 260px; }}
  .cov-subhead {{ font-size: 0.76rem; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: 0.03em; margin-top: 0.45rem; }}
  .cov-list, .cov-subtests {{ margin: 0.3rem 0 0 1.1rem; padding: 0; display: grid; gap: 0.25rem; font-size: 0.83rem; }}
  .cov-subtests {{ list-style: none; margin-left: 0; }}
  .gaps-box {{ margin-top: 1rem; background: #0d1526; border: 1px solid var(--border); border-left: 4px solid var(--skip); border-radius: 8px; padding: 0.75rem 0.95rem; }}
  .gaps-box h3 {{ margin: 0 0 0.4rem 0; font-size: 0.92rem; color: #fcd34d; }}
  .diff-list {{ list-style: none; padding: 0; margin: 0.5rem 0 0 0; display: grid; gap: 0.4rem; }}
  details summary {{ cursor: pointer; color: #38bdf8; font-weight: 600; }}
  .log-label {{ font-size: 0.74rem; color: var(--muted); margin-top: 0.45rem; font-weight: 700; }}
  pre.console {{ margin: 0.25rem 0 0 0; background: #050a14; border: 1px solid var(--border); border-radius: 6px; padding: 0.6rem; font-family: var(--mono); font-size: 0.78rem; max-height: 220px; overflow: auto; white-space: pre-wrap; word-break: break-word; }}
  pre.stderr {{ color: #fca5a5; }}
</style>
</head>
<body>
<header>
  <h1>GridLock QA Report - {_safe_esc(run_title)}</h1>
  <div class="muted">{meta_line}</div>
</header>
<main>
  <section class="kpi-grid">
    <div class="kpi"><div class="label">Pass Rate</div><div class="val">{_safe_esc(pass_rate_display)}</div></div>
    <div class="kpi"><div class="label">Passed</div><div class="val" style="color:var(--pass)">{pass_cnt}</div></div>
    <div class="kpi"><div class="label">Failed</div><div class="val" style="color:var(--fail)">{fail_cnt}</div></div>
    <div class="kpi"><div class="label">Skipped</div><div class="val" style="color:var(--skip)">{skip_cnt}</div></div>
    <div class="kpi"><div class="label">Duration</div><div class="val">{dur_ms / 1000.0:.2f}s</div></div>
    <div class="kpi"><div class="label">Flaky Tests</div><div class="val" style="color:var(--skip)">{len(flaky_tests)}</div></div>
    <div class="kpi"><div class="label">Slowdowns</div><div class="val" style="color:var(--skip)">{len(slowdowns)}</div></div>
  </section>

  <section class="panel">
    <h2>SDET Triage Alerts (Regressions, Flakes &amp; Slowdowns)</h2>
    {triage_alerts_html}
  </section>

  {clusters_html}
  {failing_section_html}
  {skip_section_html}

  <section class="charts-grid">
    <div class="panel">{donut_svg}</div>
    <div class="panel">{trend_svg}</div>
  </section>

  <section class="panel">{bars_svg}</section>

  {polyglot_html}
  {dialog_html}
  {coverage_section_html}

  <section class="panel">
    <h2>Test Cases ({len(metrics.get("test_cases") or [])})</h2>
    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>Status</th><th>Suite</th><th>Test Case</th><th>Duration</th><th>Artifacts</th><th>Logs</th></tr>
        </thead>
        <tbody>
          {"".join(tc_rows_html)}
        </tbody>
      </table>
    </div>
  </section>
</main>
<script>
(function () {{
  var searchEl = document.getElementById('covSearch');
  var catEl = document.getElementById('covCat');
  if (!searchEl || !catEl) return;
  function filterCov() {{
    var q = (searchEl.value || '').trim().toLowerCase();
    var cat = catEl.value || '';
    var rows = document.querySelectorAll('#covTable tbody tr.cov-row');
    for (var i = 0; i < rows.length; i++) {{
      var r = rows[i];
      var rCat = r.getAttribute('data-category') || '';
      var rTxt = r.getAttribute('data-search') || '';
      var show = (!cat || rCat === cat) && (!q || rTxt.indexOf(q) !== -1);
      r.style.display = show ? '' : 'none';
    }}
  }}
  searchEl.addEventListener('input', filterCov);
  catEl.addEventListener('change', filterCov);
}})();
</script>
</body>
</html>
"""
