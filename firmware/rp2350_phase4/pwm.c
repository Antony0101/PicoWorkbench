/* Pico 2 PWM on GP25 (slice 4 B), with duty updates at wrap interrupts.
 * Timing follows the project's virtual system clock. At 1 MHz, DIV=10
 * and TOP=99 give a 1 kHz waveform. Inspect GP25 in the Runner logic trace. */
#include "pico/stdlib.h"
#include "hardware/pwm.h"
#include "hardware/irq.h"

volatile uint32_t wrap_count;
static void on_wrap(void) {
    unsigned slice = pwm_gpio_to_slice_num(25);
    pwm_clear_irq(slice);
    ++wrap_count;
    pwm_set_gpio_level(25, wrap_count & 1 ? 80 : 20);
    if (wrap_count == 4) pwm_set_enabled(slice, false);
}
int main(void) {
    gpio_set_function(25, GPIO_FUNC_PWM);
    unsigned slice = pwm_gpio_to_slice_num(25);
    pwm_config config = pwm_get_default_config();
    pwm_config_set_clkdiv(&config, 10.0f);
    pwm_config_set_wrap(&config, 99);
    pwm_init(slice, &config, false);
    pwm_set_gpio_level(25, 20);
    pwm_clear_irq(slice);
    irq_set_exclusive_handler(PWM_IRQ_WRAP_0, on_wrap);
    pwm_set_irq0_enabled(slice, true);
    irq_set_enabled(PWM_IRQ_WRAP_0, true);
    pwm_set_enabled(slice, true);
    while (wrap_count < 4) __asm volatile("wfi");
    __breakpoint();
    for (;;) __asm volatile("wfi");
}
