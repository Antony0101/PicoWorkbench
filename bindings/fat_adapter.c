/* Each invocation runs in an isolated helper with one inherited disk image. */
#include <unistd.h>
#include <string.h>
#include "ff.h"
#include "diskio.h"

static FATFS volume;
static DIR listing;
static int image, writable;
static unsigned sectors;

DSTATUS disk_status(BYTE drive) {
    return drive ? STA_NOINIT : writable ? 0 : STA_PROTECT;
}
DSTATUS disk_initialize(BYTE drive) { return disk_status(drive); }

DRESULT disk_read(BYTE drive, BYTE *data, LBA_t sector, UINT count) {
    if (drive || sector >= sectors || count > sectors-sector) return RES_PARERR;
    size_t length = (size_t)count * 512;
    return pread(image, data, length, (off_t)sector * 512) == (ssize_t)length ? RES_OK : RES_ERROR;
}

DRESULT disk_write(BYTE drive, const BYTE *data, LBA_t sector, UINT count) {
    if (!writable) return RES_WRPRT;
    if (drive || sector >= sectors || count > sectors-sector) return RES_PARERR;
    size_t length = (size_t)count * 512;
    return pwrite(image, data, length, (off_t)sector * 512) == (ssize_t)length ? RES_OK : RES_ERROR;
}

DRESULT disk_ioctl(BYTE drive, BYTE command, void *data) {
    if (drive) return RES_PARERR;
    switch (command) {
        case CTRL_SYNC: return fsync(image) == 0 ? RES_OK : RES_ERROR;
        case GET_SECTOR_COUNT: *(LBA_t *)data = sectors; break;
        case GET_BLOCK_SIZE: *(DWORD *)data = 1; break;
        case GET_SECTOR_SIZE: *(WORD *)data = 512; break;
        default: return RES_PARERR;
    }
    return RES_OK;
}

int card_start(int fd, unsigned count, int write_access, int format) {
    image = fd;
    sectors = count;
    writable = write_access;
    if (format) {
        MKFS_PARM options = {.fmt = (format == 32 ? FM_FAT32 : FM_FAT) | FM_SFD, .n_fat = 2};
        BYTE buffer[16384];
        FRESULT rc = f_mkfs("", &options, buffer, sizeof buffer);
        if (rc) return rc;
    }
    FRESULT rc = f_mount(&volume, "", 1);
    if (rc) return rc;
    if (volume.fs_type != FS_FAT16 && volume.fs_type != FS_FAT32) return FR_NO_FILESYSTEM;
    if (format && (volume.fs_type == FS_FAT32 ? 32 : 16) != format) return FR_MKFS_ABORTED;
    return FR_OK;
}

int card_info(unsigned *free_sectors, unsigned *total_sectors, unsigned *fat_type) {
    DWORD clusters;
    FATFS *fs;
    FRESULT rc = f_getfree("", &clusters, &fs);
    if (rc) return rc;
    *free_sectors = clusters * fs->csize;
    *total_sectors = (fs->n_fatent - 2) * fs->csize;
    *fat_type = fs->fs_type == FS_FAT32 ? 32 : 16;
    return FR_OK;
}

int card_list(const char *path) { return f_opendir(&listing, path); }
int card_next(char *name, unsigned *size, int *directory) {
    FILINFO info = {0};
    FRESULT rc = f_readdir(&listing, &info);
    if (rc) return rc;
    memcpy(name, info.fname, sizeof info.fname);
    *directory = !!(info.fattrib & AM_DIR);
    *size = info.fsize;
    return FR_OK;
}

int card_transfer(const char *path, int host_fd, int writing, unsigned limit) {
    FIL file;
    FRESULT rc = f_open(&file, path, writing ? FA_CREATE_NEW | FA_WRITE : FA_READ);
    if (rc) return rc;
    BYTE buffer[65536];
    while (limit) {
        UINT n = limit > sizeof buffer ? sizeof buffer : limit, done = 0;
        if (writing) {
            ssize_t got = read(host_fd, buffer, n);
            if (got < 0) { rc = FR_DISK_ERR; break; }
            if (got == 0) break;
            rc = f_write(&file, buffer, got, &done);
            if (!rc && done != (UINT)got) rc = FR_DENIED;
        } else {
            rc = f_read(&file, buffer, n, &done);
            if (!rc && done && write(host_fd, buffer, done) != done) rc = FR_DISK_ERR;
        }
        if (rc || !done) break;
        limit -= done;
    }
    FRESULT closing = f_close(&file);
    return rc ? rc : closing;
}
