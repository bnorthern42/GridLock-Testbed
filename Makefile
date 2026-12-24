# GridLock Feature Testbed: Convenience Makefile Wrapper
# Targets:
#   all      - Configure and build CMake core + optional Odin/Zig/Rust targets
#   core     - Configure and build CMake core + HPC targets only
#   optional - Build optional Odin, Zig, and Rust targets if installed
#   test     - Run non-interactive serial and 4-rank MPI smoke tests
#   clean       - Remove local build directories and Rust/Zig build caches
#   reset       - Restore main branch to baseline-v1 (preserves test/merge-conflict)
#   bazel-build    - Build all non-manual Bazel targets with debug symbols (optional)
#   bazel-test     - Smoke-run key Bazel-built binaries from bazel-bin/ (optional)
#   matrix         - Build and run MPI/OpenMP/transport runtime matrix into build/matrix/
#   matrix-dry-run - Detect host toolchains and print planned runtime matrix without running
#   gui-e2e         - Run headless Selenium AT-SPI GUI E2E harness (skips live GUI if prereqs absent)
#   gui-e2e-dry-run - Run offline GUI E2E contract tests and print readiness report
#   validate        - Run unified non-GUI repository guardrail validator scorecard
.PHONY: all core optional test clean reset bazel-build bazel-test matrix matrix-dry-run gui-e2e gui-e2e-dry-run validate

all:
	@./scripts/build_all.sh all

core:
	@./scripts/build_all.sh core

optional:
	@./scripts/build_all.sh optional

test:
	@./scripts/build_all.sh test

bazel-build:
	@if command -v bazel >/dev/null 2>&1; then \
		bazel build //...; \
	else \
		echo "[gridlock-testbed] Skipping bazel-build: bazel not installed"; \
	fi

bazel-test: bazel-build
	@if command -v bazel >/dev/null 2>&1; then \
		./bazel-bin/c/c17/c17_demo && \
		./bazel-bin/cpp/cpp23/cpp23_demo && \
		OMP_NUM_THREADS=2 ./bazel-bin/hpc/c/hpc_c_omp_parallel && \
		./bazel-bin/hpc/c/hpc_c_pthreads && \
		./bazel-bin/refactor/refactor_main; \
	else \
		echo "[gridlock-testbed] Skipping bazel-test: bazel not installed"; \
	fi

matrix:
	@./scripts/run_matrix.sh

matrix-dry-run:
	@./scripts/run_matrix.sh --dry-run

gui-e2e:
	@./scripts/run_gui_e2e.sh

gui-e2e-dry-run:
	@./scripts/run_gui_e2e.sh --dry-run

validate:
	@./scripts/validate_repo.sh

clean:
	rm -rf build rust/target hpc/rust/target zig/zig-out zig/.zig-cache hpc/zig/zig-out hpc/zig/.zig-cache

reset:
	@./scripts/reset_testbed.sh
