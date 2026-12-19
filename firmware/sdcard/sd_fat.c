/* Use Runner to format a blank card first, or set FORMAT_CARD to 1 on a
 * disposable card to let the simulated firmware create its own volume. */
#include "pico/stdlib.h"
#include <stdio.h>
#include "ff.h"

#define FORMAT_CARD 0

static FATFS volume;
static FIL file;
static char buffer[64];

int main(void) {
    stdio_init_all();
    FRESULT rc = FR_OK;
#if FORMAT_CARD
    static BYTE work[4096];
    rc = f_mkfs("", NULL, work, sizeof work);
#endif
    if (!rc) rc = f_mount(&volume, "", 1);
    UINT n;
    if (!rc && f_open(&file, "host.txt", FA_READ) == FR_OK) {
        rc = f_read(&file, buffer, sizeof buffer - 1, &n);
        if (!rc) printf("From Runner: %s\n", buffer);
        f_close(&file);
    }
    if (!rc) rc = f_open(&file, "hello.txt", FA_CREATE_ALWAYS | FA_WRITE);
    if (!rc) {
        const char text[] = "Hello from FatFs!\n";
        rc = f_write(&file, text, sizeof text-1, &n);
        if (!rc && n != sizeof text-1) rc = FR_DENIED;
        if (f_close(&file)) rc = FR_DISK_ERR;
    }
    f_mount(NULL, "", 0);
    printf("FatFs result %d\n", rc);
    for (;;) __asm volatile("wfi");
}
