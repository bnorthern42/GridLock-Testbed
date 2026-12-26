# Agent Engineering & TDD Rules (`gridlock-testbed`)

This document defines the mandatory engineering, testing, safety, and repository rules for all AI coding agents operating on `gridlock-testbed`.
`AGENTS.md`, `agent.md`, and `GEMINI.md` are synchronized as regular files with byte-for-byte identical content (no symlinks, no `CLAUDE.md`).

## 1. Best-Practice Red-Green-Refactor TDD Standard

- **Red-Green-Refactor Discipline:** Establish a verifiable failing or missing contract (Red) before implementing the minimal change to satisfy it (Green), then refine structure/comments without altering behavior (Refactor).
- **Test Observable Behavior:** Write and maintain tests that verify observable behavior, domain invariants, boundary and failure contracts (e.g., NaN propagation, deadlocks, signal handling, deterministic checksums), and bug reproductions.
- **Exclude Trivial / Tautological Tests:** Do not add low-value tests for simple getters/setters, compiler/framework internals, or mock-echo assertions that only restate implementation details.
- **Test Immutability:** Once a behavioral test or smoke-test expectation is written to verify a specification, never alter, delete, or weaken its assertions to force a passing run. Fix the implementation or stop and report a blocker.

## 2. File Allowlist & Blast-Radius Lock

- **Strict Allowlist Enforcement:** Modify, create, or delete ONLY files explicitly listed in the active task's File Allowlist.
- **Immediate Hard Stop:** If completing a task strictly requires touching an unlisted file, STOP IMMEDIATELY, make no further edits, and emit a `BLOCKED` Agent Handoff explaining why the unlisted file is needed.
- **Protected Fixtures:** Never modify `c/c17/conflict_demo.c`, `test/merge-conflict`, `Cargo.lock`, or frozen documentation unless explicitly allowlisted for that ticket.

## 3. Git & Hook Safety Rules

- Never run destructive Git commands: `git reset --hard`, `git checkout --`, `git clean -fd`, or `git push --force` (except via the user-invoked `scripts/reset_testbed.sh` workflow outside automated agent runs).
- Never bypass Git hooks or verification gates: never pass `--no-verify` or set `HUSKY=0`.
- Stage only allowlisted files before committing.

## 4. Non-Interactive Shell Rules

- All shell commands executed by agents must be strictly non-interactive so headless runners never hang.
- Always pass non-interactive flags and environment variables where applicable:
  - `GIT_PAGER=cat` for all `git` read commands (`git status`, `git diff`, `git log`).
  - `CI=true` for builds and test suites (`CI=true bazel build //...`, `CI=true bazel test //...`).
  - `-y`, `--yes`, or `--no-input` for CLI tools that may prompt.

## 5. Hard-Stop Retry Cap

- If a build, test suite, or verification check still fails after **3 fix attempts**, STOP IMMEDIATELY, halt all tool calls, and emit a `BLOCKED` Agent Handoff containing the exact error output and root cause analysis.

## 6. Repository-Specific Guardrails

- **Debug Symbols Required:** Every compiled target must retain full debug info (`-g -O0` or debug profile) on Linux (`x86_64` and `aarch64`) without requiring root/sudo.
- **Zero Em-Dashes:** Do not use Unicode em-dash characters (`U+2014`) anywhere in code comments, documentation, or commit messages. Use `-` or `:` instead.
- **No Hardcoded Paths or Secrets:** Never embed absolute user home paths or credentials in source, build, script, or config files.
- **No Symlinks:** Do not create symlinks anywhere in the repository; synchronized root agent files (`AGENTS.md`, `agent.md`, `GEMINI.md`) must be regular files.
- **Preserve Merge-Conflict Fixture:** Keep `c/c17/conflict_demo.c` on `main` and the diverging `test/merge-conflict` branch intact so Git Dock conflict resolution remains reproducible.
- **Offline-Safe Posture:** Keep builds and tests 100% offline-safe with no external network downloads.

## 7. Language Style Standards

Follow the official Google Style Guides wherever published, and idiomatic language defaults everywhere else:

- **Python (`*.py`):** Follow the Google Python Style Guide (`https://google.github.io/styleguide/pyguide.html`). Keep every module under `e2e/` at a `<= 700`-line target (`1,000`-line hard cap) with module docstrings, Google-style `Args:` / `Returns:` / `Raises:` docstrings on public helpers, grouped sorted imports, type annotations on shared/public signatures, zero bare `except:`, zero wildcard imports, and explicit rationale comments on any `except ...: pass`.
- **C / C++ (`*.c`, `*.h`, `*.cpp`, `*.hpp`):** Follow the Google C++ Style Guide (`https://google.github.io/styleguide/cppguide.html`) for test fixtures and native helpers, while preserving intentional fixture formatting or compiler warnings when a test specifically verifies parser, formatter, or diagnostic behavior.
- **Shell (`*.sh`):** Follow the Google Shell Style Guide (`https://google.github.io/styleguide/shellguide.html`).
- **Other Languages with Google Style Guides:** For JS/TS, JSON, Markdown, HTML/CSS, Java, Objective-C, R, and Vimscript, follow the corresponding Google Style Guide (`https://google.github.io/styleguide/`).
- **Languages without a Google Style Guide:** For Rust, Zig, Odin, Fortran, Assembly, Lua, TOML, and Bazel/Starlark, use best judgment: follow each language's official or idiomatic conventions (`rustfmt`, `zig fmt`, `odinfmt`, Buildifier/Starlark, etc.) and keep formatting consistent within each file.
