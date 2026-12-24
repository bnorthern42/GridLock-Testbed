# GridLock Project, EventPoints & Headless Lua Fixtures (`.gridlock/`)

Configuration and automation fixtures consumed directly by GridLock (v0.18.0+).

## Files
- `project.toml`: Project manifest documenting target binary paths under `build/bin/`, `build/compile_commands.json` for `clangd`, and default 4-rank MPI settings.
- `eventpoints.toml`: Pre-configured EventPoints (`tracepoint`, `timepoint`, `watchpoint`, `catchpoint`, and conditional MPI `breakpoint`) with `lua_args` payloads mapped to anchors in [TEST_CHECKPOINTS.md](../TEST_CHECKPOINTS.md).
- `batch_smoke.lua`: Deterministic headless `--batch-script` assertion harness supporting `GRIDLOCK_EXPECT_RANKS`, `GRIDLOCK_EXPECT_OMP_THREADS`, `GRIDLOCK_TARGET_PROFILE`, and `GRIDLOCK_TARGET_BIN`. Emits `BATCH_SMOKE_RESULT: PASS` or `BATCH_SMOKE_RESULT: FAIL (<reason>)` and exits non-zero on failure.

## Quick Verification

```bash
# Standalone Lua syntax & binary-presence smoke check
luac -p .gridlock/batch_smoke.lua
lua .gridlock/batch_smoke.lua

# Embedded headless GridLock run
GRIDLOCK_EXPECT_RANKS=4 GRIDLOCK_EXPECT_OMP_THREADS=2 \
  gridlock --batch-script .gridlock/batch_smoke.lua
```
