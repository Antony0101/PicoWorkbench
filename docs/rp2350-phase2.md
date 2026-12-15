# Pico 2 / RP2350 Arm direct-load preview

This records the Phase 2 delivery. Current SDK build/startup support is described
in the [Phase 3 configured SDK shortcut](rp2350-phase3.md). Later common
peripheral deliveries are documented separately: [I²C](rp2350-phase4-i2c.md),
[SPI](rp2350-phase4-spi.md), [PWM](rp2350-phase4-pwm.md) and
[completed Phase 4](rp2350-phase4.md).

Pico 2 can build, load and execute freestanding Arm C on core 0. This is an
experimental functional model of RP2350A A4 in Secure, privileged execution.
RISC-V is excluded. SDK startup, authentic ROM boot and MicroPython have separate
later milestones in the [implementation plan](../plan/rp2350-arm.md).

## Try it

Install `arm-none-eabi-gcc`, launch `.venv/bin/rp2040-sim gui`, and select
**File → Examples → Pico 2 Arm project**. The example has its own RP2350 source
and linker script; opening it does not load a Pico binary.

1. Press **F7 / Build + Load**. Direct load is the only available startup mode.
2. Press **F5 / Run**, then open **Runner**. GP25 toggles every 250 virtual
   milliseconds and UART0 prints `Pico 2 timer tick` from TIMER0's IRQ handler.
3. Use **F6 / Pause**, **F10 / Step**, **Ctrl+R / Reset**, PC breakpoints,
   registers, memory and source locations as on Pico projects.
4. **Ctrl+S** saves the project folder, editable C, direct linker script and
   compiled ELF when present. Opening that folder restores its Pico 2 target.

For a headless run from the repository root:

```sh
.venv/bin/rp2040-sim build python/rp2040_sim/assets/pico2_starter.c --board pico2 -o build/pico2/firmware.elf
.venv/bin/rp2040-sim run build/pico2/firmware.elf --board pico2 --duration-ms 800
```

This prints three timer messages. `--board` defaults to Pico for builds; running
a saved project uses its board. An explicit `--board` must match `--project`.

ARM GCC builds with `-mcpu=cortex-m33 -mthumb -march=armv8-m.main+fp+dsp`
and `-mfloat-abi=softfp -mcmse`.
The linker maps 4 MiB flash at `0x10000000` and 520 KiB SRAM at `0x20000000`.
The initial stack is `0x20082000`; SRAM ends at that exclusive address.

The vector table starts at `0x10000000`: word 0 is an eight-byte-aligned SRAM
stack top, word 1 is an executable Thumb reset address matching the ELF entry,
and subsequent words are exception vectors. External IRQ0 starts at word 16;
52 external slots need 68 words. Firmware provides its own initialization;
there is no SDK crt0, boot2, ROM image or PICOBIN startup in this contract.
ELF segments initialize RAM and zero-fill their BSS ranges. The supplied linker
keeps the vector table and emits an ELF with Arm architecture attributes.

## Supported subset

| Area | Preview behavior and limits |
| --- | --- |
| CPU | One Cortex-M33, Thumb-2/DSP/single-precision FP execution through a private pinned Unicorn 2.1.4 backend; functional instruction timing |
| Exceptions | 52 external IRQs in two NVIC banks, four implemented priority bits, nesting, SVC, PendSV, SysTick, PRIMASK, BASEPRI and FAULTMASK |
| Stacks and FP | MSP/PSP, MSPLIM/PSPLIM, basic/eager extended frames, supported BX/POP/POP.W/LDR.W exception returns, S0–S31/FPSCR inspection, CPACR permission checks |
| Faults | Disabled FP, undefined instructions and instruction-caused stack-limit UsageFault with HardFault escalation; masked SVC escalation and lockup diagnostics |
| Sleep/debug | WFI/WFE/SEV, bounded run/step, PC/BKPT breakpoints, reset, copied registers, ELF/DWARF source mapping and side-effect-free memory peeks |
| GPIO | 30 logical pins, RP2350 SIO offsets, mux/null, output/input/OE/IRQ overrides, pad isolation/IE/OD/pulls, digital nets and core-0 GPIO IRQ21 |
| UART | UART0/1 byte TX/RX, configuration storage, RX queue, mask/clear/status and IRQ33/34; instantaneous transfers without baud waveforms or pin routing |
| Timers | TIMER0/1, four alarms each, reads/latching, pause/source/lock, force/mask/ack, independent TICKS sources and IRQ0–7 |
| Clock/reset | Fixture-oriented reset bits and atomic aliases, XOSC/PLL readiness and a bounded clock-selection subset; configured functional frequency stays authoritative |
| Projects | Board-specific builds and analysis, target/architecture/range checks, source identity, transactional rejected loads, folder save/open and target/backend-bound replay |

GPIO25 requires SIO mux 5, SIO output enable and removal of pad isolation. The
starter uses IO_BANK0 `0x40028000`, PADS_BANK0 `0x40038000`, SIO OE_SET offset
`0x38`, UART0 `0x40070000`, TIMER0 `0x400b0000` and TICKS `0x40108000`.
These are not interchangeable with RP2040 register offsets. The TICKS timer
channel must be enabled; the starter uses a fixed 12 MHz reference divided by
12 for a 1 MHz timer. Timer and SysTick source configuration is explicit.

The Cores inspector exposes live core-0 registers, masks, stack limits,
floating-point state and both IRQ banks. Core 1, FIFOs/spinlocks, PWM, PIO and
DMA show unavailable state. Physical counts such as two cores, three PIO blocks
and sixteen DMA channels describe the target, not the implemented subset.

## Explicit exclusions

Secure privileged Thread/Handler execution is the only accepted CPU domain.
Non-secure/unprivileged execution, security transitions, MPU/SAU, lazy FP
stacking and unsupported CCR/FPCCR/security configurations stop explicitly.
Eager FP context is supported; lazy stacking is rejected before executing it.
Stack-limit overflow while allocating an exception frame stops explicitly;
derived exception-stacking recovery is outside this preview. This is not
exhaustive architectural fault emulation or a security-assurance model. No
physical Pico 2 comparison has been performed.

SDK/ROM startup, raw/UF2 images, flash programming, runtime flash export, core-1
launch/synchronization and custom CP0/CP4/CP7 operations remain gated. I²C/SPI,
PWM, ADC, PIO, DMA, watchdog/reset execution, USB/HSTX and MicroPython are not
implemented on this target. Unsupported MMIO identifies the offending address
instead of applying RP2040 register semantics. Debugging an unavailable register
returns an error without advancing the program.

Wrong-profile architecture attributes, RISC-V, unsupported startup modes and
invalid segments cannot replace a running program. Bare Arm ELF files without
attributes still require explicit target selection: the simulator cannot infer
every binary's original chip. Recordings include the target model, compiler
flags and exact private-backend source/patch identity; a different identity is
rejected before reset. Legacy schema-1 recordings remain RP2040-only.

## Implementation and validation

The simulator owns exception arbitration, frames, faults, NVIC, SysTick and
peripheral state. Unicorn owns instruction execution, architectural registers
and its stopped CPU state. Private bridge calls occur between instructions;
the model does not invoke two competing exception controllers. Each engine has
its own state, while RP2040 retains the M0 controller and ABI-1 layout.

`engine/src/m33.c` and `rp2350.c` contain the separate controller and peripheral
model. CMake and CFFI use the same source list and private backend. The backend
is built from the hash-pinned source archive with a bounded state-access and
FP-permission patch. It is statically linked with hidden symbols, so an imported
stock Python Unicorn or global system `libunicorn` cannot replace it. See
[backend build instructions](backend.md) and [third-party notices](../THIRD_PARTY_NOTICES.md).

Compiler-built CPU and hardware fixtures are under `firmware/rp2350_phase2/`.
Tests independently check masks and IRQ0–51, high-bank UART wake/nesting, MSP/PSP
returns, FP save/restore and permissions, stack faults, timer sources, GPIO
isolation/overrides, reset/alias behavior, unsupported accesses and budget-independent
traces. Public API tests rebuild and run the packaged starter, reset it, inspect
upper SRAM and source mappings, relocate a saved project and replay inputs.
An offscreen GUI test builds through F7 and exercises Runner run/pause/step/reset.

Validation on Linux x86-64/Python 3.14, 2026-12-13: **787 passed, 23 optional
checks skipped**, covering all 810 collected checks in disjoint batches. This
includes 48 M33 CPU cases, 22 peripheral cases, eight public preview/CLI cases,
five private-backend cases and GUI build/run/pause/step/reset. The RP2040 engine,
ROM/MicroPython, project, SDK build/startup and desktop regressions passed.
Opt-in imported-SDK/language-server and prerequisite-dependent feasibility
checks retain their skips; this does not replace their separate acceptance.

Normal CMake and ASan/UBSan native contracts passed. LeakSanitizer was disabled
because it cannot run under this environment's ptrace. A clean source archive
built a wheel offline from the verified backend archive. Outside the checkout,
the wheel ran Pico blink and the compiled Pico 2 starter, reset/repeated the
Pico 2 run, built/ran it through the CLI, and passed an offscreen GUI smoke
check. Loading stock Unicorn globally did not replace its private backend.
The [machine-readable evidence](benchmarks/rp2350-phase2-linux.json) records
source/runtime/artifact hashes, batch coverage and remaining limitations.
