/*
 * GridLock Fixture: C17 Base Target (c17_demo)
 * Exercises: dynamic heap arrays (Array Plotter & Memory View/Diff), data watchpoints
 * (watched_counter and state.energy), conditional breakpoints, low-count tracepoints,
 * and a 10,000-iteration loop for tracepoint/timepoint stress testing.
 * Flags: none. Expected exit: 0.
 */
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

/* Struct target for field-level write watchpoint inspection (state.energy) */
typedef struct WatchTarget {
    int iteration;
    double energy;
    uint32_t checksum;
} WatchTarget;

/* FNV-1a style quantized hash over wave array for deterministic verification */
static uint32_t hash_double_array(const double *arr, size_t n) {
    uint32_t h = 2166136261U;
    for (size_t i = 0; i < n; ++i) {
        int32_t quantized = (int32_t)(arr[i] * 1000.0);
        h ^= (uint32_t)quantized;
        h *= 16777619U;
    }
    return h;
}

int main(void) {
    const size_t n = 64;
    double *wave_prev = (double *)calloc(n, sizeof(double));
    double *wave_curr = (double *)calloc(n, sizeof(double));
    if (!wave_prev || !wave_curr) {
        free(wave_prev);
        free(wave_curr);
        return 1;
    }

    for (size_t i = 0; i < n; ++i) {
        double x = (double)i / (double)n;
        wave_prev[i] = sin(6.283185307179586 * x);
        wave_curr[i] = wave_prev[i];
    }

    int watched_counter = 0;
    WatchTarget state = {0, 0.0, 0U};

    /* Low-count loop for tracepoints, timepoints, memory diff, and array plotter */
    for (int step = 1; step <= 12; ++step) {
        for (size_t i = 1; i + 1 < n; ++i) {
            wave_curr[i] = 0.25 * wave_prev[i - 1] + 0.5 * wave_prev[i] + 0.25 * wave_prev[i + 1];
        }
        double energy = 0.0;
        for (size_t i = 0; i < n; ++i) {
            energy += wave_curr[i] * wave_curr[i];
            wave_prev[i] = wave_curr[i];
        }
        watched_counter += step;
        state.iteration = step;
        state.energy = energy;
        state.checksum = hash_double_array(wave_curr, n);
        /* CHECKPOINT: c17_wave_step (step=1..12, watched_counter=step*(step+1)/2) */
    }

    /* High-iteration loop for tracepoint/timepoint stress testing */
    uint64_t stress_acc = 0;
    for (int k = 0; k < 10000; ++k) {
        stress_acc += (uint64_t)((k * 3) ^ (k >> 1));
        /* CHECKPOINT: c17_stress_loop (k=0..9999) */
    }

    printf("c17_demo: iter=%d watched=%d energy=%.6f checksum=0x%08x stress=%llu\n",
           state.iteration, watched_counter, state.energy, state.checksum,
           (unsigned long long)stress_acc);

    free(wave_prev);
    free(wave_curr);
    return 0;
}
