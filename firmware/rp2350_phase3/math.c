/* SDK default VFP/DCP helpers, including a DCP operation interrupted by SVC. */
#include <math.h>
#include "pico/stdlib.h"
#include "hardware/exception.h"
volatile double a = 1.25, b = 2.5, c = 0.125, results[7], nested;
extern double interrupted_add(double x, double y);
__asm__(
    ".syntax unified\n.thumb\n.global interrupted_add\n.type interrupted_add,%function\n.thumb_func\n"
    "interrupted_add:\n"
    "mcrr p4,#1,r0,r1,c0\nmcrr p4,#1,r2,r3,c1\nsvc #0\n"
    "cdp p4,#0,c0,c0,c1,#0\ncdp p4,#1,c0,c0,c1,#0\n"
    "cdp p4,#8,c0,c0,c0,#1\nmrrc p4,#1,r0,r1,c0\nbx lr\n"
);
static void svc_handler(void) { nested = a * b; }
int main(void) {
    exception_set_exclusive_handler(SVCALL_EXCEPTION, svc_handler);
    results[0] = a+b;
    results[1] = a-b;
    results[2] = a*b;
    results[3] = a/b;
    results[4] = sqrt(b);
    results[5] = fma(a,b,c);
    results[6] = interrupted_add(a,b);
    __breakpoint();
    for (;;) __asm volatile("wfi");
}
