/* Secure Thread mode demo: an MPU region excludes user code, SVC performs a
 * privileged write, and MemManage skips a denied user store without side
 * effects. A second SVC promotes Thread mode for reporting. */
#if defined(PICO_RP2350)
#include <stdio.h>
#include "pico/stdlib.h"
#include "hardware/exception.h"
#endif
typedef unsigned int u32;
#define REG(a) (*(volatile u32 *)(a))
volatile u32 protected_words[8] __attribute__((aligned(32)));
volatile u32 service_calls, service_exception, user_control, resumed_control;
volatile u32 fault_count, fault_cfsr, fault_address, before_store, after_store;
void svc_handler(void); void mem_handler(void);
static u32 control(void) { u32 value; __asm volatile("mrs %0,control":"=r"(value)); return value; }
__attribute__((used,noinline)) void on_svc(u32 *frame) {
    service_calls++;
    __asm volatile("mrs %0,ipsr":"=r"(service_exception));
    unsigned number=*(const unsigned char *)(frame[6]-2);
    if (number==0) protected_words[0]=0x55667788;
    else if (number==1) {
        u32 value=control()&~1u;
        __asm volatile("msr control,%0;isb"::"r"(value):"memory");
    }
}
__attribute__((used,noinline)) void on_memmanage(u32 *frame) {
    fault_count++; fault_cfsr=REG(0xe000ed28u); fault_address=REG(0xe000ed34u);
    before_store=protected_words[0];
    unsigned first=*(const unsigned short *)frame[6];
    frame[6]+=(first&0xf800)>=0xe800 ? 4 : 2; /* skip the denied store */
}
__attribute__((naked)) void svc_handler(void) {
    __asm volatile("tst lr,#4;ite eq;mrseq r0,msp;mrsne r0,psp;b on_svc");
}
__attribute__((naked)) void mem_handler(void) {
    __asm volatile("tst lr,#4;ite eq;mrseq r0,msp;mrsne r0,psp;b on_memmanage");
}
static void region(u32 n,u32 base,u32 limit) {
    REG(0xe000ed98u)=n; REG(0xe000ed9cu)=base; REG(0xe000eda0u)=limit;
}
static void demo(void) {
#if defined(PICO_RP2350)
    stdio_init_all();
    exception_set_exclusive_handler(SVCALL_EXCEPTION,svc_handler);
    exception_set_exclusive_handler(MEMMANAGE_EXCEPTION,mem_handler);
#else
    REG(0x40070030u)=0x101;
#endif
    REG(0x400280ccu)=5; REG(0x40038068u)=0x56; REG(0xd0000038u)=1u<<25;
    protected_words[0]=0x11223344;
    REG(0xe000ed24u)|=1u<<16;
    REG(0xe000edc0u)=0xff;
    u32 at=(u32)protected_words;
    region(0,0x10000006u,0x103fffe1u);  /* flash: user RO executable */
    if (at>0x20000000u) region(1,0x20000002u,(at-32)|1u);
    region(2,at|1u,at|1u);             /* protected block: privileged RW, XN */
    region(3,(at+32)|2u,0x20081fe1u);  /* user RW, SDK RAM functions executable */
    REG(0xe000ed94u)=5;
    __asm volatile("dsb;isb":::"memory");
    u32 value=control()|1;
    __asm volatile("msr control,%0;isb"::"r"(value):"memory");
    __asm volatile("svc #0":::"memory"); /* privileged service, returns user */
    user_control=control();
    protected_words[0]=0xaabbccdd;      /* MemManage: blocked, then skipped */
    resumed_control=control();
    __asm volatile("svc #1":::"memory"); /* privileged handler promotes Thread */
    after_store=protected_words[0];
    if (service_calls==2 && service_exception==11 && (user_control&1) &&
        (resumed_control&1) && !(control()&1) && fault_count==1 &&
        fault_cfsr==0x82 && before_store==0x55667788 && after_store==before_store)
        REG(0xd0000018u)=1u<<25;
#if defined(PICO_RP2350)
    printf("User MPU: SVC=%lu faults=%lu CFSR=%08lx value=%08lx\n",
        (unsigned long)service_calls,(unsigned long)fault_count,
        (unsigned long)fault_cfsr,(unsigned long)after_store);
#else
    const char *text="Unprivileged MPU + SVC recovered\n";
    while (*text) REG(0x40070000u)=(u32)*text++;
#endif
    __asm volatile("bkpt #0"); for (;;) __asm volatile("wfi");
}
#if defined(PICO_RP2350)
int main(void) { demo(); }
#else
void reset_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
    [0]=0x20082000u,[1]=(u32)reset_handler,[4]=(u32)mem_handler,[11]=(u32)svc_handler};
void reset_handler(void) { demo(); }
#endif
