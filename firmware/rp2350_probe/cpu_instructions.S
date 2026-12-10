/* Independent assembler fixtures for the Phase 0 raw Cortex-M33 backend probe.
 * These are not board startup code and must not be shipped as a Pico 2 image.
 */
.syntax unified
.file "cpu_instructions.S"
.thumb
.cpu cortex-m33
.fpu fpv5-sp-d16
.text

.macro probe name
.global \name
.type \name, %function
.thumb_func
\name:
.endm

.macro finish name
    bx lr
.size \name, . - \name
.endm

probe cpu_thumb
    movw r0, #0x5678
    movt r0, #0x1234
    movs r1, #6
    movs r2, #3
    sdiv r3, r1, r2
    udiv r4, r1, r2
    ssat r5, #8, r0
    uqadd8 r6, r1, r2
    smlad r7, r1, r2, r4
finish cpu_thumb

probe cpu_fpu
    vmov.f32 s0, #1.0
    vmov.f32 s1, #2.0
    vadd.f32 s2, s0, s1
    vmul.f32 s3, s0, s1
    vmov r0, s2
    vmov r1, s3
finish cpu_fpu

probe cpu_masks
    msr basepri, r0
    mrs r1, basepri
    msr basepri_max, r2
    mrs r3, basepri
    msr basepri_max, r4
    mrs r5, basepri
    msr primask, r6
    mrs r7, primask
    msr faultmask, r8
    mrs r9, faultmask
finish cpu_masks

probe cpu_select_psp
    msr control, r0
    isb
    mrs r1, control
    mrs r2, msp
    mrs r3, psp
    mov r4, sp
finish cpu_select_psp

/* Diagnostic guest access is deliberately separate from the public host API.
 * Success here does not make guest instruction injection a production API.
 */
probe cpu_write_banked
    msr msplim, r0
    msr psplim, r1
    msr msp_ns, r2
    msr psp_ns, r3
    msr control_ns, r4
    msr msplim_ns, r5
    msr psplim_ns, r6
finish cpu_write_banked

probe cpu_read_banked
    mrs r0, msplim
    mrs r1, psplim
    mrs r2, msp_ns
    mrs r3, psp_ns
    mrs r4, control_ns
    mrs r5, msplim_ns
    mrs r6, psplim_ns
finish cpu_read_banked

probe cpu_cross_stack_limit
    push {r0-r3}
    mov r4, sp
finish cpu_cross_stack_limit
