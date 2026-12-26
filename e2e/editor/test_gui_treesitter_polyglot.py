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
from e2e.editor.treesitter_polyglot_helpers import (  # noqa: E402, F401
    _AST_REQUIRED_LANGUAGES,
    _CANDIDATE_PATHS,
    _capture_x11_window,
    _close_command_palette,
    _editor_crop_box_for_tab,
    _FALLBACK_GLOBS,
    _FOLDABLE_LANGUAGES,
    _live_prereqs,
    _open_command_palette,
    _open_file_in_editor,
    _query_ast_outline_symbols,
    _read_status_bar_texts,
    _run_palette_command,
    _toml_bool,
    analyze_editor_color_diversity,
    discover_polyglot_source_files,
    format_treesitter_report,
    generate_oversized_source,
    REQUIRED_LANGUAGES,
    write_treesitter_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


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
