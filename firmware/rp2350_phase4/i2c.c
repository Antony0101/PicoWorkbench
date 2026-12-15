/* Pico 2 SDK register-sensor example: GP4 SDA, GP5 SCL, address 0x48. */
#include "pico/stdlib.h"
#include "hardware/i2c.h"
volatile int written, read_count;
volatile uint8_t sensor_values[2];
int main(void) {
    i2c_init(i2c0, 100000);
    gpio_set_function(4, GPIO_FUNC_I2C);
    gpio_set_function(5, GPIO_FUNC_I2C);
    gpio_pull_up(4); gpio_pull_up(5);
    uint8_t update[2] = {2, 0x9c};
    written = i2c_write_blocking(i2c0, 0x48, update, 2, false);
    uint8_t reg = 0;
    i2c_write_blocking(i2c0, 0x48, &reg, 1, true);
    read_count = i2c_read_blocking(i2c0, 0x48, (uint8_t *)sensor_values, 2, false);
    __breakpoint();
    for (;;) __asm volatile("wfi");
}
