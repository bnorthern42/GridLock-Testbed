"""Live AT-SPI2 mixin test covering the remaining 11 Preferences pages (T-049).

Mixed into ``TestGuiAllDialogsLive`` in ``e2e/chrome/test_gui_all_dialogs.py``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.all_dialogs_helpers import (  # noqa: E402
    _is_showing,
    audit_prefs_pages_coverage,
    count_interactive_controls,
    REMAINING_ELEVEN_PREFS_PAGES,
)
from e2e.common.atspi_primitives import _safe_node_name  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.sessions_resilience_helpers import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
    find_visible_dialog,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


def _click_prefs_category(dlg: Any, label: str) -> bool:
    """Click a category cell in ``Preferences categories`` tree.

    Returns ``True`` if the category exists and was clicked, ``False`` if
    absent (e.g. ``Docsets`` when Qt SQLite indexing is compiled out).
    """
    import pyatspi  # type: ignore[import-not-found]

    cat_tree = find_first(
        dlg, role="tree", name="Preferences categories", max_depth=6
    )
    if cat_tree is None:
        raise AssertionError("Preferences categories tree not found")
    cell = next(
        (
            c
            for c in find_all(cat_tree, role="table cell", max_depth=5)
            if _safe_node_name(c).strip() == label
        ),
        None,
    )
    if cell is None:
        return False
    cbb = cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    tbb = cat_tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    cx = max(24, int(cbb.x + min(48, max(12, cbb.width // 2))))
    cy = max(24, int(max(tbb.y + 8, cbb.y + cbb.height // 2)))
    if shutil.which("xdotool"):
        subprocess.run(
            ["xdotool", "mousemove", str(cx), str(cy), "click", "1"],
            check=False,
        )
    else:
        invoke_action(cell)
    time.sleep(0.2)
    return True


def _count_showing_page_controls(dlg: Any) -> int:
    """Count showing interactive widgets inside the active Preferences page."""
    roles = (
        "push button",
        "button",
        "check box",
        "combo box",
        "spin button",
        "text",
        "table",
        "list",
    )
    total = 0
    for role in roles:
        for node in find_all(dlg, role=role, max_depth=14):
            if _is_showing(node):
                total += 1
    return total


class AllDialogsPrefsPagesCasesMixin:
    """Mixin verifying navigation and controls across remaining 11 Prefs pages."""

    def test_06_remaining_eleven_preferences_pages_navigation_and_controls(
        self: Any,
    ) -> None:
        """Navigate all 11 remaining Preferences pages and exercise controls."""
        gridlock_bin = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT
        )
        assert gridlock_bin is not None

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl-prefs11-") as td:
                root = Path(td).resolve()
                cfg = root / "cfg"
                ws = root / "ws"
                cfg.mkdir()
                ws.mkdir()
                (ws / "main.c").write_text(
                    "int main(void) { return 0; }\n", encoding="utf-8"
                )

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    assert sess.pid is not None
                    _assert_frame_responsive(sess.frame)

                    dlg, helper = _open_menu_dialog(
                        sess.app,
                        sess.frame,
                        sess.pid,
                        "Edit",
                        "Preferences...",
                        title_contains="Preferences",
                        timeout=8.0,
                    )
                    visited: dict[str, int] = {}
                    skipped_optional: list[str] = []
                    try:
                        for page_name in REMAINING_ELEVEN_PREFS_PAGES:
                            found = _click_prefs_category(dlg, page_name)
                            if not found:
                                if page_name == "Docsets":
                                    skipped_optional.append(page_name)
                                    continue
                                self.fail(
                                    f"Required Preferences category {page_name!r} "
                                    "missing from Preferences categories tree"
                                )
                            ctrl_count = _count_showing_page_controls(dlg)
                            self.assertGreater(
                                ctrl_count,
                                0,
                                f"Preferences -> {page_name!r} rendered 0 showing controls",
                            )
                            visited[page_name] = ctrl_count

                            # Exercise a safe, reversible interaction on
                            # representative pages.
                            if page_name == "Keybindings":
                                filt = next(
                                    (
                                        e
                                        for e in find_all(
                                            dlg, role="text", max_depth=12
                                        )
                                        if _is_showing(e) and is_enabled(e)
                                    ),
                                    None,
                                )
                                if filt is not None:
                                    set_text(filt, "Breakpoint")
                                    time.sleep(0.1)
                                    set_text(filt, "")
                            elif page_name in ("Toolbar", "Behavior", "Git"):
                                cb = next(
                                    (
                                        c
                                        for c in find_all(
                                            dlg, role="check box", max_depth=14
                                        )
                                        if _is_showing(c) and is_enabled(c)
                                    ),
                                    None,
                                )
                                if cb is not None:
                                    before_chk = is_checked(cb)
                                    invoke_action(cb)
                                    wait_for(
                                        lambda c=cb, b=before_chk: is_checked(c)
                                        != b,
                                        timeout=2.0,
                                        interval=0.05,
                                        description=f"{page_name} checkbox toggled",
                                    )
                                    invoke_action(cb)

                        ok, errs = audit_prefs_pages_coverage(
                            visited, skipped_optional=skipped_optional
                        )
                        self.assertTrue(
                            ok, f"Preferences 11-page coverage failed: {errs}"
                        )
                        self.assertGreater(
                            count_interactive_controls(dlg)["total"], 0
                        )

                        cancel_btn = find_first(
                            dlg, role="push button", name="Cancel", max_depth=10
                        ) or find_first(
                            dlg, role="button", name="Cancel", max_depth=10
                        )
                        self.assertIsNotNone(cancel_btn, "Preferences Cancel missing")
                        invoke_action(cancel_btn)
                        wait_for(
                            lambda: find_visible_dialog(
                                sess.app, sess.frame, title_contains="Preferences"
                            )
                            is None,
                            timeout=5.0,
                            interval=0.1,
                            description="Preferences dismissed via Cancel",
                        )
                    finally:
                        _dismiss_dialogs(sess.app, sess.frame)
                        _finish_helper(helper)
                    _assert_frame_responsive(sess.frame)
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa
