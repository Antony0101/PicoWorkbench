/* Pico 2 SPI loopback: GP16 RX, GP17 software CS, GP18 SCK, GP19 TX. */
#include "pico/stdlib.h"
#include "hardware/spi.h"
#define SPI_PORT spi0
#define PIN_RX 16
#define PIN_CS 17
#define PIN_SCK 18
#define PIN_TX 19
volatile uint8_t received[4][16], read_values[4][16];
volatile int counts[4][3];
volatile uint32_t status[4];
int main(void) {
    spi_init(SPI_PORT, 1000000);
    gpio_set_function(PIN_RX, GPIO_FUNC_SPI);
    gpio_set_function(PIN_SCK, GPIO_FUNC_SPI);
    gpio_set_function(PIN_TX, GPIO_FUNC_SPI);
    gpio_init(PIN_CS); gpio_set_dir(PIN_CS, GPIO_OUT); gpio_put(PIN_CS, 1);
    gpio_set_input_enabled(PIN_CS, false);
    gpio_set_input_enabled(PIN_SCK, false);
    gpio_set_input_enabled(PIN_TX, false);
    uint8_t tx[16];
    for (unsigned i = 0; i < 16; i++) tx[i] = 0xa0+i;
    for (unsigned mode = 0; mode < 4; mode++) {
        spi_set_format(SPI_PORT, 8, (mode >> 1) & 1, mode & 1, SPI_MSB_FIRST);
        gpio_put(PIN_CS, 0);
        counts[mode][0] = spi_write_blocking(SPI_PORT, tx, 16);
        counts[mode][1] = spi_write_read_blocking(SPI_PORT, tx, (uint8_t *)received[mode], 16);
        counts[mode][2] = spi_read_blocking(SPI_PORT, 0x3c, (uint8_t *)read_values[mode], 16);
        gpio_put(PIN_CS, 1);
        status[mode] = spi_get_hw(SPI_PORT)->ris;
    }
    __breakpoint();
    for (;;) __asm volatile("wfi");
}
