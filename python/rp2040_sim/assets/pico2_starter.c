/* Pico 2 / RP2350A, Arm Secure direct-load project.
 * This source is saved as an editable starter. The Phase 1 simulator supports
 * project metadata only; RP2350 execution arrives with the M33 preview.
 */
typedef unsigned int u32;

void reset_handler(void);

__attribute__((section(".vectors"), used))
const u32 vectors[] = {0x20082000u, (u32)reset_handler};

void reset_handler(void) {
    for (;;) __asm volatile("wfi");
}
