// GridLock E2E Fixture: Zig MPI Toolbar np Linkage Verification (zig_mpi)
// Links against system libmpi via mpi_shim.c, performs MPI_Barrier + MPI_Allreduce,
// pauses cleanly at mpi_inspect_checkpoint, and flushes per-rank POLY_MPI stdout.
const std = @import("std");

extern fn gl_mpi_init() c_int;
extern fn gl_mpi_rank() c_int;
extern fn gl_mpi_size() c_int;
extern fn gl_mpi_barrier() void;
extern fn gl_mpi_allreduce_sum_double(local_val: f64) f64;
extern fn gl_mpi_finalize() void;

extern "c" fn printf(fmt: [*:0]const u8, ...) c_int;
extern "c" fn fflush(stream: ?*anyopaque) c_int;

var g_mpi_probe: c_int = 0;

export fn mpi_inspect_checkpoint(rank: c_int, size: c_int, sum_val: c_int) callconv(.c) void {
    const p: *volatile c_int = &g_mpi_probe;
    p.* = rank + size + sum_val;
    p.* = p.* + 1;
}

pub fn main() !void {
    _ = gl_mpi_init();
    defer gl_mpi_finalize();

    const rank = gl_mpi_rank();
    const size = gl_mpi_size();

    gl_mpi_barrier();
    const global_sum = gl_mpi_allreduce_sum_double(@floatFromInt(rank + 1));
    const sum_int: c_int = @intFromFloat(global_sum + 0.5);

    mpi_inspect_checkpoint(rank, size, sum_int);

    _ = printf("POLY_MPI lang=zig rank=%d size=%d sum=%d\n", rank, size, sum_int);
    _ = fflush(null);
    gl_mpi_barrier();
}
