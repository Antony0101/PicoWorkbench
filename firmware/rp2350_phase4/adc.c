/* SDK ADC inputs 0-3 (GP26-29) and temperature raw input 4.
 * Supply samples in Runner -> I/O inputs. Continuous input 3 uses FIFO IRQs. */
#include "pico/stdlib.h"
#include "hardware/adc.h"
#include "hardware/irq.h"
volatile uint32_t samples[5], fifo_samples[8], sample_count;
static void on_adc(void) {
    while (!adc_fifo_is_empty() && sample_count < 8) fifo_samples[sample_count++] = adc_fifo_get();
    if (sample_count == 8) { adc_run(false); adc_irq_set_enabled(false); }
}
int main(void) {
    adc_init();
    for (unsigned p = 26; p < 30; p++) adc_gpio_init(p);
    adc_set_temp_sensor_enabled(true);
    for (unsigned i = 0; i < 5; i++) { adc_select_input(i); samples[i] = adc_read(); }
    adc_select_input(3);
    adc_set_clkdiv(47999.0f);
    adc_fifo_setup(true, true, 1, false, false);
    irq_set_exclusive_handler(ADC_IRQ_FIFO, on_adc);
    irq_set_enabled(ADC_IRQ_FIFO, true);
    adc_irq_set_enabled(true); adc_run(true);
    while (sample_count < 8) __asm volatile("wfi");
    __breakpoint();
    for (;;) __asm volatile("wfi");
}
