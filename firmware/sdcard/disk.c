/* Minimal 512-byte SD SPI block driver for the Pico SDK examples. */
#include "pico/stdlib.h"
#include "hardware/spi.h"
#include "ff.h"
#include "diskio.h"

#define CS 17
static unsigned scale, sectors;
static uint8_t xfer(uint8_t tx) {
    uint8_t rx;
    spi_write_read_blocking(spi0, &tx, &rx, 1);
    return rx;
}

static void release(void) {
    gpio_put(CS, 1);
    xfer(255);
}

static int wait_byte(uint8_t value) {
    for (unsigned i = 0; i < 10000; ++i) if (xfer(255) == value) return 1;
    return 0;
}

static uint8_t command(uint8_t n, uint32_t arg) {
    release();
    gpio_put(CS, 0);
    xfer(64 | n);
    for (int i = 24; i >= 0; i -= 8) xfer(arg >> i);
    xfer(n == 0 ? 0x95 : n == 8 ? 0x87 : 1);
    for (unsigned i = 0; i < 16; ++i) {
        uint8_t r = xfer(255);
        if (r < 128) return r;
    }
    return 255;
}

DSTATUS disk_status(BYTE drive) {
    return drive || !sectors ? STA_NOINIT : 0;
}

DSTATUS disk_initialize(BYTE drive) {
    if (drive) return STA_NOINIT;
    sectors = 0;
    gpio_init(CS);
    gpio_put(CS, 1);
    gpio_set_dir(CS, GPIO_OUT);
    spi_init(spi0, 400000);
    gpio_set_function(16, GPIO_FUNC_SPI);
    gpio_set_function(18, GPIO_FUNC_SPI);
    gpio_set_function(19, GPIO_FUNC_SPI);
    for (int i = 0; i < 10; i++) xfer(255);
    if (command(0, 0) != 1 || command(8, 0x1aa) != 1) goto end;
    for (int i = 0; i < 4; i++) xfer(255);
    for (int i = 0; i < 100; ++i) {
        command(55, 0);
        if (!command(41, 1u << 30)) break;
    }
    if (command(58, 0)) goto end;
    scale = (xfer(255) & 64) ? 1 : 512;
    for (int i = 0; i < 3; i++) xfer(255);
    if (command(16, 512) || command(9, 0) || !wait_byte(0xfe)) goto end;
    uint8_t csd[16];
    spi_read_blocking(spi0, 255, csd, sizeof csd);
    xfer(255); xfer(255);
    if (scale == 1) {
        sectors = (1 + ((csd[7] & 63) << 16) + (csd[8] << 8) + csd[9]) * 1024;
    } else {
        unsigned size = 1 + ((csd[6] & 3) << 10) + (csd[7] << 2) + (csd[8] >> 6);
        unsigned mult = ((csd[9] & 3) << 1) | (csd[10] >> 7);
        sectors = (size << (mult + 2 + (csd[5] & 15))) / 512;
    }
end:
    release();
    return disk_status(drive);
}

DRESULT disk_read(BYTE drive, BYTE *data, LBA_t sector, UINT count) {
    if (disk_status(drive)) return RES_NOTRDY;
    for (; count; --count, data += 512, ++sector) {
        if (command(17, sector * scale) || !wait_byte(0xfe)) {
            release();
            return RES_ERROR;
        }
        spi_read_blocking(spi0, 255, data, 512);
        xfer(255); xfer(255);
        release();
    }
    return RES_OK;
}

DRESULT disk_write(BYTE drive, const BYTE *data, LBA_t sector, UINT count) {
    if (disk_status(drive)) return RES_NOTRDY;
    for (; count; --count, data += 512, ++sector) {
        if (command(24, sector * scale)) { release(); return RES_ERROR; }
        xfer(0xfe);
        spi_write_blocking(spi0, data, 512);
        xfer(255); xfer(255);
        int ok = (xfer(255) & 31) == 5 && wait_byte(255);
        release();
        if (!ok) return RES_ERROR;
    }
    return RES_OK;
}

DRESULT disk_ioctl(BYTE drive, BYTE op, void *arg) {
    if (disk_status(drive)) return RES_NOTRDY;
    if (op == CTRL_SYNC) return RES_OK;
    if (op == GET_SECTOR_COUNT) *(LBA_t *)arg = sectors;
    else if (op == GET_BLOCK_SIZE) *(DWORD *)arg = 1;
    else if (op == GET_SECTOR_SIZE) *(WORD *)arg = 512;
    else return RES_PARERR;
    return RES_OK;
}
