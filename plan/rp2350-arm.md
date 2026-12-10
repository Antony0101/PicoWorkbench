# RP2350 Arm emulation implementation plan

Status: Phases 0 and 1 implemented and validated, 2026-12-10. Phases 2–8 remain planned.

Add an RP2350 Arm Cortex-M33 target alongside the existing RP2040 simulator.
Start with Raspberry Pi Pico 2 and RP2350A, deliver a small direct-load C preview,
then extend SDK startup, peripherals, both Arm cores, protection, real ROM boot
and a tested UART MicroPython profile. RISC-V execution is excluded from every
milestone, build profile and accepted image type.

The first engineering gate is CPU integration. Unicorn already exposes an M33
model, but this engine implements its own M0 interrupt controller, exception
frames and exception returns. A CPU-model substitution cannot provide RP2350
compatibility. Preserve working RP2040 behavior while adding a separately tested
M33 implementation.

## Target and release scope

| Decision | Initial target |
| --- | --- |
| Board and silicon | Pico 2, RP2350A, 30 logical GPIOs |
| CPU | Arm Cortex-M33; first one core, then both Arm cores |
| Memory | 520 KiB SRAM; 4 MiB external flash for the Pico 2 board |
| First execution contract | Custom direct-load C with an explicit vector/reset contract and one documented Arm security domain |
| SDK baseline | Pico SDK 2.2.0, `PICO_BOARD=pico2`, `PICO_PLATFORM=rp2350-arm-s` |
| Timing | Deterministic functional timing, retaining the existing scheduling model |
| First useful preview | Build/load/run/pause/step/reset a Pico 2 C blink and UART example, with timer interrupts and memory inspection |
| Later acceptance | Selected SDK workloads, expanded peripherals, two Arm cores, protection/ROM tests and Pico 2 UART MicroPython |

Keep RP2350B/48-GPIO boards, Pico 2 W networking, Hazard3/RISC-V, USB/BOOTSEL,
HSTX, arbitrary C++ application compatibility, electrical simulation and cycle
accuracy outside the initial delivery. Cryptographic secure-boot assurance and
OTP provisioning are separate scope from ordinary Arm firmware execution.
CPU security state still needs an explicit contract; excluding secure-boot
assurance does not remove the need to handle or reject security operations.

The [Pico 2 board definition][pico2] supplies the flash/board configuration.
The [RP2350 platform definitions][platform] supply peripheral counts. Select and
record a silicon/ROM revision before enabling revision-dependent behavior.

## Hardware changes that affect the architecture

| Area | Current RP2040 model | RP2350A work |
| --- | --- | --- |
| CPU and exception handling | M0 backend, basic frames, PRIMASK, three accepted EXC_RETURN encodings | M33 Thumb-2/DSP/FPU, masking and fault state, stack limits, extended return/frame behavior and a security policy |
| SRAM | 264 KiB, ending at exclusive address `0x20042000` | 520 KiB, ending at exclusive address `0x20082000` |
| IRQ state | One 32-bit bank and 32 priorities per core | 52 external IRQ slots, multiple register banks and target-specific priority semantics |
| Timers | One generic timer with four alarms | Two generic timers with four alarms each; separate TICKS support |
| PWM | Eight slices | Twelve slices and two IRQs |
| PIO | Two blocks | Three blocks, four state machines each, and RP2350 PIO behavior |
| DMA | Twelve channels and two IRQs | Sixteen channels and four IRQs; changed DREQ/access rules |
| Startup and flash | RP2040 ROM ABI, B2 ROM, boot2 and SSI assumptions | RP2350 image definitions, ROM ABI, QMI/XIP and access/power initialization |

Use the [RP2350 address map][addressmap] rather than remapping a few constants.
For example, IO_BANK0 moves to `0x40028000`, UART0 to `0x40070000`, and TIMER0/1
to `0x400b0000`/`0x400b8000`. SIO retains its base address, but its register layout
changes: GPIO_OE_SET is at offset `0x38`, not RP2040's `0x24`.
The [pad registers][pads] also start with pin isolation enabled. Tests must verify
that firmware removes isolation before an output becomes observable.

IRQ routing must follow the [RP2350 interrupt definitions][intctrl]. UART0/1 use
slots 33/34, making UART receive interrupts a useful early check that the second
NVIC bank works. Reusing the RP2040 SIO FIFO rule of `15 + core` is incorrect.

## Architecture and compatibility contracts

### Central target descriptions

Introduce one authoritative chip description and one board description. The chip
description selects the CPU/system-controller implementation, memory regions,
MMIO decoding, IRQ routes, reset values, peripheral counts and supported
features. The board description selects flash capacity, board labels, logical
pin exposure and default examples. Separate both from the startup mode.

Move hardcoded limits out of the Python wrappers, native allocation/validation,
GUI inspectors and firmware helpers. Use actual region descriptions for MMIO
and aliases; do not extend the existing `0x3fff` peripheral-address masking by
guessing a larger mask. Unimplemented accesses should identify the chip, address
and missing capability.

Keep `pico:GP25` and the other stable circuit endpoint identifiers for both
30-GPIO boards. Change the displayed board name through the profile. Keep the
`rp2040_sim` package and `rp2040-sim` executable during this work; renaming them
is an independent migration.

### CPU and system state ownership

Extract shared backend/scheduler operations from `cpu.c`. Retain the M0 path and
add a distinct M33 system controller for NVIC, SCB, SysTick, architectural faults,
exception entry/return and core-local system state. Establish which state Unicorn
owns and which state this controller owns before writing the M33 exception path.
Two competing interrupt or security-state implementations must not operate on
the same core.

Provide a supported backend interface for all required state, including stack
limits, banked stacks/control registers and floating-point context. Guest MRS
instructions working in a probe do not establish a usable debugger/exception
control API. A maintained Unicorn extension may be needed for missing state
access. Pin any backend change and rerun RP2040 regressions.

Retain two saved CPU contexts and the single simulation-worker ownership model
only after tests prove complete per-core state isolation. Include floating-point
registers/status, masks, stack limits, exclusive monitors and security state when
those capabilities are exposed.

### Native API and snapshots

Preserve ABI-1 entry points, struct layouts and RP2040 defaults. Add target-aware
creation, capability queries and versioned/size-checked state interfaces rather
than resizing existing public arrays. Legacy fixed-size queries must reject an
incompatible RP2350 handle instead of silently truncating its state.

New Python consumers should obtain PWM/PIO/DMA/IRQ counts, flash capacity and
clock limits from capabilities. Extend snapshots/inspectors to represent every
implemented bank, channel and register set. Keep common RP2040 snapshot behavior
and native callers working.

### Projects and artifact identity

Use a new project schema for Pico 2 target selection and the supported Arm
execution profile. Continue loading schema-1 `board: pico` projects as RP2040.
Derive chip settings from the selected board/profile and reject contradictory or
unknown combinations. Preserve relative paths, transactional folder saving,
source recovery and modified-flash protections.

Bind build caches, manifests, bundled assets and replay recordings to board,
chip/Arm profile, startup contract, compiler/float-ABI options, model version,
firmware hash and ROM identity where relevant. The same source tree built for
Pico and Pico 2 must use separate caches. Late results for the previous target
must not load after a target change. Legacy recordings remain RP2040-only.

An ELF `EM_ARM` machine value alone cannot distinguish the chips. Validate
available architecture attributes, trusted build provenance, load ranges and
RP2350 image metadata against the selected profile. Bare images without enough
identity require explicit target selection; do not claim automatic identification
of every arbitrary Arm binary.

## Milestones and acceptance gates

### Phase 0 Cortex-M33 backend feasibility

Produce a reproducible backend probe and a written state-ownership decision
before enabling an RP2350 board in the app.

- [x] Pin the backend, SDK, compiler, silicon specification and intended initial
  security domain. Keep the Arm platform explicit.
- [x] Compile independent M33 fixtures for Thumb-2 operations, divide, DSP
  saturation, single-precision FPU, masks, stack limits and context save/restore.
  Alternate two saved contexts and verify FPU, masks, stack limits and supported
  banked state remain independent.
- [x] Prove a supported interface to M33 state and synthetic exception
  entry/return. Exercise MSP/PSP, BASEPRI/FAULTMASK, nesting, relevant 16/32-bit
  return forms and FP interruption. Define unsupported cases explicitly.
  Establish access to CPACR, CONTROL.FPCA, FPCCR and stack-limit fault state;
  classify backend behavior for disabled FP access and lazy/extended stacking.
  Full exception/fault semantics remain a Phase 2 implementation gate.
- [x] Compile and disassemble minimal pinned SDK programs to inventory startup
  requirements, custom coprocessors and ROM calls. Prove the backend can execute
  or accurately dispatch the required instruction forms in a small harness.
- [x] Decide whether pinned Unicorn is sufficient, requires a bounded extension,
  or needs a different backend adapter. Record maintenance and regression costs.

The [Phase 0 implementation and decision](../docs/rp2350-phase0.md) records
29 passing probe checks, eight explicit integration gaps and no failures.
It selects Unicorn 2.1.4 with an isolated, tested M33 state/FP-permission extension
and simulator-owned exceptions. The prototype proves a viable boundary;
production integration, architectural fault delivery, protection and SDK/ROM
execution retain their later gates. No installed backend or application target
was changed. The [upstream Arm API][unicorn-api],
[context implementation][unicorn-context] and [M-class helpers][unicorn-mclass]
are covered by the audit.

**Gate:** documented state ownership, reproducible tests and a viable backend
access strategy. If this fails, resolve the backend decision before broad SoC
implementation or a user-visible board selector.

### Phase 1 Target descriptions and compatibility plumbing

- [x] Add RP2040/Pico and RP2350A/Pico 2 descriptions and target-aware engine
  creation without changing RP2040 behavior.
- [x] Add extensible capabilities/snapshots and Python decoding; represent all
  required IRQ banks and peripheral counts.
- [x] Add project-schema migration, target-separated build/replay identities and
  profile-aware memory/image bounds.
- [x] Make folder saving select target-specific source/linker/firmware assets.
  An RP2350 project must never fall back to an RP2040 bundled image.
- [x] Add board selection to project creation/properties. A board change must
  explicitly reconstruct the simulation and retain existing save/flash checks.

**Gate:** legacy projects and native ABI-1 callers still work; new target metadata
survives save/open/save-as/folder relocation; invalid target choices preserve the
current session; no RP2350 state is truncated.

Delivered as [Phase 1 project/capability support](../docs/rp2350-phase1.md).
Pico 2 sessions are explicitly editing-only; the production engine creates no
M33 CPU and rejects execution. The complete test suite passed in three disjoint
batches: 721 passed and 18 opt-in checks skipped. Native ABI/target contracts,
source packaging and the installed wheel were validated separately.

### Phase 2 Single-core direct C preview

- [ ] Implement the selected single-domain M33 CPU contract, interrupt/fault
  behavior and the first RP2350 memory/MMIO regions.
- [ ] Add dedicated direct-load linker/startup fixtures. Define their vector
  placement and initial state explicitly; do not reuse RP2040 entry checks or
  the existing M0 fixture assembler as an M33 oracle.
- [ ] Add target-aware direct C compiler/analysis flags and basic ELF/profile
  validation. Reject contradictory architecture metadata and preserve the
  current program on a failed load. Keep RP2350 UF2 loading disabled until the
  Phase 7 family/metadata parser is implemented.
- [ ] Implement GPIO/SIO and pads, UART0/1, TIMER0/1, TICKS and the clock/reset
  subset needed by the fixtures. Audit atomic aliases and register reset values.
- [ ] Test disabled FP access, FPCA/FPCCR behavior, supported lazy/extended FP
  stacking and stack-limit violations with the expected fault/escalation path.
  Reject unsupported exception configurations before execution.
- [ ] Add run/pause/reset/step, breakpoints, memory reads, source mapping and
  Inspector/Help support for the tested subset.

**Gate:** a rebuilt Pico 2 direct-load blink and UART program runs headlessly and
in Runner; GPIO25 requires the correct mux, output enable and isolation handling;
UART IRQ33/34, both timers, nesting and WFI wake work; elapsed virtual time and
traces are deterministic across execution budgets. Unsupported security or
peripheral behavior stops with an accurate diagnostic.

This is the first useful preview. Label it experimental direct-load support;
it does not establish stock SDK, flash-boot or MicroPython compatibility.

### Phase 3 SDK startup and build integration

- [ ] Extend the direct C compiler/analysis profile to the pinned SDK's flags,
  float ABI and correct target multilib probes. Manage `PICO_BOARD=pico2` and
  `PICO_PLATFORM=rp2350-arm-s` explicitly in standalone and imported CMake builds.
- [ ] Validate the resulting CMake cache, target image layout and manifest.
  Preserve cancellation, source hashes, stale-build rejection and debug mapping.
- [ ] Implement RP2350 runtime initialization and the required coprocessor/ROM
  interfaces for the chosen SDK shortcut contract. Verify `.data`/`.bss`, stack
  initialization, clock setup and interrupt installation.
- [ ] First accept a clearly recorded SDK configuration subset, then add a
  separate gate for ordinary upstream SDK build settings.

RP2350-specific startup work includes GPIO CP0, double-precision CP4 and
redundancy CP7. Their roles appear in the [runtime initialization][runtime-init],
[GPIO helpers][gpio] and [CRT0][crt0]. A supported GPIO MMIO configuration such
as `PICO_USE_GPIO_COPROCESSOR=0` can simplify an early fixture, but does not remove
independent startup coprocessor requirements. `PICO_NO_CMSE` is a compiler option,
not permission to ignore hardware security state.

**Gate:** configured SDK blink, UART and timer examples build and run with exact
options recorded; later, unmodified upstream sources with the ordinary accepted
settings pass their own oracles. Required coprocessor or ROM operations must have
defined semantics, not blanket no-op handlers. An SDK shortcut must remain
distinct from authentic ROM execution.

### Phase 4 Common peripheral compatibility

- [ ] Port I²C/SPI register, reset, IRQ and pin-routing behavior while reusing
  validated transaction-level external device models.
- [ ] Implement all twelve PWM slices and their IRQ routing.
- [ ] Implement the A-profile ADC paths, with four external inputs and the
  internal temperature channel; retain explicit functional/analog limitations.
- [ ] Identify the required watchdog, clock, power/tick and RTC-related paths
  for the selected workloads; do not alias RP2350 behavior onto RP2040's RTC.

**Gate:** register-sensor, SPI loopback, PWM and ADC examples pass on both targets,
including the highest exposed slice/channel, target IRQ routes and unsupported
mode diagnostics. C OLED/plot/bus dashboards have independent Pico 2 evidence.

### Phase 5 PIO and DMA

- [ ] Implement all three PIO blocks, RP2350 register/instruction differences,
  IRQ routing, FIFO behavior and pin-window rules applicable to the A profile.
- [ ] Implement sixteen DMA channels, four IRQ paths, DREQ mappings, chaining,
  abort and target access rules. Keep bus access and FIFO pacing consistent with
  the CPU/peripheral model.
- [ ] Extend traces and dynamic inspectors without changing RP2040 layouts.

**Gate:** PIO2 and DMA channels 12–15 are exercised explicitly; paced transfers,
FIFO stalls, completion/error interrupts and cross-peripheral handoffs have
independent expected results. Existing RP2040 PIO/DMA tests remain green.

### Phase 6 Both Arm cores

- [ ] Audit and implement the RP2350 reset/launch contract from the pinned SDK
  and ROM interfaces, rather than copying the RP2040 protocol implementation.
- [ ] Implement target-correct FIFO IRQs, spinlocks, doorbells, WFE/SEV and
  reset/relaunch behavior.
- [ ] Verify complete isolation of each core's CPU, FPU, interrupt, stack-limit
  and supported security state while sharing SRAM and peripherals.
- [ ] Port the bundled two-core example to the RP2350 register/IRQ definitions.

**Gate:** both cores exchange work/replies, safely update shared SRAM, drive the
LED and produce expected UART counts. Reset/relaunch, interrupt ownership and
event wake-up work. Context switching preserves all exposed architectural state;
traces remain identical across different run budgets under the documented
serialized scheduling policy.

### Phase 7 Protection and authentic ROM boot

- [ ] Extend the initial single-domain contract with tested MPU/SAU, relevant
  Secure/Non-secure state, access-control/alias behavior and architectural faults
  before accepting images that rely on those features.
- [ ] Pin a separate RP2350 ROM revision/binary/hash and its supported entry
  state. Keep ROM preparation local and separate from RP2040 B2 preparation.
- [ ] Implement the QMI/XIP, BOOTRAM, power/clock, reset/ROM ABI and coprocessor
  behavior used by the accepted ordinary boot path.
- [ ] Parse and validate RP2350 image definitions and Arm UF2 families before
  modifying a running engine. Preserve transactional image replacement.

The [UF2 definitions][uf2] distinguish RP2040 (`0xe48bff56`), RP2350 Arm Secure
(`0xe48bff59`), Arm Non-secure (`0xe48bff5b`) and RISC-V (`0xe48bff5a`). Reject
RISC-V unconditionally; reject Non-secure images until their execution profile
is implemented. Validate [PICOBIN metadata][picobin] and
[embedded image blocks][image-block] rather than assuming the RP2040 boot2 page
or vector placement applies.

**Gate:** the pinned real ROM executes a normal accepted Arm flash-boot path,
with positive and negative image/security tests. Documented protection tests
match the intended profile; unsupported OTP/authenticated/encrypted boot paths
fail explicitly. Register/image parsing success alone is not a ROM-boot result.

### Phase 8 MicroPython and release acceptance

- [ ] Build a separate pinned Pico 2 Arm MicroPython UART profile with USB
  disabled. Do not reuse the RP2040 UF2, ROM hash or provenance file.
- [ ] Validate heap/RAM bounds, REPL upload/interrupt, GPIO/sleep, ADC, clocks,
  required RTC/power paths, flash programming and filesystem persistence.
- [ ] Update dynamic board/capability labels and contextual help across Circuit,
  Code, Runner and Info. Preserve shortcuts and detached tools.
- [ ] Publish a measured per-workload/per-startup compatibility table and
  source/binary/toolchain provenance for all bundled Pico 2 assets.
- [ ] Validate native CMake and CFFI builds, sanitizers where applicable,
  installed-wheel CLI/GUI, source packages and separate-target replay.

**Gate:** the exact UART MicroPython profile and selected C workloads pass their
headless, desktop and packaging tests. RP2040 remains supported. General Python
modules, USB REPL, threads and other untested combinations are not inferred from
a successful interpreter boot.

## Implementation areas

| Files or area | Planned responsibility |
| --- | --- |
| New chip/board and CPU backend modules | Central descriptors, M0/M33 separation, M33 state access and target dispatch |
| `engine/src/sim_internal.h`, `sim.c`, `bus.c` | Target-sized state/allocation, memory/MMIO mapping, reset and shared lifecycle |
| `cpu.c`, `multicore.c`, `system.c` | Exception/system state, IRQ routing, startup, core launch and synchronization |
| `gpio.c`, `peripherals.c`, `pio.c`, `dma.c`, `flash.c`, `rtc.c`, `bootrom.c`, `image.c` | Target-specific register/front-end behavior and defined reuse of common device logic |
| `engine/include/rp2040_sim.h`, `bindings/build.py`, `CMakeLists.txt` | Additive native interfaces and matching native/CFFI source lists |
| `project.py`, `engine.py`, `controller.py`, `images.py`, `project_files.py` | Schema/capabilities, target validation, persistence, replay and image bounds |
| `build.py`, `sdk_build.py`, `sdk_tools.py`, `sdk_projects.py` | Target flags, board/platform control, cache/manifest identity and accepted startup layouts |
| `demo.py`, `assets`, firmware fixtures and preparation tools | Separate RP2350 source, linker, binary, ROM and MicroPython provenance |
| `gui/canvas.py`, `workspace.py`, `worker.py`, inspectors and help | Board labels, explicit target change, dynamic state views and target-accurate explanations |

## Regression and acceptance matrix

| Contract | Required evidence |
| --- | --- |
| RP2040 compatibility | Existing native/Python/workspace/project/SDK tests pass; old schema and ABI callers retain their behavior |
| CPU correctness | Compiler-built Thumb-2/DSP/FPU fixtures; masks, stack limits, exception frames/returns, faults and state-isolation tests |
| Complete banks | UART IRQs above 31, highest IRQ slot behavior, last PWM slice, PIO2, last DMA channels and every exposed IRQ bank |
| File and build identity | Wrong-profile caches, stale results, contradictory image metadata, RISC-V and unsupported Arm states cannot replace the current program |
| Save and replay | Target survives folder relocation; no cross-chip asset fallback; cross-target replay rejected; traces deterministic for each accepted profile |
| UI and debugging | Source/ELF/analysis target agreement; memory/register ranges, F1 help, four views and detached tools work on both boards |
| Boot and persistence | Correct ROM/image revision and Arm family; malformed/unsupported boot paths rejected; reset, flash export and runtime files retain their contracts |
| Distribution | Native contract, CFFI extension, fresh installed wheel and source assets work outside the checkout |

Use synthetic fixtures for isolated contracts and independently expected outputs
for firmware acceptance. Build pinned official examples without rewriting their
source; record any supported build-option overrides as a separate configuration.
When Pico 2 hardware is available, compare selected exception, FPU, protection
and peripheral results against it. Retain the stated functional timing limit.

## First implementation slice

Phases 0 and 1 are complete. Next integrate the selected backend boundary for
the Phase 2 single-core GPIO/UART/timer preview. Reassess
the larger coprocessor, protection and ROM work using those results before
committing to a broad compatibility schedule.

## Primary references

- [RP2350 product specification][product] and [official datasheet][datasheet].
- [Pinned Pico SDK 2.2.0 source][sdk], [Pico 2 board definition][pico2],
  [Arm Secure platform][arm-platform] and [M33 GCC configuration][arm-toolchain].
- [Address map][addressmap], [platform counts][platform], [interrupts][intctrl],
  [SIO registers][sio] and [GPIO pads][pads].
- [SDK runtime initialization][runtime-init], [GPIO helpers][gpio],
  [CRT0][crt0], [UF2 families][uf2], [PICOBIN][picobin] and
  [embedded image blocks][image-block].
- [Unicorn Arm API][unicorn-api], [context implementation][unicorn-context],
  [CPU configuration][unicorn-cpu] and [M-class helpers][unicorn-mclass].

[product]: https://www.raspberrypi.com/products/rp2350/
[datasheet]: https://datasheets.raspberrypi.com/rp2350/rp2350-datasheet.pdf
[sdk]: https://github.com/raspberrypi/pico-sdk/tree/2.2.0
[pico2]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/boards/include/boards/pico2.h
[arm-platform]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/cmake/preload/platforms/rp2350-arm-s.cmake
[arm-toolchain]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/cmake/preload/toolchains/pico_arm_cortex_m33_gcc.cmake
[addressmap]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2350/hardware_regs/include/hardware/regs/addressmap.h
[platform]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2350/hardware_regs/include/hardware/platform_defs.h
[intctrl]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2350/hardware_regs/include/hardware/regs/intctrl.h
[sio]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2350/hardware_regs/include/hardware/regs/sio.h
[pads]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2350/hardware_regs/include/hardware/regs/pads_bank0.h
[runtime-init]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2_common/pico_runtime_init/runtime_init.c
[gpio]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2_common/hardware_gpio/include/hardware/gpio.h
[crt0]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2_common/pico_crt0/crt0.S
[uf2]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/common/boot_uf2_headers/include/boot/uf2.h
[picobin]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/common/boot_picobin_headers/include/boot/picobin.h
[image-block]: https://github.com/raspberrypi/pico-sdk/blob/2.2.0/src/rp2_common/pico_crt0/embedded_start_block.inc.S
[unicorn-api]: https://github.com/unicorn-engine/unicorn/blob/2.1.4/include/unicorn/arm.h
[unicorn-context]: https://github.com/unicorn-engine/unicorn/blob/2.1.4/qemu/target/arm/unicorn_arm.c
[unicorn-cpu]: https://github.com/unicorn-engine/unicorn/blob/2.1.4/qemu/target/arm/cpu.c
[unicorn-mclass]: https://github.com/unicorn-engine/unicorn/blob/2.1.4/qemu/target/arm/m_helper.c
