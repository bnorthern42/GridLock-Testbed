// GridLock HPC Fixture: Zig MPI Ring Halo Exchange (hpc_zig_mpi_halo)
// Exercises: Zig C-ABI FFI into mpi_shim.c, rank-indexed struct inspection,
// asymmetric page-allocator buffers, halo exchange, and fault-injection flags.
// Flags: --deadlock, --mismatch, --nan. Expected exit: 0 (normal / --nan).
const std = @import("std");

extern fn gl_mpi_init() c_int;
extern fn gl_mpi_rank() c_int;
extern fn gl_mpi_size() c_int;
extern fn gl_mpi_barrier() void;
extern fn gl_mpi_ssend_double(val: f64, dest: c_int, tag: c_int) void;
extern fn gl_mpi_recv_double(src: c_int, tag: c_int) f64;
extern fn gl_mpi_bcast_int(val: *c_int, root: c_int) void;
extern fn gl_mpi_sendrecv_double(send_val: f64, dest: c_int, src: c_int, tag: c_int) f64;
extern fn gl_mpi_allreduce_sum_double(local_val: f64) f64;
extern fn gl_mpi_finalize() void;

const RankDomain = struct {
    rank: i32,
    size: i32,
    left_rank: i32,
    right_rank: i32,
    left_ghost: f64,
    right_ghost: f64,
    local_cells: [8]f64,
};

pub fn main(init: std.process.Init.Minimal) !void {
    _ = gl_mpi_init();
    defer gl_mpi_finalize();

    const rank: i32 = @intCast(gl_mpi_rank());
    const size: i32 = @intCast(gl_mpi_size());

    const allocator = std.heap.page_allocator;

    var opt_deadlock = false;
    var opt_mismatch = false;
    var opt_nan = false;

    var args_it = init.args.iterate();
    _ = args_it.next();
    while (args_it.next()) |arg| {
        if (std.mem.eql(u8, arg, "--deadlock")) opt_deadlock = true;
        if (std.mem.eql(u8, arg, "--mismatch")) opt_mismatch = true;
        if (std.mem.eql(u8, arg, "--nan")) opt_nan = true;
    }

    var dom = RankDomain{
        .rank = rank,
        .size = size,
        .left_rank = @mod(rank - 1 + size, size),
        .right_rank = @mod(rank + 1, size),
        .left_ghost = 0.0,
        .right_ghost = 0.0,
        .local_cells = undefined,
    };
    for (0..8) |i| {
        dom.local_cells[i] = @as(f64, @floatFromInt(rank + 1)) * 10.0 + @as(f64, @floatFromInt(i));
    }

    const heap_count: usize = @intCast((size - rank) * 4096);
    const heap_buf = try allocator.alloc(f64, heap_count);
    defer allocator.free(heap_buf);
    for (heap_buf) |*v| {
        v.* = @as(f64, @floatFromInt(rank)) + 0.5;
    }

    // CHECKPOINT: hpc_zig_mpi_init
    gl_mpi_barrier();

    if (opt_deadlock and size >= 2) {
        gl_mpi_ssend_double(@floatFromInt(rank), @intCast(dom.right_rank), 77);
        _ = gl_mpi_recv_double(@intCast(dom.left_rank), 77);
    }

    if (opt_mismatch and size >= 2) {
        var val: c_int = @intCast(rank);
        if (@mod(rank, 2) == 0) {
            gl_mpi_bcast_int(&val, 0);
        } else {
            gl_mpi_barrier();
        }
    }

    var send_right = dom.local_cells[7];
    const send_left = dom.local_cells[0];
    if (opt_nan and rank == 1) {
        send_right = std.math.nan(f64);
    }

    dom.left_ghost = gl_mpi_sendrecv_double(send_right, @intCast(dom.right_rank), @intCast(dom.left_rank), 10);
    dom.right_ghost = gl_mpi_sendrecv_double(send_left, @intCast(dom.left_rank), @intCast(dom.right_rank), 20);

    var local_sum = dom.left_ghost + dom.right_ghost;
    for (dom.local_cells) |v| {
        local_sum += v;
    }
    const global_sum = gl_mpi_allreduce_sum_double(local_sum);

    // CHECKPOINT: hpc_zig_mpi_halo_done
    if (rank == 0) {
        std.debug.print("hpc_zig_mpi_halo: ranks={d} left_ghost={d:.2} right_ghost={d:.2} global_sum={d:.2} nan={}\n", .{
            size, dom.left_ghost, dom.right_ghost, global_sum, std.math.isNan(global_sum),
        });
    }
}
