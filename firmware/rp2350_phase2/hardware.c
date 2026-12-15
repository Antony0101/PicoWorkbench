/* Compiler-built RP2350A direct-load peripheral acceptance fixtures.
 * Register numbers follow RP2350 datasheet DS4; no RP2040 SDK startup.
 * CASE is selected by tests/test_rp2350_hardware.py. */
typedef unsigned int u32;
#define R(a) (*(volatile u32 *)(a))
#define RESULT ((volatile u32 *)0x20081000u)
#define BIT (1u << 25)
#define IO25 (0x40028000u + 25 * 8)
#define PAD25 (0x40038004u + 25 * 4)
#define SIO 0xd0000000u
#define TIMER0 0x400b0000u
#define TIMER1 0x400b8000u
#define UART0 0x40070000u
#define UART1 0x40078000u
#define TICKS 0x40108000u
void reset_handler(void);
void timer0_handler(void);
void timer1_handler(void);
void uart0_handler(void);
void uart1_handler(void);
void gpio_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68] = {
    [0] = 0x20082000u, [1] = (u32)reset_handler,
    [16] = (u32)timer0_handler, [20] = (u32)timer1_handler,
    [37] = (u32)gpio_handler,
    [49] = (u32)uart0_handler, [50] = (u32)uart1_handler
};
static void stop(void) { __asm volatile("bkpt #0"); for (;;) {} }
void timer0_handler(void) {
    R(TIMER0 + 0x3c) = 1;
    RESULT[0]++; RESULT[2] = RESULT[2] * 10 + 1;
    RESULT[3] = R(TIMER0 + 0x28);
    R(UART0) = 'a';
}
void timer1_handler(void) {
    R(TIMER1 + 0x3c) = 1;
    RESULT[1]++; RESULT[2] = RESULT[2] * 10 + 2;
    RESULT[4] = R(TIMER1 + 0x28);
    R(UART0) = 'b';
}
void uart0_handler(void) {
    RESULT[0]++; RESULT[2] = R(UART0);
    R(UART0) = RESULT[2];
}
void uart1_handler(void) {
    RESULT[1]++; RESULT[3] = R(UART1);
    R(UART1) = RESULT[3];
}
void gpio_handler(void) {
    u32 count = RESULT[0];
    RESULT[1 + count] = R(0x40028020u);
    RESULT[3 + count] = R(SIO + 4);
    RESULT[0] = count + 1;
    R(0x40028230u) = 0xcu << 16;
}
void reset_handler(void) {
#if CASE == 1
    /* Pad isolation must block drive until the pad is explicitly enabled. */
    RESULT[0] = R(PAD25); RESULT[1] = R(IO25 + 4);
    R(IO25 + 4) = 5;
    R(SIO + 0x38) = BIT; R(SIO + 0x18) = BIT;
    RESULT[2] = R(SIO + 4);
    R(PAD25) = 0x56;
    RESULT[3] = R(SIO + 4); RESULT[4] = R(IO25);
    R(IO25 + 4) = 31;
    RESULT[5] = R(SIO + 4);
    R(IO25 + 4) = 5; R(PAD25 + 0x2000) = 0x80;
    RESULT[6] = R(SIO + 4);
    R(PAD25 + 0x3000) = 0x80;
    R(SIO + 0x28) = BIT; RESULT[7] = R(SIO + 0x10);
    R(SIO + 0x18) = BIT; R(SIO + 0x20) = BIT;
    RESULT[8] = R(SIO + 0x10);
    R(SIO + 0x48) = BIT; RESULT[9] = R(SIO + 0x30);
    R(SIO + 0x38) = BIT; R(SIO + 0x40) = BIT;
    RESULT[10] = R(SIO + 0x30);
    /* INFROMPAD is measured before INOVER, while SIO sees INOVER. */
    R(IO25 + 4) = 5 | (3u << 16);
    RESULT[11] = R(IO25); RESULT[12] = R(SIO + 4);
    stop();
#elif CASE == 2
    /* UART0/1 are IRQ33/34 in the second NVIC bank. */
    R(UART0 + 0x30) = 0x301; R(UART1 + 0x30) = 0x301;
    R(UART0 + 0x38) = 0x10; R(UART1 + 0x38) = 0x10;
    R(0xe000e104u) = 6;
    for (;;) {
        __asm volatile("cpsid i" ::: "memory");
        if (RESULT[0] && RESULT[1]) break;
        __asm volatile("wfi\ncpsie i" ::: "memory");
    }
    __asm volatile("cpsie i" ::: "memory");
    RESULT[4] = R(UART0 + 0x40); RESULT[5] = R(UART1 + 0x40);
    stop();
#elif CASE == 3
    R(UART0 + 0x30) = 0x101;
    R(TICKS + 0x1c) = 12; R(TICKS + 0x18) = 1;
    R(TICKS + 0x28) = 24; R(TICKS + 0x24) = 1;
    R(TIMER0 + 0x40) = 1; R(TIMER1 + 0x40) = 1;
    R(0xe000e100u) = 0x11;
    R(TIMER0 + 0x10) = R(TIMER0 + 0x28) + 100;
    R(TIMER1 + 0x10) = R(TIMER1 + 0x28) + 60;
    for (;;) {
        __asm volatile("cpsid i" ::: "memory");
        if (RESULT[0] && RESULT[1]) break;
        __asm volatile("wfi\ncpsie i" ::: "memory");
    }
    __asm volatile("cpsie i" ::: "memory");
    stop();
#elif CASE == 4
    RESULT[0] = R(TIMER0 + 0x2c);
    R(TIMER0 + 0x30) = 1;
    R(TIMER0) = 0x12345678; R(TIMER0 + 4) = 0xabcdef01;
    RESULT[1] = R(TIMER0 + 0x0c); RESULT[2] = R(TIMER0 + 8);
    R(TIMER0 + 0x2040) = 5; R(TIMER0 + 0x3040) = 1;
    RESULT[3] = R(TIMER0 + 0x40);
    R(TIMER0 + 0x1040) = 6; RESULT[4] = R(TIMER0 + 0x40);
    R(TIMER0 + 0x34) = 1; R(TIMER0 + 0x40) = 15;
    RESULT[5] = R(TIMER0 + 0x40);
    R(0x40022000u) = 1u << 23;
    RESULT[6] = R(0x40020008u);
    R(TIMER0 + 0x40) = 15;
    RESULT[7] = R(TIMER0 + 0x40);
    R(0x40023000u) = 1u << 23;
    RESULT[8] = R(TIMER0 + 0x34); RESULT[9] = R(TIMER0 + 0x28);
    R(TICKS + 0x1c) = 12; R(TICKS + 0x2018) = 1;
    RESULT[10] = R(TICKS + 0x18);
    R(TICKS + 0x3018) = 1; RESULT[11] = R(TICKS + 0x18);
    stop();
#elif CASE == 5
    R(IO25 + 4) = 5; R(PAD25) = 0x56;
    R(SIO + 0x38) = BIT; R(SIO + 0x18) = BIT;
    R(0x40022000u) = (1u << 6) | (1u << 9);
    RESULT[0] = R(IO25 + 4); RESULT[1] = R(PAD25);
    R(IO25 + 4) = 5; R(PAD25) = 0x56;
    RESULT[2] = R(IO25 + 4); RESULT[3] = R(PAD25);
    RESULT[6] = R(0x4002823cu);
    R(0x40023000u) = (1u << 6) | (1u << 9);
    RESULT[4] = R(SIO + 0x10); RESULT[5] = R(SIO + 0x30);
    stop();
#elif CASE == 6
    /* IRQOVER applies to interrupts; INOVER affects the peripheral input only. */
    R(0x40038014u) = 0x56;
    R(0x40028024u) = 31 | (3u << 16) | (1u << 28);
    R(0x40028230u) = 0xcu << 16;
    R(0x40028248u) = 0xcu << 16;
    R(0xe000e100u) = 1u << 21;
    for (;;) {
        __asm volatile("cpsid i" ::: "memory");
        if (RESULT[0] == 2) break;
        __asm volatile("wfi\ncpsie i" ::: "memory");
    }
    __asm volatile("cpsie i" ::: "memory");
    stop();
#elif CASE == 7
    R(0x40010030u) = 2; RESULT[0] = R(0x40010038u);
    R(0x4001003cu) = 1; RESULT[1] = R(0x40010044u);
    R(0x40010048u) = 0x800; RESULT[2] = R(0x40010048u);
    R(0x40048000u) = 0xfabaa2; RESULT[3] = R(0x40048004u);
    R(0x40048000u) = 0x123456; RESULT[4] = R(0x40048000u);
    RESULT[5] = R(0x40048004u);
    R(0x40048004u) = 1u << 24; RESULT[6] = R(0x40048004u);
    R(0x40050000u) = 1; R(0x40050004u) = 0;
    R(0x40050008u) = 125; R(0x4005000cu) = 0x62000;
    RESULT[7] = R(0x40050000u); RESULT[8] = R(0x4005000cu);
    RESULT[9] = R(0x40020008u);
    stop();
#elif CASE == 8
    R(TIMER0 + 0x30) = 1;
    R(TIMER0 + 4) = 100;
    R(TIMER0 + 0x10) = 150;
    R(TIMER0 + 4) = 200;
    RESULT[0] = R(TIMER0 + 0x3c);
    RESULT[1] = R(TIMER0 + 0x20);
    R(TIMER0 + 4) = 150;
    RESULT[2] = R(TIMER0 + 0x3c);
    RESULT[3] = R(TIMER0 + 0x20);
    stop();
#else
    R(FAULT_ADDRESS) = FAULT_VALUE;
    stop();
#endif
}
