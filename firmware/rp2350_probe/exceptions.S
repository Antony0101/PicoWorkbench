.syntax unified
.file "exceptions.S"
.cpu cortex-m33
.fpu fpv5-sp-d16
.thumb

/* Compiler-built instruction inputs for a synthetic, host-owned exception
 * harness. No vector table, boot ROM or RP2350 peripheral is emulated here. */
.section .text, "ax", %progbits
.global thread_resume, irq_bx, irq_pop16, irq_pop32, irq_ldr32, irq_fp
.type thread_resume, %function
thread_resume:
    nop
    bkpt #0

.type irq_bx, %function
irq_bx:
    movs r0, #0x51
    bx lr

.type irq_pop16, %function
irq_pop16:
    push {r4, lr}
    movs r4, #0xaa
    pop {r4, pc}

.type irq_pop32, %function
irq_pop32:
    push.w {r8, lr}
    mov.w r8, #0xcc
    pop.w {r8, pc}

.type irq_ldr32, %function
irq_ldr32:
    push {lr}
    movs r0, #0x54
    ldr.w pc, [sp], #4

.type irq_fp, %function
irq_fp:
    vmov.f32 s0, #2.0
    vmov.f32 s15, #4.0
    bx lr
