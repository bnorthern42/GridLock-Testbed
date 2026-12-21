/*
 * GridLock HPC Fixture: C++ std::thread Mutex Contention (hpc_cpp_threads)
 * Exercises: std::thread, std::mutex/std::lock_guard contention, and AB/BA
 * lock-order deadlock inspection in GridLock Threads / Stack panes.
 * Flags:
 *   --deadlock  Reverses lock order in thread t2 to trigger deterministic deadlock
 * Expected exit: 0 (normal, total=150).
 */
#include <chrono>
#include <cstring>
#include <iostream>
#include <mutex>
#include <thread>

static std::mutex g_mtx_a;
static std::mutex g_mtx_b;
static int g_shared_total = 0;

int main(int argc, char **argv) {
    bool deadlock_mode = false;
    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--deadlock") == 0) {
            deadlock_mode = true;
        }
    }

    std::thread t1([&]() {
        for (int i = 0; i < 50; ++i) {
            std::lock_guard<std::mutex> la(g_mtx_a);
            if (deadlock_mode) {
                std::this_thread::sleep_for(std::chrono::milliseconds(50));
            }
            std::lock_guard<std::mutex> lb(g_mtx_b);
            g_shared_total += 1;
        }
    });

    std::thread t2([&]() {
        for (int i = 0; i < 50; ++i) {
            if (deadlock_mode) {
                std::lock_guard<std::mutex> lb(g_mtx_b);
                std::this_thread::sleep_for(std::chrono::milliseconds(50));
                std::lock_guard<std::mutex> la(g_mtx_a);
                g_shared_total += 2;
            } else {
                std::lock_guard<std::mutex> la(g_mtx_a);
                std::lock_guard<std::mutex> lb(g_mtx_b);
                g_shared_total += 2;
            }
        }
    });

    t1.join();
    t2.join();

    // CHECKPOINT: hpc_cpp_threads_done (g_shared_total=150)
    std::cout << "hpc_cpp_threads: total=" << g_shared_total
              << " deadlock=" << (deadlock_mode ? 1 : 0) << "\n";
    return (g_shared_total == 150) ? 0 : 1;
}
