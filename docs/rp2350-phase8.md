# Pico 2 Arm UART MicroPython and release acceptance

Phase 8 adds a separate MicroPython 1.26.1 UART firmware for Pico 2 / RP2350A,
using the Arm Secure profile and the authentic, locally prepared A2 ROM.
The RP2040 UART firmware and B2 ROM remain separate assets. The RP2350 model
version is 14; old model-13 build caches and replay identities require rebuilding
or recording again.
Recordings carrying the previous private-backend identity require recording
again on either board; legacy RP2040 recording rules remain unchanged.

## Run a Python project

From the repository root:

```sh
.venv/bin/python tools/prepare_rp2350_bootrom.py
.venv/bin/rp2040-sim gui --project examples/pico2-micropython.json
```

Alternatively choose **File → Examples → New Pico 2 MicroPython project**, or the
**Pico 2 MicroPython · Arm UART REPL** entry in Examples. Press **F7** to upload
and run the editor through the guest interpreter. Runner → Serial contains
output and **Interrupt Python**. F6 pauses the chip; Interrupt Python returns
the interpreter to its prompt. Circuit, Code, Runner and Info retain their
shortcuts, contextual help and detached panels.

For a headless script:

```sh
.venv/bin/rp2040-sim run --project examples/pico2-micropython.json \
  --script firmware/micropython_pico2/blink.py --duration-ms 1000 \
  --save-flash /tmp/pico2-flash.bin
```

An installed wheel needs `PICO2350_BOOTROM_PATH` pointing to the prepared A2
binary. ROM binaries are not distributed in source or wheel packages.
Running the bundled interpreter needs no Arm compiler or SDK installation.

Ctrl+S saves `circuit.json`, `main.py`, the Pico 2 `firmware.uf2` and its matching
provenance sidecar to a selected project folder. Opening or relocating that
folder retains the target and ROM startup contract. Device files belong to the
emulated flash: use Runner → Pico files to upload/download, rename or delete
them. Export the entire **4 MiB flash image** to preserve device files between
sessions; load that image into a Pico 2 MicroPython project. Reset and circuit
reapplication preserve programmed flash. Replacing modified flash retains the
existing export/discard protection.

## Exact profile and build provenance

`tools/prepare_micropython_pico2.py` builds unmodified upstream vendor sources;
it verifies extracted source files against their hash-pinned archives before
building. Its separate board configuration selects `pico2`,
`PICO_PLATFORM=rp2350-arm-s`, UART0 REPL, USB disabled and Python threads disabled.
Its frozen manifest includes upstream `_boot.py` and `rp2.py`. The C linker and
disabled C++ allocation overrides avoid requiring a C++ runtime for this C
firmware. No simulated instruction or Python execution is replaced with host
Python.

The runtime uses MicroPython **v1.26.1** and its SDK dependency
`9a4113fbbae65ee82d8cd6537963bc3d3b14bcca` (SDK 2.1.1), plus the pinned MbedTLS
and TinyUSB archives. This is separate from the SDK **2.2.0** C application
profile. The builder records compiler identity/hash, source archive hashes,
board/profile hashes, ROM identity, image metadata, ELF/flash/UF2 hashes and
linked heap/stack symbols in
`python/rp2040_sim/assets/micropython-pico2-provenance.json`.
The release tag and build date are explicit so an archive build cannot inherit
the surrounding workspace's Git version. The final UF2 SHA256 is
`53ae97e08792a18aa8bec0e9f2ac78e565d4682fe2a4c7e91a6036d985f049ad`.
Bundled loading verifies its hash and target/model/ROM provenance.

The linked runtime occupies less than the first 1 MiB of flash. LittleFS uses
the remaining **3 MiB**, at offset `0x100000`. Heap and stack remain within
`0x20000000`–`0x20082000` (exclusive end), the board's 520 KiB SRAM.
Dependency licenses and Cortex-M33 CMSIS attribution accompany the binary in
`MICROPYTHON-PICO2-NOTICES.txt`; compiler/C runtime notices remain in
`SDK-NOTICES.txt`.

To reproduce the firmware with the documented compiler available:

```sh
.venv/bin/python tools/prepare_micropython_pico2.py
```

`--no-package` builds into `build/micropython-pico2-uart` without replacing
packaged assets. Build caches include source, profile, compiler and build-date
identities. The profile is not an arbitrary downloaded Pico 2 USB image.

## Compatibility measured by workload

The acceptance tests use the exact bundled UF2 and locally hash-checked ROMs.
The release validation record is
[rp2350-phase8-linux.json](benchmarks/rp2350-phase8-linux.json).

| Workload | Target/startup | Acceptance and boundary |
| --- | --- | --- |
| UART interpreter boot, raw upload and traceback | Pico 2, A2 ROM | Guest MicroPython prompt, arithmetic and `math.sin`, upload completion and return to prompt |
| Python program interruption | Pico 2, A2 ROM | GUI interrupts an infinite loop and observes `KeyboardInterrupt` |
| GPIO25 and sleep | Pico 2, A2 ROM | Expected GPIO edges and 100 ms scheduled interval |
| ADC26 | Pico 2, A2 ROM | Injected 12-bit input produces expected `read_u16()` result |
| Heap and system clocks | Pico 2, A2 ROM | Free heap exceeds 400,000 bytes; 150 MHz reported clock changes to 125 MHz; simulator timing tick stays configured separately |
| RTC / POWMAN | Pico 2, A2 ROM | Calendar setting and leap-day rollover through the RP2 port's real AON timer path |
| LittleFS | Pico 2, A2 ROM | Binary/Unicode device files, directory operations, reset, full-flash export and reload |
| C NOR operations | Pico 2, direct | WEL, erase, one-to-zero programming, page wrap, queued QMI transfers and low-byte-first 16-bit frames |
| Record/replay | Each board's UART profile | Exact events after recording UART delivery; replay uses a different instruction budget on Pico 2; target/model/ROM/backend identities remain distinct |
| Existing selected C workloads | Pico 2, direct / SDK shortcut / A2 ROM | CPU, FP/DCP, interrupts, peripherals, multicore and protection regression suites retain their own phase contracts |
| Existing UART MicroPython and C demos | RP2040, B2 ROM / direct / SDK | Legacy regression and separate-target asset checks |
| Desktop and distribution | Linux x86-64, Qt offscreen/Fusion | Four views, file editor, upload/interrupt, native and CFFI builds, installed CLI/GUI outside checkout; no physical-board or interactive Wayland validation claimed |

## Implementation details and limits

QMI provides four-entry TX/RX queues, transfers prequeued before direct-mode
enable, manual/automatic CS0 and 8/16-bit frames. The serial NOR model supports
write enable/disable, status/QE, ID/UID, reads, page programming and sector/block
erase. Programming clears bits; pages wrap at 256 bytes and commit when CS is
deasserted. Erase/program updates the mapped flash and both supported ROM-mode
aliases, invalidating translated instructions. Operations complete immediately;
there is no physical flash wear, write latency or cache-coherency timing model.
Unsupported protection/status configurations stop with diagnostics. CS1 has no
attached memory. QMI translations remain identity mappings.

ROSC random-bit reads provide deterministic startup hash-seed data; debugger
peeks do not consume it. This is not entropy. The private M33 backend also fixes
counted stopping within multi-instruction IT blocks, including narrow operations
that preserve flags and wide post-indexed accesses. Independent fixtures check
the resulting arithmetic/memory values, breakpoints and instruction budgets.
RP2040 keeps its existing translator path.

General MicroPython modules, Python threads, USB REPL/BOOTSEL, networking,
PSRAM, RISC-V and CircuitPython are outside this profile. The prior Secure /
Non-secure FP, cryptographic boot, OTP provisioning and timing limitations remain
as documented in [Phase 7](rp2350-phase7.md). Peripheral availability in an
inspector does not imply every Python driver has been tested. File operations
execute guest compilation and filesystem code and can take seconds on the host.
No cycle-accurate, physical hardware or security certification result is claimed.

Primary sources: [MicroPython v1.26.1 RP2 port](https://github.com/micropython/micropython/tree/v1.26.1/ports/rp2),
[Pico 2 board configuration](https://github.com/micropython/micropython/tree/v1.26.1/ports/rp2/boards/RPI_PICO2),
[runtime SDK dependency](https://github.com/raspberrypi/pico-sdk/tree/9a4113fbbae65ee82d8cd6537963bc3d3b14bcca),
[A2 boot ROM](https://github.com/raspberrypi/pico-bootrom-rp2350/tree/A2) and
[RP2350 datasheet](https://datasheets.raspberrypi.com/rp2350/rp2350-datasheet.pdf).
