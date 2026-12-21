/*
 * GridLock HPC Fixture: C POSIX Threads Mutex Contention (hpc_c_pthreads)
 * Exercises: pthread_create/join, dual-mutex contention, Attach-to-Process,
 * and deterministic AB/BA lock-order deadlock inspection.
 * Flags:
 *   --deadlock  Reverses lock acquisition order in worker_b to trigger deadlock
 * Expected exit: 0 (normal, counter=150).
 */
#define _POSIX_C_SOURCE 200809L
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

static void sleep_ms(long ms) {
    struct timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (ms % 1000) * 1000000L;
    nanosleep(&ts, NULL);
}

static pthread_mutex_t g_lock_a = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t g_lock_b = PTHREAD_MUTEX_INITIALIZER;
static int g_shared_counter = 0;
static bool g_deadlock_mode = false;

static void *worker_a(void *arg) {
    (void)arg;
    for (int i = 0; i < 50; ++i) {
        pthread_mutex_lock(&g_lock_a);
        if (g_deadlock_mode) {
            sleep_ms(50);
        }
        pthread_mutex_lock(&g_lock_b);
        g_shared_counter += 1;
        pthread_mutex_unlock(&g_lock_b);
        pthread_mutex_unlock(&g_lock_a);
    }
    return NULL;
}

static void *worker_b(void *arg) {
    (void)arg;
    for (int i = 0; i < 50; ++i) {
        if (g_deadlock_mode) {
            /* Deliberate AB/BA lock inversion for deadlock detection */
            pthread_mutex_lock(&g_lock_b);
            sleep_ms(50);
            pthread_mutex_lock(&g_lock_a);
            g_shared_counter += 2;
            pthread_mutex_unlock(&g_lock_a);
            pthread_mutex_unlock(&g_lock_b);
        } else {
            pthread_mutex_lock(&g_lock_a);
            pthread_mutex_lock(&g_lock_b);
            g_shared_counter += 2;
            pthread_mutex_unlock(&g_lock_b);
            pthread_mutex_unlock(&g_lock_a);
        }
    }
    return NULL;
}

int main(int argc, char **argv) {
    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--deadlock") == 0) {
            g_deadlock_mode = true;
        }
    }

    pthread_t ta, tb;
    pthread_create(&ta, NULL, worker_a, NULL);
    pthread_create(&tb, NULL, worker_b, NULL);
    pthread_join(ta, NULL);
    pthread_join(tb, NULL);

    /* CHECKPOINT: hpc_c_pthreads_done (g_shared_counter=150) */
    printf("hpc_c_pthreads: counter=%d deadlock=%d\n", g_shared_counter, (int)g_deadlock_mode);
    return (g_shared_counter == 150) ? 0 : 1;
}
