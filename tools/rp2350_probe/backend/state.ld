ENTRY(read_limits)
SECTIONS {
    . = 0x10000000;
    .text : { *(.text*) }
    /DISCARD/ : { *(.comment) }
}
