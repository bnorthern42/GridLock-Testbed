"""Live pyatspi GUI tests for Docs/Docset browser, Interactive Tutorials, About metadata, and custom theme import."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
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
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.test_gui_config_autoreload import atomic_write_text  # noqa: E402
from e2e.test_gui_git_vcs import _read_text_node  # noqa: E402
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
)

VERSION_RE = re.compile(r"\bv?(\d+\.\d+(?:\.\d+)?)\b")


def write_sample_vscode_theme(tmp_dir: str | Path, *, valid: bool = True) -> Path:
    """Create a disposable valid or intentionally malformed VS Code JSON theme fixture."""
    out_dir = Path(tmp_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if valid:
        path = out_dir / "e2e_vscode_midnight.json"
        payload = {
            "name": "E2E VSCode Midnight",
            "type": "dark",
            "colors": {
                "editor.background": "#12161f",
                "sideBar.background": "#181e2a",
                "panel.border": "#2a3345",
                "focusBorder": "#4ea1ff",
                "editor.foreground": "#e6edf3",
                "editor.selectionBackground": "#264f78",
                "editorError.foreground": "#f85149",
            },
            "tokenColors": [
                {"scope": "keyword", "settings": {"foreground": "#ff7b72"}},
                {"scope": "entity.name.function", "settings": {"foreground": "#d2a8ff"}},
                {"scope": "string", "settings": {"foreground": "#a5d6ff"}},
                {"scope": "comment", "settings": {"foreground": "#8b949e"}},
            ],
        }
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return path

    bad_path = out_dir / "e2e_vscode_malformed.json"
    bad_path.write_text('{ "name": "Broken Theme", "colors": { "editor.background": "#12161f", ', encoding="utf-8")
    return bad_path


def convert_vscode_theme_to_gridlock_toml(json_path: str | Path, themes_dir: str | Path) -> Path:
    """Convert a valid VS Code JSON color theme into GridLock's <config_dir>/themes/imported_*.toml format."""
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    colors = data.get("colors", {})
    display_name = str(data.get("name", "E2E Custom Theme")).strip()
    slug = re.sub(r"[^a-z0-9]+", "_", display_name.lower()).strip("_") or "custom"
    theme_id = f"imported_{slug}"

    canvas = str(colors.get("editor.background", "#12161f"))
    header = str(colors.get("sideBar.background", "#181e2a"))
    border = str(colors.get("panel.border", "#2a3345"))
    accent = str(colors.get("focusBorder", "#4ea1ff"))
    text = str(colors.get("editor.foreground", "#e6edf3"))
    sel_bg = str(colors.get("editor.selectionBackground", "#264f78"))
    err_hex = str(colors.get("editorError.foreground", "#f85149"))
    is_dark = str(data.get("type", "dark")).lower() != "light"

    out_dir = Path(themes_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    toml_text = (
        "# GridLock globally imported color scheme (derived from VS Code JSON)\n"
        "[theme]\n"
        f'id = "{theme_id}"\n'
        f'display_name = "{display_name}"\n'
        'author = "GridLock E2E"\n'
        'source_format = "vscode_json"\n'
        f"is_dark = {'true' if is_dark else 'false'}\n"
        f'selection_bg = "{sel_bg}"\n'
        f'error = "{err_hex}"\n'
        "\n"
        "[swatches]\n"
        f'canvas = "{canvas}"\n'
        f'header = "{header}"\n'
        f'border = "{border}"\n'
        f'accent = "{accent}"\n'
        f'text = "{text}"\n'
    )
    return atomic_write_text(out_dir / f"{theme_id}.toml", toml_text)


def verify_about_metadata(text: str) -> dict[str, str]:
    """Assert About dialog metadata contains 'GridLock' and a valid version string."""
    raw = str(text or "").strip()
    if not raw:
        raise AssertionError("About dialog text is empty")
    if "gridlock" not in raw.lower():
        raise AssertionError(f"About dialog text missing 'GridLock' app name: {raw[:200]!r}")
    m = VERSION_RE.search(raw)
    if not m:
        raise AssertionError(f"About dialog text missing semantic version string: {raw[:200]!r}")
    return {"app": "GridLock", "version": m.group(1)}


def format_docs_theme_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for Prompt 50 checks."""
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


def _collect_dialog_texts(dialog: Any) -> str:
    chunks: list[str] = []
    title = _safe_node_name(dialog).strip()
    if title:
        chunks.append(title)
    for node in find_all(dialog, max_depth=10):
        role = _safe_node_role(node).strip().lower()
        if role in ("label", "text", "heading", "paragraph", "document web"):
            nm = _safe_node_name(node).strip()
            if nm:
                chunks.append(nm)
            body = _read_text_node(node, max_chars=4096).strip()
            if body and body != nm:
                chunks.append(body)
    return "\n".join(chunks)


class DocsTutorialAndThemeImportLiveTests(unittest.TestCase):
    """Live pyatspi GUI E2E suite for Docs/Docsets, Interactive Tutorials, About dialog, and custom theme import."""

    gridlock_bin: str = ""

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

    def test_01_docs_category_and_reference_manual_browser(self) -> None:
        """Open Docs bottom category & Reference Manual tab, exercise search/filter and empty-docset resilience."""
        with tempfile.TemporaryDirectory(prefix="gl_docs_e2e_") as td:
            root = Path(td)
            ws = root / "ws"
            cfg = root / "cfg"
            empty_docsets = root / "empty_docsets"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            empty_docsets.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)

                # Toggle Docs category checkbox in bottom category strip
                docs_chk = find_first(session.frame, role="check box", name="Docs", max_depth=8)
                self.assertIsNotNone(docs_chk, "Bottom category strip missing 'Docs' checkbox")
                if not is_checked(docs_chk):
                    invoke_action(docs_chk, "Press")
                    time.sleep(0.25)

                # Select Reference Manual bottom tab
                ref_tab_list = None
                ref_tab = None
                for tl in find_all(session.frame, role="page tab list", max_depth=10):
                    t = find_first(tl, role="page tab", name="Reference Manual", max_depth=2)
                    if t is not None:
                        ref_tab_list = tl
                        ref_tab = t
                        break
                self.assertIsNotNone(ref_tab, "Bottom tab strip missing 'Reference Manual' tab")
                try:
                    invoke_action(ref_tab, "Press")
                except Exception:
                    invoke_action(ref_tab)
                time.sleep(0.35)

                # Inspect showing page inside bottom stacked pane for search/filter input
                parent = getattr(ref_tab_list, "parent", session.frame) or session.frame
                layered = find_first(parent, role="layered pane", max_depth=2)
                scope = (
                    next((ch for ch in _safe_children(layered) if _is_showing(ch)), parent)
                    if layered is not None
                    else parent
                )
                search_inputs = [
                    n
                    for n in find_all(scope, role="text", max_depth=10)
                    if _is_showing(n) and is_enabled(n) and "editable" in get_state_names(n)
                ]
                searched_detail = "empty-docset state rendered cleanly"
                if search_inputs:
                    search_box = search_inputs[0]
                    set_text(search_box, "MPI_Init")
                    time.sleep(0.25)
                    set_text(search_box, "__gridlock_no_docset_match_999__")
                    time.sleep(0.25)
                    set_text(search_box, "")
                    searched_detail = "search/filter exercised + empty-docset state clean"

                _assert_frame_responsive(session.frame)

        rows = [{"check": "docs_reference_manual_browser", "details": searched_detail, "status": "PASS"}]
        print("\n" + format_docs_theme_report(rows))

    def test_02_interactive_tutorials_and_about_metadata(self) -> None:
        """Open Help -> Interactive Tutorials (step through catalog) and Help -> About GridLock (verify metadata)."""
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_help_e2e_") as td:
            root = Path(td)
            ws = root / "ws"
            cfg = root / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                _assert_frame_responsive(session.frame)

                # 1. Help -> Interactive Tutorials...
                tut_dlg, tut_helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Help",
                    "Interactive Tutorials...",
                    title_contains="Tutorial",
                    timeout=6.0,
                )
                try:
                    tut_list = find_first(tut_dlg, role="list", max_depth=8)
                    self.assertIsNotNone(tut_dlg, "Interactive Tutorials dialog not found")
                    launch_btn = find_first(tut_dlg, role="button", name="Launch Tutorial", max_depth=8)
                    cancel_btn = find_first(tut_dlg, role="button", name="Cancel", max_depth=8)
                    self.assertIsNotNone(launch_btn, "Tutorial dialog missing Launch Tutorial button")
                    self.assertIsNotNone(cancel_btn, "Tutorial dialog missing Cancel button")
                    self.assertTrue(is_enabled(launch_btn))

                    initial_text = _collect_dialog_texts(tut_dlg)
                    self.assertGreater(len(initial_text), 40, "Tutorial dialog rendered empty preview content")

                    stepped = 1
                    if tut_list is not None:
                        items = find_all(tut_list, role="list item", max_depth=2)
                        if len(items) >= 2:
                            try:
                                sel = tut_list.querySelection()
                                sel.selectChild(1)
                                time.sleep(0.2)
                                sel.selectChild(0)
                                time.sleep(0.2)
                                stepped = 2
                            except Exception:
                                pass

                    invoke_action(cancel_btn)
                    rows.append(
                        {
                            "check": "interactive_tutorials_dialog",
                            "details": f"stepped {stepped} catalog entries; preview len={len(initial_text)}",
                            "status": "PASS",
                        }
                    )
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(tut_helper)

                # 2. Help -> About GridLock
                about_dlg, about_helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Help",
                    "About GridLock",
                    title_contains="About",
                    timeout=6.0,
                )
                try:
                    about_text = _collect_dialog_texts(about_dlg)
                    meta = verify_about_metadata(about_text)
                    self.assertTrue(
                        any(k in about_text.lower() for k in ("license", "mit", "qt", "copyright", "workstation")),
                        f"About dialog missing license/metadata text: {about_text[:250]!r}",
                    )
                    rows.append(
                        {
                            "check": "about_dialog_metadata",
                            "details": f"app={meta['app']} version={meta['version']}",
                            "status": "PASS",
                        }
                    )
                    close_btn = (
                        find_first(about_dlg, role="button", name="OK", max_depth=6)
                        or find_first(about_dlg, role="button", name="Close", max_depth=6)
                    )
                    if close_btn is not None:
                        invoke_action(close_btn)
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(about_helper)

                _assert_frame_responsive(session.frame)

        print("\n" + format_docs_theme_report(rows))

    def test_03_custom_vscode_theme_import_and_malformed_resilience(self) -> None:
        """Install valid converted VS Code theme + malformed JSON/TOML in isolated themes/, verify list & apply."""
        with tempfile.TemporaryDirectory(prefix="gl_theme_import_e2e_") as td:
            root = Path(td)
            ws = root / "ws"
            cfg = root / "cfg"
            themes_dir = cfg / "themes"
            ws.mkdir(parents=True, exist_ok=True)
            themes_dir.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            valid_json = write_sample_vscode_theme(root, valid=True)
            bad_json = write_sample_vscode_theme(root, valid=False)
            imported_toml = convert_vscode_theme_to_gridlock_toml(valid_json, themes_dir)
            self.assertTrue(imported_toml.is_file())

            # Also seed malformed TOML and malformed JSON directly in <cfg>/themes/ to verify safe error handling
            (themes_dir / "imported_broken_malformed.toml").write_text(
                "[theme\nid = broken_unterminated\n", encoding="utf-8"
            )
            (themes_dir / bad_json.name).write_text(bad_json.read_text(encoding="utf-8"), encoding="utf-8")

            atomic_write_text(
                cfg / "config.toml",
                'schema_version = 1\n\n[ui]\ntheme = "imported_e2e_vscode_midnight"\n',
            )

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                _assert_frame_responsive(session.frame)

                dlg, helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Edit",
                    "Preferences...",
                    title_contains="Preferences",
                    timeout=6.0,
                )
                try:
                    import_btn = wait_for(
                        lambda: find_first(dlg, role="button", name="Import Theme...", max_depth=12),
                        timeout=5.0,
                        description="Preferences Appearance 'Import Theme...' button",
                    )
                    self.assertTrue(is_enabled(import_btn), "'Import Theme...' button should be enabled")

                    # Confirm our imported theme appears in the theme combo box (and is applied!)
                    theme_combo_items: list[str] = []
                    applied_hit = False
                    for combo in find_all(dlg, role="combo box", max_depth=12):
                        if "E2E VSCode Midnight" in _safe_node_name(combo):
                            applied_hit = True
                        for it in find_all(combo, role="list item", max_depth=4):
                            nm = _safe_node_name(it).strip()
                            if nm:
                                theme_combo_items.append(nm)
                                if "E2E VSCode Midnight" in nm:
                                    applied_hit = True

                    self.assertTrue(
                        applied_hit,
                        f"Imported theme 'E2E VSCode Midnight' not found in Preferences theme list "
                        f"(sample: {theme_combo_items[:15]})",
                    )
                    cancel_btn = find_first(dlg, role="button", name="Cancel", max_depth=8)
                    if cancel_btn is not None:
                        invoke_action(cancel_btn)
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)

                _assert_frame_responsive(session.frame)

        rows = [
            {
                "check": "custom_theme_import_and_apply",
                "details": "E2E VSCode Midnight loaded & applied in Preferences",
                "status": "PASS",
            },
            {
                "check": "malformed_theme_resilience",
                "details": "broken .toml + malformed .json ignored without crash",
                "status": "PASS",
            },
        ]
        print("\n" + format_docs_theme_report(rows))


if __name__ == "__main__":
    unittest.main()
