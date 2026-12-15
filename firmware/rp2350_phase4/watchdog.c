/* Watchdog expiry restarts the configured ELF entry, with scratch retention.
 * This uses the simulator SDK shortcut; no real ROM boot executes. */
#include "pico/stdlib.h"
#include "hardware/watchdog.h"
volatile uint32_t watchdog_reset, enable_reset, zeroed_bss;
int main(void) {
    watchdog_reset = watchdog_caused_reboot();
    enable_reset = watchdog_enable_caused_reboot();
    if (watchdog_reset) {
        __breakpoint();
    } else {
        zeroed_bss = 123;
        watchdog_hw->scratch[0] = 0xcafe;
        watchdog_enable(2, false);
    }
    for (;;) __asm volatile("wfi");
}
