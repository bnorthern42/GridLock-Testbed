// GridLock E2E Fixture: Deterministic Rust Multi-Threading Inspection (rust_threads)
// Spawns 2 native std::thread workers and holds them alive across threads_inspect_checkpoint
// so GridLock deterministically observes >= 3 live threads (main + 2 workers) at breakpoint.
use std::io::{self, Write};
use std::sync::atomic::{AtomicI32, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

static PROBE: AtomicI32 = AtomicI32::new(0);

#[no_mangle]
#[inline(never)]
pub extern "C" fn threads_inspect_checkpoint(ready_count: i32) {
    // Deterministic breakpoint site with both worker threads guaranteed alive.
    let v = PROBE.fetch_add(ready_count + 1, Ordering::SeqCst);
    PROBE.store(v + 1, Ordering::SeqCst);
}

fn main() {
    let ready = Arc::new(AtomicI32::new(0));
    let release = Arc::new(AtomicI32::new(0));
    let done = Arc::new(AtomicI32::new(0));

    let mut handles = Vec::new();
    for _ in 0..2 {
        let r = Arc::clone(&ready);
        let rel = Arc::clone(&release);
        let d = Arc::clone(&done);
        handles.push(thread::spawn(move || {
            r.fetch_add(1, Ordering::SeqCst);
            while rel.load(Ordering::SeqCst) == 0 {
                thread::sleep(Duration::from_millis(5));
            }
            d.fetch_add(1, Ordering::SeqCst);
        }));
    }

    while ready.load(Ordering::SeqCst) < 2 {
        thread::sleep(Duration::from_millis(2));
    }

    threads_inspect_checkpoint(ready.load(Ordering::SeqCst));

    release.store(1, Ordering::SeqCst);
    for h in handles {
        h.join().unwrap();
    }

    println!("THREADS_DONE lang=rust count={}", done.load(Ordering::SeqCst));
    let _ = io::stdout().flush();
}
