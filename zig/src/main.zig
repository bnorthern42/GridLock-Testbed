// GridLock Fixture: Zig Base Target (zig_demo)
// Exercises: structs, error unions (CalcError!f64), slices, and loop breakpoint inspection.
// Flags: none. Expected exit: 0.
const std = @import("std");

const CalcError = error{
    EmptySlice,
};

// Struct inspected in GridLock Variables pane across loop iterations
const Sample = struct {
    id: u32,
    value: f64,
};

// Computes arithmetic mean over a non-empty slice; returns CalcError.EmptySlice on empty input
fn averageSamples(samples: []const Sample) CalcError!f64 {
    if (samples.len == 0) return CalcError.EmptySlice;
    var sum: f64 = 0.0;
    for (samples) |s| {
        sum += s.value;
    }
    return sum / @as(f64, @floatFromInt(samples.len));
}

pub fn main() !void {
    var samples = [_]Sample{
        .{ .id = 1, .value = 2.0 },
        .{ .id = 2, .value = 4.0 },
        .{ .id = 3, .value = 6.0 },
        .{ .id = 4, .value = 8.0 },
    };

    var avg: f64 = 0.0;
    for (0..4) |step| {
        for (&samples) |*s| {
            s.value += 1.0;
        }
        avg = try averageSamples(samples[0..]);
        // CHECKPOINT: zig_loop_step (step=0..3, final avg=9.0)
        _ = step;
    }

    std.debug.print("zig_demo: avg={d:.2} count={d}\n", .{ avg, samples.len });
}
