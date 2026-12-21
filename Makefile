# GridLock Feature Testbed: Convenience Makefile Wrapper
# Targets:
#   all      - Configure and build CMake core + optional Odin/Zig/Rust targets
#   core     - Configure and build CMake core + HPC targets only
#   optional - Build optional Odin, Zig, and Rust targets if installed
#   test     - Run non-interactive serial and 4-rank MPI smoke tests
#   clean    - Remove local build directories and Rust/Zig build caches
#   reset    - Restore main branch to baseline-v1 (preserves test/merge-conflict)
.PHONY: all core optional test clean reset

all:
	@./scripts/build_all.sh all

core:
	@./scripts/build_all.sh core

optional:
	@./scripts/build_all.sh optional

test:
	@./scripts/build_all.sh test

clean:
	rm -rf build rust/target hpc/rust/target zig/zig-out zig/.zig-cache hpc/zig/zig-out hpc/zig/.zig-cache

reset:
	@./scripts/reset_testbed.sh
