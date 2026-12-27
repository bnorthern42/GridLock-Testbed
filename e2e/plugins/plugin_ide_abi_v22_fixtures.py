"""Workspace fixtures, template discovery, log parser, and report formatting
for e2e/plugins/test_gui_plugin_ide_abi_v22.py.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.plugins.plugin_ide_abi_v22_source import (  # noqa: E402, F401
    IDE_HOOK_PAIRS,
    write_ide_abi_v22_probe_source,
)


EXPECTED_IDE_HOOK_KEYS: tuple[str, ...] = (
    "build",
    "refactor",
    "lsp",
    "formatter",
    "file_icon",
    "lang_metadata",
    "diag_parser",
)

EXPECTED_IDE_DESTROY_KEYS: tuple[str, ...] = (
    "build",
    "refactor",
    "formatter",
    "diag_parser",
)


def write_bar_workspace_fixtures(ws_dir: str | Path) -> tuple[Path, Path]:
    """Create disposable `Barfile` manifest and `demo.bar` source file.

    Args:
        ws_dir: Disposable workspace directory.

    Returns:
        Tuple of `(barfile_path, demo_bar_path)`.
    """
    ws = Path(ws_dir)
    ws.mkdir(parents=True, exist_ok=True)
    barfile = ws / "Barfile"
    barfile.write_text("name = bar_e2e_demo\ntarget = demo.bar\n", encoding="utf-8")
    demo_bar = ws / "demo.bar"
    demo_bar.write_text(
        "module bar_demo\n"
        "UNFORMATTED_BAR_LINE\n"
        "let x = 10\n"
        "let y = 20\n",
        encoding="utf-8",
    )
    return barfile, demo_bar


def write_toy_workspace_fixtures(ws_dir: str | Path) -> tuple[Path, Path]:
    """Create disposable `Toyfile` manifest and `hello.toy` for
    `lang_pack_template.c` validation.

    Args:
        ws_dir: Disposable workspace directory.

    Returns:
        Tuple of `(toyfile_path, hello_toy_path)`.
    """
    ws = Path(ws_dir)
    ws.mkdir(parents=True, exist_ok=True)
    toyfile = ws / "Toyfile"
    toyfile.write_text("package = toy_e2e\n", encoding="utf-8")
    hello_toy = ws / "hello.toy"
    hello_toy.write_text(
        "// ToyLang sample   \n"
        "fn toy_compute(x) {   \n"
        '  let msg = "toy_ok";   \n'
        "  return x + 1;   \n"
        "}\n",
        encoding="utf-8",
    )
    return toyfile, hello_toy


def find_lang_pack_template_source(
    gridlock_root: str | Path | None = None,
) -> Path | None:
    """Locate `plugins/examples/lang_pack_template/lang_pack_template.c` under
    the read-only sibling GridLock tree.

    Args:
        gridlock_root: Optional root directory of sibling GridLock checkout.

    Returns:
        Resolved path to `lang_pack_template.c`, or `None` if absent.
    """
    base = Path(gridlock_root).resolve() if gridlock_root is not None else (REPO_ROOT.parent / "Gridlock").resolve()
    cand = base / "plugins" / "examples" / "lang_pack_template" / "lang_pack_template.c"
    return cand.resolve() if cand.is_file() else None


def parse_ide_probe_log(raw_text: str) -> dict[str, Any]:
    """Parse structured markers written by the 7-hook IDE ABI v2.2 probe.

    Args:
        raw_text: UTF-8 text read from the probe log file.

    Returns:
        Dict with `host_abi`, `hooks`, `missing_hooks`, `failed_hooks`,
        `callbacks`, `destroys`, `missing_destroys`, `shutdown`, and `events`.
    """
    hooks: dict[str, dict[str, str]] = {}
    callbacks: dict[str, int] = {}
    destroys: set[str] = set()
    events: list[str] = []
    host_abi: str | None = None
    shutdown = False

    for raw_line in str(raw_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        events.append(line)
        parts = line.split("|")
        tag = parts[0]
        kv: dict[str, str] = {}
        for tok in parts[2:] if tag in ("HOOK", "CALLBACK", "DESTROY") else parts[1:]:
            if "=" in tok:
                k, v = tok.split("=", 1)
                kv[k.strip()] = v.strip()
        if tag == "INIT":
            host_abi = kv.get("host_abi")
        elif tag == "HOOK" and len(parts) >= 2:
            hooks[parts[1].strip()] = kv
        elif tag == "CALLBACK" and len(parts) >= 2:
            name = parts[1].strip()
            callbacks[name] = callbacks.get(name, 0) + 1
        elif tag == "DESTROY" and len(parts) >= 2 and kv.get("ok") == "1":
            destroys.add(parts[1].strip())
        elif tag == "SHUTDOWN" and kv.get("ok") == "1":
            shutdown = True

    missing_hooks = [k for k in EXPECTED_IDE_HOOK_KEYS if k not in hooks]
    failed_hooks = [
        k
        for k in EXPECTED_IDE_HOOK_KEYS
        if k in hooks
        and (hooks[k].get("rc") != "0" or hooks[k].get("handle") in (None, "", "0"))
    ]
    missing_destroys = [k for k in EXPECTED_IDE_DESTROY_KEYS if k not in destroys]

    return {
        "host_abi": host_abi,
        "hooks": hooks,
        "missing_hooks": missing_hooks,
        "failed_hooks": failed_hooks,
        "callbacks": callbacks,
        "destroys": sorted(destroys),
        "missing_destroys": missing_destroys,
        "shutdown": shutdown,
        "events": events,
    }


def format_ide_abi_v22_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Format a compact ASCII summary table for IDE ABI v2.2 E2E results.

    Args:
        rows: Sequence of row dicts containing `check`, `details`, `status`.

    Returns:
        Multi-line aligned summary table string.
    """
    headers = ("check", "details", "status")
    widths = [len(h) for h in headers]
    norm_rows: list[tuple[str, str, str]] = []
    for r in rows:
        vals = (
            str(r.get("check", "")),
            str(r.get("details", "")),
            str(r.get("status", "")),
        )
        norm_rows.append(vals)
        for i, v in enumerate(vals):
            widths[i] = max(widths[i], len(v))
    sep = "-+-".join("-" * w for w in widths)
    out = [" | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)), sep]
    for vals in norm_rows:
        out.append(" | ".join(vals[i].ljust(widths[i]) for i in range(3)))
    return "\n".join(out)
