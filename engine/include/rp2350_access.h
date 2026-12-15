/* RP2350 A2 bus endpoint decode, shared by CPU, DMA and debugger filters.
 * Register values follow the pinned Pico SDK 2.2.0 accessctrl/addressmap headers.
 */
#ifndef PICOWORKBENCH_RP2350_ACCESS_H
#define PICOWORKBENCH_RP2350_ACCESS_H
#include <stdint.h>
#include <stdbool.h>
static inline unsigned rp2350_access_index(uint32_t a) {
    if (a < 0x10000000u) return 5; /* ROM */
    if (a < 0x20000000u) return 6; /* all XIP windows */
    if (a >= 0x20000000u && a < 0x20080000u)
        return 7 + (((a-0x20000000u)>>16)&4) + ((a>>2)&3);
    if (a >= 0x20080000u && a < 0x20082000u) return 15 + ((a-0x20080000u)>>12);
    static const struct { uint32_t base, size; unsigned index; } ports[] = {
        {0x50000000u, 0x8000u, 17}, /* DMA */
        {0x50100000u, 0x20000u, 18}, /* USBCTRL */
        {0x50200000u, 0x8000u, 19}, /* PIO0 */
        {0x50300000u, 0x8000u, 20}, /* PIO1 */
        {0x50400000u, 0x8000u, 21}, /* PIO2 */
        {0x50700000u, 0x8000u, 22}, /* CORESIGHT_TRACE */
        {0x40140000u, 0x10000u, 23}, /* CORESIGHT_PERIPH */
        {0x40000000u, 0x8000u, 24}, /* SYSINFO */
        {0x40020000u, 0x8000u, 25}, /* RESETS */
        {0x40028000u, 0x8000u, 26}, /* IO_BANK0 */
        {0x40030000u, 0x8000u, 27}, /* IO_BANK1 */
        {0x40038000u, 0x8000u, 28}, /* PADS_BANK0 */
        {0x40040000u, 0x8000u, 29}, /* PADS_QSPI */
        {0x40068000u, 0x8000u, 30}, /* BUSCTRL */
        {0x400a0000u, 0x8000u, 31}, /* ADC0 */
        {0x400c0000u, 0x8000u, 32}, /* HSTX */
        {0x40090000u, 0x8000u, 33}, /* I2C0 */
        {0x40098000u, 0x8000u, 34}, /* I2C1 */
        {0x400a8000u, 0x8000u, 35}, /* PWM */
        {0x40080000u, 0x8000u, 36}, /* SPI0 */
        {0x40088000u, 0x8000u, 37}, /* SPI1 */
        {0x400b0000u, 0x8000u, 38}, /* TIMER0 */
        {0x400b8000u, 0x8000u, 39}, /* TIMER1 */
        {0x40070000u, 0x8000u, 40}, /* UART0 */
        {0x40078000u, 0x8000u, 41}, /* UART1 */
        {0x40120000u, 0x20000u, 42}, /* OTP */
        {0x40160000u, 0x8000u, 43}, /* TBMAN */
        {0x40100000u, 0x8000u, 44}, /* POWMAN */
        {0x400f0000u, 0x8000u, 45}, /* TRNG */
        {0x400f8000u, 0x8000u, 46}, /* SHA256 */
        {0x40008000u, 0x8000u, 47}, /* SYSCFG */
        {0x40010000u, 0x8000u, 48}, /* CLOCKS */
        {0x40048000u, 0x8000u, 49}, /* XOSC */
        {0x400e8000u, 0x8000u, 50}, /* ROSC */
        {0x40050000u, 0x8000u, 51}, /* PLL_SYS */
        {0x40058000u, 0x8000u, 52}, /* PLL_USB */
        {0x40108000u, 0x8000u, 53}, /* TICKS */
        {0x400d8000u, 0x8000u, 54}, /* WATCHDOG */
        {0x40018000u, 0x8000u, 55}, /* RSM */
        {0x400c8000u, 0x8000u, 56}, /* XIP_CTRL */
        {0x400d0000u, 0x8000u, 57}, /* XIP_QMI */
        {0x50500000u, 0x8000u, 58}, /* XIP_AUX */
        {0x50600000u, 0x1000u, 32}, /* HSTX FIFO, same endpoint as HSTX */
    };
    for (unsigned n=0;n<sizeof(ports)/sizeof(ports[0]);n++)
        if (a >= ports[n].base && (uint64_t)a < (uint64_t)ports[n].base+ports[n].size) return ports[n].index;
    return 64;
}
static inline bool rp2350_bus_allowed(const uint32_t permission[64], uint32_t a,
    bool write, bool secure, bool privileged, unsigned master, uint32_t force) {
    if (master == 1 && (force&2)) secure = false;
    if ((a&~0x7fffu)==0x40060000u) return !write || (privileged && master != 2);
    if ((a&~0x7fffu)==0x400e0000u) return secure; /* BOOTRAM is hardwired Secure */
    unsigned index=rp2350_access_index(a);
    if (index==64) return true;
    uint32_t required=(1u<<(4+master)) | (secure ? 8u : 2u);
    if (!privileged) required |= secure ? 4u : 1u;
    return (permission[index]&required)==required;
}
#endif
