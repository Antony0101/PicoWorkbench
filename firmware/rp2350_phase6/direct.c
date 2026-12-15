/* Direct-load RP2350A Arm two-core demo. Core 0 sends work every 250 ms;
 * core 1 updates shared SRAM under spinlock 31 and drives GP25. FIFO IRQ25
 * returns work, doorbell IRQ26 announces readiness. The six-word launch
 * handshake uses the simulator's ROM interface shim, not an embedded ROM. */
typedef unsigned int u32;
#define REG(a) (*(volatile u32 *)(a))
#define SIO 0xd0000000u
#define TIMER0 0x400b0000u
void reset_handler(void); void timer_handler(void); void fifo_handler(void);
void bell_handler(void); void core1_entry(void);
__attribute__((section(".vectors"), used))
const u32 vectors[68] = {
    [0]=0x20082000u, [1]=(u32)reset_handler, [16]=(u32)timer_handler,
    [41]=(u32)fifo_handler, [42]=(u32)bell_handler
};
volatile u32 sent, processed, replies, ready, core_ids[2];
static void lock(void) { while (!REG(SIO+0x17c)) {} }
static void unlock(void) { REG(SIO+0x17c)=0; }
static void push(u32 word) {
    while (!(REG(SIO+0x50)&2)) {}
    REG(SIO+0x54)=word; __asm volatile("sev");
}
static u32 pop(void) {
    while (!(REG(SIO+0x50)&1)) __asm volatile("wfe");
    return REG(SIO+0x58);
}
void timer_handler(void) {
    REG(TIMER0+0x3c)=1;
    lock(); ++sent; unlock(); push(1);
    if (sent<8) REG(TIMER0+0x10)=REG(TIMER0+0x28)+250000u;
}
void fifo_handler(void) {
    while (REG(SIO+0x50)&1) {
        u32 value=pop(); ++replies;
        const char *text="Core 1 count: ";
        while (*text) REG(0x40070000u)=(u32)*text++;
        for (unsigned nibble=0;nibble<8;nibble++) {
            REG(0x40070000u)="0123456789abcdef"[value>>28]; value<<=4;
        }
        REG(0x40070000u)='\n';
    }
}
void bell_handler(void) { REG(SIO+0x18c)=1; ready=1; }
void core1_entry(void) {
    core_ids[1]=REG(SIO); REG(SIO+0x180)=1;
    for (;;) {
        u32 word=pop();
        lock(); processed+=word; u32 value=processed; unlock();
        REG(SIO+(value&1?0x18:0x20))=1u<<25;
        push(value);
    }
}
void reset_handler(void) {
    core_ids[0]=REG(SIO);
    REG(0x40028000u+25*8+4)=5;
    REG(0x40038000u+4+25*4)=0x56;
    REG(SIO+0x38)=1u<<25;
    REG(0x40070030u)=0x101;
    const u32 launch[6]={0,0,1,0x10000000u,0x20080000u,(u32)core1_entry};
    for (unsigned i=0;i<6;i++) { push(launch[i]); (void)pop(); }
    REG(0xe000e280u)=1u<<25;
    REG(0xe000e100u)=(1u<<25)|(1u<<26)|1;
    while (!ready) __asm volatile("wfi");
    REG(0x4010801cu)=12; REG(0x40108018u)=1;
    REG(TIMER0+0x40)=1;
    REG(TIMER0+0x10)=REG(TIMER0+0x28)+250000u;
    while (replies<8) __asm volatile("wfi");
    __asm volatile("bkpt #0");
    for (;;) __asm volatile("wfi");
}
