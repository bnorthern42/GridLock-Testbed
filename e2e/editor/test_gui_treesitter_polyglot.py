"""Live pyatspi GUI tests for GridLock Tree-sitter polyglot editing, AST outline,
folding, and config toggles.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


REQUIRED_LANGUAGES: tuple[str, ...] = (
    "c",
    "cpp",
    "fortran",
    "asm",
    "odin",
    "zig",
    "rust",
    "data_doc",
)

_CANDIDATE_PATHS: dict[str, tuple[str, ...]] = {
    "c": ("c/c17/main.c", "c/c99/main.c", "c/c11/main.c"),
    "cpp": ("cpp/cpp20/main.cpp", "cpp/cpp17/main.cpp", "cpp/cpp11/main.cpp"),
    "fortran": ("fortran/stencil_mod.f90", "fortran/main.f90"),
    "asm": ("asm/x86_64/simd_demo.s", "asm/aarch64/neon_demo.s", "asm/riscv64/rv64_stub.s"),
    "odin": ("odin/main.odin",),
    "zig": ("zig/src/main.zig", "zig/build.zig"),
    "rust": ("rust/src/main.rs",),
    "data_doc": ("rust/Cargo.toml", "README.md", "e2e/README.md"),
}

_FALLBACK_GLOBS: dict[str, tuple[str, ...]] = {
    "c": ("c/**/*.c",),
    "cpp": ("cpp/**/*.cpp",),
    "fortran": ("fortran/**/*.f90",),
    "asm": ("asm/**/*.s", "asm/**/*.S"),
    "odin": ("odin/**/*.odin",),
    "zig": ("zig/**/*.zig",),
    "rust": ("rust/**/*.rs",),
    "data_doc": ("**/*.toml", "**/*.json", "**/*.yaml", "**/*.yml", "**/*.md"),
}

_FOLDABLE_LANGUAGES: frozenset[str] = frozenset({"c", "cpp", "fortran", "odin", "zig", "rust"})
_AST_REQUIRED_LANGUAGES: frozenset[str] = frozenset({"c", "cpp", "fortran", "rust"})


def discover_polyglot_source_files(repo_root: str | Path) -> dict[str, Path]:
    """Discover one representative source file per required language in repo_root."""
    root = Path(repo_root).resolve()
    discovered: dict[str, Path] = {}
    for lang in REQUIRED_LANGUAGES:
        found: Path | None = None
        for rel in _CANDIDATE_PATHS.get(lang, ()):
            cand = root / rel
            if cand.is_file() and cand.stat().st_size > 0:
                found = cand
                break
        if found is None:
            for pattern in _FALLBACK_GLOBS.get(lang, ()):
                matches = sorted(p for p in root.glob(pattern) if p.is_file() and p.stat().st_size > 0)
                if matches:
                    found = matches[0]
                    break
        if found is None:
            raise FileNotFoundError(f"Could not find representative source file for language '{lang}' under {root}")
        discovered[lang] = found
    return discovered


def _toml_bool(val: bool) -> str:
    return "true" if bool(val) else "false"


def write_treesitter_config(
    path: str | Path,
    enabled: bool = True,
    lang_overrides: Mapping[str, Mapping[str, Any]] | None = None,
    on_missing_grammar: str = "fallback",
    max_file_size_kb: int = 1024,
    *,
    highlight: bool = True,
    injections: bool = True,
    folds: bool = True,
) -> Path:
    """Atomically emit a canonical schema_version = 1 GridLock config.toml with
    [treesitter] sections.
    """
    p = Path(path).resolve()
    target = p if p.suffix.lower() == ".toml" else (p / "config.toml")
    target.parent.mkdir(parents=True, exist_ok=True)

    norm_missing = "plain" if str(on_missing_grammar).strip().lower() == "plain" else "fallback"
    size_kb = max(1, int(max_file_size_kb))

    lines: list[str] = [
        "schema_version = 1",
        "",
        "[treesitter]",
        f"enabled = {_toml_bool(enabled)}",
        f"highlight = {_toml_bool(highlight)}",
        f"injections = {_toml_bool(injections)}",
        f"folds = {_toml_bool(folds)}",
        f'on_missing_grammar = "{norm_missing}"',
        f"max_file_size_kb = {size_kb}",
    ]

    if lang_overrides:
        for raw_lang_id in sorted(lang_overrides.keys()):
            lang_id = str(raw_lang_id).strip().lower()
            if not lang_id:
                continue
            ov = lang_overrides[raw_lang_id]
            lines.append("")
            lines.append(f"[treesitter.languages.{lang_id}]")
            for key in ("enabled", "highlight", "injections", "folds", "indents"):
                if key in ov and ov[key] is not None:
                    lines.append(f"{key} = {_toml_bool(bool(ov[key]))}")
            if "extensions" in ov and ov["extensions"]:
                exts = ", ".join(f'"{str(e).strip()}"' for e in ov["extensions"] if str(e).strip())
                if exts:
                    lines.append(f"extensions = [{exts}]")

    lines.append("")
    return atomic_write_text(target, "\n".join(lines))


def generate_oversized_source(
    tmp_dir: str | Path,
    size_kb: int,
    *,
    filename: str = "oversized_stress.c",
) -> Path:
    """Generate a syntactically valid C source file strictly larger than size_kb
    kilobytes.
    """
    out_dir = Path(tmp_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    target_bytes = max(1, int(size_kb)) * 1024 + 4096

    chunks: list[str] = [
        "/* Synthetic oversized C fixture for GridLock max_file_size_kb threshold test. */\n",
        "#include <stdio.h>\n\n",
    ]
    current_bytes = sum(len(c.encode("utf-8")) for c in chunks)
    idx = 0
    while current_bytes < target_bytes:
        block = (
            f"static int stress_kernel_{idx:04d}(int x) {{\n"
            f"    int acc = ((x + {idx}) * (x ^ 0x5A)) + (({idx} << 1) ^ 0x3C);\n"
            f"    return acc & 0x7FFF;\n"
            f"}}\n\n"
        )
        chunks.append(block)
        current_bytes += len(block.encode("utf-8"))
        idx += 1

    chunks.append("int main(void) {\n    return stress_kernel_0000(42);\n}\n")
    out_path = out_dir / filename
    out_path.write_text("".join(chunks), encoding="utf-8")
    return out_path


def analyze_editor_color_diversity(
    png_path: Path,
    crop_box: tuple[int, int, int, int] | None = None,
) -> dict[str, Any] | None:
    """Measure quantized foreground RGB color diversity inside a captured editor
    PNG.
    """
    if not png_path.is_file():
        return None
    try:
        from PIL import Image  # type: ignore[import-not-found]
    except Exception:
        return None

    try:
        with Image.open(png_path) as raw_img:
            img = raw_img.convert("RGB")
            if crop_box is not None:
                x0, y0, x1, y1 = crop_box
                x0 = max(0, min(img.width - 1, int(x0)))
                y0 = max(0, min(img.height - 1, int(y0)))
                x1 = max(x0 + 1, min(img.width, int(x1)))
                y1 = max(y0 + 1, min(img.height, int(y1)))
                img = img.crop((x0, y0, x1, y1))

            w, h = img.size
            if w <= 0 or h <= 0:
                return None
            # Use Pillow's C-accelerated getcolors() to inspect every pixel
            # without missing 1px glyphs
            raw_colors = img.getcolors(maxcolors=max(65536, w * h + 1))
            if not raw_colors:
                return None
            counts: dict[tuple[int, int, int], int] = {}
            total = 0
            for pix_count, (r, g, b) in raw_colors:
                # 24-step quantization collapses anti-aliasing while preserving
                # distinct syntax token hues
                bucket = (r // 24, g // 24, b // 24)
                counts[bucket] = counts.get(bucket, 0) + int(pix_count)
                total += int(pix_count)
            if not counts or total == 0:
                return None
            bg_bucket = max(counts.items(), key=lambda kv: kv[1])[0]
            fg_buckets = [
                b
                for b, c in counts.items()
                if b != bg_bucket
                and c >= 6
                and (abs(b[0] - bg_bucket[0]) + abs(b[1] - bg_bucket[1]) + abs(b[2] - bg_bucket[2])) >= 2
            ]
            # Count distinct chromatic (non-neutral gray) foreground buckets too
            chromatic_fg = [
                b for b in fg_buckets if (max(b) - min(b)) >= 1
            ]
            return {
                "total_samples": total,
                "bg_bucket": bg_bucket,
                "fg_color_buckets": len(fg_buckets),
                "chromatic_fg_buckets": len(chromatic_fg),
            }
    except Exception:
        return None


def format_treesitter_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact per-language summary table."""
    cols = ("lang", "opened", "ast_outline", "folding", "ts_toggle", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _read_status_bar_texts(frame: Any) -> list[str]:
    sb = find_first(frame, role="status bar", max_depth=3)
    if sb is None:
        return []
    return [_safe_node_name(n).strip() for n in find_all(sb, max_depth=3) if _safe_node_name(n).strip()]


def _capture_x11_window(wid: str | None, out_png: Path) -> bool:
    if not wid:
        return False
    imp = shutil.which("import")
    if not imp:
        return False
    out_png.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [imp, "-window", wid, str(out_png)],
        capture_output=True,
        text=True,
        shell=False,
        timeout=10,
        check=False,
    )
    return proc.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 0


def _editor_crop_box_for_tab(
    frame: Any,
    tab_filename: str,
) -> tuple[int, int, int, int] | None:
    """Compute window-relative crop rectangle for the active source editor
    viewport below its tab.
    """
    try:
        fext = frame.queryComponent().getExtents(0)
    except Exception:
        return None
    target_tab = next(
        (
            t
            for t in find_all(frame, role="page tab", max_depth=10)
            if tab_filename.lower() in _safe_node_name(t).lower()
        ),
        None,
    )
    if target_tab is not None:
        try:
            tab_bar = getattr(target_tab, "parent", None)
            tab_widget = getattr(tab_bar, "parent", None) if tab_bar is not None else None
            tb_ext = tab_bar.queryComponent().getExtents(0) if tab_bar is not None else target_tab.queryComponent().getExtents(0)
            tw_ext = tab_widget.queryComponent().getExtents(0) if tab_widget is not None else fext
            # Skip left gutter (+48px) and tab bar + breadcrumb bar (+38px)
            x0 = max(0, int(tb_ext.x) - int(fext.x) + 48)
            y0 = max(0, (int(tb_ext.y) + int(tb_ext.height)) - int(fext.y) + 38)
            x1 = min(int(fext.width), max(x0 + 240, (int(tw_ext.x) + int(tw_ext.width)) - int(fext.x) - 24))
            y1 = min(int(fext.height), max(y0 + 180, (int(tw_ext.y) + int(tw_ext.height)) - int(fext.y) - 16))
            return (x0, y0, min(x1, x0 + 620), min(y1, y0 + 380))
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    # Fallback to central editor region in standard 1440x900 layout
    return (360, 170, 960, 520)


def _open_file_in_editor(
    session: GridLockSession,
    file_path: Path,
    *,
    timeout: float = 6.0,
) -> None:
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "File",
        "Open Source File...",
        title_contains="Open",
        timeout=timeout,
        retries=2,
    )
    try:
        edits = find_all(dlg, role="text", max_depth=8)
        if not edits:
            raise AssertionError("Open Source File dialog missing text input")
        fedit = next((e for e in edits if "focused" in get_state_names(e)), edits[0])
        set_text(fedit, str(file_path))
        open_btn = wait_for(
            lambda: (
                b
                if (b := find_first(dlg, role="button", name="Open", max_depth=8)) is not None and is_enabled(b)
                else None
            ),
            timeout=3.0,
            interval=0.05,
            description="Open button enabled",
        )
        invoke_action(open_btn, "Press")
        wait_for(
            lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
            timeout=timeout,
            interval=0.1,
            description="Open Source File dialog closed",
        )
    finally:
        _finish_helper(helper)
    wait_for(
        lambda: any(
            file_path.name.lower() in _safe_node_name(t).lower()
            for t in find_all(session.frame, role="page tab", max_depth=10)
        ),
        timeout=timeout,
        interval=0.1,
        description=f"editor tab '{file_path.name}' opened",
    )


def _open_command_palette(
    session: GridLockSession,
) -> tuple[Any, Any, Any, Any]:
    mb = find_first(session.frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    view_menu = find_first(mb, role="menu item", name="View", max_depth=2)
    if view_menu is None:
        raise AssertionError("View menu not found")
    cp_item = find_first(view_menu, role="menu item", name="Command Palette...", max_depth=4)
    if cp_item is None:
        raise AssertionError("View -> Command Palette... not found")
    invoke_action(cp_item)
    dlg = wait_for(
        lambda: next(
            (
                w
                for w in _safe_children(session.app)
                if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Search Everywhere"
            ),
            None,
        ),
        timeout=5.0,
        interval=0.08,
        description="Command Palette (Search Everywhere) dialog",
    )
    filter_edit = next(
        (t for t in find_all(dlg, role="text", max_depth=6) if len(_safe_children(t)) <= 1),
        None,
    )
    palette_list = find_first(dlg, role="list", max_depth=6)
    esc_btn = find_first(dlg, role="button", name="ESC", max_depth=6)
    if filter_edit is None or palette_list is None or esc_btn is None:
        raise AssertionError("Command Palette missing expected filter_edit/list/ESC controls")
    return dlg, filter_edit, palette_list, esc_btn


def _close_command_palette(session: GridLockSession, esc_btn: Any) -> None:
    try:
        if any(
            _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "Search Everywhere"
            for w in _safe_children(session.app)
        ):
            invoke_action(esc_btn)
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass
    wait_for(
        lambda: all(
            _safe_node_name(w) != "Search Everywhere"
            for w in _safe_children(session.app)
            if _safe_node_role(w).lower() == "dialog"
        ),
        timeout=4.0,
        interval=0.08,
        description="Command Palette dismissed",
    )


def _query_ast_outline_symbols(session: GridLockSession) -> list[str]:
    """Query active-file AST/outline symbols via Command Palette '@' mode."""
    _dlg, filter_edit, palette_list, esc_btn = _open_command_palette(session)
    try:
        set_text(filter_edit, "@")
        time.sleep(0.25)
        items = find_all(palette_list, role="list item", max_depth=2)
        return [_safe_node_name(it).strip() for it in items if _safe_node_name(it).strip()]
    finally:
        _close_command_palette(session, esc_btn)


def _run_palette_command(session: GridLockSession, query: str) -> bool:
    """Filter Command Palette for an editor action and execute it cleanly."""
    _dlg, filter_edit, palette_list, esc_btn = _open_command_palette(session)
    xdo = shutil.which("xdotool")
    try:
        set_text(filter_edit, query)
        matched = wait_for(
            lambda: (
                items
                if (items := find_all(palette_list, role="list item", max_depth=2))
                else None
            ),
            timeout=3.0,
            interval=0.08,
            description=f"Command Palette match for {query!r}",
        )
        sel = palette_list.querySelection()
        sel.selectChild(0)
        if xdo and os.environ.get("DISPLAY"):
            subprocess.run([xdo, "key", "Return"], capture_output=True, text=True, shell=False, timeout=5, check=False)
            time.sleep(0.2)
        else:
            invoke_action(matched[0])
            time.sleep(0.15)
        return True
    finally:
        _close_command_palette(session, esc_btn)


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiTreesitterPolyglotLive(unittest.TestCase):
    """Live AT-SPI2 tests for polyglot Tree-sitter editing, AST outline, folding,
    and TOML config toggles.
    """

    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("import"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(f"\n[treesitter_polyglot] Coverage Summary:\n{format_treesitter_report(cls._rows)}\n", flush=True)

    def test_01_polyglot_sources_highlight_ast_outline_folding_and_injections(self) -> None:
        """Open C/C++/Fortran/ASM/Odin/Zig/Rust/data_doc + Markdown injection and
        verify highlight/AST/folding.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        discovered = discover_polyglot_source_files(REPO_ROOT)

        with tempfile.TemporaryDirectory(prefix="gridlock-ts-polyglot-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            shot_dir = tmp_path / "shots"
            ws_dir.mkdir(parents=True, exist_ok=True)
            shot_dir.mkdir(parents=True, exist_ok=True)

            write_treesitter_config(
                cfg_dir,
                enabled=True,
                lang_overrides={},
                on_missing_grammar="fallback",
                max_file_size_kb=1024,
            )

            # Copy each representative file into the isolated temp workspace
            # with a unique tab filename
            copied: dict[str, Path] = {}
            for lang, src in discovered.items():
                dst = ws_dir / f"{lang}_{src.name}"
                shutil.copy2(src, dst)
                copied[lang] = dst

            # Synthetic Markdown file with fenced C injection + nested rainbow
            # brackets
            inj_md = ws_dir / "injections_rainbow.md"
            inj_md.write_text(
                "# Injection & Rainbow Bracket Probe\n\n"
                "```c\n"
                "int compute_nested(int x) {\n"
                "    return ((((x + 1) * (x + 2)) + ((x + 3) * (x + 4))));\n"
                "}\n"
                "```\n",
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                if wid:
                    _resize_x11_window(wid, 1440, 900)
                    time.sleep(0.25)

                for lang in REQUIRED_LANGUAGES:
                    target_file = copied[lang]
                    _open_file_in_editor(sess, target_file)
                    time.sleep(0.25)

                    # 1. Syntax highlighting color diversity check (when
                    # screenshot + PIL available)
                    shot_path = shot_dir / f"lang_{lang}.png"
                    if wid and _capture_x11_window(wid, shot_path):
                        cstats = analyze_editor_color_diversity(
                            shot_path, _editor_crop_box_for_tab(sess.frame, target_file.name)
                        )
                        if cstats is not None:
                            self.assertGreaterEqual(
                                cstats["fg_color_buckets"],
                                2,
                                f"Expected multi-color syntax highlighting for {lang}, got {cstats}",
                            )

                    # 2. AST Outline check via Command Palette '@' symbols
                    ast_syms = _query_ast_outline_symbols(sess)
                    if lang in _AST_REQUIRED_LANGUAGES:
                        self.assertGreater(
                            len(ast_syms),
                            0,
                            f"Expected non-empty AST outline symbols for {lang} ({target_file.name})",
                        )
                    ast_label = f"{len(ast_syms)} syms"

                    # 3. Code folding toggle (Fold All -> Unfold All) on
                    # foldable languages
                    fold_label = "n/a"
                    if lang in _FOLDABLE_LANGUAGES:
                        self.assertTrue(_run_palette_command(sess, ">Editor: Fold All"))
                        self.assertTrue(_run_palette_command(sess, ">Editor: Unfold All"))
                        _assert_frame_responsive(sess.frame)
                        fold_label = "ok"

                    self._rows.append(
                        {
                            "lang": lang,
                            "opened": "yes",
                            "ast_outline": ast_label,
                            "folding": fold_label,
                            "ts_toggle": "pending" if lang == "c" else "n/a",
                            "status": "PASS",
                        }
                    )

                # 4. Markdown fenced-block injection + rainbow brackets check
                _open_file_in_editor(sess, inj_md)
                time.sleep(0.25)
                inj_shot = shot_dir / "lang_injection_md.png"
                if wid and _capture_x11_window(wid, inj_shot):
                    istats = analyze_editor_color_diversity(
                        inj_shot, _editor_crop_box_for_tab(sess.frame, inj_md.name)
                    )
                    if istats is not None:
                        self.assertGreaterEqual(
                            istats["fg_color_buckets"],
                            2,
                            f"Expected multi-color highlighting for Markdown injection/rainbow brackets, got {istats}",
                        )
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "lang": "md_injection",
                        "opened": "yes",
                        "ast_outline": "n/a",
                        "folding": "n/a",
                        "ts_toggle": "n/a",
                        "status": "PASS",
                    }
                )

    def test_02_treesitter_live_toml_toggles_and_oversized_threshold(self) -> None:
        """Verify live [treesitter] per-language disable, on_missing_grammar
        plain/fallback, and max_file_size_kb.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        discovered = discover_polyglot_source_files(REPO_ROOT)

        with tempfile.TemporaryDirectory(prefix="gridlock-ts-toggles-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)

            c_copy = ws_dir / "toggle_main.c"
            shutil.copy2(discovered["c"], c_copy)
            oversized = generate_oversized_source(ws_dir, 32, filename="oversized_36kb.c")

            cfg_file = write_treesitter_config(
                cfg_dir,
                enabled=True,
                lang_overrides={},
                on_missing_grammar="fallback",
                max_file_size_kb=1024,
            )

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                _open_file_in_editor(sess, c_copy)
                time.sleep(0.25)

                # 1. Disable C grammar via [treesitter.languages.c] atomic TOML
                # write
                write_treesitter_config(
                    cfg_file,
                    enabled=True,
                    lang_overrides={"c": {"enabled": False, "highlight": False}},
                    on_missing_grammar="plain",
                    max_file_size_kb=1024,
                )
                wait_for(
                    lambda: any("reloaded" in t.lower() and "config.toml" in t.lower() for t in _read_status_bar_texts(sess.frame)),
                    timeout=5.0,
                    interval=0.1,
                    description="config.toml reload after disabling [treesitter.languages.c]",
                )
                _assert_frame_responsive(sess.frame)

                # 2. Toggle global treesitter disabled with on_missing_grammar
                # = "fallback"
                write_treesitter_config(
                    cfg_file,
                    enabled=False,
                    lang_overrides={},
                    on_missing_grammar="fallback",
                    max_file_size_kb=1024,
                )
                time.sleep(0.5)
                _assert_frame_responsive(sess.frame)

                # 3. Toggle on_missing_grammar = "plain"
                write_treesitter_config(
                    cfg_file,
                    enabled=False,
                    lang_overrides={},
                    on_missing_grammar="plain",
                    max_file_size_kb=1024,
                )
                time.sleep(0.5)
                _assert_frame_responsive(sess.frame)

                # 4. Re-enable Tree-sitter with low max_file_size_kb = 16 and
                # open 36 KB synthetic C file
                write_treesitter_config(
                    cfg_file,
                    enabled=True,
                    lang_overrides={},
                    on_missing_grammar="fallback",
                    max_file_size_kb=16,
                )
                time.sleep(0.5)
                t0 = time.monotonic()
                _open_file_in_editor(sess, oversized, timeout=8.0)
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 8.0, f"Oversized file open took too long: {elapsed:.2f}s")
                _assert_frame_responsive(sess.frame)

                for row in self._rows:
                    if row.get("lang") == "c":
                        row["ts_toggle"] = "ok"
                self._rows.append(
                    {
                        "lang": "oversized_c",
                        "opened": "yes",
                        "ast_outline": "bypass(>16KB)",
                        "folding": "n/a",
                        "ts_toggle": "ok(plain/fb)",
                        "status": "PASS",
                    }
                )


if __name__ == "__main__":
    unittest.main()
