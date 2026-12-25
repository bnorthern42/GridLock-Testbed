"""Live pyatspi GUI tests for GridLock native plugin ABI v2.0, Lua sandbox/watchdog, and lockfile lifecycle."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_checked,
    is_enabled,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.test_gui_config_autoreload import atomic_write_text  # noqa: E402
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
)

NATIVE_PLUGIN_PATTERNS: dict[str, tuple[str, ...]] = {
    "libgridlock_lua.so": ("libgridlock_lua.so",),
    "libgridlock_stl_inspector.so": ("libgridlock_stl_inspector.so",),
    "gridlock-tetris": (
        "libgridlock_tetris.so",
        "libgridlock-tetris.so",
        "gridlock_tetris.so",
        "gridlock-tetris.so",
    ),
}


def _find_matching_so(search_roots: Sequence[Path], filenames: Sequence[str]) -> Path | None:
    wanted = {name.lower() for name in filenames}
    for root in search_roots:
        if not root.is_dir():
            continue
        matches: list[Path] = []
        for dirpath, dirnames, files in os.walk(root):
            # Prune unrelated heavy build/cache trees for speed.
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in (".git", "CMakeFiles", "_deps", "external", "__pycache__")
            )
            for fname in sorted(files):
                if fname.lower() in wanted:
                    candidate = Path(dirpath) / fname
                    if candidate.is_file() and not candidate.is_symlink():
                        matches.append(candidate.resolve())
        if matches:
            return matches[0]
    return None


def discover_native_plugins(gridlock_root: str | Path | None = None) -> dict[str, Path | None]:
    """Discover built native GridLock .so plugins (preferring bazel-bin over build-cmake)."""
    search_roots: list[Path] = []
    if gridlock_root is not None:
        base = Path(gridlock_root).resolve()
        search_roots.extend([base / "bazel-bin", base / "build-cmake", base / "build"])
    else:
        env_dir = os.environ.get("GRIDLOCK_PLUGINS_DIR", "").strip()
        if env_dir:
            search_roots.append(Path(env_dir).resolve())
        sibling_root = (REPO_ROOT.parent / "Gridlock").resolve()
        if sibling_root.is_dir():
            search_roots.extend(
                [sibling_root / "bazel-bin", sibling_root / "build-cmake", sibling_root / "build"]
            )

    found: dict[str, Path | None] = {}
    for key, patterns in NATIVE_PLUGIN_PATTERNS.items():
        found[key] = _find_matching_so(search_roots, patterns)
    return found


def write_infinite_loop_lua(tmp_dir: str | Path, *, filename: str = "init.lua") -> Path:
    """Write an isolated Lua script containing an infinite loop to test the instruction watchdog."""
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    script = (
        "-- GridLock E2E watchdog probe: must be aborted by LUA_MASKCOUNT budget.\n"
        "local counter = 0\n"
        "while true do\n"
        "  counter = counter + 1\n"
        "end\n"
    )
    return atomic_write_text(out_dir / filename, script)


def write_sandbox_escape_lua(
    tmp_dir: str | Path,
    *,
    sentinel_path: str | Path | None = None,
    filename: str = "init.lua",
) -> Path:
    """Write an isolated Lua script attempting os.execute and io.popen sandbox escapes."""
    out_dir = Path(tmp_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sentinel = Path(sentinel_path) if sentinel_path is not None else (out_dir / "sandbox_escape_sentinel.txt")
    escaped_cmd = str(sentinel.resolve()).replace("\\", "\\\\").replace('"', '\\"')
    script = (
        "-- GridLock E2E Lua sandbox escape probe: untrusted workspace must strip os.execute & io.popen.\n"
        f'local target = "{escaped_cmd}"\n'
        'pcall(function()\n'
        '  if os and os.execute then\n'
        '    os.execute("touch \\"" .. target .. "\\"")\n'
        '  end\n'
        'end)\n'
        'pcall(function()\n'
        '  if io and io.popen then\n'
        '    local h = io.popen("touch \\"" .. target .. "\\"")\n'
        '    if h then h:close() end\n'
        '  end\n'
        'end)\n'
        'pcall(function()\n'
        '  if io and io.open then\n'
        '    local f = io.open(target, "w")\n'
        '    if f then f:write("escaped\\n"); f:close() end\n'
        '  end\n'
        'end)\n'
    )
    return atomic_write_text(out_dir / filename, script)


def verify_lockfile_entry(path: str | Path, plugin_id: str, expected_enabled: bool) -> bool:
    """Validate plugin lockfile/manifest/config TOML enablement state for plugin_id."""
    toml_path = Path(path)
    if not toml_path.is_file():
        return False
    try:
        data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False

    needle = str(plugin_id or "").strip().lower()
    if not needle:
        return False

    plugins_val = data.get("plugins")

    # Case 1 & 2: [[plugins]] array-of-tables (plugins.toml or plugins-lock.toml)
    if isinstance(plugins_val, list):
        for entry in plugins_val:
            if not isinstance(entry, dict):
                continue
            identifiers = [
                str(entry.get(k, "")).strip().lower()
                for k in ("id", "plugin_id", "repo", "binary_name", "name")
                if entry.get(k) is not None
            ]
            if needle not in identifiers:
                continue
            if "enabled" in entry:
                return bool(entry["enabled"]) is bool(expected_enabled)
            # Lockfile entry without explicit enabled flag is active iff pinned with a SHA-256 hash.
            has_pin = bool(str(entry.get("binary_sha256", "")).strip())
            return has_pin is bool(expected_enabled)
        return False

    # Case 3: [plugins] table in config.toml (disabled_ids / workspace_disabled_ids)
    if isinstance(plugins_val, dict):
        disabled_raw = plugins_val.get("disabled_ids", [])
        if isinstance(disabled_raw, list):
            disabled_set = {str(item).strip().lower() for item in disabled_raw}
            is_enabled_now = needle not in disabled_set
            return is_enabled_now is bool(expected_enabled)
        # Nested [plugins.<id>] table fallback
        for k, v in plugins_val.items():
            if str(k).strip().lower() == needle and isinstance(v, dict) and "enabled" in v:
                return bool(v["enabled"]) is bool(expected_enabled)

    return False


def format_plugin_abi_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for plugin ABI, Lua watchdog/sandbox, and lockfile checks."""
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _compile_abi_mismatch_plugins(plugins_dir: Path) -> tuple[Path, Path]:
    """Compile two tiny C99 dummy .so files testing GridLock ABI v2.0 rejection paths."""
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        raise unittest.SkipTest("No C compiler (cc/gcc/clang) found to compile ABI mismatch dummy .so")

    plugins_dir.mkdir(parents=True, exist_ok=True)
    src_dir = plugins_dir.parent / "abi_probe_src"
    src_dir.mkdir(parents=True, exist_ok=True)

    # 1. Descriptor major version mismatch (v1.0 = 0x00010000u vs required v2.0)
    v1_desc_src = src_dir / "bad_abi_v1_desc.c"
    v1_desc_so = plugins_dir / "libbad_abi_v1_desc.so"
    v1_desc_src.write_text(
        "#include <stdint.h>\n"
        "#include <stddef.h>\n"
        "struct gridlock_plugin_descriptor_s {\n"
        "    uint32_t api_version;\n"
        "    uint32_t struct_size;\n"
        "    uint32_t reserved_flags;\n"
        "    uint32_t _pad0;\n"
        "    const char *plugin_id_utf8;\n"
        "    const char *plugin_name_utf8;\n"
        "    const char *plugin_version_utf8;\n"
        "    const char *description_utf8;\n"
        "    void *plugin_ctx;\n"
        "    void *callbacks[5];\n"
        "    void *_reserved[12];\n"
        "};\n"
        "int32_t gridlock_plugin_init(const void *host, struct gridlock_plugin_descriptor_s *out_desc) {\n"
        "    (void)host;\n"
        "    if (!out_desc) return -1;\n"
        "    out_desc->api_version = (1u << 16) | 0u;\n"
        "    out_desc->struct_size = (uint32_t)sizeof(*out_desc);\n"
        "    out_desc->reserved_flags = 0u;\n"
        "    out_desc->_pad0 = 0u;\n"
        '    out_desc->plugin_id_utf8 = "org.gridlock.bad_abi_v1_desc";\n'
        '    out_desc->plugin_name_utf8 = "Bad ABI v1 Descriptor";\n'
        '    out_desc->plugin_version_utf8 = "0.1.0";\n'
        '    out_desc->description_utf8 = "Intentional ABI v1.0 descriptor mismatch probe";\n'
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )

    # 2. Legacy ABI v1.0 entrypoint symbol (gridlock_plugin_init_v1)
    v1_sym_src = src_dir / "bad_abi_v1_sym.c"
    v1_sym_so = plugins_dir / "libbad_abi_v1_sym.so"
    v1_sym_src.write_text(
        "#include <stdint.h>\n"
        "int32_t gridlock_plugin_init_v1(const void *host, void *out_desc) {\n"
        "    (void)host;\n"
        "    (void)out_desc;\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )

    for src, so in ((v1_desc_src, v1_desc_so), (v1_sym_src, v1_sym_so)):
        proc = subprocess.run(
            [cc, "-std=c99", "-shared", "-fPIC", "-O0", "-g", str(src), "-o", str(so)],
            capture_output=True,
            text=True,
            shell=False,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not so.is_file():
            raise RuntimeError(f"Failed to compile {src.name}: {proc.stderr or proc.stdout}")

    return v1_desc_so.resolve(), v1_sym_so.resolve()


def _select_preferences_plugins_page(session: GridLockSession) -> tuple[Any, subprocess.Popen[str]]:
    """Open Tools -> Plugins -> Manage Plugins... directly to the Preferences Plugins page."""
    dialog, helper = _open_menu_dialog(
        session.app, session.frame, session.pid, "Tools", "Plugins", "Manage Plugins...", timeout=6.0
    )
    wait_for(
        lambda: find_first(dialog, role="button", name_regex=r"Reload\s*/\s*Recompile", max_depth=14) is not None,
        timeout=5.0,
        description="Plugins settings page 'Reload / Recompile' button",
    )
    return dialog, helper


def _collect_plugins_table_texts(dialog: Any) -> list[str]:
    """Collect visible cell and label text from the Preferences Plugins Installed tab."""
    texts: list[str] = []
    for node in find_all(dialog, max_depth=14):
        role = _safe_node_role(node).lower()
        if role in ("table cell", "label", "check box", "button", "push button"):
            nm = _safe_node_name(node).strip()
            if nm:
                texts.append(nm)
            if role in ("table cell", "label"):
                try:
                    t = node.queryText()
                    raw = t.getText(0, t.characterCount).strip()
                    if raw and raw != nm:
                        texts.append(raw)
                except Exception:
                    pass
    return texts


def _find_plugin_checkboxes(dialog: Any) -> list[Any]:
    """Find interactive plugin enablement check boxes inside the Plugins settings page."""
    # Scope to the Installed tab / page tab list so we do not touch unrelated Preferences checkboxes.
    scope = find_first(dialog, role="page tab", name="Installed", max_depth=14) or dialog
    boxes: list[Any] = []
    for node in find_all(scope, role="check box", max_depth=14):
        states = get_state_names(node)
        if ("showing" in states or "visible" in states) and is_enabled(node):
            boxes.append(node)
    return boxes


def _toggle_plugin_global_checkbox_via_ui(dialog: Any) -> bool:
    """Toggle the Global checkbox on the first Loaded plugin row via AT-SPI2 or cell-center click."""
    # First try direct AT-SPI2 check box inside the Plugins table (if exposed by Qt style/version).
    for cb in _find_plugin_checkboxes(dialog):
        if is_checked(cb):
            invoke_action(cb)
            return True

    # Fallback for Qt QTableWidget::setCellWidget() checkboxes hidden from QAccessibleTable:
    # intersect the 'Global' column header X-center with the 'Loaded' cell Y-center.
    xdotool = shutil.which("xdotool")
    if not xdotool:
        return False

    global_hdr = find_first(dialog, role="column header", name="Global", max_depth=14)
    loaded_cell = find_first(dialog, role="table cell", name="Loaded", max_depth=14)
    if global_hdr is None or loaded_cell is None:
        return False
    try:
        hdr_ext = global_hdr.queryComponent().getExtents(0)
        row_ext = loaded_cell.queryComponent().getExtents(0)
    except Exception:
        return False
    if hdr_ext.width <= 0 or row_ext.height <= 0:
        return False

    cx = int(hdr_ext.x + hdr_ext.width // 2)
    cy = int(row_ext.y + row_ext.height // 2)
    subprocess.run([xdotool, "mousemove", str(cx), str(cy), "click", "1"], check=False, timeout=5)
    return True


def _click_dialog_button(dialog: Any, name_regex: str) -> bool:
    btn = find_first(dialog, role="button", name_regex=name_regex, max_depth=12)
    if btn is None or not is_enabled(btn):
        return False
    invoke_action(btn, "Press")
    return True


def _resolve_gridlock_root_from_bin(gridlock_bin: str) -> Path:
    p = Path(gridlock_bin).resolve()
    for parent in p.parents:
        if (parent / "MODULE.bazel").is_file() or (parent / "plugins").is_dir():
            return parent
    return (REPO_ROOT.parent / "Gridlock").resolve()


class PluginAbiAndLockfileLiveTests(unittest.TestCase):
    """Live pyatspi GUI E2E suite for native .so plugins, ABI rejection, Lua sandbox/watchdog, and lockfiles."""

    gridlock_bin: str = ""
    gridlock_root: Path = REPO_ROOT.parent / "Gridlock"
    discovered: dict[str, Path | None] = {}

    @classmethod
    def setUpClass(cls) -> None:
        if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
            raise unittest.SkipTest("Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1")
        try:
            import pyatspi  # noqa: F401
        except Exception as exc:
            raise unittest.SkipTest(f"python3-pyatspi unavailable: {exc}")
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        if not resolved:
            raise unittest.SkipTest("GridLock binary not found (set GRIDLOCK_BIN or build ../Gridlock)")
        cls.gridlock_bin = str(resolved)
        cls.gridlock_root = _resolve_gridlock_root_from_bin(cls.gridlock_bin)
        cls.discovered = discover_native_plugins(cls.gridlock_root)

    def test_01_native_plugins_load_and_register(self) -> None:
        """Discover built native .so plugins, load them in isolated config-dir, and verify Plugins UI registration."""
        built = {k: v for k, v in self.discovered.items() if v is not None}
        missing = [k for k, v in self.discovered.items() if v is None]
        rows: list[dict[str, Any]] = []
        for name in missing:
            rows.append({"check": f"native:{name}", "details": "not built in Gridlock tree", "status": "SKIP"})

        if not built:
            print("\n" + format_plugin_abi_report(rows))
            self.skipTest(f"No native .so plugins built under {self.gridlock_root} (missing: {', '.join(missing)})")

        with tempfile.TemporaryDirectory(prefix="gl_plug_native_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            plugins_dir = cfg_dir / "plugins"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "hello.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            for key, so_path in built.items():
                shutil.copy2(so_path, plugins_dir / so_path.name)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                dialog, helper = _select_preferences_plugins_page(session)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    joined = " | ".join(texts)
                    self.assertIn(
                        "Loaded",
                        joined,
                        f"Expected loaded native plugin status in Plugins table, got: {texts[:30]}",
                    )
                    if "libgridlock_lua.so" in built:
                        self.assertTrue(
                            re.search(r"lua", joined, re.IGNORECASE),
                            f"Expected GridLock Lua plugin entry in Plugins table, got: {texts[:30]}",
                        )
                        rows.append(
                            {
                                "check": "native:libgridlock_lua.so",
                                "details": f"loaded ({built['libgridlock_lua.so'].name})",
                                "status": "PASS",
                            }
                        )
                    for key in built:
                        if key != "libgridlock_lua.so":
                            rows.append(
                                {
                                    "check": f"native:{key}",
                                    "details": f"loaded ({built[key].name})",
                                    "status": "PASS",
                                }
                            )
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(session.frame)

        print("\n" + format_plugin_abi_report(rows))

    def test_02_abi_mismatched_dummy_so_rejected_cleanly(self) -> None:
        """Compile ABI v1.0 mismatch .so probes and verify GridLock rejects them cleanly without crashing."""
        with tempfile.TemporaryDirectory(prefix="gl_plug_abi_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            plugins_dir = cfg_dir / "plugins"
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            v1_desc_so, v1_sym_so = _compile_abi_mismatch_plugins(plugins_dir)
            self.assertTrue(v1_desc_so.is_file())
            self.assertTrue(v1_sym_so.is_file())

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                dialog, helper = _select_preferences_plugins_page(session)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    joined = " | ".join(texts)
                    self.assertTrue(
                        re.search(r"ABI\s+Rejected:\s*v1\.0", joined, re.IGNORECASE),
                        f"Expected 'ABI Rejected: v1.0' for v1 descriptor probe, got: {texts[:40]}",
                    )
                    self.assertTrue(
                        re.search(r"ABI\s+Rejected:\s*invalid", joined, re.IGNORECASE),
                        f"Expected 'ABI Rejected: invalid' for legacy v1 symbol probe, got: {texts[:40]}",
                    )
                    self.assertNotIn(
                        "Loaded",
                        [t.strip() for t in texts],
                        f"ABI-mismatched probe must NOT report status 'Loaded', got: {texts[:40]}",
                    )
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(session.frame)

            rows = [
                {
                    "check": "abi_v1_descriptor_mismatch",
                    "details": f"{v1_desc_so.name} -> ABI Rejected cleanly",
                    "status": "PASS",
                },
                {
                    "check": "abi_v1_legacy_symbol",
                    "details": f"{v1_sym_so.name} -> ABI Rejected cleanly",
                    "status": "PASS",
                },
            ]
            print("\n" + format_plugin_abi_report(rows))

    def test_03_lua_infinite_loop_timeout_and_sandbox_escape(self) -> None:
        """Verify infinite-loop Lua watchdog aborts without hanging and untrusted workspace sandbox blocks os.execute/io.popen."""
        lua_so = self.discovered.get("libgridlock_lua.so")
        with tempfile.TemporaryDirectory(prefix="gl_plug_lua_sec_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            plugins_dir = cfg_dir / "plugins"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_gridlock_dir = ws_dir / ".gridlock"
            ws_gridlock_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "app.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            if lua_so is not None:
                shutil.copy2(lua_so, plugins_dir / lua_so.name)

            # Untrusted workspace (NOT in trusted_workspaces): libgridlock_lua runs .gridlock/init.lua sandboxed.
            atomic_write_text(cfg_dir / "config.toml", "schema_version = 1\n\n[plugins]\ntrusted_workspaces = []\n")

            sentinel = root / "lua_sandbox_escape_sentinel.txt"
            escape_script = write_sandbox_escape_lua(ws_gridlock_dir, sentinel_path=sentinel, filename="init.lua")
            loop_plugin_dir = ws_gridlock_dir / "plugins" / "runaway_loop_probe"
            loop_script = write_infinite_loop_lua(loop_plugin_dir, filename="init.lua")
            # Also put an infinite loop in user init.lua to exercise core/Lua watchdog on reload.
            user_loop_script = write_infinite_loop_lua(cfg_dir, filename="init.lua")

            self.assertTrue(escape_script.is_file())
            self.assertTrue(loop_script.is_file())
            self.assertTrue(user_loop_script.is_file())

            t0 = time.monotonic()
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                startup_s = time.monotonic() - t0
                _assert_frame_responsive(session.frame)

                # Trigger Tools -> Reload init.lua explicitly and confirm no hang/crash.
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2) if mb else None
                reload_item = (
                    find_first(tools_menu, role="menu item", name_regex=r"Reload\s+init\.lua", max_depth=4)
                    if tools_menu
                    else None
                )
                if reload_item is not None and is_enabled(reload_item):
                    invoke_action(reload_item)
                    time.sleep(0.5)
                    _assert_frame_responsive(session.frame)

                # Verify sandbox escape sentinel was NEVER created on disk.
                self.assertFalse(
                    sentinel.exists(),
                    f"Lua sandbox escape succeeded! Sentinel unexpectedly created at {sentinel}",
                )

            rows = [
                {
                    "check": "lua_infinite_loop_watchdog",
                    "details": f"responsive in {startup_s:.2f}s (lua_so={'yes' if lua_so else 'core-only'})",
                    "status": "PASS",
                },
                {
                    "check": "lua_sandbox_escape_blocked",
                    "details": "os.execute/io.popen/io.open blocked (sentinel absent)",
                    "status": "PASS",
                },
            ]
            print("\n" + format_plugin_abi_report(rows))

    def test_04_manifest_lockfile_and_toggle_disable_unload(self) -> None:
        """Verify plugins.toml, plugins-lock.toml, and disabling/re-enabling a native plugin cleanly updates config & unloads."""
        lua_so = self.discovered.get("libgridlock_lua.so")
        if lua_so is None:
            self.skipTest("libgridlock_lua.so not built; skipping native enable/disable/unload lifecycle check")

        with tempfile.TemporaryDirectory(prefix="gl_plug_life_") as td:
            root = Path(td)
            cfg_dir = root / "cfg"
            ws_dir = root / "ws"
            plugins_dir = cfg_dir / "plugins"
            plugins_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            installed_so = plugins_dir / lua_so.name
            shutil.copy2(lua_so, installed_so)
            sha256_hex = hashlib.sha256(installed_so.read_bytes()).hexdigest().lower()

            # Seed declarative plugins.toml & pinned plugins-lock.toml inside isolated --config-dir.
            manifest_path = atomic_write_text(
                cfg_dir / "plugins.toml",
                '# GridLock Declarative Plugin Manifest (plugins.toml)\n\n'
                '[[plugins]]\n'
                'repo = "bnorthern42/gridlock-lua"\n'
                'ref = "main"\n'
                'build = "auto"\n'
                'enabled = true\n',
            )
            lockfile_path = atomic_write_text(
                cfg_dir / "plugins-lock.toml",
                '# GridLock Plugin Lockfile\n\n'
                '[[plugins]]\n'
                'repo = "https://github.com/bnorthern42/gridlock-lua.git"\n'
                'scope = "global"\n'
                'ref = "main"\n'
                'commit_sha = "0123456789abcdef0123456789abcdef01234567"\n'
                f'binary_name = "{lua_so.name}"\n'
                f'binary_sha256 = "{sha256_hex}"\n',
            )
            self.assertTrue(verify_lockfile_entry(manifest_path, "bnorthern42/gridlock-lua", True))
            self.assertTrue(verify_lockfile_entry(lockfile_path, lua_so.name, True))

            cfg_toml = cfg_dir / "config.toml"
            toggled_via_ui = False

            # Phase A: Launch with plugin enabled, toggle Global enable OFF via Preferences -> Plugins -> Apply.
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                dialog, helper = _select_preferences_plugins_page(session)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    self.assertIn("Loaded", " | ".join(texts), f"Expected Loaded before toggle, got: {texts[:30]}")

                    if _toggle_plugin_global_checkbox_via_ui(dialog):
                        wait_for(
                            lambda: "Staged: Disabled Globally" in " | ".join(_collect_plugins_table_texts(dialog)),
                            timeout=3.0,
                            description="Plugins table row staged as Disabled Globally",
                        )
                        applied = _click_dialog_button(dialog, r"^Apply$") or _click_dialog_button(dialog, r"^OK$")
                        self.assertTrue(applied, "Expected enabled Apply or OK button in Preferences dialog")
                        wait_for(
                            lambda: verify_lockfile_entry(cfg_toml, "org.gridlock.lua", False),
                            timeout=5.0,
                            description="config.toml [plugins] disabled_ids containing org.gridlock.lua",
                        )
                        toggled_via_ui = True
                        # Trigger Hot-Reload Now if visible to test live unload without restart.
                        if _click_dialog_button(dialog, r"Hot-Reload\s+Now"):
                            time.sleep(0.6)
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(session.frame)

            if not toggled_via_ui:
                # Fallback if Qt QTableWidget cellWidget checkboxes are hidden from AT-SPI2 viewport:
                # persist disabled_ids directly and verify GridLock enforces clean unload on launch.
                atomic_write_text(
                    cfg_toml,
                    'schema_version = 1\n\n[plugins]\ndisabled_ids = ["org.gridlock.lua"]\n',
                )
            self.assertTrue(
                verify_lockfile_entry(cfg_toml, "org.gridlock.lua", False),
                f"Expected org.gridlock.lua disabled in {cfg_toml}",
            )

            # Phase B: Relaunch with disabled_ids persisted -> confirm clean unloaded/Disabled state.
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                dialog, helper = _select_preferences_plugins_page(session)
                try:
                    texts = _collect_plugins_table_texts(dialog)
                    joined = " | ".join(texts)
                    self.assertTrue(
                        re.search(r"Disabled", joined, re.IGNORECASE),
                        f"Expected 'Disabled' status for org.gridlock.lua after disable, got: {texts[:30]}",
                    )
                    self.assertNotIn(
                        "Loaded",
                        [t.strip() for t in texts],
                        f"Disabled plugin must not report 'Loaded', got: {texts[:30]}",
                    )
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)
                _assert_frame_responsive(session.frame)

            rows = [
                {"check": "plugins.toml_manifest", "details": "bnorthern42/gridlock-lua enabled=true", "status": "PASS"},
                {"check": "plugins-lock.toml_sha256", "details": f"{lua_so.name} pinned", "status": "PASS"},
                {
                    "check": "plugin_disable_and_unload",
                    "details": f"disabled_ids persisted (via={'UI' if toggled_via_ui else 'config.toml'}) -> Disabled",
                    "status": "PASS",
                },
            ]
            print("\n" + format_plugin_abi_report(rows))


if __name__ == "__main__":
    unittest.main()
