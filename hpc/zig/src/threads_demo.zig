// GridLock HPC Fixture: Zig Native Threads Contention (hpc_zig_threads)
// Exercises: std.Thread spawning, std.atomic.Mutex spinlock contention, and
// optional AB/BA lock-order deadlock inspection in GridLock.
// Flags: --deadlock. Expected exit: 0 (normal, counter=150).
const std = @import("std");

const SpinMutex = struct {
    inner: std.atomic.Mutex = .unlocked,

    pub fn lock(self: *SpinMutex) void {
        while (!self.inner.tryLock()) {
            std.atomic.spinLoopHint();
        }
    }

    pub fn unlock(self: *SpinMutex) void {
        self.inner.unlock();
    }
};

fn sleepMs(ms: i64) void {
    const req = std.os.linux.timespec{
        .sec = @divTrunc(ms, 1000),
        .nsec = @mod(ms, 1000) * 1_000_000,
    };
    _ = std.os.linux.nanosleep(&req, null);
}

const SharedState = struct {
    lock_a: SpinMutex = .{},
    lock_b: SpinMutex = .{},
    counter: i32 = 0,
    deadlock_mode: bool = false,
};

fn workerA(state: *SharedState) void {
    for (0..50) |_| {
        state.lock_a.lock();
        if (state.deadlock_mode) {
            sleepMs(50);
        }
        state.lock_b.lock();
        state.counter += 1;
        state.lock_b.unlock();
        state.lock_a.unlock();
    }
}

fn workerB(state: *SharedState) void {
    for (0..50) |_| {
        if (state.deadlock_mode) {
            state.lock_b.lock();
            sleepMs(50);
            state.lock_a.lock();
            state.counter += 2;
            state.lock_a.unlock();
            state.lock_b.unlock();
        } else {
            state.lock_a.lock();
            state.lock_b.lock();
            state.counter += 2;
            state.lock_b.unlock();
            state.lock_a.unlock();
        }
    }
}

pub fn main(init: std.process.Init.Minimal) !void {
    var state = SharedState{};
    var args_it = init.args.iterate();
    _ = args_it.next();
    while (args_it.next()) |arg| {
        if (std.mem.eql(u8, arg, "--deadlock")) state.deadlock_mode = true;
    }

    const ta = try std.Thread.spawn(.{}, workerA, .{&state});
    const tb = try std.Thread.spawn(.{}, workerB, .{&state});
    ta.join();
    tb.join();

    // CHECKPOINT: hpc_zig_threads_done (counter=150)
    std.debug.print("hpc_zig_threads: counter={d} deadlock={}\n", .{ state.counter, state.deadlock_mode });
}
