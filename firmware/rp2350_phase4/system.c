/* Pico 2 running-time POWMAN alarm and fed watchdog (SDK 2.2.0). */
#include "pico/stdlib.h"
#include "hardware/powman.h"
#include "hardware/watchdog.h"
#include "hardware/irq.h"
volatile uint32_t alarm_count, remaining[2];
volatile uint64_t alarm_time;
static void on_alarm(void) {
    powman_timer_disable_alarm(); powman_clear_alarm();
    alarm_time = powman_timer_get_ms(); ++alarm_count;
}
int main(void) {
    watchdog_enable(20, true);
    sleep_ms(2);
    remaining[0] = watchdog_get_time_remaining_us();
    watchdog_update(); remaining[1] = watchdog_get_time_remaining_us();
    powman_timer_set_1khz_tick_source_lposc();
    powman_timer_set_ms(UINT64_C(0xfffffffd));
    powman_timer_start();
    powman_timer_set_1khz_tick_source_xosc();
    irq_set_exclusive_handler(POWMAN_IRQ_TIMER, on_alarm);
    irq_set_enabled(POWMAN_IRQ_TIMER, true);
    powman_timer_enable_alarm_at_ms(UINT64_C(0x100000002));
    while (!alarm_count) __asm volatile("wfi");
    watchdog_disable(); powman_timer_stop();
    __breakpoint();
    for (;;) __asm volatile("wfi");
}
