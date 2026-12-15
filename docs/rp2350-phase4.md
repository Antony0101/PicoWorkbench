# Pico 2 Phase 4: common peripherals and running-time controls

Phase 4 is complete for the documented functional Arm Secure core-0 C profile.
I²C0/1, SPI0/1 and twelve-slice PWM are joined by RP2350A ADC, watchdog ELF
restart and POWMAN timekeeping. PIO/DMA and both-core execution are Phase 5/6;
authentic ROM boot and power/security transitions retain their later gates.

## Run the examples

Use SDK 2.2.0 and the supported ARM toolchain. Restart the GUI after upgrading,
open one of these project JSON files, press **F7** to build/load, then **F5**:

| Project | Expected behavior |
| --- | --- |
| `examples/pico2-sdk-adc.json` | Reads ADC0–4, then captures eight ADC3 samples using FIFO IRQ35; halts at a breakpoint. Set Runner input sliders after building and before running. |
| `examples/pico2-sdk-dashboard.json` | Unmodified bundled SDK C dashboard: ADC0 feeds OLED digits/bar, UART temperature/voltage plots, sensor reads, SPI echo and a missing-device NACK. At sample 2048, telemetry reports temperature 50 and voltage 1.650. |
| `examples/pico2-sdk-system.json` | Feeds a watchdog, switches the running POWMAN timer from LPOSC to XOSC, crosses a 32-bit time boundary and handles alarm IRQ45; halts. |
| `examples/pico2-sdk-watchdog.json` | Lets the watchdog expire, restarts SDK initialization and checks reset reason and retained scratch; halts on the second entry to `main`. |

The existing [I²C](rp2350-phase4-i2c.md), [SPI](rp2350-phase4-spi.md) and
[PWM](rp2350-phase4-pwm.md) examples remain supported. ADC0–3 are manual 12-bit
samples on GP26–29. ADC4 is the temperature sensor's raw sample, not degrees
Celsius. The fifth Runner slider supplies that sample; firmware must enable
the temperature sensor. Inputs, including ADC4, are included in recording/replay.

## ADC contract

ADC registers start at `0x400a0000`, reset bit 0, FIFO IRQ35. The A-profile has
four external inputs plus temperature input 4, and an **eight-entry FIFO**.
Single conversions, continuous sampling, five-channel round robin, RESULT,
FIFO shift/error configuration, level/full/empty, overflow/drop, underflow,
write-one-to-clear flags, IRQ enable/force/status and reset aliases are modeled.
Debug peeks never pop samples or set underflow. DREQ configuration is stored;
RP2350 DMA transfers remain a later phase.

Conversion takes 96 ticks of a functional 48 MHz ADC clock (2 µs). Q16.8 DIV
paces subsequent starts at `max(96, 1+DIV)` ADC ticks, with deterministic
fractional accumulation. Sampling progresses through WFI/WFE and budget stops.
Clearing START_MANY lets the in-flight conversion finish; clearing EN cancels
it. `clk_adc` enable gates conversion progress. The accepted ADC source is
nominal 48 MHz PLL_USB with unity clock division; other sources are rejected.
Direct-load mode provides that clock; the SDK shortcut configures it at startup.

External inputs require NULL GPIO mux, no digital input/pulls or forced GPIO
output, and removed pad isolation. SDK `adc_gpio_init()` supplies this setup.
Inputs above 4, unavailable round-robin bits, disabled temperature sampling and
invalid pin setup stop explicitly. Samples are captured at conversion start.
No analogue solver, settling/noise, calibrated temperature, metastability/error
injection or silicon clock/power-up latency is claimed.

## System-control audit and accepted workloads

| Required path | Implemented behavior and boundary |
| --- | --- |
| SDK clocks and timers | Existing XOSC/PLL readiness, unity dividers, TIMER0/1 and 12 MHz TICKS reference remain functional. Clock writes do not change the project's CPU/PWM rate. No oscillator latency or general clock-tree simulation. |
| Watchdog tick | TICKS generator 4 supplies the watchdog; its enable and cycle prescaler control countdown independently of CPU speed. Generator stop/resume and reload/disable are tested. No RP2040 divide-by-two erratum is copied onto RP2350. |
| Watchdog registers | Base `0x400d8000`: 24-bit load/time remaining, enable, force trigger, timer/force reasons, debug-control storage and eight retained scratch registers. SDK enable/update/disable and normal `watchdog_reboot(0,0,delay)` work. Virtual time freezes when the app pauses. |
| Reset selection | PSM at `0x40018000` accepts the SDK whole-system selection excluding ROSC/XOSC; unsupported partial PSM selections and forced power transitions stop explicitly. RESETS watchdog selection can reset implemented peripheral blocks without restarting the CPU. |
| Watchdog restart | Between CPU instructions, restart the original direct/SDK ELF entry with fresh M33/FPU/interrupt/peripheral state. Preserve SRAM, AON time, watchdog scratch/reason, external inputs/wiring, future input events and monotonic simulation time/instruction counts. SDK crt0 reinitializes data/BSS. Debugger Reset restores original ELF RAM and clears watchdog state. |
| Reset diagnostics | The SDK ROM shortcut adds only `GS(SYS_INFO_BOOT_INFO)` into a validated five-word SRAM buffer, reporting normal-flash shortcut metadata. This enables `watchdog_caused_reboot()`; no actual ROM, partition or security checks run. Existing `SR` bookkeeping remains supported. |
| RTC-related functionality | RP2350 uses POWMAN's 64-bit millisecond counter, not RP2040's calendar RTC. Base `0x40100000`: password checks, stopped-time programming, start/stop/clear, nominal LPOSC/XOSC selection, rollover and alarm enable/clear/force/status on IRQ45 are modeled. Alarm programming preserves the running counter and phase. |
| Power boundary | The shortcut starts in its running, powered state. Dormant/deep sleep, switched power domains, voltage regulation, GPIO time references, non-nominal calibration, POWMAN reset sequencing and PC/SP ROM reboot are rejected. They are not needed by the selected Phase 4 C workloads. |

The watchdog restart is an ELF-entry shortcut, not an authentic RP2350 reset-to-ROM
boot result. Security/protection, ROM/UF2/PICOBIN, QMI flash programming, general
MicroPython power/RTC/filesystem behavior and electrical accuracy remain outside
this phase. Previously documented I²C/SPI/PWM mode limits also remain in force.

## Validation and identity

Target model is **8**, retaining SDK profile `rp2350-sdk-coproc-v2`. Older Pico 2
firmware/manifests and recordings require rebuilding or a new recording.
Native ABI layouts and the RP2040 implementation retain their existing contracts.

Compiler-built oracles exercise all ADC inputs, round robin, FIFO ordering,
overflow/underflow, peeks, fractional pacing, clocks, IRQ35, reset and rejected
modes. The SDK ADC example runs on both targets. Watchdog tests cover feeding,
tick gating, timer/force reset, scratch/SRAM retention, cold reset and normal
SDK reboot. POWMAN tests cover passwords, rollover, live alarm programming and
IRQ45. The Pico 2 C dashboard has OLED, UART plot, bus capture, replay and
offscreen Runner acceptance tests. Existing RP2040 peripheral examples and the
Pico 2 slice-11 PWM/dual-IRQ cases remain part of the regression suite.

Exact full-suite, native sanitizer and installed-package results are in the
[Phase 4 validation record](benchmarks/rp2350-phase4-linux.json).

The clean full suite passed **951 tests**, with 18 optional skips. All 37 final
ADC/system oracles, normal and ASan/UBSan native contracts, dedicated native
reset/FIFO/IRQ oracles and fresh installed-wheel SDK/dashboard/replay checks
passed. No physical-hardware or leak-sanitizer result is claimed.
