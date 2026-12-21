-- GridLock Headless Automation Fixture (.gridlock/batch_smoke.lua)
-- Exercises: `--batch-script .gridlock/batch_smoke.lua` headless verification.
-- Checks that core debug-built binaries exist under build/bin/ without mutating repo files.
-- Safe to run standalone via lua or inside GridLock's embedded Lua runtime.

local function file_exists(path)
    local f = io.open(path, "r")
    if f then
        f:close()
        return true
    end
    return false
end

local targets = {
    "build/bin/c17_demo",
    "build/bin/cpp23_demo",
    "build/bin/hpc_c_mpi_halo",
    "build/bin/hpc_c_omp_parallel",
    "build/bin/hpc_c_pthreads",
}

local found = 0
for _, path in ipairs(targets) do
    local ok = file_exists(path)
    print(string.format("[batch_smoke] target=%s present=%s", path, tostring(ok)))
    if ok then
        found = found + 1
    end
end

if found == 0 then
    error("[batch_smoke] No built targets found. Run scripts/build_all.sh first.")
end

-- If running inside GridLock's embedded Lua runtime, query basic APIs safely
if type(gridlock) == "table" then
    if type(gridlock.log) == "function" then
        gridlock.log("batch_smoke.lua completed: " .. tostring(found) .. " targets ready")
    end
end

print(string.format("[batch_smoke] PASS (%d/%d core targets present)", found, #targets))
