#include <stdalign.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#define TYPE_NAME(x) _Generic((x), \
    int: "int", \
    double: "double", \
    float: "float", \
    default: "other")

typedef struct AlignedCounter {
    _Alignas(64) atomic_int count;
    _Alignas(64) double accumulator;
} AlignedCounter;

_Static_assert(sizeof(uint64_t) == 8, "uint64_t must be 8 bytes");
_Static_assert(_Alignof(AlignedCounter) >= 64, "AlignedCounter must be 64-byte aligned");

int main(void) {
    AlignedCounter ctr;
    atomic_init(&ctr.count, 0);
    ctr.accumulator = 0.0;

    int iv = 42;
    double dv = 2.5;
    const char *i_type = TYPE_NAME(iv);
    const char *d_type = TYPE_NAME(dv);

    for (int step = 0; step < 10; ++step) {
        atomic_fetch_add_explicit(&ctr.count, 1, memory_order_relaxed);
        ctr.accumulator += dv;
    }

    int expected = 10;
    int cas_ok = atomic_compare_exchange_strong(&ctr.count, &expected, 99);
    int final_count = atomic_load(&ctr.count);
    size_t align_val = _Alignof(AlignedCounter);

    /* CHECKPOINT: c11_atomic_done (final_count=99, cas_ok=1, accumulator=25.0) */
    printf("c11_demo: i_type=%s d_type=%s align=%zu count=%d cas=%d acc=%.2f\n",
           i_type, d_type, align_val, final_count, cas_ok, ctr.accumulator);
    return (final_count == 99 && cas_ok == 1) ? 0 : 1;
}
