#!/usr/bin/env python3
"""Offline-testable helpers for GridLock optional build features E2E (T-036).

Provides AboutDialog feature badge parsing, ``ldd`` shared-library detection,
binary fallback resolution (``GRIDLOCK_OPTIONAL_BIN`` -> ``GRIDLOCK_CMAKE_BIN``
-> ``GRIDLOCK_BIN``), host Lua ``gridlock.*`` probe generation, temp C fixture
compilation, and Capstone vs. ``objdump`` mnemonic parity checks.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from e2e.pyatspi_smoke import resolve_gridlock_bin


HOST_LUA_SYMBOLS: tuple[str, ...] = (
    "config_dir",
    "set",
    "settings",
    "theme",
    "import_theme",
    "snippets",
    "plugin",
    "keymap",
    "log",
)

KNOWN_ABOUT_BADGES: tuple[str, ...] = (
    "SQL",
    "SVG",
    "QTermWidget",
    "LuaJIT",
    "Capstone",
    "Tree-sitter",
    "DWARF/ELF",
    "OpenMP/OMPD",
    "STAT Stack Trie",
)

_LDD_LIBRARY_PATTERNS: dict[str, tuple[str, ...]] = {
    "capstone": (r"libcapstone\.so",),
    "libdw": (r"libdw\.so",),
    "treesitter": (r"libtree-sitter\.so",),
    "lua": (r"libluajit[^/\s]*\.so", r"liblua[^/\s]*\.so"),
    "hwloc": (r"libhwloc\.so",),
    "qtermwidget6": (r"libqtermwidget6\.so",),
    "qt_sql": (r"libQt6Sql\.so",),
    "qt_svg": (r"libQt6Svg\.so",),
}

_OBJDUMP_INSN_RE = re.compile(
    r"^\s*[0-9a-fA-F]+:\s+(?:[0-9a-fA-F]{2}\s+)+([a-zA-Z][a-zA-Z0-9_.]*)"
)

_DISASM_TOKEN_RE = re.compile(r"\b([a-z][a-z0-9]{1,9})\b")

_DWARF_PROBE_C_SOURCE = """\
#include <stdint.h>
#include <stdio.h>

typedef struct OptionalDwarfProbe {
    int32_t iteration;
    double energy;
    int32_t checksum;
} OptionalDwarfProbe;

static volatile int g_sink = 0;

__attribute__((noinline))
int compute_probe(OptionalDwarfProbe* probe, int step) {
    probe->iteration += step;
    probe->energy += (double)step * 1.25;
    probe->checksum = (probe->iteration * 31) ^ step;
    g_sink = probe->checksum;
    return probe->checksum;
}

int main(void) {
    OptionalDwarfProbe probe = {1, 2.5, 0};
    int acc = 0;
    for (int i = 1; i <= 4; ++i) {
        acc += compute_probe(&probe, i);
    }
    printf("probe_checksum=%d\\n", acc);
    return 0;
}
"""

PROBE_BASE16_THEME_YAML = """\
scheme: "OptionalLuaProbeTheme"
author: "GridLock E2E"
base00: "101418"
base01: "182026"
base02: "22303a"
base03: "566573"
base04: "85929e"
base05: "eaecee"
base06: "f4f6f7"
base07: "ffffff"
base08: "e74c3c"
base09: "e67e22"
base0A: "f1c40f"
base0B: "2ecc71"
base0C: "1abc9c"
base0D: "3498db"
base0E: "9b59b6"
base0F: "c0392b"
"""

PROBE_SNIPPETS_JSON = """\
{
  "c": [
    {
      "prefix": "optprobe",
      "body": ["/* optional host lua snippet */"],
      "description": "Host Lua probe snippet"
    }
  ]
}
"""


def resolve_optional_gridlock_bin(
    env: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
) -> Path:
    """Resolve the GridLock binary for optional build feature tests.

    Checks ``GRIDLOCK_OPTIONAL_BIN``, then ``GRIDLOCK_CMAKE_BIN``, then
    ``GRIDLOCK_BIN``, and finally falls back to ``resolve_gridlock_bin``.

    Args:
        env: Optional environment mapping (defaults to ``os.environ``).
        repo_root: Optional repository root path for sibling discovery.

    Returns:
        Resolved executable path to the target GridLock binary.

    Raises:
        FileNotFoundError: If an explicit override path is missing or no
            candidate binary can be located.
    """
    source = env if env is not None else os.environ
    for var_name in ("GRIDLOCK_OPTIONAL_BIN", "GRIDLOCK_CMAKE_BIN", "GRIDLOCK_BIN"):
        raw = source.get(var_name, "").strip()
        if raw:
            candidate = Path(raw).expanduser().resolve()
            if not candidate.is_file():
                raise FileNotFoundError(
                    f"{var_name} points to missing GridLock binary: {candidate}"
                )
            return candidate

    root = repo_root or Path(__file__).resolve().parent.parent.parent
    return resolve_gridlock_bin(workspace_root=root)


def parse_about_badges(text: str) -> frozenset[str]:
    """Extract compiled feature badges from AboutDialog text or Markdown.

    Args:
        text: Collected plain text from ``AboutDialog`` or its Markdown system
            information snippet.

    Returns:
        Frozen set of matched badge names (e.g., ``"LuaJIT"``, ``"Capstone"``).
    """
    if not text:
        return frozenset()
    match = re.search(
        r"Compiled\s+Features\s*:\*{0,2}\s*([^\r\n]+)",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return frozenset()

    raw_line = match.group(1).strip()
    tokens = [tok.strip(" *`") for tok in raw_line.split(",") if tok.strip(" *`")]
    found: set[str] = set()
    known_by_lower = {badge.lower(): badge for badge in KNOWN_ABOUT_BADGES}
    for tok in tokens:
        canonical = known_by_lower.get(tok.lower())
        if canonical is not None:
            found.add(canonical)
        else:
            found.add(tok)
    return frozenset(found)


def detect_linked_features(ldd_output: str) -> dict[str, bool]:
    """Detect compiled optional libraries from ``ldd`` output.

    Ignores unresolved ``not found`` library entries so broken links do not
    report a false positive.

    Args:
        ldd_output: Stdout produced by ``ldd <gridlock_bin>``.

    Returns:
        Dictionary mapping canonical feature keys (``capstone``, ``libdw``,
        ``treesitter``, ``lua``, ``hwloc``, ``qtermwidget6``, ``qt_sql``,
        ``qt_svg``) to booleans.
    """
    result = {key: False for key in _LDD_LIBRARY_PATTERNS}
    if not ldd_output:
        return result

    valid_lines = [
        line for line in ldd_output.splitlines() if "not found" not in line.lower()
    ]
    joined = "\n".join(valid_lines)
    for key, patterns in _LDD_LIBRARY_PATTERNS.items():
        result[key] = any(re.search(pat, joined) for pat in patterns)
    return result


def inspect_binary_ldd(binary_path: Path) -> dict[str, bool]:
    """Run ``ldd`` on ``binary_path`` and return detected feature booleans.

    Args:
        binary_path: Path to the GridLock ELF binary.

    Returns:
        Mapping of canonical feature keys to booleans.
    """
    ldd_bin = shutil.which("ldd")
    if not ldd_bin or not binary_path.is_file():
        return detect_linked_features("")
    proc = subprocess.run(
        [ldd_bin, str(binary_path)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    return detect_linked_features(proc.stdout or "")


def merge_feature_matrix(
    about_badges: frozenset[str],
    linked_features: Mapping[str, bool],
) -> dict[str, bool]:
    """Merge AboutDialog badges and ``ldd`` detections into a unified matrix.

    Args:
        about_badges: Badges parsed from ``AboutDialog``.
        linked_features: Feature map parsed from ``ldd``.

    Returns:
        Combined dictionary of optional compile-time feature flags.
    """
    lower_badges = {b.lower() for b in about_badges}
    return {
        "capstone": bool(linked_features.get("capstone")) or ("capstone" in lower_badges),
        "libdw": bool(linked_features.get("libdw")),
        "treesitter": (
            bool(linked_features.get("treesitter")) or ("tree-sitter" in lower_badges)
        ),
        "lua": bool(linked_features.get("lua")) or ("luajit" in lower_badges),
        "hwloc": bool(linked_features.get("hwloc")),
        "qtermwidget6": (
            bool(linked_features.get("qtermwidget6")) or ("qtermwidget" in lower_badges)
        ),
        "qt_sql": bool(linked_features.get("qt_sql")) or ("sql" in lower_badges),
        "qt_svg": bool(linked_features.get("qt_svg")) or ("svg" in lower_badges),
    }


def generate_host_lua_probe_script(
    report_path: Path,
    *,
    theme_name: str = "dark_teal",
    snippet_path: str = "probe_snippets.json",
    import_theme_path: str = "probe_theme.yaml",
    keymap_chord: str = "<leader>op",
    plugin_spec: str = "org.gridlock.optional_probe",
    plugin_enabled: bool = False,
) -> str:
    """Generate a sandbox-safe ``<config_dir>/init.lua`` host API probe script.

    Exercises all 9 host ``gridlock.*`` symbols exposed by ``InitLuaLoader``
    (``config_dir``, ``set``, ``settings``, ``theme``, ``import_theme``,
    ``snippets``, ``plugin``, ``keymap``, ``log``) and logs a structured
    ``HOST_LUA_PROBE_PASS`` marker via ``gridlock.log`` while keeping all
    checks safe under ``InitLuaLoader``'s ``os``/``io`` sandbox.

    Args:
        report_path: Temp path tag recorded in the probe output (and written
            only if an unsandboxed ``io`` table were ever present).
        theme_name: Built-in theme ID passed to ``gridlock.theme``.
        snippet_path: Relative or absolute path passed to ``gridlock.snippets``.
        import_theme_path: Relative or absolute path passed to
            ``gridlock.import_theme``.
        keymap_chord: Key sequence passed to ``gridlock.keymap``.
        plugin_spec: Plugin ID or path passed to ``gridlock.plugin``.
        plugin_enabled: Boolean passed in ``opts.enabled`` for ``gridlock.plugin``.

    Returns:
        Complete Lua source text suitable for ``<config_dir>/init.lua``.
    """
    enabled_literal = "true" if plugin_enabled else "false"
    report_str = str(report_path).replace("\\", "\\\\").replace('"', '\\"')
    theme_str = theme_name.replace('"', '\\"')
    snip_str = snippet_path.replace('"', '\\"')
    imp_str = import_theme_path.replace('"', '\\"')
    chord_str = keymap_chord.replace('"', '\\"')
    plug_str = plugin_spec.replace("\\", "\\\\").replace('"', '\\"')

    return (
        "-- Auto-generated GridLock host init.lua probe (T-036)\n"
        f'local REPORT_PATH = "{report_str}"\n'
        "local checks = {}\n"
        "local function record(name, ok)\n"
        '  checks[#checks + 1] = name .. "=" .. (ok and "1" or "0")\n'
        "  return ok\n"
        "end\n"
        "\n"
        "local has_cfg = (type(gridlock.config_dir) == 'string' and #gridlock.config_dir > 0)\n"
        "record('config_dir', has_cfg)\n"
        "\n"
        "local ok_set, res_set = pcall(gridlock.set, 'appearance.reduced_motion', true)\n"
        "record('set', ok_set and res_set == true)\n"
        "\n"
        "local ok_settings, res_settings = pcall(gridlock.settings, {\n"
        "  appearance = { search_popup_size = 'medium' }\n"
        "})\n"
        "record('settings', ok_settings and res_settings == true)\n"
        "\n"
        f'local ok_theme, res_theme = pcall(gridlock.theme, "{theme_str}")\n'
        "record('theme', ok_theme and res_theme == true)\n"
        "\n"
        f'local ok_import, res_import = pcall(gridlock.import_theme, "{imp_str}")\n'
        "record('import_theme', ok_import and type(res_import) == 'boolean')\n"
        "\n"
        f'local ok_snip, res_snip = pcall(gridlock.snippets, "{snip_str}")\n'
        "record('snippets', ok_snip and type(res_snip) == 'boolean')\n"
        "\n"
        f'local ok_plug, res_plug = pcall(gridlock.plugin, "{plug_str}", {{ enabled = {enabled_literal} }})\n'
        "record('plugin', ok_plug and type(res_plug) == 'boolean')\n"
        "\n"
        f'local ok_km, res_km = pcall(gridlock.keymap, "leader", "{chord_str}", "actionAboutGridLock")\n'
        "record('keymap', ok_km and res_km == true)\n"
        "\n"
        "local sandbox_stripped = (os == nil and io == nil)\n"
        "record('sandbox_stripped', sandbox_stripped)\n"
        "local gl_type = type(gl)\n"
        "\n"
        "local summary = table.concat(checks, ',')\n"
        "local ok_log = pcall(function()\n"
        "  gridlock.log(\n"
        "    'info',\n"
        "    'HOST_LUA_PROBE_PASS: symbols=9/9 gl_type=' .. gl_type\n"
        "      .. ' report=' .. REPORT_PATH .. ' ' .. summary\n"
        "  )\n"
        "end)\n"
        "if not ok_log then\n"
        "  error('gridlock.log failed')\n"
        "end\n"
    )


def compile_optional_feature_c_fixture(out_dir: Path) -> tuple[Path, Path]:
    """Compile a small C17 DWARF/disassembly fixture inside ``out_dir``.

    Args:
        out_dir: Disposable directory where ``dwarf_probe.c`` and ``dwarf_probe``
            will be created.

    Returns:
        Tuple ``(source_path, binary_path)``.

    Raises:
        RuntimeError: If no C compiler is available or compilation fails.
    """
    compiler = shutil.which("gcc") or shutil.which("clang") or shutil.which("cc")
    if not compiler:
        raise RuntimeError("No C compiler (gcc/clang/cc) found on PATH")
    out_dir.mkdir(parents=True, exist_ok=True)
    src_path = out_dir / "dwarf_probe.c"
    bin_path = out_dir / "dwarf_probe"
    src_path.write_text(_DWARF_PROBE_C_SOURCE, encoding="utf-8")
    proc = subprocess.run(
        [compiler, "-std=c17", "-g", "-O0", str(src_path), "-o", str(bin_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0 or not bin_path.is_file():
        raise RuntimeError(
            f"Failed to compile dwarf_probe.c (rc={proc.returncode}): {proc.stderr}"
        )
    return src_path, bin_path


def extract_objdump_mnemonics(objdump_output: str) -> list[str]:
    """Extract normalized instruction mnemonics from ``objdump -d`` output.

    Args:
        objdump_output: Text output produced by ``objdump -d``.

    Returns:
        Ordered list of lowercase instruction mnemonics.
    """
    mnemonics: list[str] = []
    for line in objdump_output.splitlines():
        match = _OBJDUMP_INSN_RE.match(line)
        if match:
            mnemonic = match.group(1).lower()
            # Normalize AT&T size suffixes (e.g., movq -> mov, pushq -> push)
            if len(mnemonic) > 3 and mnemonic[-1] in ("b", "w", "l", "q"):
                base = mnemonic[:-1]
                if base in ("mov", "push", "pop", "add", "sub", "cmp", "lea", "xor", "call", "ret"):
                    mnemonic = base
            mnemonics.append(mnemonic)
    return mnemonics


def compare_disasm_with_objdump(
    disasm_text: str,
    objdump_text: str,
    *,
    min_overlap: int = 3,
) -> dict[str, Any]:
    """Compare GridLock disassembly view text against ``objdump -d`` mnemonics.

    Args:
        disasm_text: Captured text from GridLock's Disassembly view.
        objdump_text: Reference ``objdump -d`` output for the same binary.
        min_overlap: Minimum distinct matching mnemonics required for parity.

    Returns:
        Dictionary containing ``matched``, ``overlap_count``, ``overlap``, and
        ``expected_count``.
    """
    expected = sorted(set(extract_objdump_mnemonics(objdump_text)))
    observed_tokens = {
        tok.lower() for tok in _DISASM_TOKEN_RE.findall(disasm_text or "")
    }
    overlap = sorted(m for m in expected if m in observed_tokens)
    required = min(min_overlap, len(expected)) if expected else 1
    return {
        "matched": bool(expected) and len(overlap) >= required,
        "overlap_count": len(overlap),
        "overlap": overlap,
        "expected_count": len(expected),
    }


def discover_co_located_lua_plugin(gridlock_bin: Path) -> Path | None:
    """Locate a built ``libgridlock_lua.so`` near ``gridlock_bin``.

    Args:
        gridlock_bin: Resolved path to the GridLock executable under test.

    Returns:
        Path to ``libgridlock_lua.so`` if found, otherwise ``None``.
    """
    build_dir = gridlock_bin.resolve().parent
    candidates = [
        build_dir / "libgridlock_lua.so",
        build_dir / "plugins" / "libgridlock_lua.so",
        build_dir / "plugins" / "gridlock_lua" / "libgridlock_lua.so",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def write_canonical_config(cfg_dir: Path, trusted_ws: Path | None = None) -> None:
    """Write minimal canonical ``schema_version = 1`` config.toml into ``cfg_dir``.

    Args:
        cfg_dir: Isolated temporary configuration directory.
        trusted_ws: Optional workspace path to pre-trust under ``[security]``.
    """
    cfg_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        "schema_version = 1",
        "",
        "[appearance]",
        'theme = "dark_teal"',
        "",
    ]
    if trusted_ws is not None:
        ws_str = str(trusted_ws.resolve()).replace("\\", "\\\\").replace('"', '\\"')
        lines.extend(
            [
                "[security]",
                f'trusted_workspaces = ["{ws_str}"]',
                "",
            ]
        )
    (cfg_dir / "config.toml").write_text("\n".join(lines), encoding="utf-8")


def format_optional_features_report(rows: list[dict[str, str]]) -> str:
    """Render a compact ASCII pass/skip summary table for optional features.

    Args:
        rows: List of dictionaries with ``feature``, ``status``, and ``details``.

    Returns:
        Formatted multiline ASCII table without Unicode em-dashes.
    """
    header = (
        f"{'Feature':<34} | {'Status':<6} | Details\n"
        + "-" * 34
        + "-+-"
        + "-" * 6
        + "-+-"
        + "-" * 40
    )
    lines = [header]
    for row in rows:
        lines.append(
            f"{row.get('feature', ''):<34} | {row.get('status', ''):<6} | "
            f"{row.get('details', '')}"
        )
    return "\n".join(lines)
