"""Shared offline-testable helpers for a11y, Wayland, CLI, and packaged smoke tests."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from e2e.common.pyatspi_harness import find_all, get_state_names
from e2e.pyatspi_smoke import _safe_node_name, _safe_node_role


INTERACTIVE_A11Y_ROLES: frozenset[str] = frozenset(
    {
        "button",
        "push button",
        "toggle button",
        "push button menu",
        "check box",
        "radio button",
        "combo box",
        "text",
        "spin button",
        "slider",
        "menu item",
        "page tab",
    }
)

VERSION_LINE_RE = re.compile(r"\b\d+\.\d+(?:\.\d+)?\b")

DEFAULT_MAX_UNNAMED_NODES = 10

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

PACKAGED_ARTIFACT_ENV_VARS: tuple[str, ...] = (
    "GRIDLOCK_APPIMAGE",
    "GRIDLOCK_DEB_BIN",
    "GRIDLOCK_NIX_BIN",
)


def audit_unnamed_interactive_nodes(
    nodes: Sequence[Mapping[str, Any]],
    *,
    max_unnamed: int = DEFAULT_MAX_UNNAMED_NODES,
) -> dict[str, Any]:
    """Count interactive AT-SPI2 nodes lacking both name and accessible label and
    enforce ceiling.

    Args:
        nodes: Collected node dictionaries containing ``role``, ``name``, and
            ``accessible`` fields.
        max_unnamed: Maximum permitted unnamed interactive nodes.

    Returns:
        Audit summary dictionary with ``total_interactive``, ``unnamed_count``,
        ``max_unnamed``, ``unnamed_samples``, and ``ok``.
    """
    total_interactive = 0
    unnamed_samples: list[dict[str, Any]] = []
    for idx, node in enumerate(nodes):
        role = str(node.get("role", "")).strip().lower()
        if role not in INTERACTIVE_A11Y_ROLES:
            continue
        total_interactive += 1
        name = str(node.get("name", "") or "").strip()
        accessible = str(
            node.get("accessible", node.get("accessible_name", node.get("description", ""))) or ""
        ).strip()
        if not name and not accessible:
            unnamed_samples.append({"index": idx, "role": role})

    unnamed_count = len(unnamed_samples)
    return {
        "total_interactive": total_interactive,
        "unnamed_count": unnamed_count,
        "max_unnamed": int(max_unnamed),
        "unnamed_samples": unnamed_samples[:25],
        "ok": unnamed_count <= int(max_unnamed),
    }


def check_cli_matrix_result(
    flag: str,
    returncode: int,
    stdout: str,
    stderr: str,
) -> dict[str, Any]:
    """Validate CLI contract for ``--help``, ``--version``, and unknown flags.

    Args:
        flag: CLI flag tested.
        returncode: Subprocess exit status.
        stdout: Captured standard output.
        stderr: Captured standard error.

    Returns:
        Dictionary with ``flag``, ``ok``, and diagnostic ``reason``.
    """
    f = str(flag or "").strip()
    out = str(stdout or "")
    err = str(stderr or "")
    combined = out + "\n" + err

    if f in ("--help", "-h"):
        ok = returncode == 0 and ("usage:" in combined.lower() or "options:" in combined.lower())
        reason = "OK" if ok else f"Expected rc=0 and Usage/Options for {f}, got rc={returncode}"
        return {"flag": f, "ok": ok, "reason": reason}

    if f in ("--version", "-v"):
        ok = returncode == 0 and "gridlock" in combined.lower() and bool(VERSION_LINE_RE.search(combined))
        reason = "OK" if ok else f"Expected rc=0 and GridLock version for {f}, got rc={returncode} out={out!r}"
        return {"flag": f, "ok": ok, "reason": reason}

    ok = returncode != 0 and bool(err.strip())
    reason = "OK" if ok else f"Expected non-zero rc and stderr message for unknown flag {f}, got rc={returncode} err={err!r}"
    return {"flag": f, "ok": ok, "reason": reason}


def verify_png_magic(png_path: str | Path) -> tuple[bool, str]:
    """Verify ``png_path`` exists, is non-empty, and starts with valid PNG magic bytes.

    Args:
        png_path: Path to the PNG file to inspect.

    Returns:
        Tuple ``(ok, reason)`` describing validation status.
    """
    p = Path(png_path)
    if not p.is_file() or p.stat().st_size <= len(PNG_MAGIC):
        return False, f"PNG file missing or too small: {p}"
    header = p.read_bytes()[: len(PNG_MAGIC)]
    if header != PNG_MAGIC:
        return False, f"PNG file has invalid header magic: {header!r}"
    return True, ""


def verify_perf_log_csv(csv_path: str | Path) -> tuple[bool, str]:
    """Verify ``--perf-log`` CSV file exists and contains the telemetry header.

    Args:
        csv_path: Path to the generated CSV telemetry file.

    Returns:
        Tuple ``(ok, reason)`` describing validation status.
    """
    p = Path(csv_path)
    if not p.is_file() or p.stat().st_size == 0:
        return False, f"Perf log CSV missing or empty: {p}"
    first_line = p.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip().lower()
    for col in ("timestamp_ms", "frame_ms", "paint_ms"):
        if col not in first_line:
            return False, f"Perf log CSV missing column '{col}' in header: {first_line!r}"
    return True, ""


def binary_has_host_lua(
    binary_path: str | Path,
    *,
    ldd_output: str | None = None,
) -> bool:
    """Return True when ``binary_path`` links host ``libluajit`` or ``liblua``.

    Args:
        binary_path: Path to the GridLock executable.
        ldd_output: Optional pre-captured ``ldd`` stdout for offline testing.

    Returns:
        True if host Lua is linked cleanly, False otherwise.
    """
    out = ldd_output
    if out is None:
        import shutil as _shutil

        ldd_bin = _shutil.which("ldd")
        bin_p = Path(binary_path)
        if not ldd_bin or not bin_p.is_file():
            return False
        proc = subprocess.run(
            [ldd_bin, str(bin_p)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=10,
            check=False,
        )
        out = proc.stdout or ""
    for line in out.splitlines():
        low = line.lower()
        if "not found" in low:
            continue
        if re.search(r"libluajit[^/\s]*\.so|liblua[^/\s]*\.so", low):
            return True
    return False


def check_verify_plugin_rejection(
    returncode: int,
    stdout: str,
    stderr: str,
) -> dict[str, Any]:
    """Validate clean non-zero rejection (no crash) for ``--verify-plugin``.

    Args:
        returncode: Process exit code (must be ``> 0``; negative indicates signal crash).
        stdout: Captured stdout text.
        stderr: Captured stderr text.

    Returns:
        Dictionary with ``ok`` and ``reason``.
    """
    combined = ((stdout or "") + "\n" + (stderr or "")).strip()
    if returncode <= 0:
        return {
            "ok": False,
            "reason": f"Expected clean positive non-zero exit code for invalid plugin, got rc={returncode}",
        }
    if not combined:
        return {
            "ok": False,
            "reason": f"Expected diagnostic output on --verify-plugin failure (rc={returncode}), got empty output",
        }
    return {"ok": True, "reason": "OK"}


def resolve_packaged_artifact_env(
    env_var: str,
    *,
    env: Mapping[str, str] | None = None,
) -> tuple[Path | None, str]:
    """Resolve a packaged GridLock executable from ``env_var``.

    Args:
        env_var: Environment variable name (e.g. ``GRIDLOCK_APPIMAGE``).
        env: Optional environment mapping (defaults to ``os.environ``).

    Returns:
        Tuple ``(resolved_path, skip_reason)``. ``skip_reason`` is empty when
        the artifact exists on disk.
    """
    source = env if env is not None else os.environ
    raw = str(source.get(env_var, "")).strip()
    if not raw:
        return None, f"{env_var} is unset; skipping packaged artifact smoke"
    candidate = Path(raw).expanduser().resolve()
    if not candidate.is_file():
        return None, f"{env_var} points to missing file: {candidate}"
    return candidate, ""


def run_packaged_artifact_smoke(
    pkg_path: Path,
    env_var: str,
) -> list[dict[str, Any]]:
    """Run ``--version``, ``--headless --snapshot``, and ``--verify-plugin`` smoke
    checks on ``pkg_path`` inside an isolated temporary directory.

    Args:
        pkg_path: Path to the packaged GridLock binary (AppImage, deb, or Nix).
        env_var: Source environment variable label for reporting.

    Returns:
        List of structured report row dictionaries.

    Raises:
        AssertionError: If any of the 3 packaged smoke checks fails.
    """
    rows: list[dict[str, Any]] = []

    # 1. --version
    ver_proc = subprocess.run(
        [str(pkg_path), "--version"],
        capture_output=True,
        text=True,
        shell=False,
        timeout=20,
        check=False,
    )
    ver_res = check_cli_matrix_result("--version", ver_proc.returncode, ver_proc.stdout, ver_proc.stderr)
    if not ver_res["ok"]:
        raise AssertionError(f"{env_var} --version failed: {ver_res['reason']}")
    rows.append(
        {
            "check": f"{env_var}:version",
            "details": f"rc=0 ({ver_proc.stdout.strip()[:60]})",
            "status": "PASS",
        }
    )

    with tempfile.TemporaryDirectory(prefix="gl_pkg_smoke_") as td:
        root = Path(td).resolve()
        ws = root / "ws"
        cfg = root / "cfg"
        ws.mkdir(parents=True, exist_ok=True)
        cfg.mkdir(parents=True, exist_ok=True)
        (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

        # 2. --headless --snapshot <tmp.png>
        snap_png = root / "packaged_snapshot.png"
        snap_proc = subprocess.run(
            [
                str(pkg_path),
                str(ws),
                "--config-dir",
                str(cfg),
                "--no-init-lua",
                "--headless",
                "--snapshot",
                str(snap_png),
            ],
            capture_output=True,
            text=True,
            shell=False,
            timeout=25,
            check=False,
        )
        if snap_proc.returncode != 0:
            raise AssertionError(
                f"{env_var} --headless --snapshot failed (rc={snap_proc.returncode}): "
                f"{snap_proc.stderr or snap_proc.stdout}"
            )
        png_ok, png_reason = verify_png_magic(snap_png)
        if not png_ok:
            raise AssertionError(f"{env_var} snapshot invalid PNG: {png_reason}")
        rows.append(
            {
                "check": f"{env_var}:headless_snapshot",
                "details": f"rc=0 valid PNG ({snap_png.stat().st_size} bytes)",
                "status": "PASS",
            }
        )

        # 3. --verify-plugin clean rejection on invalid plugin path (no crash)
        missing_so = root / "nonexistent_packaged_probe.so"
        vp_proc = subprocess.run(
            [
                str(pkg_path),
                "--config-dir",
                str(cfg),
                "--verify-plugin",
                str(missing_so),
            ],
            capture_output=True,
            text=True,
            shell=False,
            timeout=15,
            check=False,
        )
        vp_res = check_verify_plugin_rejection(vp_proc.returncode, vp_proc.stdout, vp_proc.stderr)
        if not vp_res["ok"]:
            raise AssertionError(f"{env_var} --verify-plugin check failed: {vp_res['reason']}")
        rows.append(
            {
                "check": f"{env_var}:verify_plugin",
                "details": f"clean non-zero rc={vp_proc.returncode} on missing plugin probe",
                "status": "PASS",
            }
        )

    return rows


def format_a11y_cli_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact ASCII summary table for a11y, Wayland, and CLI checks."""
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _is_showing(node: Any) -> bool:
    st = get_state_names(node)
    return "visible" in st and "showing" in st


def _collect_interactive_node_dicts(
    root: Any,
    *,
    max_depth: int = 8,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for node in find_all(root, max_depth=max_depth):
        role = _safe_node_role(node).strip().lower()
        if role not in INTERACTIVE_A11Y_ROLES:
            continue
        if not _is_showing(node):
            continue
        desc = ""
        try:
            desc = str(getattr(node, "description", "") or "").strip()
        except Exception:  # AT-SPI node may lack description property.
            desc = ""
        out.append({"role": role, "name": _safe_node_name(node).strip(), "accessible": desc})
    return out


def _read_focused_node_signature(root: Any, *, max_depth: int = 8) -> str:
    for node in find_all(root, max_depth=max_depth):
        if "focused" in get_state_names(node):
            return f"{_safe_node_role(node)}:{_safe_node_name(node)}"
    return ""
