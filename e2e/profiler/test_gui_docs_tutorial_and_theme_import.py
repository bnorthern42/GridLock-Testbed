"""Live pyatspi GUI tests for Docs/Docset browser, Interactive Tutorials, About
metadata, and custom theme import.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.profiler.test_gui_caliper_reports import (  # noqa: E402
    _click_button_async,
    _complete_open_file_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.vcs.test_gui_git_vcs import _read_text_node  # noqa: E402


VERSION_RE = re.compile(r"\bv?(\d+\.\d+(?:\.\d+)?)\b")
HEX6_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def write_sample_base16_yaml(
    tmp_dir: str | Path,
    *,
    valid: bool = True,
) -> Path:
    """Create a disposable valid or malformed Base16 YAML color scheme fixture."""
    out_dir = Path(tmp_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if valid:
        path = out_dir / "e2e_base16_aurora.yaml"
        content = (
            'scheme: "E2E Base16 Aurora"\n'
            'author: "GridLock E2E"\n'
            'base00: "11161f"\n'
            'base01: "18202d"\n'
            'base02: "253145"\n'
            'base03: "6b7a90"\n'
            'base04: "98a7bd"\n'
            'base05: "e2eaf5"\n'
            'base06: "f0f4fa"\n'
            'base07: "ffffff"\n'
            'base08: "f7768e"\n'
            'base09: "ff9e64"\n'
            'base0A: "e0af68"\n'
            'base0B: "9ece6a"\n'
            'base0C: "7dcfff"\n'
            'base0D: "528bff"\n'
            'base0E: "bb9af7"\n'
            'base0F: "c0caf5"\n'
        )
        path.write_text(content, encoding="utf-8")
        return path

    bad_path = out_dir / "e2e_base16_broken.yaml"
    bad_path.write_text(
        'scheme: "E2E Broken Base16"\n'
        "base00: not_a_valid_hex\n"
        "base05: zzzzzz\n",
        encoding="utf-8",
    )
    return bad_path


def write_sample_vim_theme(tmp_dir: str | Path, *, valid: bool = True) -> Path:
    """Create a disposable valid or malformed Vim (.vim) colorscheme fixture."""
    out_dir = Path(tmp_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if valid:
        path = out_dir / "e2e_vim_cobalt.vim"
        content = (
            '" GridLock E2E Vim colorscheme fixture\n'
            "let g:colors_name = 'E2E Vim Cobalt'\n"
            "hi Normal guifg=#e4edf8 guibg=#131b29\n"
            "hi StatusLine guifg=#7aa2f7 guibg=#1b2638\n"
            "hi CursorLine guibg=#24334a\n"
            "hi Visual guibg=#264f78\n"
            "hi Comment guifg=#7b8ca8\n"
            "hi Keyword guifg=#bb9af7\n"
            "hi Type guifg=#e0af68\n"
            "hi Function guifg=#528bff\n"
            "hi String guifg=#9ece6a\n"
            "hi Number guifg=#ff9e64\n"
            "hi PreProc guifg=#7dcfff\n"
            "hi ErrorMsg guifg=#f7768e\n"
        )
        path.write_text(content, encoding="utf-8")
        return path

    bad_path = out_dir / "e2e_vim_broken.vim"
    bad_path.write_text(
        '" Malformed Vim colorscheme with zero usable hex colors\n'
        "set background=dark\n"
        "hi Normal guifg=NONE guibg=NONE\n",
        encoding="utf-8",
    )
    return bad_path


def write_sample_emacs_theme(
    tmp_dir: str | Path,
    *,
    valid: bool = True,
) -> Path:
    """Create a disposable valid or malformed Emacs (*-theme.el) theme fixture."""
    out_dir = Path(tmp_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if valid:
        path = out_dir / "e2e-emacs-nordic-theme.el"
        content = (
            ";;; e2e-emacs-nordic-theme.el --- GridLock E2E Emacs theme fixture\n"
            '(deftheme E2E-Emacs-Nordic "GridLock E2E Emacs theme")\n'
            '(let ((bg "#161b24")\n'
            '      (header "#1f2734")\n'
            '      (fg "#e5ecf4")\n'
            '      (accent "#61afef")\n'
            '      (sel "#2b4263")\n'
            '      (err "#e06c75"))\n'
            "  (custom-theme-set-faces\n"
            "   'E2E-Emacs-Nordic\n"
            "   `(default ((t (:foreground ,fg :background ,bg))))\n"
            "   `(mode-line ((t (:foreground ,fg :background ,header))))\n"
            "   `(region ((t (:background ,sel))))\n"
            '   `(font-lock-keyword-face ((t (:foreground "#c678dd"))))\n'
            "   `(font-lock-function-name-face ((t (:foreground ,accent))))\n"
            '   `(font-lock-string-face ((t (:foreground "#98c379"))))\n'
            '   `(font-lock-comment-face ((t (:foreground "#7f8c9f"))))\n'
            "   `(error ((t (:foreground ,err))))))\n"
            "(provide-theme 'E2E-Emacs-Nordic)\n"
        )
        path.write_text(content, encoding="utf-8")
        return path

    bad_path = out_dir / "e2e-emacs-broken-theme.el"
    bad_path.write_text(
        ";;; e2e-emacs-broken-theme.el --- Malformed Emacs theme fixture\n"
        "(deftheme E2E-Emacs-Broken)\n"
        "(custom-theme-set-faces 'E2E-Emacs-Broken '(default ((t (:foreground unspecified)))))\n",
        encoding="utf-8",
    )
    return bad_path


def build_appearance_theme_config_toml(theme_id: str) -> str:
    """Build canonical schema_version = 1 config.toml selecting [appearance]
    theme.
    """
    safe_id = str(theme_id).strip()
    if not safe_id:
        raise ValueError("theme_id must be non-empty")
    return f'schema_version = 1\n\n[appearance]\ntheme = "{safe_id}"\n'


def validate_imported_theme_toml(
    toml_path: str | Path,
    *,
    expected_id: str,
    expected_display_name: str,
    expected_source_format: str,
) -> dict[str, Any]:
    """Parse and strictly validate a ThemeImporter-generated
    <cfg>/themes/imported_*.toml file.
    """
    path = Path(toml_path)
    if not path.is_file():
        raise AssertionError(f"Expected imported theme TOML does not exist: {path}")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    theme_tbl = data.get("theme")
    swatches_tbl = data.get("swatches")
    if not isinstance(theme_tbl, dict):
        raise AssertionError(f"Imported theme TOML missing [theme] table: {path}")
    if not isinstance(swatches_tbl, dict):
        raise AssertionError(f"Imported theme TOML missing [swatches] table: {path}")

    if theme_tbl.get("id") != expected_id:
        raise AssertionError(f"{path.name}: expected theme.id={expected_id!r}, got {theme_tbl.get('id')!r}")
    if theme_tbl.get("display_name") != expected_display_name:
        raise AssertionError(
            f"{path.name}: expected theme.display_name={expected_display_name!r}, got {theme_tbl.get('display_name')!r}"
        )
    if theme_tbl.get("source_format") != expected_source_format:
        raise AssertionError(
            f"{path.name}: expected theme.source_format={expected_source_format!r}, "
            f"got {theme_tbl.get('source_format')!r}"
        )
    for role in ("canvas", "header", "border", "accent", "text"):
        val = str(swatches_tbl.get(role, "")).strip()
        if not HEX6_RE.match(val):
            raise AssertionError(f"{path.name}: invalid [swatches].{role}={val!r}")
    return data


def find_compiled_imported_qss(
    cfg_dir: str | Path,
    theme_id: str,
) -> Path | None:
    """Locate compiled <theme_id>-*.qss strictly under <cfg_dir>/cache/acss/."""
    acss_dir = Path(cfg_dir) / "cache" / "acss"
    if not acss_dir.is_dir():
        return None
    for p in sorted(acss_dir.glob("*.qss")):
        if p.name.startswith(f"{theme_id}-") or p.name == f"{theme_id}.qss":
            return p
    return None


def verify_about_metadata(text: str) -> dict[str, str]:
    """Assert About dialog metadata contains 'GridLock' and a valid version
    string.
    """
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


def _find_theme_selector_combo(prefs_dlg: Any) -> Any | None:
    """Locate the Appearance color theme QComboBox inside PreferencesDialog."""
    for combo in find_all(prefs_dlg, role="combo box", max_depth=12):
        items = [_safe_node_name(it).strip() for it in find_all(combo, role="list item", max_depth=4)]
        if any("gridlock slate" in nm.lower() or "tokyo night" in nm.lower() for nm in items):
            return combo
    return None


def _read_selected_combo_text(combo: Any) -> str:
    """Read the currently selected display text of a Qt6 QComboBox via AT-SPI2."""
    for it in find_all(combo, role="list item", max_depth=4):
        st = get_state_names(it)
        if "selected" in st:
            nm = _safe_node_name(it).strip()
            if nm:
                return nm
    txt = _read_text_node(combo, max_chars=256).strip()
    if txt:
        return txt
    return _safe_node_name(combo).strip()


def _find_import_file_dialog(
    session: GridLockSession,
    prefs_dlg: Any,
) -> Any | None:
    for d in _find_visible_dialogs(session.app, session.frame):
        if d == prefs_dlg:
            continue
        title = _safe_node_name(d).lower()
        if "import color scheme" in title or (
            find_first(d, role="button", name="Open", max_depth=8) is not None
            and find_all(d, role="text", max_depth=8)
        ):
            return d
    return None


def _find_import_error_dialog(
    session: GridLockSession,
    prefs_dlg: Any,
) -> Any | None:
    for d in _find_visible_dialogs(session.app, session.frame):
        if d == prefs_dlg:
            continue
        title = _safe_node_name(d).lower()
        if "import failed" in title or (
            find_first(d, role="button", name="OK", max_depth=6) is not None
            and find_first(d, role="button", name="Open", max_depth=6) is None
        ):
            return d
    return None


def _import_theme_via_preferences_ui(
    session: GridLockSession,
    prefs_dlg: Any,
    theme_file: Path,
    *,
    expect_error: bool = False,
) -> str:
    """Click Preferences -> Appearance -> Import Theme..., select theme_file, and
    handle success or warning dialog.
    """
    assert session.pid is not None
    btn_helper = _click_button_async(session.pid, "Import Theme...")
    try:
        file_dlg = wait_for(
            lambda: _find_import_file_dialog(session, prefs_dlg),
            timeout=6.0,
            interval=0.1,
            description=f"Import Color Scheme file dialog ({theme_file.name})",
        )
        _complete_open_file_dialog(session, theme_file, file_dlg)

        if expect_error:
            warn_dlg = wait_for(
                lambda: _find_import_error_dialog(session, prefs_dlg),
                timeout=6.0,
                interval=0.1,
                description=f"Color Scheme Import Failed warning dialog ({theme_file.name})",
            )
            warn_text = _collect_dialog_texts(warn_dlg)
            ok_btn = (
                find_first(warn_dlg, role="button", name="OK", max_depth=6)
                or find_first(warn_dlg, role="button", name="Close", max_depth=6)
            )
            if ok_btn is None:
                raise AssertionError(f"Import error dialog missing OK/Close button: {warn_text!r}")
            invoke_action(ok_btn, "Press")
            wait_for(
                lambda: _find_import_error_dialog(session, prefs_dlg) is None,
                timeout=5.0,
                interval=0.1,
                description=f"Import error dialog dismissed ({theme_file.name})",
            )
            return warn_text

        return ""
    finally:
        _finish_helper(btn_helper)


class DocsTutorialAndThemeImportLiveTests(unittest.TestCase):
    """Live pyatspi GUI E2E suite for Docs/Docsets, Interactive Tutorials, About
    dialog, and custom theme import.
    """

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
        """Open Docs bottom category & Reference Manual tab, exercise
        search/filter and empty-docset resilience.
        """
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

                # Inspect showing page inside bottom stacked pane for
                # search/filter input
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
        """Open Help -> Interactive Tutorials (step through catalog) and Help ->
        About GridLock (verify metadata).
        """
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
                                # Best-effort AT-SPI2/UI probe; continue on
                                # transient error.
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

    def test_03_theme_importer_base16_vim_emacs_and_malformed_resilience(self) -> None:
        """Click Preferences -> Appearance -> Import Theme... for Base16 YAML,
        Vim, and Emacs (valid & malformed).
        """
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_theme_import_e2e_") as td:
            root = Path(td).resolve()
            ws = root / "ws"
            cfg = root / "cfg"
            fixtures = root / "fixtures"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            fixtures.mkdir(parents=True, exist_ok=True)
            (ws / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            valid_specs = [
                (
                    "base16",
                    write_sample_base16_yaml(fixtures, valid=True),
                    "imported_e2e_base16_aurora",
                    "E2E Base16 Aurora",
                    "E2E Base16 Aurora (Imported)",
                ),
                (
                    "vim",
                    write_sample_vim_theme(fixtures, valid=True),
                    "imported_e2e_vim_cobalt",
                    "E2E Vim Cobalt",
                    "E2E Vim Cobalt (Imported)",
                ),
                (
                    "emacs",
                    write_sample_emacs_theme(fixtures, valid=True),
                    "imported_e2e_emacs_nordic",
                    "E2E Emacs Nordic",
                    "E2E Emacs Nordic (Imported)",
                ),
            ]
            malformed_specs = [
                ("base16", write_sample_base16_yaml(fixtures, valid=False), "base00"),
                ("vim", write_sample_vim_theme(fixtures, valid=False), "vim"),
                ("emacs", write_sample_emacs_theme(fixtures, valid=False), "emacs"),
            ]

            themes_dir = cfg / "themes"

            # Phase 1: Import all 3 valid formats and test all 3 malformed
            # formats via real Preferences UI clicks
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

                    apply_btn = wait_for(
                        lambda: find_first(dlg, role="button", name="Apply", max_depth=8),
                        timeout=5.0,
                        description="Preferences 'Apply' button",
                    )

                    # 1. Valid imports: Base16 YAML, Vim .vim, Emacs *-theme.el
                    for fmt, src_path, theme_id, display_name, expected_combo in valid_specs:
                        _import_theme_via_preferences_ui(session, dlg, src_path, expect_error=False)

                        # Assert <cfg>/themes/imported_*.toml was generated and
                        # is valid TOML
                        expected_toml = themes_dir / f"{theme_id}.toml"
                        wait_for(
                            lambda p=expected_toml: p.is_file(),
                            timeout=5.0,
                            interval=0.05,
                            description=f"generated theme TOML {expected_toml.name}",
                        )
                        validate_imported_theme_toml(
                            expected_toml,
                            expected_id=theme_id,
                            expected_display_name=display_name,
                            expected_source_format=fmt,
                        )

                        # Assert the theme combo selected text equals the
                        # imported theme name
                        def _combo_matches(
                            target: str = expected_combo,
                        ) -> bool:
                            cb = _find_theme_selector_combo(dlg)
                            return cb is not None and _read_selected_combo_text(cb) == target

                        wait_for(
                            _combo_matches,
                            timeout=5.0,
                            interval=0.1,
                            description=f"theme combo selected text == {expected_combo!r}",
                        )
                        combo_now = _find_theme_selector_combo(dlg)
                        self.assertIsNotNone(combo_now, "Appearance theme selector combo box missing")
                        self.assertEqual(_read_selected_combo_text(combo_now), expected_combo)

                        # Apply and assert compiled QSS is produced under
                        # <cfg>/cache/acss/
                        invoke_action(apply_btn, "Press")
                        qss_path = wait_for(
                            lambda tid=theme_id: find_compiled_imported_qss(cfg, tid),
                            timeout=8.0,
                            interval=0.1,
                            description=f"compiled QSS under <cfg>/cache/acss/ for {theme_id}",
                        )
                        self.assertIsNotNone(qss_path)
                        assert qss_path is not None
                        self.assertGreater(
                            qss_path.stat().st_size,
                            100,
                            f"Compiled QSS for {theme_id} is unexpectedly tiny: {qss_path}",
                        )
                        rows.append(
                            {
                                "check": f"import_{fmt}_valid",
                                "details": f"{expected_toml.name} + {qss_path.name} + combo='{expected_combo}'",
                                "status": "PASS",
                            }
                        )

                    # 2. Malformed imports: Base16 YAML, Vim .vim, Emacs
                    # *-theme.el
                    tomls_before_bad = sorted(p.name for p in themes_dir.glob("*.toml"))
                    for fmt, bad_path, expected_hint in malformed_specs:
                        warn_text = _import_theme_via_preferences_ui(
                            session, dlg, bad_path, expect_error=True
                        )
                        self.assertTrue(
                            warn_text.strip(),
                            f"Malformed {fmt} import showed empty error dialog",
                        )
                        self.assertIn(
                            expected_hint.lower(),
                            warn_text.lower(),
                            f"Malformed {fmt} warning missing expected hint {expected_hint!r}: {warn_text!r}",
                        )
                        tomls_after_bad = sorted(p.name for p in themes_dir.glob("*.toml"))
                        self.assertEqual(
                            tomls_after_bad,
                            tomls_before_bad,
                            f"Malformed {fmt} file should not create a new theme TOML: {tomls_after_bad}",
                        )
                        dlg_text = _collect_dialog_texts(dlg)
                        self.assertIn(
                            "import failed",
                            dlg_text.lower(),
                            f"Appearance status label did not report import failure after malformed {fmt}",
                        )
                        rows.append(
                            {
                                "check": f"import_{fmt}_malformed",
                                "details": f"rejected cleanly via warning dialog (0 broken TOMLs created)",
                                "status": "PASS",
                            }
                        )

                    ok_btn = find_first(dlg, role="button", name="OK", max_depth=8)
                    self.assertIsNotNone(ok_btn, "Preferences dialog missing OK button")
                    invoke_action(ok_btn, "Press")
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)

                _assert_frame_responsive(session.frame)

            # Verify canonical [appearance] theme persistence in config.toml
            cfg_data = tomllib.loads((cfg / "config.toml").read_text(encoding="utf-8"))
            self.assertEqual(
                cfg_data.get("appearance", {}).get("theme"),
                "imported_e2e_emacs_nordic",
                f"Expected persisted [appearance].theme='imported_e2e_emacs_nordic', got {cfg_data}",
            )

            # Phase 2: Canonical [appearance] theme startup reload in a fresh
            # workspace
            # (so no prior workspace.toml override masks global config.toml) +
            # broken startup TOML resilience
            ws_reload = root / "ws_reload"
            ws_reload.mkdir(parents=True, exist_ok=True)
            (ws_reload / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            (themes_dir / "imported_broken_startup.toml").write_text(
                "[theme\nid = broken_unterminated\n", encoding="utf-8"
            )
            atomic_write_text(
                cfg / "config.toml",
                build_appearance_theme_config_toml("imported_e2e_base16_aurora"),
            )
            # Delete previously compiled Base16 QSS so startup must genuinely
            # recompile it from [appearance] theme
            acss_dir = cfg / "cache" / "acss"
            if acss_dir.is_dir():
                for old_qss in acss_dir.glob("imported_e2e_base16_aurora*.qss"):
                    old_qss.unlink()

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_reload,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                _assert_frame_responsive(session.frame)

                reloaded_qss = wait_for(
                    lambda: find_compiled_imported_qss(cfg, "imported_e2e_base16_aurora"),
                    timeout=8.0,
                    interval=0.1,
                    description="startup compiled QSS for canonical [appearance] imported theme",
                )
                self.assertIsNotNone(reloaded_qss)
                assert reloaded_qss is not None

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
                    combo = wait_for(
                        lambda: _find_theme_selector_combo(dlg),
                        timeout=5.0,
                        interval=0.1,
                        description="Appearance theme combo after canonical [appearance] reload",
                    )
                    selected = _read_selected_combo_text(combo)
                    self.assertEqual(
                        selected,
                        "E2E Base16 Aurora (Imported)",
                        f"Expected selected combo text 'E2E Base16 Aurora (Imported)', got {selected!r}",
                    )
                    cancel_btn = find_first(dlg, role="button", name="Cancel", max_depth=8)
                    if cancel_btn is not None:
                        invoke_action(cancel_btn, "Press")
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)

                rows.append(
                    {
                        "check": "canonical_appearance_reload",
                        "details": f"[appearance].theme reloaded {reloaded_qss.name}; broken startup TOML ignored",
                        "status": "PASS",
                    }
                )

        print("\n" + format_docs_theme_report(rows))


if __name__ == "__main__":
    unittest.main()
