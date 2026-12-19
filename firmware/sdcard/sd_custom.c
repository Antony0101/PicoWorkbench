/* Minimal one-entry directory on a raw scratch card. Sector 0 stores the
 * signature, data sector, byte count and name. Sector 1 stores the contents. */
#include <stdio.h>
#include <string.h>
#include "pico/stdlib.h"
#include "ff.h"
#include "diskio.h"

static BYTE block[512];
int main(void) {
    stdio_init_all();
    if (disk_initialize(0) || disk_read(0, block, 0, 1)) return 1;
    if (!memcmp(block, "PWB1", 4)) {
        unsigned sector = block[4], length = block[5];
        printf("File %.24s: ", block + 6);
        if (disk_read(0, block, sector, 1)) return 2;
        block[length] = 0;
        puts((char *)block);
    } else {
        for (unsigned i = 0; i < sizeof block; ++i)
            if (block[i]) { puts("Use a blank card"); return 3; }
        const char payload[] = "Custom storage works";
        memcpy(block, payload, sizeof payload);
        if (disk_write(0, block, 1, 1)) return 4;
        memset(block, 0, sizeof block);
        memcpy(block, "PWB1", 4);
        block[4] = 1;
        block[5] = sizeof payload - 1;
        memcpy(block + 6, "hello.txt", 9);
        if (disk_write(0, block, 0, 1)) return 5;
        puts("Created hello.txt. Reset to read it.");
    }
    for (;;) __asm volatile("wfi");
}
