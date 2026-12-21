# Accessibility Commitment

`gridlock-testbed` aims to keep its documentation, CLI output, and QA workflows accessible to all developers and testers, including users relying on screen readers, keyboard-only navigation, and high-contrast terminal themes.

## Standards & Practices

- **Structured Markdown:** Documentation (`README.md`, `CHECKLIST.md`, `TEST_CHECKPOINTS.md`, and community docs) uses clear, hierarchical headings, concise link text, and properly formatted Markdown tables for screen-reader navigation.
- **Plain-Text & High-Contrast Friendly CLI Output:** Build scripts (`scripts/build_all.sh`, `scripts/reset_testbed.sh`) and smoke-test fixtures emit plain, uncolored, parseable ASCII/UTF-8 text without relying on color alone to convey pass/fail status.
- **Keyboard-Accessible QA Workflows:** `CHECKLIST.md` explicitly documents keyboard shortcuts (`Shift+F5`, `F6`, `Ctrl+Alt+H`, `Shift+Alt+H`, `Ctrl+Shift+R`, `Ctrl+Alt+Shift+R`) and headless CLI workflows (`--batch-script`, `--mcp-stdio`) alongside GUI button checks.
- **Non-Interactive Execution:** All scripts support non-interactive execution (`CI=true`, `GIT_PAGER=cat`) for assistive automation and headless runners.

## Reporting Accessibility Barriers

If you encounter an accessibility barrier in our documentation, scripts, or test fixtures, please open an issue using the repository issue tracker with details about the file, assistive technology or environment used, and suggested improvement.
