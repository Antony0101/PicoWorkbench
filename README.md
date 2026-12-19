# RP2040 Lab

Run C firmware or MicroPython on a simulated RP2040, connect virtual peripherals,
and inspect the chip while your program runs. RP2040 Lab provides a desktop GUI
and a command-line interface, with a C simulation engine and a Python/PySide6 UI.

![RP2040 Lab circuit workspace](docs/images/desktop.png)

**Status:** experimental, with tested firmware examples. Linux x86-64 and WSLg
are the validated platforms. The simulator uses approximate, deterministic
timing; it is not cycle accurate and does not run every Pico application.
See the [compatibility matrix](docs/compatibility.md) before choosing a workload.

## What you can do

- Run, pause and step real ARM firmware; inspect registers, memory and breakpoints.
- Wire LEDs, buttons, sensors, an SSD1306 OLED and a SPI loopback device.
- Attach [SPI SD cards](docs/sd-card.md) on Pico and Pico 2, manage FAT16/FAT32 files or work directly with 512-byte sectors.
- Inspect GPIO traces, plot serial values and examine I²C/SPI exchanges.
- Edit one C or MicroPython source file, with optional local code assistance.
- Configure existing Pico SDK CMake projects, select targets and build multi-file C firmware.
- Use the MicroPython UART REPL and manage files in simulated flash.
- Open editor, output and inspector panels in separate windows sharing one chip.
- Save circuit projects, export flash and replay recorded inputs from the CLI.
- Build and run experimental two-core Pico 2 Arm C projects with GPIO, UART, timers, I²C, SPI, PWM, ADC, PIO and DMA.

Pico 2 supports Arm Secure direct-load C and a configured SDK 2.2.0 startup
shortcut. Open **File → Examples → Pico 2 SDK blink** or **Pico 2 SDK UART**,
set up the SDK/toolchain, press **F7** to build, then **F5** to run. The
[Pico 2 SDK profile](docs/rp2350-phase3.md) uses upstream GPIO and VFP/DCP math defaults.
The [Phase 4 guide](docs/rp2350-phase4.md) adds ADC/dashboard examples, watchdog
ELF restart and POWMAN timekeeping. [PIO/DMA](docs/rp2350-phase5.md) and
[both Arm cores](docs/rp2350-phase6.md) have their own SDK examples.
The [Secure MPU step](docs/rp2350-phase7-mpu.md) adds per-core protection and
MemManage recovery with direct/SDK examples. [Secure user mode and SVC](docs/rp2350-phase7-unprivileged.md)
add Thread privilege, user MPU permissions and PPB BusFault recovery.
[Phase 7](docs/rp2350-phase7.md) adds SAU, Secure/Non-secure calls, ACCESSCTRL,
validated Arm Secure UF2 and ordinary flash boot through the real A2 ROM.
[Phase 8](docs/rp2350-phase8.md) adds a separate Pico 2 Arm MicroPython UART
profile with script upload/interrupt, ADC/RTC and persistent flash files. Prepare
the A2 ROM, then choose **File → Examples → New Pico 2 MicroPython project** or open
`examples/pico2-micropython.json`. USB and Python threads are disabled in this
profile. The [direct C preview](docs/rp2350-phase2.md) needs ARM GCC only.

PIO, DMA and two-core examples are included. Core-0 B2 ROM boot is supported
following a separate ROM preparation step. USB/BOOTSEL transfers, an analog circuit
solver and general Arduino/CircuitPython compatibility are not implemented.

## Quick start on Linux

To add this checkout to your shell and desktop launcher after installing its
virtual environment, run:

```sh
python3 tools/install_desktop.py
picoworkbench                 # Open the default workspace
picoworkbench .               # Open the current project folder
picoworkbench /path/to/project
picoworkbench /path/to/circuit.json
```

The installer adds `~/.local/bin/picoworkbench`, a PicoWorkbench application-menu
entry, an icon and a desktop-folder shortcut. It uses this checkout's `.venv`
without activating it and can be rerun after moving the checkout. No system
installation or shell configuration edit is needed when `~/.local/bin` is on PATH.
Use `--no-desktop` to omit the desktop-folder copy, or `--python /path/to/python`
to choose another environment with the app and GUI dependencies installed.

A folder containing `circuit.json` opens that project. A folder without it opens
a new starter project rooted there; Ctrl+S saves its files there. Existing files
are preserved by choosing unused starter filenames. A missing location reports
an error. With no location, startup remains unchanged. These arguments also work
with `rp2040-sim` and `rp2040-sim gui`; existing build/run subcommands still work.

You need **Python 3.10+**, a C compiler, matching Python development headers,
CMake, Ninja and a working Linux desktop display. Python 3.12 on Linux x86-64 is the tested setup.
No physical Pico, ARM compiler or Pico SDK is needed to run the bundled C demos.

On Ubuntu/Debian, install the build prerequisites:

```sh
sudo apt update
sudo apt install build-essential python3-dev python3-venv cmake ninja-build
```

Clone this repository or extract its source archive, then run these commands
from the repository's root directory:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e '.[gui]'
.venv/bin/rp2040-sim gui
```

Installation downloads Python dependencies and compiles the native engine with
a private, pinned Unicorn source build. For offline builds, set
`PICOWORKBENCH_UNICORN_ARCHIVE` to the verified source archive; see
[backend build instructions](docs/backend.md#dependencies-and-distribution).
For minimal Linux/WSL installations, see the
[installation and display guide](docs/getting-started.md) for Qt runtime packages
and troubleshooting. Native Windows and macOS builds are not validated.

## Edit with another editor

Edit saved C or MicroPython source in your preferred editor. PicoWorkbench
detects external saves and automatically reloads a clean buffer. Conflicting
unsaved edits show a notice and remain in the editor. Use **File → Reload source
from disk** (**Ctrl+Shift+R**) for manual reload, then **F7** to build or upload.
Automatic reload can be disabled in File. See [source and loaded program](docs/desktop.md#source-and-loaded-program)
for conflict handling and the distinction between host and device files.

## Try your first circuit

1. Launch the GUI and press **F5 / Run**. The bundled LED example starts blinking.
2. Choose **Layout → Circuit monitoring**. Hold the circuit button to make the LED blink faster and release it to slow down.
3. Scroll down to **Logic analyzer** to inspect GPIO25.
4. Press **F6 / Pause**, then choose **Circuit** before editing. Right-click to add components
   or click two ports to wire them; use **Apply circuit + Reset** to apply wiring.
5. Save all project files with **Ctrl+S**. Choose a folder for the circuit,
   source, firmware and linker files; later saves update the same folder.
   Export modified runtime flash separately.

The **Circuit**, **Code**, **Runner** and **Info** switches sit beside the menus.
In Runner, choose **Step mode** to reset and pause before the first instruction.
Press **F10** or **Step / F5** for one machine instruction at a time. **Reset**
starts again from the beginning; switching to **Normal mode** lets **Run / F5**
continue from the current position. C builds remain paused at instruction zero.
Circuit contains the designer and component details; Code contains the editor;
Runner contains a read-only live circuit, execution controls and inspectors;
Info contains project details and build logs. **Ctrl+Alt+1–4** switches views.
**Ctrl+J** opens or toggles Runner output. Use **↗** or **View → Panels** to open a tool in another window;
close that window to dock it back. **View → Reset layout** restores the defaults.

### Build a debugging dashboard

Open **Runner → Layout → Multicore** for two register banks, two assembly
views, both stacks and shared SRAM. For just GPIO or DMA, start with
**Layout → Empty** and click **Add widget**. A single widget fills the page.
Use **⋮ → Duplicate** on a memory viewer to watch another address. **F10**
refreshes all inspectors together. Drag the dotted handle to reorder widgets
and the bottom-right grip to resize. **View → Appearance** adjusts font sizes.

![PicoWorkbench Runner stepping through a C program](docs/images/runner.png)

See [Runner layouts and live source tracking](docs/desktop.md#runner-dashboards)
for saved layouts, assembly, C and optional MicroPython tracing.

To check a calculation, open **File → Examples → Verify an array and GPIO25 · Pico 2 C**
from a source checkout. Build with **F7**, run in Normal mode with **F5**, then press
**Check now** at the breakpoint in **Runner → Layout → Verification**. All five checks
should pass. Add a Verification widget to any layout to [compare memory, GPIO and
registers with your own expected data](docs/verification.md).

To try removable storage in the source checkout, open **File → Examples → SD Card (SPI) → Raw sectors · Pico 2 C**.
Press **F7** to build with ARM GCC, then **F5** to run. In **Runner → Layout → SD storage**,
open **Raw sectors** and go to sector `100`. The [SD card guide](docs/sd-card.md)
also covers formatting, adding files, importing images and mounting the card from MicroPython.

Click **?** beside a form or tool for an explanation, examples and useful details.
Focus a control and press **F1** for its help; the question mark beside the view
switches explains the current workspace.

To edit and rebuild C, [install the ARM toolchain](docs/getting-started.md#build-your-own-c-code).
**F7** builds and loads the source; **F5** runs it. The Startup selector chooses
Direct load, ROM boot or the SDK shortcut. These modes require different source
entry points; the [boot guide](docs/boot.md) explains which to choose.

For MicroPython, first [prepare the B2 ROM](docs/boot.md#prepare-the-rom-once),
then open **File → Examples → New MicroPython project** and press **F7 / Run Python**.
The bundled UART firmware is a specific tested profile; stock USB firmware is
not supported. See the [MicroPython guide](docs/micropython.md).

## Run without a GUI

For a headless-only installation, use `.venv/bin/python -m pip install -e .`
instead of the GUI installation command above. Run blink or a named example:

```sh
.venv/bin/rp2040-sim run --duration-ms 1000
.venv/bin/rp2040-sim run --project examples/workbench.json --duration-ms 1000
```

UART output goes to stdout; the execution summary goes to stderr. Durations use
simulated time. See [examples and CLI workflows](docs/examples.md) for trace
export, replay, custom firmware and the OLED dashboards.

## Documentation

Start with the [documentation index](docs/README.md), or choose a guide:

| I want to… | Read |
| --- | --- |
| Install or fix a display/build error | [Getting started](docs/getting-started.md) |
| Learn the GUI, shortcuts and separate windows | [Desktop workflow](docs/desktop.md) |
| Edit code and set up clangd/Pyright | [Code editor](docs/editor.md) |
| Install/remove the SDK or build an existing Pico project | [Pico SDK projects](docs/sdk-projects.md) |
| Try firmware examples or automate a run | [Examples and CLI](docs/examples.md) |
| Use the OLED, plots, buses or Pico files | [Runtime tools](docs/runtime-tools.md) |
| Format an SD card, browse files or read raw sectors | [SPI SD cards](docs/sd-card.md) |
| Understand supported hardware and limits | [Compatibility](docs/compatibility.md) |
| Understand the implementation | [Engine and backend](docs/backend.md) |
| Contribute or run checks | [Contributing](CONTRIBUTING.md) |

Development plans and historical milestone evidence live under [plan/](plan/README.md).
Current behavior is described in the user guides and compatibility matrix.

## License

Original RP2040 Lab code and documentation are licensed under the
**GNU General Public License, version 2 or later** (`GPL-2.0-or-later`). See
[LICENSE](LICENSE) for the full terms. Third-party code and bundled firmware
retain their own licenses; see [third-party notices](THIRD_PARTY_NOTICES.md).
