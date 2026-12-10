.syntax unified
.cpu cortex-m33
.thumb
.section .text
.global _start
.thumb_func
_start:
    movs r0, #25
    movs r1, #1
    /* GPIO single-bit output: exact form used by gpio_put(). */
    mcrr p0, #4, r0, r1, c0
    /* DCP runtime RCMP: clear/read engaged flag; no arithmetic claimed. */
    mrc p4, #0, r2, c0, c0, #1
    /* CP7 startup seed initialization and initialized-state query. */
    mcrr p7, #8, r0, r1, c0
    mcrr p7, #8, r1, r0, c1
    mrc p7, #1, apsr_nzcv, c0, c0, #0
    /* Representative DCP state transfer and arithmetic instruction forms.
       Decoder coverage only: these must be rejected without a DCP model. */
.global unsupported_dcp
unsupported_dcp:
    mcr p4, #0, r0, c0, c0, #0
    mrrc p4, #0, r2, r3, c0
    cdp p4, #0, c0, c0, c0, #0
    mrc2 p4, #0, pc, c0, c0, #1
    mcrr2 p4, #0, r0, r1, c0
    mrrc2 p4, #0, r2, r3, c8
    cdp2 p4, #0, c0, c0, c0, #0
.global done
done:
    nop
