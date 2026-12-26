#!/usr/bin/env python3
"""Offline QA Report Generator with Inline SVG & Gnuplot Charts (qa/report_gen.py).

Strictly Python 3 standard library plus optional system `gnuplot` CLI invocation
(shell=False). Generates self-contained dark-mode HTML reports, structured JSON,
flat CSV, and portable Gnuplot scripts/data/PNG charts directly from SQLite
(qa_results/results.db) with zero external JS/CSS/CDN dependencies."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.db import open_qa_db  # noqa: E402
from qa.report_coverage import (  # noqa: E402, F401
    STATUS_COLORS,
    USER_HOME_RE,
    ISO_TS_RE,
    HEX_ADDR_RE,
    PID_KV_RE,
    PID_SPACE_RE,
    TMP_PATH_RE,
    XML_ILLEGAL_RE,
    ERROR_LINE_RE,
    MAX_XML_LOG_CHARS,
    SUITE_COVERAGE_DESCRIPTIONS,
    KNOWN_COVERAGE_GAPS,
    UNITTEST_SUBTEST_START_RE,
    UNITTEST_STATUS_ONLY_RE,
    _normalize_subtest_status,
    extract_subtests,
    get_suite_coverage_info,
    _strip_user_home_paths,
    _xml_safe_text,
    _safe_esc,
    _sanitize_gnuplot_str,
    format_short_case_label,
)
from qa.report_triage import (  # noqa: E402, F401
    normalize_error_signature,
    build_repro_command,
    extract_skip_reason,
    cluster_failures,
    _identify_dry_run_ids,
    _case_key,
    compute_test_stability,
    compute_duration_deltas,
    _git_cmd,
    collect_environment_metadata,
    resolve_workspace_root,
)
from qa.report_metrics import (  # noqa: E402, F401
    _as_connection,
    _parse_pipe_tables,
    compute_regression_diff,
    _fetch_cases_with_artifacts,
    _find_previous_run_id,
    build_run_metrics,
)
from qa.report_charts import (  # noqa: E402, F401
    render_svg_donut,
    render_svg_duration_bars,
    render_svg_trend_line,
    generate_gnuplot_script,
    _write_gnuplot_data_files,
    render_gnuplot_reports,
    render_gnuplot_png_bytes,
)
from qa.report_html import (  # noqa: E402, F401
    _render_summary_table_html,
    generate_html_report,
)
from qa.report_formats import (  # noqa: E402, F401
    generate_markdown_report,
    generate_junit_xml,
    generate_json_report,
    generate_csv_report,
)


def export_reports(
    db_path: str | Path,
    out_dir: str | Path,
    *,
    run_id: int | None = None,
    fmt: str = "all",
    suite: str | None = None,
    trend_limit: int = 20,
    gnuplot_bin: str | None = None,
) -> dict[str, Any]:
    """Generate requested report formats from SQLite and write them to disk.

    Args:
        db_path: Path to the SQLite results database.
        out_dir: Output directory where reports are written.
        run_id: Optional run ID (defaults to latest run).
        fmt: Output format selector (``html``, ``json``, ``csv``, ``gnuplot``,
            ``md``, ``junit``, or ``all``).
        suite: Optional suite filter name.
        trend_limit: Maximum historical runs included in trend series.
        gnuplot_bin: Optional explicit path to the ``gnuplot`` binary.

    Returns:
        Export summary dictionary with ``run_id``, ``written`` paths,
        ``gnuplot`` metadata, and computed ``metrics``.
    """
    target_dir = Path(out_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    with open_qa_db(db_path) as db:
        metrics = build_run_metrics(db.conn, run_id, suite=suite, trend_limit=trend_limit)

    resolved_id = metrics["run_id"]
    prefix = f"report_run_{resolved_id}" if resolved_id is not None else "report_run_latest"
    written: list[str] = []
    gnuplot_info: dict[str, Any] | None = None

    formats = {"html", "json", "csv", "gnuplot", "md", "junit"} if fmt == "all" else {fmt}
    if "html" in formats:
        p = target_dir / f"{prefix}.html"
        p.write_text(generate_html_report(metrics), encoding="utf-8")
        written.append(str(p))
    if "json" in formats:
        p = target_dir / f"{prefix}.json"
        p.write_text(generate_json_report(metrics), encoding="utf-8")
        written.append(str(p))
    if "csv" in formats:
        p = target_dir / f"{prefix}.csv"
        p.write_text(generate_csv_report(metrics), encoding="utf-8")
        written.append(str(p))
    if "md" in formats:
        p = target_dir / f"{prefix}.md"
        p.write_text(generate_markdown_report(metrics), encoding="utf-8")
        written.append(str(p))
    if "junit" in formats:
        p = target_dir / f"{prefix}.xml"
        p.write_text(generate_junit_xml(metrics), encoding="utf-8")
        written.append(str(p))
    if "gnuplot" in formats:
        gnuplot_info = render_gnuplot_reports(metrics, target_dir, gnuplot_bin=gnuplot_bin)
        written.append(gnuplot_info["script_path"])
        written.extend(gnuplot_info["data_files"])
        if gnuplot_info["png_path"]:
            written.append(gnuplot_info["png_path"])

    return {
        "run_id": resolved_id,
        "written": written,
        "gnuplot": gnuplot_info,
        "metrics": metrics,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for exporting offline QA reports from SQLite.

    Args:
        argv: Optional CLI argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Exit code ``0`` on success or ``1`` if no matching run is found.
    """
    parser = argparse.ArgumentParser(
        description="Generate offline HTML, JSON, CSV, and Gnuplot QA reports from SQLite."
    )
    parser.add_argument("--run-id", type=int, default=None, help="Run ID to export (default: latest)")
    parser.add_argument(
        "--db",
        default="qa_results/results.db",
        help="Path to SQLite DB (default: qa_results/results.db)",
    )
    parser.add_argument(
        "--out-dir",
        default="qa_results/reports",
        help="Output directory (default: qa_results/reports)",
    )
    parser.add_argument(
        "--format",
        choices=("html", "json", "csv", "gnuplot", "md", "junit", "all"),
        default="all",
        help="Report format(s) to generate (default: all)",
    )
    parser.add_argument("--suite", default=None, help="Optional suite filter")
    parser.add_argument("--trend-limit", type=int, default=20, help="Number of historical runs in trend")
    args = parser.parse_args(argv)

    root = resolve_workspace_root()
    db_path = Path(args.db)
    if not db_path.is_absolute():
        db_path = (root / db_path).resolve()
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = (root / out_dir).resolve()

    try:
        res = export_reports(
            db_path=db_path,
            out_dir=out_dir,
            run_id=args.run_id,
            fmt=args.format,
            suite=args.suite,
            trend_limit=args.trend_limit,
        )
    except LookupError as exc:
        print(f"[report_gen] ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"[report_gen] Run ID: {res['run_id']}")
    for path in res["written"]:
        print(f"[report_gen] Wrote : {path}")
    gp = res.get("gnuplot")
    if gp and not gp.get("rendered") and gp.get("error"):
        print(f"[report_gen] Gnuplot note: {gp['error']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
