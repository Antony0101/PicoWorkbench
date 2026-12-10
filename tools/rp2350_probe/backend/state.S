.syntax unified
.file "state.S"
.cpu cortex-m33
.fpu fpv5-sp-d16
.thumb
.section .text,"ax",%progbits
.global read_limits, read_ns_limits, fp_operation
.thumb_func
read_limits:
    mrs r0, msplim
    mrs r1, psplim
    nop
.thumb_func
read_ns_limits:
    mrs r0, msplim_ns
    mrs r1, psplim_ns
    nop
.thumb_func
fp_operation:
    vmov.f32 s0, #1.0
    vmov.f32 s1, #2.0
    vadd.f32 s2, s0, s1
    nop
