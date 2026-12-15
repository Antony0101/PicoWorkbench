/* Direct-load Arm security demo. Secure code grants a RAM function, stack and
 * GP25 to Non-secure code. An SG gateway updates a Secure word; an attempted
 * Non-secure overwrite faults without changing it. No cryptographic boot. */
typedef unsigned int u32;
#define R(a) (*(volatile u32 *)(a))
void reset_handler(void);void secure_fault(void);void ns_entry(void);void gateway(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[7]=(u32)secure_fault};
static void region(u32 n,u32 base,u32 limit) {
 R(0xe000edd8)=n;R(0xe000eddc)=base;R(0xe000ede0)=limit;
}
__attribute__((used,noinline)) void recover(u32 *frame) {
 R(0x20080010)=R(0xe000ede4);R(0x20080014)=R(0xe000ede8);
 unsigned first=*(const unsigned short *)frame[6];
 frame[6]+=(first&0xf800)>=0xe800 ? 4 : 2;
}
__attribute__((naked)) void secure_fault(void) {
 __asm volatile("mrs r0,msp_ns;b recover");
}
__attribute__((naked,aligned(32))) void gateway(void) {
 __asm volatile("sg;ldr r1,=0x20081080;ldr r0,[r1];adds r0,#1;str r0,[r1];bxns lr");
}
__attribute__((naked,section(".ramtext"))) void ns_entry(void) {
 __asm volatile(
  "push {r4,lr};ldr r4,=gateway;blx r4;ldr r1,=0x20080000;str r0,[r1];"
  "ldr r1,=0x20081080;movs r0,#42;str r0,[r1];"
  "ldr r1,=0xd0000018;mov r0,#0x2000000;str r0,[r1];pop {r4,pc}");
}
void reset_handler(void) {
 R(0x40070030)=0x101;
 R(0x400280cc)=5;R(0x40038068)=0x56;R(0xd0000038)=1u<<25;
 R(0x4006000c)=1u<<25;
 R(0x20081080)=0x11223344;
 R(0xe000ed24)=1u<<19;
 region(0,0x20000000,0x20000fe1);
 region(1,0x20080000,0x20080fe1);
 region(2,(u32)gateway&~31u,((u32)gateway&~31u)|3);
 R(0xe000edd0)=1;
 __asm volatile("msr msp_ns,%0;mov r0,%1;blxns r0"::
  "r"(0x20081000),"r"((u32)ns_entry&~1u):"r0","r1","r2","r3","r12","lr","cc","memory");
 const char *text=R(0x20081080)==0x11223345 && R(0x20080010)==0x48 ?
  "SAU gateway + SecureFault recovered\n" : "Security demo failed\n";
 while(*text) R(0x40070000)=(u32)*text++;
 __asm volatile("bkpt #0");for(;;) __asm volatile("wfi");
}
