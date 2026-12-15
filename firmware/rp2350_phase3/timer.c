/* SDK 2.2.0 C runtime, real software locks, RAM vectors and timer IRQ callbacks. */
#include <stdio.h>
#include "pico/stdlib.h"
#include "pico/time.h"
volatile uint32_t initialized_data = 0x13579bdf;
volatile uint32_t zeroed_bss, ticks;
volatile float fa = 1.25f, fb = 2.5f, fc;
volatile double da = 1.25, db = 2.5, dc;
static bool tick(struct repeating_timer *timer) {
    (void)timer;
    ++ticks;
    gpio_xor_mask(1u << PICO_DEFAULT_LED_PIN);
    puts("SDK timer tick");
    return true;
}
int main(void) {
    if (initialized_data != 0x13579bdf || zeroed_bss) __breakpoint();
    fc = fa + fb;
    dc = da + db;
    stdio_init_all();
    gpio_init(PICO_DEFAULT_LED_PIN);
    gpio_set_dir(PICO_DEFAULT_LED_PIN, GPIO_OUT);
    struct repeating_timer timer;
    if (!add_repeating_timer_ms(-25, tick, NULL, &timer)) __breakpoint();
    sleep_ms(120);
    cancel_repeating_timer(&timer);
    if (ticks != 4) __breakpoint();
    zeroed_bss = 0x600d;
    __breakpoint();
    for (;;) __asm volatile("wfi");
}
