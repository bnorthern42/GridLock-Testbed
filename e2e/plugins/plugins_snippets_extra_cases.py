"""Live E2E mixin for multi-tabstop snippet expansion and snippets.d/ layering.

Mixed into ``TestGuiPluginsAndSnippetsLive`` in
``e2e/plugins/test_gui_plugins_and_snippets.py``.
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

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    wait_for,
)
from e2e.plugins.plugins_snippets_helpers import (  # noqa: E402
    create_temp_lua_workspace,
)
from e2e.pyatspi_smoke import resolve_gridlock_bin  # noqa: E402


GLOBAL_SNIPPETS_D_PACK = """\
[pack]
slug = "layer_base"
title = "E2E Global Base Pack"
version = "1.0.0"

[[snippets]]
prefix = "gltab"
name = "E2E Multi Tabstop Decl"
language = "cpp"
body = "${1:def_type} ${2:var_name} = $0;"

[[snippets]]
prefix = "gllayer"
name = "E2E Layered Override"
language = "cpp"
body = "int from_global_layer = 100;"
"""

WORKSPACE_SNIPPETS_D_PACK = """\
[pack]
slug = "layer_ws"
title = "E2E Workspace Override Pack"
version = "1.0.0"

[[snippets]]
prefix = "gllayer"
name = "E2E Layered Override"
language = "cpp"
body = "int from_workspace_layer = 999;"
"""


def write_layered_snippet_packs(config_dir: Path, workspace_dir: Path) -> dict[str, Path]:
    """Write global and workspace ``snippets.d/`` TOML packs for layering tests.

    Args:
        config_dir: Isolated GridLock config directory.
        workspace_dir: Isolated temporary workspace directory.

    Returns:
        Dict mapping ``"global_pack"`` and ``"workspace_pack"`` to file paths.
    """
    global_dir = config_dir / "snippets.d"
    ws_dir = workspace_dir / ".gridlock" / "snippets.d"
    global_dir.mkdir(parents=True, exist_ok=True)
    ws_dir.mkdir(parents=True, exist_ok=True)
    global_pack = global_dir / "snippets-layer-base.toml"
    ws_pack = ws_dir / "snippets-layer-ws.toml"
    global_pack.write_text(GLOBAL_SNIPPETS_D_PACK, encoding="utf-8")
    ws_pack.write_text(WORKSPACE_SNIPPETS_D_PACK, encoding="utf-8")
    return {"global_pack": global_pack, "workspace_pack": ws_pack}


class PluginsSnippetsExtraCasesMixin:
    """Mixin verifying $1/$2/$0 + ${1:default} multi-tabstop snippets and snippets.d/ layering."""

    def test_05_multi_tabstop_snippets_and_snippets_d_layering(self: Any) -> None:
        """Expand multi-tabstop ${1:default}/$2/$0 snippet (default + custom) and
        verify workspace snippets.d/ overrides global snippets.d/.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to trigger and tab through multi-tabstop snippets")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.chrome.test_gui_chrome_and_menus import _find_x11_window_id
        from e2e.editor.test_gui_treesitter_polyglot import _open_file_in_editor

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-snip-tabstop-") as tmp:
                ws = create_temp_lua_workspace(tmp, valid=True)
                write_layered_snippet_packs(ws["config_dir"], ws["workspace_dir"])
                gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws["workspace_dir"],
                    extra_args=["--config-dir", str(ws["config_dir"])],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _open_file_in_editor(session, ws["source_file"], timeout=8.0)
                    wid = _find_x11_window_id(session.pid or 0)
                    if wid:
                        subprocess.run(["xdotool", "windowactivate", "--sync", wid], shell=False, check=False)
                        time.sleep(0.15)

                    fbb = session.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    ex = int(fbb.x + fbb.width // 2)
                    ey = int(fbb.y + fbb.height // 3)
                    subprocess.run(["xdotool", "mousemove", str(ex), str(ey), "click", "1"], shell=False, check=False)
                    time.sleep(0.15)

                    # Move to fresh line inside main()
                    subprocess.run(["xdotool", "key", "ctrl+Home"], shell=False, check=False)
                    time.sleep(0.08)
                    subprocess.run(["xdotool", "key", "Down", "Down", "Down", "End", "Return"], shell=False, check=False)
                    time.sleep(0.1)

                    # 1. Expand gltab: keep ${1:def_type} default via Tab, fill $2 and $0.
                    subprocess.run(["xdotool", "type", "--delay", "25", "gltab"], shell=False, check=False)
                    time.sleep(0.2)
                    subprocess.run(["xdotool", "key", "ctrl+space"], shell=False, check=False)
                    time.sleep(0.35)
                    subprocess.run(["xdotool", "key", "Return"], shell=False, check=False)
                    time.sleep(0.2)
                    # Tab past ${1:def_type} preserving default text
                    subprocess.run(["xdotool", "key", "Tab"], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "type", "--delay", "25", "my_val"], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "key", "Tab"], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "type", "--delay", "25", "777"], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "key", "End", "Return"], shell=False, check=False)
                    time.sleep(0.1)

                    # 2. Expand gltab again: overwrite ${1:def_type} with double, fill $2 and $0.
                    subprocess.run(["xdotool", "type", "--delay", "25", "gltab"], shell=False, check=False)
                    time.sleep(0.2)
                    subprocess.run(["xdotool", "key", "ctrl+space"], shell=False, check=False)
                    time.sleep(0.35)
                    subprocess.run(["xdotool", "key", "Return"], shell=False, check=False)
                    time.sleep(0.2)
                    subprocess.run(["xdotool", "type", "--delay", "25", "double"], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "key", "Tab"], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "type", "--delay", "25", "ratio"], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "key", "Tab"], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "type", "--delay", "25", "3.5"], shell=False, check=False)
                    time.sleep(0.15)
                    subprocess.run(["xdotool", "key", "End", "Return"], shell=False, check=False)
                    time.sleep(0.1)

                    # 3. Expand gllayer: workspace snippets.d/ pack must override global snippets.d/.
                    subprocess.run(["xdotool", "type", "--delay", "25", "gllayer"], shell=False, check=False)
                    time.sleep(0.2)
                    subprocess.run(["xdotool", "key", "ctrl+space"], shell=False, check=False)
                    time.sleep(0.35)
                    subprocess.run(["xdotool", "key", "Return"], shell=False, check=False)
                    time.sleep(0.2)

                    subprocess.run(["xdotool", "key", "ctrl+s"], shell=False, check=False)
                    # Wait for workspace snippets.d/ override to save first, then strictly assert
                    # multi-tabstop $1/$2/$0 expansion accuracy on disk.
                    saved_text = wait_for(
                        lambda: (
                            txt
                            if "from_workspace_layer = 999;"
                            in (txt := ws["source_file"].read_text(encoding="utf-8", errors="replace"))
                            else None
                        ),
                        timeout=6.0,
                        interval=0.15,
                        description="Workspace snippets.d/ override saved on disk",
                    )
                    self.assertNotIn("from_global_layer", saved_text)
                    self.assertIn(
                        "def_type my_val = 777;",
                        saved_text,
                        "Multi-tabstop ${1:default}/$2/$0 misaligned after editing $2 "
                        "(SourceCodeView never shifts SnippetSession spans on typing): "
                        f"disk={saved_text!r}",
                    )
                    self.assertIn(
                        "double ratio = 3.5;",
                        saved_text,
                        "Multi-tabstop $1/$2/$0 misaligned after editing $1 and $2: "
                        f"disk={saved_text!r}",
                    )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa
