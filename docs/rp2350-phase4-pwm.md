# Pico 2 PWM support

All twelve RP2350 PWM slices now have functional counters, A/B comparison and
inversion, Q8.4 clock division, buffered CC/TOP updates and wrap interrupts.
Both interrupt outputs (IRQ8/9) have independent enable/force/status banks and
share the raw, write-one-to-clear wrap status. This is the third Phase 4
delivery; ADC and the required system-control paths were subsequently delivered
in [the completed Phase 4 profile](rp2350-phase4.md).

Open `examples/pico2-sdk-pwm.json`, press **F7** to build/load, then **F5** to run.
It uses SDK 2.2.0 PWM APIs to drive the GP25 LED/probe, changes duty from wrap
interrupts, and halts after four wraps. Inspect `wrap_count`, the Runner's PWM
table and GP25 logic trace. The pinned SDK and ARM toolchain are required.

PWM is at `0x400a8000`, reset bit 16. Each slice occupies 20 bytes, with CSR,
DIV, CTR, CC and TOP. Global EN starts at offset `0xf0`, raw INTR at `0xf4`,
IRQ0 enable/force/status at `0xf8`–`0x100`, and IRQ1 at `0x104`–`0x10c`.
SET/CLR/XOR aliases work on writable configuration. Reset restores DIV=1,
TOP=65535, disabled counters and cleared IRQs; reset-held writes are ignored.
Snapshots expose all twelve slices without consuming or advancing state.

Free-running mode repeats after TOP+1 counter steps. Phase-correct mode counts
up and down, repeating both TOP and zero for two steps each, as specified by
the pinned DS-4: TOP=3 gives `0,1,2,3,3,2,1,0,0,…`. Its period is therefore
2×(TOP+1). CC/TOP writes while enabled become active at wrap (bottom in
phase-correct mode); disabled writes take effect immediately. DIV=0 encodes
divide-by-256. Fractional division uses a deterministic Q4 accumulator.

PWM uses the project's virtual system clock, including during WFI/WFE sleep;
clock-control register writes do not change that clock. For example, at 1 MHz,
DIV=10 and TOP=99 produce 1 kHz. Edges are scheduled at counter comparison and
wrap boundaries while asleep. Running instructions observe functional ticks;
this is not a bus-cycle or silicon sigma-delta timing model. The GUI frequency
and duty columns describe the programmed settings, including pending shadows.

GPIO function 4 routes the outputs through the existing overrides, pad
isolation, input/output enables and net resolver. On RP2350A's GPIO0–29,
slice=`(gpio>>1)&7`, channel=`gpio&1`. GP25 is slice 4 B. Slices 8–11 have
working counters and interrupts but no physical output pins in this A-profile
package; no extra GPIOs are invented.

External B clock/gating and phase advance/retard requests stop explicitly.
Reserved dividers below 1, counter writes above active TOP, and disabling or
programming a disabled slice with TOP below its counter are also rejected.
DMA execution, electrical/analog PWM behavior, clock gating, detailed divider
restart behavior and physical-hardware comparison remain outside this subset.
The existing RP2040 PWM model keeps its documented behavior.

This milestone introduced target model 7; the completed Phase 4 profile uses
model 8, retaining `rp2350-sdk-coproc-v2`.
Rebuild older Pico 2 firmware and create new recordings when upgrading.

Validation covers all slices, reset/aliases, both IRQ outputs including slice
11, W1C/masks/forces, GPIO mapping/pads/overrides, 0/100% and inverted outputs,
phase-correct endpoints, integer/fractional division, buffered updates and
budget-independent sleeping waveforms. The SDK example and GUI table also have
acceptance coverage. Exact suite, native and package results are recorded in
the [validation record](benchmarks/rp2350-phase4-pwm-linux.json).

The clean full suite passed **913 tests**, with 18 optional skips. All 47
focused PWM/GUI checks, normal and ASan/UBSan native contracts, dedicated
waveform/IRQ/reset oracles and the offline installed-wheel SDK PWM example
passed. No physical-hardware or leak-sanitizer result is claimed.
