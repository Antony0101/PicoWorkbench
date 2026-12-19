/* Build with F7, run with F5, then press Check now at the breakpoint. */
typedef unsigned int u32;
#define REG(a) (*(volatile u32 *)(a))
#define LED (1u << 25)
#ifdef __ARM_ARCH_8M_MAIN__
#define STACK_TOP 0x20082000u
#define GPIO_CTRL 0x40028004u
#define OE_SET 0xd0000038u
#define OUT_SET 0xd0000018u
#else
#define STACK_TOP 0x20042000u
#define GPIO_CTRL 0x40014004u
#define OE_SET 0xd0000024u
#define OUT_SET 0xd0000014u
#endif

void reset_handler(void);
__attribute__((section(".vectors"), used))
const u32 vectors[] = { STACK_TOP, (u32)reset_handler };

volatile unsigned char input_buffer[64], output_buffer[64];

void reset_handler(void) {
    REG(GPIO_CTRL + 25 * 8) = 5;
#ifdef __ARM_ARCH_8M_MAIN__
    REG(0x40038004u + 25 * 4) = 0x58;
#endif
    REG(OE_SET) = LED;
    for (unsigned i = 0; i < 64; i++)
        input_buffer[i] = (i & 1) ? 0x55 : 0xaa;
    for (unsigned i = 0; i < 64; i++)
        output_buffer[i] = input_buffer[i] ^ 0x0f;
    REG(OUT_SET) = LED;
    __asm volatile ("movs r0, #42\nbkpt 0" ::: "r0", "cc", "memory");
    for (;;) __asm volatile ("wfi");
}
