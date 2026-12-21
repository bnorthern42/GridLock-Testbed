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
