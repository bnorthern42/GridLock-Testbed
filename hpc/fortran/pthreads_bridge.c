/*
 * GridLock HPC Fixture: C-ABI Pthreads Bridge for Fortran (hpc/fortran/pthreads_bridge.c)
 * Called from hpc/fortran/pthreads_demo.f90 via iso_c_binding to exercise
 * dual-mutex contention and optional AB/BA lock-order deadlock (deadlock_flag != 0).
 */
#define _POSIX_C_SOURCE 200809L
#include <pthread.h>
#include <time.h>

static void sleep_ms_f(long ms) {
    struct timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (ms % 1000) * 1000000L;
    nanosleep(&ts, NULL);
}

static pthread_mutex_t g_f_lock_a = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t g_f_lock_b = PTHREAD_MUTEX_INITIALIZER;
static int g_f_counter = 0;
static int g_f_deadlock = 0;

static void *f_worker_a(void *arg) {
    (void)arg;
    for (int i = 0; i < 50; ++i) {
        pthread_mutex_lock(&g_f_lock_a);
        if (g_f_deadlock) sleep_ms_f(50);
        pthread_mutex_lock(&g_f_lock_b);
        g_f_counter += 1;
        pthread_mutex_unlock(&g_f_lock_b);
        pthread_mutex_unlock(&g_f_lock_a);
    }
    return NULL;
}

static void *f_worker_b(void *arg) {
    (void)arg;
    for (int i = 0; i < 50; ++i) {
        if (g_f_deadlock) {
            pthread_mutex_lock(&g_f_lock_b);
            sleep_ms_f(50);
            pthread_mutex_lock(&g_f_lock_a);
            g_f_counter += 2;
            pthread_mutex_unlock(&g_f_lock_a);
            pthread_mutex_unlock(&g_f_lock_b);
        } else {
            pthread_mutex_lock(&g_f_lock_a);
            pthread_mutex_lock(&g_f_lock_b);
            g_f_counter += 2;
            pthread_mutex_unlock(&g_f_lock_b);
            pthread_mutex_unlock(&g_f_lock_a);
        }
    }
    return NULL;
}

int fortran_run_pthreads(int deadlock_flag) {
    g_f_counter = 0;
    g_f_deadlock = deadlock_flag;

    pthread_t ta, tb;
    pthread_create(&ta, NULL, f_worker_a, NULL);
    pthread_create(&tb, NULL, f_worker_b, NULL);
    pthread_join(ta, NULL);
    pthread_join(tb, NULL);
    return g_f_counter;
}
