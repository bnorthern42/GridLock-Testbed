## Summary
<!-- Briefly describe what this PR adds or updates in gridlock-testbed -->

## Verification Checklist
- [ ] `CI=true make all` succeeds with debug symbols (`-g -O0` / debug profile) on all available targets.
- [ ] `CI=true make test` passes all serial and 4-rank MPI smoke tests without regressions.
- [ ] DWARF debug info (`.debug_info`) is retained in any new or modified binary targets.
- [ ] `TEST_CHECKPOINTS.md` and `.gridlock/` fixtures remain aligned with source `CHECKPOINT:` anchors.
- [ ] Zero Unicode em-dashes (`U+2014`) in newly authored comments, docs, or commit messages.
- [ ] Zero symlinks added; no hardcoded user home paths or secrets.
- [ ] `c/c17/conflict_demo.c` and the `test/merge-conflict` branch remain intact (unless explicitly updating the merge-conflict fixture).
