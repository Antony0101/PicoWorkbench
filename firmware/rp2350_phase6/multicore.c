/* Pico 2 SDK 2.2.0: core 0 sends work every 250 ms. Core 1 updates
 * shared SRAM under spinlock 31, drives GP25, and replies via FIFO IRQ25.
 * Doorbell IRQ26 announces that core 1 is ready. Direct SDK ELF startup
 * uses the documented simulator ROM launch shim, not an embedded ROM. */
#include <stdio.h>
#include "pico/stdlib.h"
#include "pico/multicore.h"
#include "hardware/irq.h"
#include "hardware/sync.h"
#include "hardware/structs/sio.h"
volatile uint32_t sent, processed, replies, ready, core_ids[2];
static void on_fifo(void) {
    while (multicore_fifo_rvalid()) {
        uint32_t value = multicore_fifo_pop_blocking();
        ++replies;
        printf("Core 1 count: %08lx\n", (unsigned long)value);
    }
    multicore_fifo_clear_irq();
}
static void on_doorbell(void) {
    sio_hw->doorbell_in_clr = 1;
    ready = 1;
}
static void core1_entry(void) {
    core_ids[1] = get_core_num();
    sio_hw->doorbell_out_set = 1;
    for (;;) {
        uint32_t word = multicore_fifo_pop_blocking();
        uint32_t saved = spin_lock_blocking(spin_lock_instance(31));
        processed += word;
        uint32_t value = processed;
        spin_unlock(spin_lock_instance(31), saved);
        gpio_put(25, value & 1);
        multicore_fifo_push_blocking(value);
    }
}
int main(void) {
    stdio_init_all();
    core_ids[0] = get_core_num();
    gpio_init(25); gpio_set_dir(25, true);
    irq_set_exclusive_handler(SIO_IRQ_FIFO, on_fifo);
    irq_set_exclusive_handler(SIO_IRQ_BELL, on_doorbell);
    multicore_launch_core1(core1_entry);
    multicore_fifo_clear_irq();
    irq_clear(SIO_IRQ_FIFO);
    irq_set_enabled(SIO_IRQ_FIFO, true);
    irq_set_enabled(SIO_IRQ_BELL, true);
    while (!ready) __wfi();
    for (uint i = 0; i < 8; ++i) {
        sleep_ms(250);
        uint32_t saved = spin_lock_blocking(spin_lock_instance(31));
        ++sent;
        spin_unlock(spin_lock_instance(31), saved);
        multicore_fifo_push_blocking(1);
    }
    while (replies != 8) __wfi();
    __breakpoint();
    for (;;) __wfi();
}
