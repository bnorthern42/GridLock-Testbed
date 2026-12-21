// GridLock HPC Fixture: Odin Native Threads Mutex Contention (hpc_odin_threads)
// Exercises: core:thread spawning, core:sync.Mutex contention, and optional
// AB/BA lock-order deadlock inspection in GridLock.
// Flags: --deadlock. Expected exit: 0 (normal, counter=150).
package main

import "core:fmt"
import "core:os"
import "core:sync"
import "core:thread"
import "core:time"

SharedState :: struct {
    lock_a:        sync.Mutex,
    lock_b:        sync.Mutex,
    counter:       int,
    deadlock_mode: bool,
}

g_state: SharedState

worker_a :: proc(t: ^thread.Thread) {
    _ = t
    for _ in 0..<50 {
        sync.mutex_lock(&g_state.lock_a)
        if g_state.deadlock_mode {
            time.sleep(50 * time.Millisecond)
        }
        sync.mutex_lock(&g_state.lock_b)
        g_state.counter += 1
        sync.mutex_unlock(&g_state.lock_b)
        sync.mutex_unlock(&g_state.lock_a)
    }
}

worker_b :: proc(t: ^thread.Thread) {
    _ = t
    for _ in 0..<50 {
        if g_state.deadlock_mode {
            sync.mutex_lock(&g_state.lock_b)
            time.sleep(50 * time.Millisecond)
            sync.mutex_lock(&g_state.lock_a)
            g_state.counter += 2
            sync.mutex_unlock(&g_state.lock_a)
            sync.mutex_unlock(&g_state.lock_b)
        } else {
            sync.mutex_lock(&g_state.lock_a)
            sync.mutex_lock(&g_state.lock_b)
            g_state.counter += 2
            sync.mutex_unlock(&g_state.lock_b)
            sync.mutex_unlock(&g_state.lock_a)
        }
    }
}

main :: proc() {
    for arg in os.args[1:] {
        if arg == "--deadlock" {
            g_state.deadlock_mode = true
        }
    }

    ta := thread.create(worker_a)
    tb := thread.create(worker_b)
    thread.start(ta)
    thread.start(tb)
    thread.join(ta)
    thread.join(tb)
    thread.destroy(ta)
    thread.destroy(tb)

    // CHECKPOINT: hpc_odin_threads_done (counter=150)
    fmt.printf("hpc_odin_threads: counter=%d deadlock=%v\n", g_state.counter, g_state.deadlock_mode)
}
