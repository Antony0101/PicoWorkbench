/* Format the card as FAT16 or FAT32, then adjust ADC0 in Runner. */
#include <stdio.h>
#include "pico/stdlib.h"
#include "hardware/adc.h"
#include "ff.h"

static FATFS fs;
static FIL log_file;

int main(void) {
    stdio_init_all();
    adc_init();
    adc_gpio_init(26);
    adc_select_input(0);
    if (f_mount(&fs, "", 1)) { puts("Format and insert the SD card first"); return 1; }
    for (unsigned i = 0; i < 10; ++i) {
        char line[48];
        unsigned len = snprintf(line, sizeof line, "%u,%u\n", i, adc_read());
        UINT written;
        if (f_open(&log_file, "sensor.csv", FA_OPEN_APPEND | FA_WRITE)) return 2;
        FRESULT rc = f_write(&log_file, line, len, &written);
        if (f_close(&log_file) || rc || written != len) return 3;
        printf("%s", line);
        sleep_ms(500);
    }
    f_mount(NULL, "", 0);
    puts("Log saved");
    for (;;) __asm volatile("wfi");
}
