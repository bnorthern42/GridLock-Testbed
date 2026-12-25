-- GridLock Headless Batch Lua Smoke & Assertion Harness (.gridlock/batch_smoke.lua)
-- Exercises GridLock's real BatchLuaRunner (`batch.*` and `ctx:*`) APIs via:
--   gridlock --batch-script .gridlock/batch_smoke.lua [-- <target_bin> [ranks]]
-- Refuses false-green execution if the `batch` runtime API table is absent.

if type(batch) ~= "table"
    or type(batch.launch) ~= "function"
    or type(batch.on_break) ~= "function"
    or type(batch.run) ~= "function"
    or type(batch.stop) ~= "function"
    or type(batch.exit) ~= "function" then
    error("BATCH_SMOKE_RESULT: FAIL (GridLock BatchLuaRunner 'batch' API table is absent; refusing false-green pass)")
end

local target_bin = (type(arg) == "table" and type(arg[1]) == "string" and arg[1] ~= "")
    and arg[1]
    or "build/bin/c17_demo"
local target_ranks = (type(arg) == "table" and tonumber(arg[2])) or 1

local checks_passed = 0
local checks_failed = 0
local failure_reasons = {}

local function log_line(msg)
    local formatted = string.format("[batch_smoke] %s", tostring(msg))
    if type(batch.print) == "function" then
        batch.print(formatted)
    else
        print(formatted)
    end
end

local function assert_true(cond, msg)
    if cond then
        checks_passed = checks_passed + 1
        return true
    end
    checks_failed = checks_failed + 1
    table.insert(failure_reasons, msg)
    log_line("ASSERT FAIL: " .. msg)
    return false
end

-- 1. Configure target launch via BatchLuaRunner `batch.launch`
local launch_res = batch.launch({
    program = target_bin,
    ranks = target_ranks,
    timeout_ms = 20000,
})
assert_true(
    type(launch_res) == "table" and launch_res.ok == true,
    "batch.launch failed for " .. target_bin .. ": " .. tostring(type(launch_res) == "table" and launch_res.error or "invalid result")
)

if checks_failed > 0 then
    log_line("BATCH_SMOKE_RESULT: FAIL (" .. table.concat(failure_reasons, "; ") .. ")")
    batch.exit(1)
end

-- 2. Register breakpoint on `main` and exercise `ctx` inspection APIs on stop
local bp_hits = 0
local rule_id = batch.on_break("main", function(ctx)
    bp_hits = bp_hits + 1
    assert_true(type(ctx.rank) == "number" and ctx.rank >= 0, "ctx.rank must be a non-negative integer")
    assert_true(
        type(ctx["function"]) == "string" and string.find(ctx["function"], "main", 1, true) ~= nil,
        "ctx.function expected to reference 'main', got: " .. tostring(ctx["function"])
    )

    local eval_val, eval_err = ctx:eval("1 + 2")
    assert_true(
        eval_val ~= nil and string.find(tostring(eval_val), "3", 1, true) ~= nil,
        "ctx:eval('1 + 2') expected '3', got: " .. tostring(eval_val) .. " err=" .. tostring(eval_err)
    )

    local bt = ctx:backtrace(8)
    assert_true(type(bt) == "table" and #bt >= 1, "ctx:backtrace(8) must return at least 1 stack frame")

    local regs = ctx:registers()
    local reg_count = 0
    if type(regs) == "table" then
        for _ in pairs(regs) do
            reg_count = reg_count + 1
        end
    end
    assert_true(reg_count > 0, "ctx:registers() must return populated CPU registers")

    local locals_tbl = ctx:locals()
    assert_true(type(locals_tbl) == "table", "ctx:locals() must return a table")

    local act_ok, act_err = ctx:action("continue")
    assert_true(act_ok == true, "ctx:action('continue') failed: " .. tostring(act_err))
    return "continue"
end, { once = true })

assert_true(type(rule_id) == "number" and rule_id > 0, "batch.on_break('main', ...) must return a positive rule id")

-- 3. Execute headless batch run and verify breakpoint hit + clean exit
local run_res = batch.run()
batch.stop()

assert_true(bp_hits >= 1, "expected at least 1 stop callback hit on 'main' (hits=" .. tostring(bp_hits) .. ")")
assert_true(type(run_res) == "table", "batch.run() must return a status table")
if type(run_res) == "table" then
    assert_true(run_res.timed_out == false, "batch.run() timed out unexpectedly")
    assert_true(
        run_res.ok == true and run_res.exited == true and run_res.exit_code == 0,
        string.format(
            "batch.run() did not exit cleanly (ok=%s exited=%s exit_code=%s error=%s)",
            tostring(run_res.ok),
            tostring(run_res.exited),
            tostring(run_res.exit_code),
            tostring(run_res.error)
        )
    )
end

if checks_failed == 0 then
    log_line(string.format(
        "BATCH_SMOKE_RESULT: PASS (target=%s ranks=%d bp_hits=%d checks=%d)",
        target_bin,
        target_ranks,
        bp_hits,
        checks_passed
    ))
    batch.exit(0)
else
    log_line("BATCH_SMOKE_RESULT: FAIL (" .. table.concat(failure_reasons, "; ") .. ")")
    batch.exit(1)
end
