// GridLock HPC Fixture: Rust Native Threads Mutex Contention (hpc_rust_threads)
// Exercises: std::thread spawning, Arc<Mutex<i32>> lock contention, and optional
// AB/BA lock-order deadlock inspection in GridLock Threads / Stack panes.
// Flags: --deadlock. Expected exit: 0 (normal, counter=150).
use std::env;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

fn main() {
    let deadlock_mode = env::args().any(|a| a == "--deadlock");

    let lock_a = Arc::new(Mutex::new(0i32));
    let lock_b = Arc::new(Mutex::new(0i32));

    let a1 = Arc::clone(&lock_a);
    let b1 = Arc::clone(&lock_b);
    let t1 = thread::spawn(move || {
        for _ in 0..50 {
            let mut ga = a1.lock().unwrap();
            if deadlock_mode {
                thread::sleep(Duration::from_millis(50));
            }
            let mut gb = b1.lock().unwrap();
            *ga += 1;
            *gb += 1;
        }
    });

    let a2 = Arc::clone(&lock_a);
    let b2 = Arc::clone(&lock_b);
    let t2 = thread::spawn(move || {
        for _ in 0..50 {
            if deadlock_mode {
                let mut gb = b2.lock().unwrap();
                thread::sleep(Duration::from_millis(50));
                let mut ga = a2.lock().unwrap();
                *ga += 2;
                *gb += 2;
            } else {
                let mut ga = a2.lock().unwrap();
                let mut gb = b2.lock().unwrap();
                *ga += 2;
                *gb += 2;
            }
        }
    });

    t1.join().unwrap();
    t2.join().unwrap();

    let total = *lock_a.lock().unwrap();
    // CHECKPOINT: hpc_rust_threads_done (total=150)
    println!("hpc_rust_threads: counter={} deadlock={}", total, deadlock_mode);
    assert_eq!(total, 150);
}
