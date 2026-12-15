ENTRY(reset_handler)
MEMORY { FLASH(rx) : ORIGIN = 0x10000000, LENGTH = 4M
         RAM(rwx) : ORIGIN = 0x20000000, LENGTH = 520K }
SECTIONS {
 .text : { KEEP(*(.vectors)) *(.text*) *(.rodata*) } > FLASH
 .ramtext : { *(.ramtext*) } > RAM
 .data : { *(.data*) } > RAM
 .bss (NOLOAD) : { *(.bss*) *(COMMON) } > RAM
 /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment) }
}
