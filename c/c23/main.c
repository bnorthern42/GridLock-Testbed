#include <stdint.h>
#include <stdio.h>

int main(void) {
    constexpr int base_mask = 0b10110101;
    constexpr int shift_bits = 2;
    bool enabled = true;
    int *empty_ptr = nullptr;

    typeof(base_mask) shifted = (base_mask << shift_bits) & 0xFF;
    typeof(enabled) is_null = (empty_ptr == nullptr);

    /* CHECKPOINT: c23_features (base_mask=181, shifted=212, enabled=true, is_null=true) */
    printf("c23_demo: mask=%d shifted=%d enabled=%d is_null=%d\n",
           base_mask, shifted, (int)enabled, (int)is_null);
    return (shifted == 212 && is_null) ? 0 : 1;
}
