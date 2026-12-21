#include <stdio.h>

/*
 * Git Merge Conflict Fixture
 * Both main and test/merge-conflict modify the lines between the markers below.
 */

/* CONFLICT_REGION_START */
static const char *MERGE_PROFILE = "baseline-main";
static const double RELAXATION_FACTOR = 0.50;
static const int MAX_SWEEPS = 16;
/* CONFLICT_REGION_END */

double run_conflict_demo_step(double value) {
    double acc = value;
    for (int i = 0; i < MAX_SWEEPS; ++i) {
        acc = acc * RELAXATION_FACTOR + 1.0;
    }
    return acc;
}

int main(void) {
    double out = run_conflict_demo_step(4.0);
    printf("conflict_demo: profile=%s sweeps=%d out=%.6f\n",
           MERGE_PROFILE, MAX_SWEEPS, out);
    return 0;
}
