# Pico 2 I²C master support

This is the first delivered part of Phase 4. Both RP2350A I²C controllers
support functional 7-bit master transactions using the existing register-sensor
and SSD1306 device models. The subsequent [SPI milestone](rp2350-phase4-spi.md)
adds SPI; PWM and ADC/system controls subsequently completed
[Phase 4](rp2350-phase4.md).

Open `examples/pico2-sdk-i2c.json` in the GUI and press **F7** to build/load,
then **F5** to run. The example wires GP4/GP5 to a sensor at address `0x48`,
writes `0x9c` into register 2, reads ID `0x42` and temperature `25`, then halts
at a breakpoint. Inspect `written`, `read_count` and `sensor_values` in memory,
or use the bus capture tool. Building requires the pinned SDK 2.2.0/toolchain.

I²C0 maps at `0x40090000`, I²C1 at `0x40098000`; their interrupts use IRQ36/37.
Reset bits 4/5 restore controller configuration, FIFO and interrupt state.
The interface shares the validated DesignWare master protocol operations with
RP2040, while address decoding, reset values, pin/pad checks and IRQ delivery
are target-specific. RP2040 behavior is retained.

Implemented registers include CON/TAR/ENABLE, DATA_CMD, standard/fast timing
counts, RX FIFO and thresholds, supported interrupt mask/status/clear paths,
TX-abort source, SDA hold and spike filtering storage. Transfers retire once
and stop the CPU until the external device reply arrives. Repeated run calls
while waiting preserve CPU state. FIFO peeks and interrupt-clear peeks have no
side effects. ACK, NACK, STOP and repeated-start flags reach the device models.

Device selection requires connected pins with I²C mux function 3, the correct
controller pin pairing, enabled input pads and removed pad isolation/output
disable. Missing or mismatched devices NACK. Both sensor and OLED models work
through this path, including existing bus capture and Runner controls.

Timing is transaction based. This does not model electrical SDA/SCL waveforms,
slave mode, 10-bit addresses, arbitration, stretching or exact FIFO/bus timing.
Unsupported register/mode accesses stop explicitly. DMA request-enable storage
is accepted because SDK initialization enables it; RP2350 DMA transfers remain
unimplemented. Only the implemented interrupt sources become active.

This milestone introduced target model 5; SPI introduced model 6, PWM model 7 and completed Phase 4 model 8.
Rebuild older Pico 2 firmware and create new
recordings when upgrading; target/profile checks still protect the running image.

Validation uses compiler-built fixtures for both IRQs, RX/clear peeks, request
pause/token validation, ACK/NACK and reset. SDK tests exercise both controllers,
register writes, repeated-start reads, disconnected devices and budget-independent
traces. Direct OLED tests check framebuffer writes and pad-isolation rejection.

The full suite passed **857 tests** with 18 optional skips. The final targeted
run passed 38 I²C/project tests. Native ASan/UBSan oracles passed both controllers'
ACK/NACK, pause, IRQ and reset paths; an offline source-to-wheel build and
installed SDK sensor/CLI/GUI checks passed. Exact source/artifact identities are
in the [validation record](benchmarks/rp2350-phase4-i2c-linux.json).
