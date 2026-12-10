ENTRY(thread_resume)
SECTIONS {
    . = 0x10000000;
    .text : { *(.text*) *(.rodata*) }
    /DISCARD/ : { *(.comment) }
}
