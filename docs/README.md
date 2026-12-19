# Documentation

New to RP2040 Lab? Follow [Getting started](getting-started.md), run the bundled
LED/button example, then read [Desktop workflow](desktop.md). You do not need a
physical board or cross compiler for that first run.

## User guides

| Guide | What it covers |
| --- | --- |
| [Getting started](getting-started.md) | Fresh Linux installation, first run, optional tools and WSLg troubleshooting |
| [Desktop workflow](desktop.md) | Circuit/Code/Runner/Info views, detachable panels, wiring, saving, debugging and traces |
| [Verification](verification.md) | Compare paused memory, GPIO and registers with saved expectations, inspect byte differences and export reports |
| [Code editor](editor.md) | Editing, search, Problems, shortcuts and local C/MicroPython language services |
| [Pico SDK projects](sdk-projects.md) | Managed SDK installation/removal, CMake targets, multi-file builds and source provenance |
| [Examples and CLI](examples.md) | Bundled projects, expected results, custom firmware, traces and replay |
| [Runtime tools](runtime-tools.md) | SSD1306 OLED, serial plotter, bus inspector and MicroPython device files |
| [Boot modes](boot.md) | Direct load versus SDK shortcut/ROM boot, B2 ROM preparation, UF2 and flash |
| [MicroPython](micropython.md) | UART REPL, script upload, persistent files and the supported interpreter profile |

## Hardware support

The [compatibility matrix](compatibility.md) is the reference for implemented
behavior and limits. The project models supported digital interactions with
functional timing, rather than reproducing every silicon cycle or electrical
characteristic.

| Guide | What it covers |
| --- | --- |
| [Pico SDK startup](sdk-startup.md) | SDK 2.2.0 setup, supported initialization and fixture provenance |
| [PIO](pio.md) | State machines, instruction support, inspection and timing |
| [DMA](dma.md) | Channels, pacing, completion/error behavior and inspection |
| [SPI SD cards](sd-card.md) | Wiring, persistent disk images, FAT files, raw sectors, C and MicroPython examples |
| [Multicore](multicore.md) | Shared memory, core scheduling, launch protocol and synchronization |
| [Pico 2 direct-load preview](rp2350-phase2.md) | Experimental core-0 Arm C build/run/debug, GPIO/UART/timer subset and unsupported features |
| [Pico 2 SDK shortcut](rp2350-phase3.md) | SDK 2.2.0 GPIO/VFP/DCP defaults, upstream examples, C initialization, clocks/locks, timer callbacks, manifests and GUI/CLI workflows |
| [Pico 2 I²C](rp2350-phase4-i2c.md) | I²C0/1 master transfers, sensor/OLED routing, IRQs and the first Phase 4 example |
| [Pico 2 SPI](rp2350-phase4-spi.md) | SPI0/1 master and loopback transfers, FIFO/overrun IRQs, pad routing and SDK example |
| [Pico 2 PWM](rp2350-phase4-pwm.md) | Twelve slices, two IRQ outputs, buffered duty/TOP, phase-correct waveforms and SDK example |
| [Pico 2 Phase 4](rp2350-phase4.md) | ADC, watchdog ELF restart, POWMAN timekeeping, system-control audit and combined dashboard acceptance |

| [Pico 2 PIO/DMA](rp2350-phase5.md) | Three PIO v1 blocks, sixteen DMA channels, pacing, IRQs and Runner inspectors |
| [Pico 2 both Arm cores](rp2350-phase6.md) | SDK launch, FIFO/doorbell IRQs, spinlocks, reset/relaunch, separate CPU/FPU/NVIC state |

| [Pico 2 Secure MPU](rp2350-phase7-mpu.md) | Eight regions per Arm core, read/write/XN protection, MemManage recovery and inspection; first Phase 7 step |
| [Pico 2 Secure user mode](rp2350-phase7-unprivileged.md) | Unprivileged Thread mode, SVC, user MPU/coprocessor permissions, PPB BusFaults and Runner inspection |
| [Pico 2 protection and A2 ROM](rp2350-phase7.md) | SAU/security banks, gateways, ACCESSCTRL, ordinary Arm Secure PICOBIN/UF2 boot, project identity and explicit limits |

## Development and verification

- [Contributing](../CONTRIBUTING.md): environment setup, repository structure,
  tests and useful bug reports.
- [Engine and backend](backend.md): the C/Python boundary, thread ownership,
  virtual-time contract and dependency choices.
- [RP2350 Arm Phase 0](rp2350-phase0.md): reproducible M33 probes, SDK startup
  inventory, isolated backend extension and the state-ownership decision.
- [RP2350 Arm Phase 1](rp2350-phase1.md): board selection, portable target-aware
  projects, capability APIs, build/replay identities and editing-only Pico 2 views.
- [RP2350 Arm Phase 2](rp2350-phase2.md): the production M33 adapter and single-core
  direct-load C preview, with separate RP2040 regression evidence.
- [Validation](validation.md): automated checks, recorded evidence and remaining
  hardware/platform/accessibility checks.
- [Third-party notices](../THIRD_PARTY_NOTICES.md): license scope, bundled assets
  and dependency provenance.
- [Development plans](../plan/README.md): design history and milestone records.
  Some pages describe proposals or evidence for earlier revisions; they are not
  a substitute for the current user guides.
- [Phase 4 SDK project status](../plan/phase-4/implementation-status.md): current
  implementation and acceptance evidence for existing CMake projects and official examples.

## Quick terminology

| Term | Meaning here |
| --- | --- |
| Firmware | The program running inside the simulated chip |
| GPIO | A logical general-purpose input/output pin, such as GP25 |
| ELF / UF2 | Compiled program/image formats; ELF can also carry debug information, while UF2 describes flash blocks |
| ROM / boot2 | The chip's built-in startup code and the small flash-resident second-stage loader |
| SDK | The Pico C/C++ software development kit; imported projects can build multiple files while editing one buffer at a time |
| REPL | MicroPython's interactive read–evaluate–print prompt, reached through UART in the supported profile |
| Virtual time | Time inside the simulation; playback speed changes how quickly it advances relative to wall time |
| Language server | A local tool such as clangd/Pyright supplying editor completion and diagnostics |

Commands in these guides assume you are in the repository root and have installed
the `.venv` environment. Commands under `tools/` may download dependencies or
rebuild packaged assets when explicitly invoked; the application does not install
tools or download firmware while running a project. Managed SDK installation is
available through a separate explicit setup action.
