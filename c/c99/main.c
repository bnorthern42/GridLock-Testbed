/*
 * GridLock Fixture: C99 Base Target (c99_demo)
 * Exercises: -std=c99 VLAs, designated initializers, <stdbool.h>, and DWARF
 * struct padding / cache-line layout inspection in the Struct Layout & Variables panes.
 * Flags: none. Expected exit: 0.
 */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

/* Deliberately unoptimized layout (32 bytes on 64-bit) for DWARF padding inspection */
typedef struct PaddedPacket {
    uint8_t tag;
    /* 7 bytes padding on 64-bit */
    double value;
    uint16_t flags;
    /* 2 bytes padding */
    uint32_t sequence;
    bool active;
    /* 7 bytes tail padding */
} PaddedPacket;

/* Compact layout (16 bytes) for side-by-side struct layout comparison against PaddedPacket */
typedef struct CompactPacket {
    double value;
    uint32_t sequence;
    uint16_t flags;
    uint8_t tag;
    bool active;
} CompactPacket;

/* Cache-line sized record (64 bytes = 8 doubles) for cache-line alignment inspection */
typedef struct CacheLineRow {
    double cells[8];
} CacheLineRow;

/* Uses a C99 variable-length array (VLA) on the stack for debugger stack-frame inspection */
static double accumulate_vla(size_t n, double scale) {
    double vla[n];
    double sum = 0.0;
    for (size_t i = 0; i < n; ++i) {
        vla[i] = (double)(i + 1) * scale;
        sum += vla[i];
    }
    /* CHECKPOINT: c99_vla_sum (n=8, scale=1.5 -> sum=54.0) */
    return sum;
}

int main(void) {
    PaddedPacket pkt = {
        .tag = 0x2A,
        .value = 3.14159265,
        .flags = 0x0102,
        .sequence = 1001U,
        .active = true
    };

    CompactPacket compact = {
        .value = pkt.value,
        .sequence = pkt.sequence,
        .flags = pkt.flags,
        .tag = pkt.tag,
        .active = pkt.active
    };

    CacheLineRow row = {
        .cells = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0}
    };

    double vla_total = accumulate_vla(8, 1.5);
    size_t padded_sz = sizeof(PaddedPacket);
    size_t compact_sz = sizeof(CompactPacket);
    size_t row_sz = sizeof(CacheLineRow);

    /* CHECKPOINT: c99_struct_sizes */
    printf("c99_demo: vla_total=%.2f padded=%zu compact=%zu cache_row=%zu active=%d seq=%u\n",
           vla_total, padded_sz, compact_sz, row_sz, (int)compact.active, compact.sequence);
    return (row.cells[7] == 8.0) ? 0 : 1;
}
