/* Startup inventory: compile unchanged SDK startup for flash, RAM and an
 * explicitly configured GPIO-MMIO/compiler-double variant. This is not an
 * emulated board acceptance program. */
#include "pico/stdlib.h"

volatile double input = 1.25;
volatile double result;

int main(void) {
    gpio_init(25);
    gpio_set_dir(25, GPIO_OUT);
    gpio_put(25, true);
    result = input + 2.5;
    for (;;) {
        tight_loop_contents();
    }
}
