"""Desktop-only adapter for the same FatFs used in the SPI firmware example."""
from cffi import FFI

ffibuilder = FFI()
ffibuilder.cdef("""
int card_start(int fd, unsigned sectors, int writable, int format);
int card_info(unsigned *free_sectors, unsigned *total_sectors, unsigned *fat_type);
int card_list(const char *path);
int card_next(char *name, unsigned *size, int *directory);
int card_transfer(const char *path, int host_fd, int writing, unsigned limit);
int f_unlink(const char *path);
int f_rename(const char *old, const char *new_name);
int f_mkdir(const char *path);
""")
ffibuilder.set_source("rp2040_sim._fatfs", '#include "fat_adapter.c"',
    sources=['firmware/sdcard/fatfs/ff.c', 'firmware/sdcard/fatfs/ffunicode.c'],
    include_dirs=['firmware/sdcard/fatfs', 'bindings'],
    depends=['bindings/fat_adapter.c', 'firmware/sdcard/fatfs/ffconf.h'],
    define_macros=[('_FILE_OFFSET_BITS', '64')])
