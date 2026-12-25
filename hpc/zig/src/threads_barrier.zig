// GridLock E2E Fixture: Deterministic Zig Multi-Threading Inspection (zig_threads)
// Spawns 2 native std.Thread workers and holds them alive across threads_inspect_checkpoint
// so GridLock deterministically observes >= 3 live threads (main + 2 workers) at breakpoint.
const std = @import("std");

var g_ready = std.atomic.Value(i32).init(0);
var g_release = std.atomic.Value(i32).init(0);
var g_done = std.atomic.Value(i32).init(0);
var g_probe: i32 = 0;

fn sleepMs(ms: i64) void {
    const req = std.os.linux.timespec{
        .sec = @divTrunc(ms, 1000),
        .nsec = @mod(ms, 1000) * 1_000_000,
    };
    _ = std.os.linux.nanosleep(&req, null);
}

export fn threads_inspect_checkpoint() callconv(.c) void {
    // Deterministic breakpoint site with both worker threads guaranteed alive.
    const v = g_ready.load(.seq_cst);
    const p: *volatile i32 = &g_probe;
    p.* = v + 1;
    p.* = p.* + 1;
}

fn workerFn() void {
    _ = g_ready.fetchAdd(1, .seq_cst);
    while (g_release.load(.seq_cst) == 0) {
        sleepMs(5);
    }
    _ = g_done.fetchAdd(1, .seq_cst);
}

pub fn main() !void {
    const ta = try std.Thread.spawn(.{}, workerFn, .{});
    const tb = try std.Thread.spawn(.{}, workerFn, .{});

    while (g_ready.load(.seq_cst) < 2) {
        sleepMs(2);
    }

    threads_inspect_checkpoint();

    g_release.store(1, .seq_cst);
    ta.join();
    tb.join();

    var buf: [64]u8 = undefined;
    const msg = try std.fmt.bufPrint(&buf, "THREADS_DONE lang=zig count={d}\n", .{g_done.load(.seq_cst)});
    _ = std.os.linux.write(1, msg.ptr, msg.len);
}
