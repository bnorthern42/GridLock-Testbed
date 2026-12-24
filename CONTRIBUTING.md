# Contributing to `gridlock-testbed`

Thank you for helping improve `gridlock-testbed`, the polyglot and HPC validation suite for **GridLock**.

## Adding or Updating Fixtures

1. Keep every fixture compact, self-contained, and deterministic so debugger checkpoints and smoke tests are reproducible across hosts.
2. **Debug symbols required:** All compiled targets must retain full debug info (`-g -O0` or debug profile) on Linux (`x86_64` and `aarch64`) without requiring root/sudo.
3. **Graceful optional toolchains:** Any target requiring optional compilers or flags (`c23`, `odin`, `zig`, `rustc`/`cargo`, `mpifort`, cross-arch assembly, or Caliper) must be build-gated in `CMakeLists.txt` or `scripts/build_all.sh` so core targets always build cleanly.
4. **Update checkpoints:** When adding a new target or debug anchor, document the exact `CHECKPOINT:` comment and expected values in `TEST_CHECKPOINTS.md` (avoid relying on fragile line numbers alone).

## Local Build & Verification

Run the non-interactive build and smoke-test suite before opening a pull request:

```bash
CI=true bazel build //...
CI=true bazel test //...
CI=true ./scripts/validate_repo.sh
```

## Repository Guardrails

- **Zero em-dashes:** Do not use Unicode em-dash characters (`U+2014`) in code comments, documentation, or commit messages. Use `-` or `:` instead.
- **No symlinks:** All tracked files (including synchronized root agent rules `AGENTS.md`, `agent.md`, and `GEMINI.md`) must be regular files.
- **No hardcoded paths or secrets:** Never embed user home directories or credentials in source, build, script, or config files.
- **Preserve the merge-conflict fixture:** Do not modify `c/c17/conflict_demo.c` or delete/rewrite the diverging `test/merge-conflict` branch unless explicitly updating the Git Dock conflict scenario.
- **Offline-safe builds:** Builds and smoke tests must not require network downloads.

## Contribution License Terms

All contributions to this repository are licensed under the **MIT License**. By submitting a pull request, you agree that your contributions may be distributed under the terms of `LICENSE`.
