"""Offline inline SVG and Gnuplot chart renderers for GridLock QA reports."""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.report_coverage import (  # noqa: E402
    STATUS_COLORS,
    _safe_esc,
    _sanitize_gnuplot_str,
    format_short_case_label,
)


def render_svg_donut(
    pass_count: int,
    fail_count: int,
    skip_count: int,
    *,
    title: str = "Pass / Fail / Skip Breakdown",
) -> str:
    """Render an offline inline SVG donut chart for test status counts.

    Args:
        pass_count: Number of passing test cases.
        fail_count: Number of failing test cases.
        skip_count: Number of skipped test cases.
        title: Chart title text.

    Returns:
        Inline ``<svg>...</svg>`` markup string.
    """
    p = max(0, int(pass_count))
    f = max(0, int(fail_count))
    s = max(0, int(skip_count))
    total = p + f + s
    executed = p + f
    pass_rate = round((p / executed) * 100.0, 1) if executed > 0 else 0.0

    cx, cy, r = 92.0, 108.0, 56.0
    circ = 2.0 * math.pi * r
    segments: list[str] = []

    if total == 0:
        segments.append(
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#334155" stroke-width="20"/>'
        )
        center_main = "0%"
        center_sub = "No tests"
    else:
        offset = 0.0
        for label, count, color in (
            ("PASS", p, STATUS_COLORS["PASS"]),
            ("FAIL", f, STATUS_COLORS["FAIL"]),
            ("SKIP", s, STATUS_COLORS["SKIP"]),
        ):
            if count <= 0:
                continue
            seg_len = (count / total) * circ
            segments.append(
                f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{color}" '
                f'stroke-width="20" stroke-dasharray="{seg_len:.2f} {circ:.2f}" '
                f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {cx} {cy})">'
                f"<title>{label}: {count}</title></circle>"
            )
            offset += seg_len
        if executed == 0 and s > 0:
            center_main = "DRY-RUN"
            center_sub = f"{s} skipped"
        else:
            center_main = f"{pass_rate:.1f}%"
            center_sub = f"{total} total"

    safe_title = _safe_esc(title)
    return (
        f'<svg viewBox="0 0 340 200" width="100%" height="200" role="img" aria-label="{safe_title}">'
        f'<rect x="0" y="0" width="340" height="200" rx="10" fill="#0f172a"/>'
        f'<text x="16" y="26" fill="#e2e8f0" font-size="13" font-weight="700">{safe_title}</text>'
        + "".join(segments)
        + f'<text x="{cx}" y="{cy + 4}" text-anchor="middle" fill="#f8fafc" font-size="19" font-weight="700">{_safe_esc(center_main)}</text>'
        + f'<text x="{cx}" y="{cy + 22}" text-anchor="middle" fill="#94a3b8" font-size="11">{_safe_esc(center_sub)}</text>'
        + f'<rect x="186" y="64" width="12" height="12" rx="3" fill="{STATUS_COLORS["PASS"]}"/>'
        + f'<text x="206" y="74" fill="#cbd5e1" font-size="12">PASS: {p}</text>'
        + f'<rect x="186" y="96" width="12" height="12" rx="3" fill="{STATUS_COLORS["FAIL"]}"/>'
        + f'<text x="206" y="106" fill="#cbd5e1" font-size="12">FAIL: {f}</text>'
        + f'<rect x="186" y="128" width="12" height="12" rx="3" fill="{STATUS_COLORS["SKIP"]}"/>'
        + f'<text x="206" y="138" fill="#cbd5e1" font-size="12">SKIP: {s}</text>'
        + "</svg>"
    )


def render_svg_duration_bars(
    test_cases: Sequence[dict[str, Any]],
    *,
    max_bars: int = 12,
    title: str = "Test Duration (seconds, slowest first)",
) -> str:
    """Render an offline horizontal SVG duration bar chart (slowest first).

    Args:
        test_cases: Sequence of test case dictionaries with ``duration_ms``.
        max_bars: Maximum number of slowest bars to render.
        title: Chart title text.

    Returns:
        Inline ``<svg>...</svg>`` markup string.
    """
    sorted_cases = sorted(
        test_cases,
        key=lambda tc: (-int(tc.get("duration_ms", 0) or 0), str(tc.get("name", ""))),
    )[: max(1, int(max_bars))]

    safe_title = _safe_esc(title)
    if not sorted_cases:
        return (
            f'<svg viewBox="0 0 540 120" width="100%" height="120" role="img" aria-label="{safe_title}">'
            f'<rect x="0" y="0" width="540" height="120" rx="10" fill="#0f172a"/>'
            f'<text x="16" y="26" fill="#e2e8f0" font-size="13" font-weight="700">{safe_title}</text>'
            f'<text x="270" y="72" text-anchor="middle" fill="#94a3b8" font-size="12">No test cases recorded.</text>'
            "</svg>"
        )

    row_h = 24
    top_pad = 40
    height = top_pad + len(sorted_cases) * row_h + 16
    label_x = 16
    bar_x = 200
    bar_max_w = 265
    max_ms = max(1, max(int(tc.get("duration_ms", 0) or 0) for tc in sorted_cases))

    parts = [
        f'<svg viewBox="0 0 540 {height}" width="100%" height="{height}" role="img" aria-label="{safe_title}">',
        f'<rect x="0" y="0" width="540" height="{height}" rx="10" fill="#0f172a"/>',
        f'<text x="16" y="25" fill="#e2e8f0" font-size="13" font-weight="700">{safe_title}</text>',
    ]

    for idx, tc in enumerate(sorted_cases):
        y = top_pad + idx * row_h
        ms = max(0, int(tc.get("duration_ms", 0) or 0))
        secs = ms / 1000.0
        full_label = f"{tc.get('suite', '')}:{tc.get('name', '')}".strip(":")
        short_label = format_short_case_label(full_label, max_len=26)
        color = STATUS_COLORS.get(str(tc.get("status", "")), "#38bdf8")
        bar_w = max(3.0, (ms / max_ms) * bar_max_w) if ms > 0 else 3.0

        parts.append(
            f'<text x="{label_x}" y="{y + 13}" fill="#cbd5e1" font-size="11">{_safe_esc(short_label)}</text>'
        )
        parts.append(
            f'<rect x="{bar_x}" y="{y + 2}" width="{bar_w:.1f}" height="14" rx="3" fill="{color}">'
            f"<title>{_safe_esc(full_label)}: {secs:.3f}s ({_safe_esc(tc.get('status', ''))})</title></rect>"
        )
        parts.append(
            f'<text x="{bar_x + bar_max_w + 10}" y="{y + 13}" fill="#94a3b8" font-size="11">{secs:.2f}s</text>'
        )

    parts.append("</svg>")
    return "".join(parts)


def render_svg_trend_line(
    trend: Sequence[dict[str, Any]],
    *,
    title: str = "Historical Pass-Rate Trend (%)",
    excluded_dry_runs: int = 0,
) -> str:
    """Render an offline inline SVG polyline chart for historical pass rates.

    Args:
        trend: Sequence of historical run trend dictionaries.
        title: Chart title text.
        excluded_dry_runs: Count of dry-run entries excluded from the trend.

    Returns:
        Inline ``<svg>...</svg>`` markup string.
    """
    valid_trend = [item for item in trend if item.get("pass_rate") is not None]
    dry_note = ""
    if excluded_dry_runs > 0:
        noun = "dry-run" if excluded_dry_runs == 1 else "dry-runs"
        dry_note = f" ({excluded_dry_runs} {noun} excluded)"
    safe_title = _safe_esc(title)
    safe_note = _safe_esc(dry_note)
    w, h = 540, 200
    if not valid_trend:
        empty_msg = (
            f"No executed runs in history{dry_note}."
            if excluded_dry_runs > 0
            else "No run history available."
        )
        return (
            f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}" role="img" aria-label="{safe_title}">'
            f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#0f172a"/>'
            f'<text x="16" y="25" fill="#e2e8f0" font-size="13" font-weight="700">{safe_title}</text>'
            f'<text x="{w // 2}" y="{h // 2 + 6}" text-anchor="middle" fill="#94a3b8" font-size="12">{_safe_esc(empty_msg)}</text>'
            "</svg>"
        )

    left, right, top, bottom = 46.0, 22.0, 42.0, 32.0
    plot_w = w - left - right
    plot_h = h - top - bottom

    parts = [
        f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}" role="img" aria-label="{safe_title}">',
        f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#0f172a"/>',
        f'<text x="16" y="25" fill="#e2e8f0" font-size="13" font-weight="700">{safe_title}</text>',
    ]
    if safe_note:
        parts.append(
            f'<text x="{w - 16}" y="25" text-anchor="end" fill="#94a3b8" font-size="10">{safe_note.strip()}</text>'
        )

    for pct in (0, 50, 100):
        gy = top + plot_h * (1.0 - pct / 100.0)
        parts.append(
            f'<line x1="{left:.1f}" y1="{gy:.1f}" x2="{w - right:.1f}" y2="{gy:.1f}" '
            'stroke="#1e293b" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{left - 8:.1f}" y="{gy + 4:.1f}" text-anchor="end" fill="#64748b" font-size="10">{pct}%</text>'
        )

    n = len(valid_trend)
    coords: list[tuple[float, float, dict[str, Any]]] = []
    for idx, item in enumerate(valid_trend):
        rate = max(0.0, min(100.0, float(item.get("pass_rate", 0.0) or 0.0)))
        x = left + (plot_w * 0.5 if n == 1 else (idx / (n - 1)) * plot_w)
        y = top + plot_h * (1.0 - rate / 100.0)
        coords.append((x, y, item))

    poly_points = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in coords)
    parts.append(
        f'<polyline fill="none" stroke="#22d3ee" stroke-width="2.5" points="{poly_points}"/>'
    )

    label_step = max(1, math.ceil(n / 8))
    for idx, (x, y, item) in enumerate(coords):
        rate = float(item.get("pass_rate", 0.0) or 0.0)
        dot_color = "#22c55e" if rate >= 99.9 else ("#f59e0b" if rate >= 50.0 else "#ef4444")
        rid = item.get("run_id", idx + 1)
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{dot_color}" stroke="#0f172a" stroke-width="1.5">'
            f"<title>Run #{_safe_esc(rid)}: {rate:.1f}%</title></circle>"
        )
        if idx % label_step == 0 or idx == n - 1:
            parts.append(
                f'<text x="{x:.1f}" y="{h - 10}" text-anchor="middle" fill="#94a3b8" font-size="10">#{_safe_esc(rid)}</text>'
            )

    parts.append("</svg>")
    return "".join(parts)


def generate_gnuplot_script(
    metrics: dict[str, Any],
    *,
    output_prefix: str = "report_run_latest",
    terminal: str = "pngcairo",
) -> str:
    """Build a self-contained dark-mode Gnuplot script using inline datablocks.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.
        output_prefix: Output filename stem for generated charts.
        terminal: Gnuplot terminal name (e.g., ``pngcairo`` or ``svg``).

    Returns:
        Complete Gnuplot script source string.
    """
    run_id = metrics.get("run_id")
    run_label = f"Run #{run_id}" if run_id is not None else "No Runs"
    suite_label = _sanitize_gnuplot_str(metrics.get("suite_label") or "all", 36)
    safe_prefix = re.sub(r"[^a-zA-Z0-9._-]", "_", output_prefix)

    term_lower = terminal.lower()
    if term_lower == "svg":
        term_line = "set terminal svg size 1600,950 noenhanced font 'Sans,11' background rgb '#0b1120'"
        out_file = f"{safe_prefix}_gnuplot.svg"
    elif term_lower == "dumb":
        term_line = "set terminal dumb size 100,34"
        out_file = ""
    else:
        term_line = "set terminal pngcairo size 1600,950 noenhanced font 'Sans,11' background rgb '#0b1120'"
        out_file = f"{safe_prefix}_gnuplot.png"

    pass_cnt = int(metrics.get("pass_count", 0) or 0)
    fail_cnt = int(metrics.get("fail_count", 0) or 0)
    skip_cnt = int(metrics.get("skip_count", 0) or 0)
    total_cnt = pass_cnt + fail_cnt + skip_cnt
    status_max = max(1, pass_cnt, fail_cnt, skip_cnt)

    def _pct_str(cnt: int) -> str:
        pct = (cnt / total_cnt * 100.0) if total_cnt > 0 else 0.0
        return f"{cnt} ({pct:.0f}%)"

    # Horizontal status bars (top -> bottom: PASS, FAIL, SKIP)
    status_lines = [
        f'2 "PASS" {pass_cnt} 0x22c55e "{_pct_str(pass_cnt)}"',
        f'1 "FAIL" {fail_cnt} 0xef4444 "{_pct_str(fail_cnt)}"',
        f'0 "SKIP" {skip_cnt} 0xf59e0b "{_pct_str(skip_cnt)}"',
    ]

    # Top 12 slowest test cases plotted horizontally with slowest at top
    sorted_cases = sorted(
        metrics.get("test_cases") or [],
        key=lambda tc: (-int(tc.get("duration_ms", 0) or 0), str(tc.get("name", ""))),
    )[:12]
    dur_lines: list[str] = []
    max_dur_s = 0.1
    if sorted_cases:
        n_cases = len(sorted_cases)
        for idx, tc in enumerate(sorted_cases):
            y_pos = n_cases - 1 - idx
            secs = max(0.0, int(tc.get("duration_ms", 0) or 0) / 1000.0)
            max_dur_s = max(max_dur_s, secs)
            raw_lbl = f"{tc.get('suite', '')}:{tc.get('name', '')}".strip(":")
            short_lbl = _sanitize_gnuplot_str(format_short_case_label(raw_lbl, max_len=28), 28)
            color_hex = STATUS_COLORS.get(str(tc.get("status", "")), "#38bdf8").lstrip("#")
            dur_lines.append(f'{y_pos} "{short_lbl}" {secs:.4f} 0x{color_hex}')
    else:
        n_cases = 1
        dur_lines.append('0 "(no tests)" 0.0000 0x64748b')

    # Historical trend (executed runs only; SKIP-only dry-runs already excluded)
    valid_trend = [
        item for item in (metrics.get("trend") or []) if item.get("pass_rate") is not None
    ]
    excluded_dry_runs = int(metrics.get("excluded_dry_runs", 0) or 0)
    dry_note = ""
    if excluded_dry_runs > 0:
        noun = "dry-run" if excluded_dry_runs == 1 else "dry-runs"
        dry_note = f"({excluded_dry_runs} {noun} excluded)"

    trend_lines: list[str] = []
    has_trend = len(valid_trend) > 0
    if has_trend:
        for idx, item in enumerate(valid_trend):
            rid = _sanitize_gnuplot_str(f"#{item.get('run_id', idx + 1)}", 12)
            rate = max(0.0, min(100.0, float(item.get("pass_rate", 0.0) or 0.0)))
            trend_lines.append(f'{idx} "{rid}" {rate:.1f}')
    else:
        trend_lines.append('0 "(none)" 0.0')

    reg = metrics.get("regression_diff") or {}
    reg_cnt = len(reg.get("regressions") or [])
    fix_cnt = len(reg.get("fixed") or [])
    raw_pass_rate = metrics.get("pass_rate")
    rate_str = "N/A (dry-run)" if raw_pass_rate is None else f"{float(raw_pass_rate):.1f}%"
    dur_s = (int(metrics.get("total_duration_ms", 0) or 0)) / 1000.0

    header_title = _sanitize_gnuplot_str(
        f"GridLock QA Report - {run_label} | Suite: {suite_label}",
        120,
    )
    subtitle_parts = [
        f"Pass Rate: {rate_str}",
        f"PASS: {pass_cnt}  FAIL: {fail_cnt}  SKIP: {skip_cnt}",
        f"Duration: {dur_s:.2f}s",
        f"Regressions: {reg_cnt}",
        f"Fixed: {fix_cnt}",
    ]
    if dry_note:
        subtitle_parts.append(dry_note)
    header_subtitle = _sanitize_gnuplot_str(" | ".join(subtitle_parts), 150)

    trend_title = "Historical Pass-Rate Trend (%)"
    if dry_note:
        trend_title = f"{trend_title}  {dry_note}"

    out_stmt = f"set output '{out_file}'" if out_file else "# stdout terminal"
    lines = [
        "# Auto-generated offline Gnuplot report script by qa/report_gen.py",
        term_line,
        out_stmt,
        "set border 3 lc rgb '#475569'",
        "set key textcolor rgb '#e2e8f0'",
        "set tics nomirror tc rgb '#cbd5e1' font 'Sans,9.5'",
        "set title tc rgb '#f8fafc' font 'Sans,11.5'",
        "set xlabel tc rgb '#cbd5e1' font 'Sans,10'",
        "set ylabel tc rgb '#cbd5e1' font 'Sans,10'",
        "",
        "$STATUS << EOD",
        *status_lines,
        "EOD",
        "",
        "$DURATIONS << EOD",
        *dur_lines,
        "EOD",
        "",
        "$TREND << EOD",
        *trend_lines,
        "EOD",
        "",
        "set multiplot",
        f'set label 901 "{header_title}" at screen 0.50, 0.968 center tc rgb "#f8fafc" font "Sans,15"',
        f'set label 902 "{header_subtitle}" at screen 0.50, 0.934 center tc rgb "#94a3b8" font "Sans,10"',
        "",
        "# Panel 1 (Top-Left): Horizontal Status Breakdown",
        "set origin 0.02, 0.49",
        "set size 0.43, 0.40",
        "set lmargin 10",
        "set rmargin 6",
        "set tmargin 3",
        "set bmargin 4",
        'set title "Status Breakdown (Count & Share)" tc rgb "#f8fafc" font "Sans,11.5"',
        "set style fill solid 0.88 border lc rgb '#0f172a'",
        "unset grid",
        "set grid xtics lc rgb '#1e293b' lw 1 dt 2",
        f"set xrange [0:{status_max * 1.42:.2f}]",
        "set yrange [-0.65:2.65]",
        "set xlabel 'Test Cases' tc rgb '#cbd5e1' font 'Sans,10'",
        "unset ylabel",
        "set xtics tc rgb '#cbd5e1' font 'Sans,9.5'",
        "set ytics tc rgb '#e2e8f0' font 'Sans,10'",
        "unset key",
        "plot $STATUS using ($3/2.0):1:($3/2.0):(0.30):4:ytic(2) with boxxyerror lc rgb variable notitle, \\",
        "     $STATUS using ($3):1:(sprintf(' %s', stringcolumn(5))) with labels left offset 0.5,0 tc rgb '#e2e8f0' font 'Sans,10' notitle",
        "unset label 901",
        "unset label 902",
        "",
        "# Panel 2 (Top-Right): Horizontal Duration Bars (slowest at top)",
        "set origin 0.47, 0.49",
        "set size 0.51, 0.40",
        "set lmargin 24",
        "set rmargin 6",
        "set tmargin 3",
        "set bmargin 4",
        'set title "Test Case Duration (seconds, slowest first)" tc rgb "#f8fafc" font "Sans,11.5"',
        "set grid xtics lc rgb '#1e293b' lw 1 dt 2",
        f"set xrange [0:{max_dur_s * 1.26:.4f}]",
        f"set yrange [-0.65:{max(0, n_cases - 1) + 0.65:.2f}]",
        "set xlabel 'Duration (seconds)' tc rgb '#cbd5e1' font 'Sans,10'",
        "unset ylabel",
        "set xtics tc rgb '#cbd5e1' font 'Sans,9.5'",
        "set ytics tc rgb '#e2e8f0' font 'Sans,9.5'",
        "plot $DURATIONS using ($3/2.0):1:($3/2.0):(0.32):4:ytic(2) with boxxyerror lc rgb variable notitle, \\",
        "     $DURATIONS using ($3):1:(sprintf(' %.2fs', $3)) with labels left offset 0.5,0 tc rgb '#e2e8f0' font 'Sans,9.5' notitle",
        "",
        "# Panel 3 (Bottom Full-Width): Historical Pass-Rate Trend",
        "set origin 0.02, 0.03",
        "set size 0.96, 0.42",
        "set lmargin 10",
        "set rmargin 4",
        "set tmargin 3",
        "set bmargin 4.5",
        f'set title "{_sanitize_gnuplot_str(trend_title, 110)}" tc rgb "#f8fafc" font "Sans,11.5"',
        "unset grid",
        "set grid ytics lc rgb '#1e293b' lw 1 dt 2",
        "set xlabel 'Run ID' tc rgb '#cbd5e1' font 'Sans,10'",
        "set ylabel 'Pass Rate (%)' tc rgb '#cbd5e1' font 'Sans,10'",
        "set xtics norotate center tc rgb '#cbd5e1' font 'Sans,9.5'",
        "set ytics 0,25,100 tc rgb '#cbd5e1' font 'Sans,9.5'",
        f"set xrange [-0.5:{max(0, len(trend_lines) - 1) + 0.5:.1f}]",
        "set yrange [0:115]",
    ]
    if has_trend:
        lines.extend(
            [
                "plot $TREND using 1:3:xtic(2) with linespoints lw 2.5 pt 7 ps 1.4 lc rgb '#38bdf8' notitle, \\",
                "     $TREND using 1:3:(sprintf('%.0f%%', $3)) with labels offset 0,1.0 tc rgb '#e2e8f0' font 'Sans,9.5' notitle",
            ]
        )
    else:
        lines.extend(
            [
                'set label 903 "No executed runs in history (dry-runs excluded)" at graph 0.5, 0.5 center tc rgb "#94a3b8" font "Sans,11"',
                "plot $TREND using 1:(NaN):xtic(2) with points notitle",
                "unset label 903",
            ]
        )

    lines.extend(
        [
            "",
            "unset multiplot",
            "unset output",
            "",
        ]
    )
    return "\n".join(lines)


def _write_gnuplot_data_files(
    metrics: dict[str, Any],
    out_dir: Path,
    prefix: str,
) -> list[Path]:
    """Write TSV .dat files alongside the .gp script for ad-hoc gnuplot
    exploration.
    """
    durations_path = out_dir / f"{prefix}_durations.dat"
    trend_path = out_dir / f"{prefix}_trend.dat"

    sorted_cases = sorted(
        metrics.get("test_cases") or [],
        key=lambda tc: (-int(tc.get("duration_ms", 0) or 0), str(tc.get("name", ""))),
    )
    dur_rows = ["# index\tsuite\tname\tstatus\tduration_s"]
    for idx, tc in enumerate(sorted_cases):
        secs = max(0.0, int(tc.get("duration_ms", 0) or 0) / 1000.0)
        s_name = _sanitize_gnuplot_str(tc.get("suite", ""), 32)
        t_name = _sanitize_gnuplot_str(tc.get("name", ""), 64)
        st = _sanitize_gnuplot_str(tc.get("status", ""), 12)
        dur_rows.append(f"{idx}\t{s_name}\t{t_name}\t{st}\t{secs:.4f}")
    durations_path.write_text("\n".join(dur_rows) + "\n", encoding="utf-8")

    trend_rows = ["# index\trun_id\tpass_rate_pct\tduration_s"]
    for idx, item in enumerate(metrics.get("trend") or []):
        rid = int(item.get("run_id", idx + 1) or 0)
        rate = float(item.get("pass_rate", 0.0) or 0.0)
        secs = max(0.0, int(item.get("duration_ms", 0) or 0) / 1000.0)
        trend_rows.append(f"{idx}\t{rid}\t{rate:.1f}\t{secs:.4f}")
    trend_path.write_text("\n".join(trend_rows) + "\n", encoding="utf-8")

    return [durations_path, trend_path]


def render_gnuplot_reports(
    metrics: dict[str, Any],
    out_dir: str | Path,
    *,
    gnuplot_bin: str | None = None,
    terminal: str = "pngcairo",
) -> dict[str, Any]:
    """Write ``.gp``/``.dat`` files and render Gnuplot charts if installed.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.
        out_dir: Destination directory for script, data, and chart files.
        gnuplot_bin: Optional explicit path to the ``gnuplot`` executable.
        terminal: Gnuplot terminal name (``pngcairo`` or ``svg``).

    Returns:
        Metadata dictionary describing written files and render status.
    """
    target_dir = Path(out_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    run_id = metrics.get("run_id")
    prefix = f"report_run_{run_id}" if run_id is not None else "report_run_latest"

    script_text = generate_gnuplot_script(metrics, output_prefix=prefix, terminal=terminal)
    script_path = target_dir / f"{prefix}.gp"
    script_path.write_text(script_text, encoding="utf-8")
    data_files = _write_gnuplot_data_files(metrics, target_dir, prefix)

    resolved_gp = gnuplot_bin if gnuplot_bin is not None else shutil.which("gnuplot")
    result: dict[str, Any] = {
        "script_path": str(script_path),
        "data_files": [str(p) for p in data_files],
        "png_path": None,
        "svg_path": None,
        "rendered": False,
        "gnuplot_bin": resolved_gp,
        "error": None,
    }
    if not resolved_gp or not Path(resolved_gp).is_file():
        result["error"] = "gnuplot binary not found"
        return result

    try:
        proc = subprocess.run(
            [str(resolved_gp), str(script_path)],
            cwd=str(target_dir),
            capture_output=True,
            text=True,
            shell=False,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        result["error"] = str(exc)
        return result

    if proc.returncode != 0:
        result["error"] = (proc.stderr or proc.stdout or f"gnuplot exited {proc.returncode}").strip()
        return result

    if terminal.lower() == "svg":
        svg_path = target_dir / f"{prefix}_gnuplot.svg"
        if svg_path.is_file():
            result["svg_path"] = str(svg_path)
            result["rendered"] = True
    else:
        png_path = target_dir / f"{prefix}_gnuplot.png"
        if png_path.is_file():
            result["png_path"] = str(png_path)
            result["rendered"] = True
    return result


def render_gnuplot_png_bytes(
    metrics: dict[str, Any],
    *,
    gnuplot_bin: str | None = None,
) -> bytes | None:
    """Render a Gnuplot multiplot PNG in a temp directory and return bytes.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.
        gnuplot_bin: Optional explicit path to the ``gnuplot`` executable.

    Returns:
        Raw PNG byte payload, or ``None`` if ``gnuplot`` is unavailable or
        rendering fails.
    """
    resolved_gp = gnuplot_bin if gnuplot_bin is not None else shutil.which("gnuplot")
    if not resolved_gp:
        return None
    with tempfile.TemporaryDirectory(prefix="gridlock-gnuplot-") as tmp:
        res = render_gnuplot_reports(metrics, Path(tmp), gnuplot_bin=resolved_gp, terminal="pngcairo")
        if res["rendered"] and res["png_path"]:
            return Path(res["png_path"]).read_bytes()
    return None
