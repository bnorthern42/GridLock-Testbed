-- GridLock Headless Automation & Assertion Harness (.gridlock/batch_smoke.lua)
-- Exercises: `--batch-script .gridlock/batch_smoke.lua` headless verification.
-- Validates core or matrix binary availability, rank discovery (PMIx / MPIR),
-- post-init checkpoint variable inspection, and OpenMP thread/region visibility.
-- Safe to run standalone via lua or inside GridLock's embedded Lua runtime.

local expect_ranks = tonumber(os.getenv("GRIDLOCK_EXPECT_RANKS") or "4") or 4
local expect_omp_threads = tonumber(os.getenv("GRIDLOCK_EXPECT_OMP_THREADS") or "2") or 2
local target_profile = os.getenv("GRIDLOCK_TARGET_PROFILE") or "default"
local target_bin_override = os.getenv("GRIDLOCK_TARGET_BIN")

local assertions_passed = 0
local assertions_failed = 0
local failure_reasons = {}

local function log_info(msg)
    print(string.format("[batch_smoke][%s] %s", target_profile, msg))
    if type(gridlock) == "table" and type(gridlock.log) == "function" then
        gridlock.log(string.format("[batch_smoke][%s] %s", target_profile, msg))
    end
end

local function assert_true(cond, msg)
    if cond then
        assertions_passed = assertions_passed + 1
        return true
    else
        assertions_failed = assertions_failed + 1
        table.insert(failure_reasons, msg)
        log_info("ASSERT FAIL: " .. msg)
        return false
    end
end

local function assert_eq(actual, expected, msg)
    if actual == expected then
        assertions_passed = assertions_passed + 1
        return true
    else
        local detail = string.format("%s (expected=%s, actual=%s)", msg, tostring(expected), tostring(actual))
        assertions_failed = assertions_failed + 1
        table.insert(failure_reasons, detail)
        log_info("ASSERT FAIL: " .. detail)
        return false
    end
end

local function file_exists(path)
    local f = io.open(path, "r")
    if f then
        f:close()
        return true
    end
    return false
end

local function report_summary()
    if assertions_failed == 0 then
        log_info(string.format("Assertions passed: %d", assertions_passed))
        print(string.format("BATCH_SMOKE_RESULT: PASS (profile=%s checks=%d)", target_profile, assertions_passed))
        return true
    else
        local reason = table.concat(failure_reasons, "; ")
        print(string.format("BATCH_SMOKE_RESULT: FAIL (%s)", reason))
        return false
    end
end

-- 1. Verify target binary availability (supports both default build/bin and matrix profile overrides)
local targets = {}
if target_bin_override and target_bin_override ~= "" then
    targets = { target_bin_override }
else
    targets = {
        "build/bin/c17_demo",
        "build/bin/cpp23_demo",
        "build/bin/hpc_c_mpi_halo",
        "build/bin/hpc_c_omp_parallel",
        "build/bin/hpc_c_pthreads",
    }
end

local found = 0
for _, path in ipairs(targets) do
    local ok = file_exists(path)
    log_info(string.format("target=%s present=%s", path, tostring(ok)))
    if ok then
        found = found + 1
    end
end

assert_true(found > 0, "at least one target binary must exist (run scripts/build_all.sh or scripts/run_matrix.sh)")

-- 2. Headless GridLock session assertions (active when embedded inside GridLock --batch-script)
if type(gridlock) == "table" then
    log_info("Detected GridLock embedded Lua runtime; executing debugger assertions")

    -- 2a. Rank discovery validation (PMIx and MPIR attach paths)
    if type(gridlock.rank_count) == "function" then
        local discovered_ranks = gridlock.rank_count()
        assert_eq(discovered_ranks, expect_ranks, "MPI rank discovery count mismatch")
    elseif type(gridlock.ranks) == "function" then
        local ranks = gridlock.ranks()
        assert_true(type(ranks) == "table", "gridlock.ranks() must return a table")
        if type(ranks) == "table" then
            assert_eq(#ranks, expect_ranks, "MPI rank list length mismatch")
        end
    end

    -- 2b. Breakpoint hit and post-init rank-indexed variable inspection
    if type(gridlock.eval) == "function" then
        local rank_val = gridlock.eval("dom.rank")
        if rank_val ~= nil then
            local num_rank = tonumber(rank_val)
            assert_true(num_rank ~= nil and num_rank >= 0 and num_rank < expect_ranks,
                "post-init checkpoint dom.rank must be within [0, expect_ranks)")
        end
        local size_val = gridlock.eval("dom.size")
        if size_val ~= nil then
            assert_eq(tonumber(size_val), expect_ranks, "post-init checkpoint dom.size mismatch")
        end
    end

    -- 2c. OpenMP thread / region visibility check (libgomp / libomp OMPD)
    if expect_omp_threads > 0 then
        if type(gridlock.omp_thread_count) == "function" then
            local omp_count = gridlock.omp_thread_count()
            assert_true(omp_count ~= nil and omp_count >= expect_omp_threads,
                string.format("OpenMP thread visibility expected >= %d threads", expect_omp_threads))
        elseif type(gridlock.omp_regions) == "function" then
            local regions = gridlock.omp_regions()
            assert_true(type(regions) == "table" and #regions > 0,
                "OpenMP inspector must expose at least one active/recorded region")
        end
    end
else
    log_info("Standalone Lua mode: verified target binaries and assertion harness")
end

local ok = report_summary()
if not ok then
    os.exit(1)
end
