# Pico 2 SPI master support

SPI0 and SPI1 support functional 8-bit Motorola master transfers in all four
CPOL/CPHA modes, using the existing external byte-loopback device or the
controller's internal loopback. This is the second Phase 4 delivery after I²C;
PWM was subsequently delivered in the [PWM milestone](rp2350-phase4-pwm.md);
ADC and the required system controls subsequently completed [Phase 4](rp2350-phase4.md).

Open `examples/pico2-sdk-spi.json`, press **F7** to build/load, then **F5** to run.
Wire the external loopback's RX/MISO to GP16, CS to GP17, SCK to GP18 and TX/MOSI
to GP19, as provided by the example. Firmware tests all four modes with SDK
write-only, read-only and full-duplex calls, then halts at a breakpoint. Inspect
`received`, `read_values`, `counts`, `status` and the bus capture. Each transfer
API returns 16; full-duplex receives `a0` through `af`, and reads receive `3c`.
The pinned SDK 2.2.0 and ARM toolchain are required to build.

SPI0/SPI1 map at `0x40080000`/`0x40088000`, with IRQ31/32 and reset bits 18/19.
Both NVIC banks are exercised. CR0, CR1, DR, SR, CPSR, interrupt mask/raw/masked
status, overrun clear and DMA-enable storage are supported, together with the
pinned PL022 identification registers. Reset clears configuration, FIFO and
sticky flags; writes while held in reset are ignored.

The RX FIFO holds eight bytes. Debug peeks do not consume data. Pushing while
full discards the new byte and latches receive-overrun, allowing SDK write-only
calls longer than the FIFO to complete. RX threshold, TX-empty and overrun IRQs
are supported; the sticky overrun clears through ICR. Native internal loopback
requires no circuit component or chip select and generates SPI trace events.

External transfers pause the CPU until a matching device reply arrives. Repeated
run calls preserve the paused CPU, and invalid reply tokens are rejected.
Device selection checks the controller's pin mapping, SPI mux function 1,
pad isolation and direction requirements. MISO needs an enabled input buffer;
MOSI/SCK/CS outputs may disable theirs. CS uses an enabled SIO output and its
actual output/override state, so an input-disabled high CS never selects a device.
Missing devices, wrong wiring, inactive loopback CS and invalid pads stop
explicitly. On a wired [SPI SD bus](sd-card.md), an ejected or deselected
card permits idle clocks with MISO high.

Timing is transaction based: there are no SCK waveforms or exact transfer/FIFO
timings. Slave mode, 16-bit/other frame widths, TI/Microwire formats, automatic
chip select and receive-timeout interrupts are not supported. Enabling the
timeout interrupt stops with a diagnostic. The subsequent [DMA implementation](rp2350-phase5.md)
supports SPI0/1 TX/RX requests. The external devices available are the byte
echo component and the SD Card.

This milestone introduced model 6; PWM introduced model 7; completed Phase 4 uses model 8. Rebuild older Pico 2 firmware and create new
recordings when upgrading. For current RP2040 SPI support see the
[compatibility matrix](compatibility.md).

Validation includes compiler-built tests for both IRQ banks, FIFO ordering,
overrun/drop/clear, pause/reply protection, reset and unsupported modes. Real
SDK tests cover both controllers, all four modes, all three transfer APIs,
internal/external loopback and deterministic results across run budgets.
Negative circuit tests cover CS, mux, controller, isolation and input/output pads.
Exact results are recorded in the [validation record](benchmarks/rp2350-phase4-spi-linux.json).

The clean full suite passed **878 tests**, with 18 optional skips, including
21 SPI cases. Normal and ASan/UBSan native contracts passed; dedicated native
oracles exercised both controllers' pause, FIFO, overrun, IRQ and reset paths
twice with different budgets. Offline source-to-wheel and installed-wheel SDK
SPI mode/read/write/full-duplex tests passed alongside I²C, math, UART, RP2040
blink, private-backend isolation and GUI checks.
