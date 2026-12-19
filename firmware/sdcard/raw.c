/* Direct-load Pico / Pico 2. Use an unformatted scratch card.
 * Writes sector 100, reads it back, and leaves the copy in SRAM. */
typedef unsigned int u32;
typedef unsigned char u8;
#define R(a) (*(volatile u32 *)(a))
#define CS (1u << 17)
#ifdef __ARM_ARCH_8M_MAIN__
#define SPI 0x40080000u
#define IO 0x40028004u
#define TOP 0x20082000u
#define SELECT 0xd0000020u
#define DESELECT 0xd0000018u
#define ENABLE 0xd0000038u
#else
#define SPI 0x4003c000u
#define IO 0x40014004u
#define TOP 0x20042000u
#define SELECT 0xd0000018u
#define DESELECT 0xd0000014u
#define ENABLE 0xd0000024u
#endif

void reset_handler(void);
__attribute__((section(".vectors"), used))
const u32 vectors[] = {TOP, (u32)reset_handler};
volatile u8 received[512];
volatile u32 success;

static u8 transfer(u8 value) {
    R(SPI + 8) = value;
    while (!(R(SPI + 12) & 4)) {}
    return R(SPI + 8);
}

static u8 command(u8 number, u32 argument, u8 crc) {
    R(DESELECT) = CS;
    transfer(255);
    R(SELECT) = CS;
    transfer(64 | number);
    for (int i = 24; i >= 0; i -= 8) transfer(argument >> i);
    transfer(crc);
    for (int i = 0; i < 16; ++i) {
        u8 r = transfer(255);
        if (r < 128) return r;
    }
    return 255;
}

static int check_sector(void) {
    for (int i = 0; i < 10; ++i) transfer(255);
    if (command(0, 0, 0x95) != 1 || command(8, 0x1aa, 0x87) != 1) return 0;
    for (int i = 0; i < 4; ++i) transfer(255);
    for (int i = 0; i < 100; ++i) {
        command(55, 0, 1);
        if (!command(41, 1u << 30, 1)) break;
    }
    if (command(58, 0, 1)) return 0;
    u32 address = (transfer(255) & 64) ? 100 : 100 * 512;
    for (int i = 0; i < 3; ++i) transfer(255);
    if (command(16, 512, 1) || command(24, address, 1)) return 0;
    transfer(0xfe);
    for (int i = 0; i < 512; ++i) transfer(i);
    transfer(255);
    transfer(255);
    if ((transfer(255) & 31) != 5) return 0;
    while (transfer(255) == 0) {}
    if (command(17, address, 1)) return 0;
    for (int i = 0; i < 1000; ++i) {
        if (transfer(255) != 0xfe) continue;
        for (int j = 0; j < 512; ++j) received[j] = transfer(255);
        transfer(255);
        transfer(255);
        for (int j = 0; j < 512; ++j) if (received[j] != (u8)j) return 0;
        return 1;
    }
    return 0;
}

void reset_handler(void) {
    for (u32 p = 16; p <= 19; ++p) {
        R(IO + p*8) = p == 17 ? 5 : 1;
#ifdef __ARM_ARCH_8M_MAIN__
        R(0x40038004u + p*4) = 0x58;
#endif
    }
    R(DESELECT) = CS;
    R(ENABLE) = CS;
    R(SPI) = 7;
    R(SPI + 16) = 2;
    R(SPI + 4) = 2;
    success = check_sector();
    R(DESELECT) = CS;
    __asm volatile("bkpt 0");
    for (;;) {}
}
