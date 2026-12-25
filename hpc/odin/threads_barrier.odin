// GridLock E2E Fixture: Deterministic Odin Multi-Threading Inspection (odin_threads)
// Spawns 2 native core:thread workers and holds them alive across threads_inspect_checkpoint
// so GridLock deterministically observes >= 3 live threads (main + 2 workers) at breakpoint.
package main

import "core:c/libc"
import "core:sync"
import "core:thread"
import "core:time"

g_ready:   i32 = 0
g_release: i32 = 0
g_done:    i32 = 0
g_probe:   i32 = 0

@(export, link_name="threads_inspect_checkpoint")
threads_inspect_checkpoint :: proc "c" () {
    // Deterministic breakpoint site with both worker threads guaranteed alive.
    v := sync.atomic_load(&g_ready)
    g_probe = v + 1
    g_probe += 1
}

worker_proc :: proc(t: ^thread.Thread) {
    _ = t
    sync.atomic_add(&g_ready, 1)
    for sync.atomic_load(&g_release) == 0 {
        time.sleep(5 * time.Millisecond)
    }
    sync.atomic_add(&g_done, 1)
}

main :: proc() {
    ta := thread.create(worker_proc)
    tb := thread.create(worker_proc)
    thread.start(ta)
    thread.start(tb)

    for sync.atomic_load(&g_ready) < 2 {
        time.sleep(2 * time.Millisecond)
    }

    threads_inspect_checkpoint()

    sync.atomic_store(&g_release, 1)
    thread.join(ta)
    thread.join(tb)
    thread.destroy(ta)
    thread.destroy(tb)

    done_count := sync.atomic_load(&g_done)
    libc.printf("THREADS_DONE lang=odin count=%d\n", done_count)
    libc.fflush(nil)
}
