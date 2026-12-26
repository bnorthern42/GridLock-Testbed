"""Helper utilities for e2e/profiler/test_gui_docs_tutorial_and_theme_import.py."""

from __future__ import annotations

import re
import sys
import tomllib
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
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _find_visible_dialogs,
    _finish_helper,
)
from e2e.profiler.test_gui_caliper_reports import (  # noqa: E402
    _click_button_async,
    _complete_open_file_dialog,
)
from e2e.pyatspi_smoke import _safe_node_name, _safe_node_role  # noqa: E402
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
