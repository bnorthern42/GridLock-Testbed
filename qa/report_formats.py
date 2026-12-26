"""Markdown, JUnit XML, JSON, and CSV formatters for GridLock QA reports."""

from __future__ import annotations

import csv
import io
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


QA_DIR = Path(__file__).resolve().parent
FALLBACK_REPO_ROOT = QA_DIR.parent
if str(FALLBACK_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(FALLBACK_REPO_ROOT))

from qa.report_coverage import (  # noqa: E402
    _safe_esc,
    _strip_user_home_paths,
    _xml_safe_text,
)
from qa.report_triage import (  # noqa: E402
    extract_skip_reason,
    normalize_error_signature,
)


def generate_markdown_report(metrics: dict[str, Any]) -> str:
    """Generate a GitHub-flavored Markdown summary for PRs or job summaries.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.

    Returns:
        Formatted Markdown report string.
    """
    run_id = metrics.get("run_id")
    run_info = metrics.get("run") or {}
    env_meta = metrics.get("environment") or {}
    run_title = f"Run #{run_id}" if run_id is not None else "No Runs"
    pass_cnt = int(metrics.get("pass_count", 0) or 0)
    fail_cnt = int(metrics.get("fail_count", 0) or 0)
    skip_cnt = int(metrics.get("skip_count", 0) or 0)
    raw_rate = metrics.get("pass_rate")
    rate_str = "N/A (dry-run)" if raw_rate is None else f"{float(raw_rate):.1f}%"
    dur_s = int(metrics.get("total_duration_ms", 0) or 0) / 1000.0
    status_badge = "PASS" if fail_cnt == 0 and pass_cnt > 0 else ("FAIL" if fail_cnt > 0 else "SKIP")

    lines = [
        f"# GridLock QA Report - {run_title} [{status_badge}]",
        "",
        f"**Summary:** `{status_badge}` | **Pass Rate:** `{rate_str}` | "
        f"**PASS:** `{pass_cnt}` | **FAIL:** `{fail_cnt}` | **SKIP:** `{skip_cnt}` | "
        f"**Duration:** `{dur_s:.2f}s` | **Dry-Runs Excluded:** `{int(metrics.get('excluded_dry_runs', 0) or 0)}`",
        "",
        "## Build & Environment",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| Suite | `{metrics.get('suite_label', 'all')}` |",
        f"| Testbed Commit | `{env_meta.get('testbed_commit', run_info.get('git_commit', 'unknown'))}` (`{env_meta.get('testbed_branch', 'unknown')}`) |",
        f"| GridLock Commit | `{env_meta.get('gridlock_commit', 'unknown')}` |",
        f"| Host OS / Kernel | `{env_meta.get('os_info', run_info.get('host_os', '-'))}` |",
        f"| Python | `{env_meta.get('python_version', '-')}` |",
        f"| Qt Platform / Compositor | `{env_meta.get('qt_qpa_platform', '(default)')}` / `{env_meta.get('compositor', '-')}` |",
        f"| Timestamp | `{run_info.get('timestamp', '-')}` |",
        "",
        "## Regressions, Flakes & Fixed",
        "",
    ]

    reg_diff = metrics.get("regression_diff") or {}
    regressions = reg_diff.get("regressions") or []
    fixed = reg_diff.get("fixed") or []
    flaky_tests = metrics.get("flaky_tests") or []
    slowdowns = metrics.get("slowdowns") or []

    if regressions or flaky_tests or fixed or slowdowns:
        lines.extend(
            [
                "| Signal | Suite | Test Case | Details |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        for item in regressions:
            delta = item.get("duration_delta_ms")
            det = f"PASS -> FAIL ({delta:+d} ms)" if isinstance(delta, int) else "PASS -> FAIL"
            lines.append(f"| `REGRESSION` | `{item.get('suite', '')}` | `{item.get('name', '')}` | {det} |")
        for item in flaky_tests:
            lines.append(
                f"| `FLAKY` | `{item.get('suite', '')}` | `{item.get('name', '')}` | "
                f"{int(item.get('flip_count', 0))} flips ({float(item.get('flake_rate', 0.0)):.1f}%) |"
            )
        for item in slowdowns:
            lines.append(
                f"| `SLOWDOWN` | `{item.get('suite', '')}` | `{item.get('name', '')}` | "
                f"{int(item.get('curr_ms', 0)) / 1000.0:.2f}s vs {int(item.get('baseline_avg_ms') or 0) / 1000.0:.2f}s avg "
                f"(+{float(item.get('delta_pct') or 0.0):.1f}%) |"
            )
        for item in fixed:
            lines.append(f"| `FIXED` | `{item.get('suite', '')}` | `{item.get('name', '')}` | FAIL -> PASS |")
    else:
        lines.append("No regressions, flaky tests, slowdowns, or newly fixed cases.")

    lines.extend(["", "## Failure Clusters", ""])
    clusters = metrics.get("failure_clusters") or []
    if clusters:
        for cl in clusters:
            sig = _strip_user_home_paths(str(cl.get("signature", "")))
            affected = ", ".join(f"`{c}`" for c in (cl.get("cases") or []))
            repro = _strip_user_home_paths(str(cl.get("repro_command", "")))
            snippet = _strip_user_home_paths(str(cl.get("snippet", "")))
            lines.extend(
                [
                    "<details>",
                    f"<summary><strong>[{int(cl.get('count', 0))} failure(s)]</strong> <code>{_safe_esc(sig)}</code></summary>",
                    "",
                    f"- **Affected tests:** {affected}",
                    f"- **Repro command:** `{repro}`",
                    "",
                    "```text",
                    snippet or "(no error output)",
                    "```",
                    "</details>",
                    "",
                ]
            )
    else:
        lines.append("Zero failure clusters in this run.")

    skipped_details = metrics.get("skipped_details") or []
    if skipped_details:
        lines.extend(
            [
                "",
                "## Skipped Tests",
                "",
                "| Suite | Test Case | Reason |",
                "| :--- | :--- | :--- |",
            ]
        )
        for item in skipped_details:
            lines.append(
                f"| `{item['suite']}` | `{item['name']}` | {_strip_user_home_paths(item['reason'])} |"
            )

    sorted_cases = sorted(
        metrics.get("test_cases") or [],
        key=lambda tc: (-int(tc.get("duration_ms", 0) or 0), str(tc.get("name", ""))),
    )[:10]
    if sorted_cases:
        lines.extend(
            [
                "",
                "## Slowest Tests",
                "",
                "| Suite | Test Case | Status | Duration | Baseline Avg |",
                "| :--- | :--- | :--- | ---: | ---: |",
            ]
        )
        for tc in sorted_cases:
            secs = int(tc.get("duration_ms", 0) or 0) / 1000.0
            base = tc.get("baseline_avg_ms")
            base_str = f"{base / 1000.0:.2f}s" if isinstance(base, int) else "-"
            lines.append(
                f"| `{tc.get('suite', '')}` | `{tc.get('name', '')}` | `{tc.get('status', '')}` | {secs:.2f}s | {base_str} |"
            )

    for sec_title, rows in (
        ("Polyglot Coverage Matrix", metrics.get("polyglot_summary") or []),
        ("Dialog Coverage Summary", metrics.get("dialog_summary") or []),
    ):
        if not rows:
            continue
        cols = list(rows[0].keys())
        lines.extend(
            [
                "",
                f"## {sec_title}",
                "",
                "| " + " | ".join(cols) + " |",
                "| " + " | ".join(":---" for _ in cols) + " |",
            ]
        )
        for row in rows:
            lines.append("| " + " | ".join(_strip_user_home_paths(str(row.get(c, ""))) for c in cols) + " |")

    return _strip_user_home_paths("\n".join(lines).rstrip() + "\n")


def generate_junit_xml(metrics: dict[str, Any]) -> str:
    """Serialize run results as standard JUnit XML.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.

    Returns:
        UTF-8 JUnit XML document string.
    """
    cases = list(metrics.get("test_cases") or [])
    by_suite: dict[str, list[dict[str, Any]]] = {}
    for tc in cases:
        s_name = str(tc.get("suite") or "default")
        by_suite.setdefault(s_name, []).append(tc)

    total_time_s = int(metrics.get("total_duration_ms", 0) or 0) / 1000.0
    root = ET.Element(
        "testsuites",
        {
            "name": "GridLock QA",
            "tests": str(len(cases)),
            "failures": str(int(metrics.get("fail_count", 0) or 0)),
            "skipped": str(int(metrics.get("skip_count", 0) or 0)),
            "time": f"{total_time_s:.3f}",
        },
    )

    for suite_name, suite_cases in sorted(by_suite.items()):
        s_fail = sum(1 for tc in suite_cases if tc.get("status") == "FAIL")
        s_skip = sum(1 for tc in suite_cases if tc.get("status") == "SKIP")
        s_time = sum(int(tc.get("duration_ms", 0) or 0) for tc in suite_cases) / 1000.0
        ts_el = ET.SubElement(
            root,
            "testsuite",
            {
                "name": suite_name,
                "tests": str(len(suite_cases)),
                "failures": str(s_fail),
                "skipped": str(s_skip),
                "time": f"{s_time:.3f}",
            },
        )
        for tc in suite_cases:
            c_time = int(tc.get("duration_ms", 0) or 0) / 1000.0
            tc_el = ET.SubElement(
                ts_el,
                "testcase",
                {
                    "classname": f"gridlock.{suite_name}",
                    "name": _xml_safe_text(str(tc.get("name", ""))),
                    "time": f"{c_time:.3f}",
                },
            )
            st = str(tc.get("status", ""))
            if st == "FAIL":
                sig = normalize_error_signature(
                    str(tc.get("stderr") or "") or str(tc.get("stdout") or "") or str(tc.get("name", ""))
                )
                fail_el = ET.SubElement(
                    tc_el,
                    "failure",
                    {"message": _xml_safe_text(sig), "type": "Failure"},
                )
                repro = str(tc.get("repro_command") or "")
                body_parts = []
                if repro:
                    body_parts.append(f"Repro: {repro}")
                if tc.get("stderr"):
                    body_parts.append(str(tc["stderr"]))
                fail_el.text = _xml_safe_text(_strip_user_home_paths("\n\n".join(body_parts)))
            elif st == "SKIP":
                reason = str(tc.get("skip_reason") or extract_skip_reason(tc))
                ET.SubElement(tc_el, "skipped", {"message": _xml_safe_text(reason)})

            if tc.get("stdout"):
                so = ET.SubElement(tc_el, "system-out")
                so.text = _xml_safe_text(_strip_user_home_paths(str(tc["stdout"])))
            if tc.get("stderr"):
                se = ET.SubElement(tc_el, "system-err")
                se.text = _xml_safe_text(_strip_user_home_paths(str(tc["stderr"])))

    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def generate_json_report(metrics: dict[str, Any]) -> str:
    """Serialize structured run metrics, regression diff, and cases as JSON.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.

    Returns:
        Pretty-printed JSON document string.
    """
    return json.dumps(metrics, indent=2, sort_keys=False) + "\n"


def generate_csv_report(metrics: dict[str, Any]) -> str:
    """Serialize test cases for a run as a flat CSV document.

    Args:
        metrics: Run metrics dictionary returned by ``build_run_metrics``.

    Returns:
        CSV document string with header row.
    """
    run_info = metrics.get("run") or {}
    run_id = metrics.get("run_id")
    buf = io.StringIO()
    fieldnames = [
        "run_id",
        "timestamp",
        "git_commit",
        "suite",
        "name",
        "profile",
        "status",
        "duration_ms",
        "duration_s",
        "artifacts",
        "regression_status",
        "duration_delta_ms",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for tc in metrics.get("test_cases") or []:
        ms = int(tc.get("duration_ms", 0) or 0)
        arts = ";".join(str(a.get("file_path", "")) for a in (tc.get("artifacts") or []))
        delta = tc.get("duration_delta_ms")
        writer.writerow(
            {
                "run_id": run_id if run_id is not None else "",
                "timestamp": run_info.get("timestamp", ""),
                "git_commit": run_info.get("git_commit", ""),
                "suite": tc.get("suite", ""),
                "name": tc.get("name", ""),
                "profile": tc.get("profile", ""),
                "status": tc.get("status", ""),
                "duration_ms": ms,
                "duration_s": f"{ms / 1000.0:.3f}",
                "artifacts": arts,
                "regression_status": tc.get("regression_status", ""),
                "duration_delta_ms": "" if delta is None else str(delta),
            }
        )
    return buf.getvalue()
