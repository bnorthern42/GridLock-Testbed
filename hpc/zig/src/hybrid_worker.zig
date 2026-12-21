// GridLock HPC Fixture: Zig Hybrid MPI + Native Threads (hpc_zig_hybrid)
// Exercises: MPI_THREAD_FUNNELED via C-ABI shim combined with std.Thread
// workers per rank and deterministic MPI_Allreduce checksum (212.00 for 4 ranks).
// Flags: none (run with mpirun -np 4). Expected exit: 0.
const std = @import("std");

extern fn gl_mpi_init_funneled(provided: *c_int) c_int;
extern fn gl_mpi_rank() c_int;
extern fn gl_mpi_size() c_int;
extern fn gl_mpi_allreduce_sum_double(local_val: f64) f64;
extern fn gl_mpi_finalize() void;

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

const WorkerCtx = struct {
    rank: i32,
    tid: i32,
    mtx: *SpinMutex,
    local_sum: *f64,
};

fn workerFn(ctx: WorkerCtx) void {
    const partial = @as(f64, @floatFromInt(ctx.rank + 1)) * 10.0 + @as(f64, @floatFromInt(ctx.tid + 1));
    ctx.mtx.lock();
    ctx.local_sum.* += partial;
    ctx.mtx.unlock();
}

pub fn main() !void {
    var provided: c_int = 0;
    _ = gl_mpi_init_funneled(&provided);
    defer gl_mpi_finalize();

    const rank: i32 = @intCast(gl_mpi_rank());
    const size: i32 = @intCast(gl_mpi_size());

    var mtx = SpinMutex{};
    var local_sum: f64 = 0.0;

    const t0 = try std.Thread.spawn(.{}, workerFn, .{WorkerCtx{ .rank = rank, .tid = 0, .mtx = &mtx, .local_sum = &local_sum }});
    const t1 = try std.Thread.spawn(.{}, workerFn, .{WorkerCtx{ .rank = rank, .tid = 1, .mtx = &mtx, .local_sum = &local_sum }});
    t0.join();
    t1.join();

    const global_sum = gl_mpi_allreduce_sum_double(local_sum);

    // CHECKPOINT: hpc_zig_hybrid_done
    if (rank == 0) {
        std.debug.print("hpc_zig_hybrid: ranks={d} provided={d} checksum={d:.2}\n", .{ size, provided, global_sum });
    }
}
