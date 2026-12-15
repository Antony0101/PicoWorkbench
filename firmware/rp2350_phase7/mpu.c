/* Pico 2 Secure MPU demonstration. Region 7 makes one aligned SRAM block
 * read-only and execute-never. MemManage records the original word, CFSR and
 * MMFAR, disables protection, and returns to retry the blocked store. */
#if defined(PICO_RP2350)
#include <stdio.h>
#include "pico/stdlib.h"
#include "hardware/exception.h"
#endif
typedef unsigned int u32;
#define REG(a) (*(volatile u32 *)(a))
volatile u32 protected_words[8] __attribute__((aligned(32)));
volatile u32 fault_exception, fault_cfsr, fault_address, fault_pc, before_store, after_store;
void mem_handler(void);
__attribute__((used, noinline)) void on_memmanage(u32 *frame) {
    __asm volatile("mrs %0,ipsr" : "=r"(fault_exception));
    fault_cfsr=REG(0xe000ed28u); fault_address=REG(0xe000ed34u);
    fault_pc=frame[6]; before_store=protected_words[0];
    REG(0xe000ed94u)=0;
    __asm volatile("dsb; isb" ::: "memory");
}
__attribute__((naked)) void mem_handler(void) {
    __asm volatile("mrs r0,msp; b on_memmanage");
}
static void report(void) {
#if defined(PICO_RP2350)
    printf("MemManage: CFSR=%08lx before=%08lx after=%08lx\n",
        (unsigned long)fault_cfsr,(unsigned long)before_store,(unsigned long)after_store);
#else
    const char *text="MPU MemManage recovered\n";
    while (*text) REG(0x40070000u)=(u32)*text++;
#endif
}
static void demo(void) {
#if defined(PICO_RP2350)
    stdio_init_all();
    exception_set_exclusive_handler(MEMMANAGE_EXCEPTION,mem_handler);
#else
    REG(0x40070030u)=0x101;
#endif
    REG(0x400280ccu)=5; REG(0x40038068u)=0x56; REG(0xd0000038u)=1u<<25;
    protected_words[0]=0x11223344;
    REG(0xe000ed24u)|=1u<<16;
    REG(0xe000edc0u)=0xff;       /* MAIR0 Attr0: Normal memory, functional timing */
    REG(0xe000ed98u)=7;
    REG(0xe000ed9cu)=(u32)protected_words|5; /* privileged RO, XN */
    REG(0xe000eda0u)=(u32)protected_words|1; /* inclusive 32-byte limit, Attr0 */
    REG(0xe000ed94u)=5;         /* enable + privileged default background */
    __asm volatile("dsb; isb" ::: "memory");
    protected_words[0]=0xaabbccdd; /* faults; handler returns to retry this store */
    after_store=protected_words[0];
    REG(0xe000ed94u)=5;         /* leave the region protected for inspection */
    __asm volatile("dsb; isb" ::: "memory");
    if (fault_exception==4 && before_store==0x11223344 && after_store==0xaabbccdd)
        REG(0xd0000018u)=1u<<25;
    report(); __asm volatile("bkpt #0");
    for (;;) __asm volatile("wfi");
}
#if defined(PICO_RP2350)
int main(void) { demo(); }
#else
void reset_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
    [0]=0x20082000u,[1]=(u32)reset_handler,[3]=(u32)mem_handler,[4]=(u32)mem_handler};
void reset_handler(void) { demo(); }
#endif
