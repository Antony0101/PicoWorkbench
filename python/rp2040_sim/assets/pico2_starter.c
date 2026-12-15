/* Experimental Pico 2 / RP2350A Arm Secure direct-load preview.
 * Core 0 toggles GP25 every 250 ms and prints to UART0 from TIMER0 IRQ0.
 * No SDK startup, ROM boot or core-1 launch is required.
 */
typedef unsigned int u32;
#define REG(a) (*(volatile u32 *)(a))
#define SIO 0xd0000000u
#define TIMER0 0x400b0000u
void reset_handler(void);
void timer_handler(void);
__attribute__((section(".vectors"), used))
const u32 vectors[68] = {
    [0] = 0x20082000u, [1] = (u32)reset_handler, [16] = (u32)timer_handler
};
volatile u32 ticks;
void timer_handler(void) {
    REG(TIMER0 + 0x3c) = 1;
    ticks++;
    REG(SIO + 0x28) = 1u << 25;
    const char *text = "Pico 2 timer tick\n";
    while (*text) REG(0x40070000u) = (u32)*text++;
    REG(TIMER0 + 0x10) = REG(TIMER0 + 0x28) + 250000u;
}
void reset_handler(void) {
    REG(0x40028000u + 25 * 8 + 4) = 5;
    REG(0x40038000u + 4 + 25 * 4) = 0x56;
    REG(SIO + 0x38) = 1u << 25;
    REG(0x40070030u) = 0x101;
    REG(0x4010801cu) = 12;
    REG(0x40108018u) = 1;
    REG(0xe000e100u) = 1;
    REG(TIMER0 + 0x40) = 1;
    REG(TIMER0 + 0x10) = REG(TIMER0 + 0x28) + 250000u;
    for (;;) __asm volatile("wfi");
}
