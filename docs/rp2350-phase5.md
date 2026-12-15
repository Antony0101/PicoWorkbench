# Pico 2 Phase 5: PIO and DMA

All three PIO v1 blocks and sixteen DMA channels are available in the RP2350A
Arm direct/SDK C profile. Open `examples/pico2-sdk-pio-dma.json`, build with
**F7**, then run with **F5**. SDK 2.2.0 is required. PIO2 SM3 drives GP25;
DMA13 feeds eight words and DMA15 records the sampled values. DMA IRQ3 wakes
the CPU, which stops at a breakpoint. Runner exposes PIO2, SM3, DMA15 and all
four DMA interrupt outputs.

## PIO contract

PIO0/1/2 use `0x50200000`, `0x50300000`, `0x50400000`, reset bits 11–13 and
IRQ15–20. Each block has four state machines and 32 instruction words. Shared
instruction/FIFO/shift/divider/side-set logic retains the RP2040 functional timing
contract. The native v1 layout includes GPIOBASE at `+0x168`, interrupt controls
at `+0x16c..0x184`, and all eight flags on both interrupt outputs.

GPIOBASE selects logical windows 0–31 or 16–47. Only physical GP0–29 exist in
this A-profile; pins outside that range do not become simulated package pins.
GPIO functions 6, 7 and 8 select PIO0, PIO1 and PIO2 respectively. IN_COUNT masks
input mapping. WAIT JMPPIN, previous/next-block IRQ operations, IRQ-based MOV
STATUS, RX random access with PUT/GET joins, and cross-block enable/disable and
clock-divider restart commands are implemented. Relative IRQ indexing preserves
flag bit 2. Clock phases and FIFO stalls continue while CPUs sleep.

PIO uses functional, deterministic timing with the configured simulator clock.
There is no pad electrical model or synchronizer latency. OUT_STICKY and
INLINE_OUT_EN remain explicit unsupported modes, as in the existing RP2040
implementation; reserved instructions/configurations stop with diagnostics.

## DMA contract

DMA at `0x50000000` has sixteen channels, reset bit 2 and IRQ10–13. Native
control fields, increment/reverse/skip addressing, rings, transfer widths,
byte-swap, chaining, quiet completion, abort and timer pacing use the RP2350
layout. Checksum sniffing remains an explicit unsupported mode. Count modes NORMAL, TRIGGER_SELF and ENDLESS are supported;
reserved count modes fail. High/low priority arbitration is deterministic and
serialized at one transfer beat per simulator clock tick.

DREQ0–23 cover all PIO FIFOs; 24–27 SPI, 28–31 UART, 32–43 PWM wraps, 44–47 I²C,
48 ADC, 59–62 DMA timers, and 63 permanent request. Unsupported DREQ49–58 fail.
CPU and DMA share device queues and host request ownership: an outstanding
external I²C/SPI request cannot be overwritten. I²C DATA_CMD transfers require
word width in this functional bus model. ADC/PWM pacing continues through WFI.

DMA can read mapped SRAM/flash and access supported peripheral registers; writes
to flash and accesses to processor-private SIO/PPB fail with channel AHB error
status and an interrupt. Out-of-range SRAM/flash is not silently aliased. Secure
privileged channel/IRQ defaults and locking are supported; security transitions,
MPU programming and additional bus masters await Phase 7.

ABI-1 keeps its RP2040 layouts. Versioned indexed snapshots expose every native
block, channel and IRQ without manufacturing unavailable values. Python and
Runner decode the target's actual BUSY, pacing and control fields.

## Verification

Compiler-built oracles cover PIO2 and channels 12–15, all interrupt outputs,
GPIO windows, cross-block operations, native DREQs, FIFO stalls, SRAM bounds,
error handling, repeat/endless/abort, and an SDK PIO/DMA handoff. RP2040 PIO/DMA
regressions are retained. Combined Phase 5/6 evidence is recorded in
[the validation record](benchmarks/rp2350-phase56-linux.json).
