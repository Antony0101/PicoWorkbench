# Validation

## Pico 2 Phase 4 completed — 2026-12-14

The clean full suite passed **951 tests**, with 18 optional skips. This adds
21 ADC cases, 16 watchdog/POWMAN cases and a Runner dashboard acceptance case.
The final ADC/system run passed 37 cases; target-session checks passed 61 cases
after an older ADC-unavailable expectation was updated to verify acceptance.

Coverage includes all five A-profile ADC inputs, the eight-entry FIFO, round
robin, fractional pacing, clock gating, IRQ35 and replay. Watchdog tests cover
feeding, tick control, timer/force reset, retained scratch/SRAM, normal SDK
reboot and cold reset. POWMAN tests cover passwords, 64-bit rollover, IRQ45 and
alarm programming without disturbing the running counter. The unmodified C
dashboard has independent Pico 2 OLED, UART plot, bus, replay and Runner checks.
The SDK ADC example runs on both Pico and Pico 2.

Normal and ASan/UBSan native contracts passed. Dedicated native oracles exercised
FIFO ordering, round robin, POWMAN IRQ45, watchdog timer/force reset, SDK GS/CRT
restart and peripheral-only watchdog reset twice with different budgets
(`detect_leaks=0`). The offline source-to-wheel and fresh installed-wheel SDK
ADC/system/watchdog examples passed, along with dashboard/replay, existing
PWM/SPI/I²C/math/UART, RP2040, private-backend isolation and GUI checks.

The accepted functional subset and remaining power/boot limits are described in
[Phase 4](rp2350-phase4.md). Exact source, binary and test identities are in the
[validation record](benchmarks/rp2350-phase4-linux.json).

## Pico 2 PWM, third Phase 4 delivery — 2026-12-14

The clean full suite passed **913 tests**, with 18 optional skips, including
34 new PWM cases and a new GUI frequency/duty case. Coverage includes all
twelve slices, slice-11 IRQ8/9, reset/aliases, buffering, phase-correct endpoints,
fractional division, GPIO mapping/pads/overrides and budget-independent sleeping
waveforms. All 47 focused PWM/GUI checks passed. A separate 150 MHz waveform
check also passed with small and large run budgets.

Normal and ASan/UBSan native contracts passed. Native PWM oracles exercised
waveforms, slice-11 interrupts through both outputs and reset twice with
different budgets (`detect_leaks=0`). Offline source-to-wheel and installed SDK
PWM/IRQ/snapshot checks passed alongside SPI, I²C, math, UART, RP2040 and GUI
checks. The first full attempt stalled in an existing GUI test; that case
passed alone and the clean full rerun completed. Accepted limits are in
[PWM support](rp2350-phase4-pwm.md); exact identities/results are in
[the validation record](benchmarks/rp2350-phase4-pwm-linux.json).

## Pico 2 SPI master, second Phase 4 delivery — 2026-12-14

The clean full suite passed **878 tests**, with 18 optional skips. Twenty-one
SPI cases cover both controllers, IRQ31/32, FIFO order, overrun/drop/clear,
reset, pause/reply tokens, pin roles and unsupported modes. Pinned SDK tests
exercise all four Motorola modes and read/write/full-duplex APIs through
internal and external loopback, with deterministic results across budgets.
Normal and ASan/UBSan native contracts and SPI oracles passed. Offline source/
wheel and installed-package SPI/I²C/math/UART/Pico/GUI checks also passed.
Scope and identities are in [SPI support](rp2350-phase4-spi.md) and
[the evidence](benchmarks/rp2350-phase4-spi-linux.json).

## Pico 2 I²C, first Phase 4 delivery — 2026-12-14

Ten new acceptance cases cover both I²C controllers, IRQ36/37, ACK/NACK,
non-destructive peeks, reset, pending-request protection, SDK sensor transfers,
budget determinism and OLED pad routing. All 38 final I²C/target-project checks
passed. ASan/UBSan native oracles also exercised both controllers with ACK/NACK,
IRQ and reset; the installed wheel built and ran the SDK sensor example.
The full suite passed **857 tests**, with 18 optional skips. The accepted subset
and example are in [Pico 2 I²C](rp2350-phase4-i2c.md).

## Pico 2 SDK coprocessors and ordinary defaults — 2026-12-14

The full suite, including Phase 0 feasibility probes, passed **847 tests** with
18 optional skips. The SDK acceptance uses upstream GPIO/VFP/DCP settings and
unmodified pinned Raspberry Pi blink, serial and DCP examples. Numeric oracles
cover canned arithmetic, conversion boundaries, signed zero, NaNs/infinities and
denormal flushing; interrupt, IT/permission, RCP assertion and reset checks also
pass. Normal and ASan/UBSan C contracts execute SDK UART and interrupted DCP
math twice with reset and different budgets (`detect_leaks=0`). The exact scope,
packaging checks and remaining hardware gates are in the
[profile guide](rp2350-phase3.md) and
[follow-up evidence](benchmarks/rp2350-phase3-coproc-linux.json).

## Pico 2 configured SDK shortcut — 2026-12-14

The application suite excluding unchanged Phase 0 feasibility probes passed
**764 tests**, with 18 optional skips, in disjoint batches. SDK acceptance covers
standalone/imported builds, data/BSS and stack setup, clocks/locks, RAM vectors,
blink/UART/timer callbacks, FP and compiler double math, profile/provenance
rejection, source mutation and GUI save/reopen/reconstruction. Normal and
ASan/UBSan native contracts passed with a real Pico 2 SDK image; an offline
source/wheel build and installed-wheel SDK CLI/GUI checks passed. Scope, the
serial GUI timing rerun, and remaining gates are recorded in the
[SDK profile guide](rp2350-phase3.md) and
[evidence](benchmarks/rp2350-phase3-linux.json).

## RP2350 Arm direct-load preview — 2026-12-13

All 810 collected checks were covered in disjoint batches: **787 passed and
23 optional checks skipped**. The new preview includes 48 M33 CPU, 22 hardware,
eight public preview/CLI and five private-backend tests, alongside RP2040 and
desktop regressions. The final native extension, normal and ASan/UBSan CMake
contracts, offline source/wheel builds, and wheel Pico/Pico 2 CLI/GUI checks
passed. Scope, skip categories, artifact identities and unsupported behavior
are recorded in the [Pico 2 preview guide](rp2350-phase2.md) and
[evidence](benchmarks/rp2350-phase2-linux.json). The earlier sections below are
historical results for their respective revisions.

## Contextual help — 2026-12-10

The Linux/offscreen suite passed **456 tests**, with 47 optional-prerequisite
skips and four ROM-dependent runtime tests excluded because the checkout lacks
the B2 ROM. The styled desktop validation also passed at **1366×768**, including
keyboard source search, component editing/undo, wire cancellation, accessibility
names and font preferences. The minimum main-window size remained below the
requested laptop size.

Help checks cover the four workspace topics, component-specific explanations,
memory and execution controls, SDK/assistance setup, all runtime panels,
detached-panel F1 handling and return of keyboard focus after closing help.
Opening help sends no simulator commands, applies no settings and does not pause
a running program. Text-entry checks cover Go to, component labels, and the
shared device-path form: Enter on a question mark opens help without submitting
the form; normal Enter/OK, Escape/Cancel and invalid-input behavior remain intact.

## Four workspace views — 2026-12-06

The Linux/offscreen suite passed **430 tests**, with 47 optional-prerequisite
skips and four ROM-dependent runtime tests excluded because this checkout lacks
the B2 ROM. The excluded tests are the MicroPython floating dashboard and the
three MicroPython file-management checks in `test_runtime_gui.py`. This run does
not establish MicroPython runtime acceptance.

`test_workspace_views.py` verifies the four menu-row switches and keyboard
shortcuts, separate view contents, read-only Runner wiring and positions,
interactive runtime buttons, instruction stepping, preserved source/execution
state, and migration of saved Debug layouts to Runner. Existing editor, project,
panel detach/dock and preference checks also pass with the new panel destinations.

The styled `tools/validate_desktop.py` check passed at **1366×768** offscreen,
including view changes without simulation resets, keyboard source search,
component editing/undo, keyboard context menus, accessible widget names,
wire-preview cancellation and font preference restoration. Current Circuit,
Code and Runner screenshots are included in the desktop/editor guides.

## Official SDK projects — 2026-11-24

The Phase 4 delivery passes **464 tests with no skips** with SDK-project and
language-server acceptance enabled. Nine unchanged stock examples pass eleven
startup combinations, with reset, different execution budgets and recorded replay.
Separate multi-source, SPI and dashboard fixtures, native/sanitizer checks,
installed-wheel CLI/GUI and Linux/WSLg laptop/scaling checks also pass. Exact
identities, commands, limitations and remaining external checks are in the
[Phase 4 evidence](../plan/phase-4/evidence.md) and
[machine-readable summary](benchmarks/phase4-sdk-linux.json).

## Automated checks

Run `.venv/bin/python -m pytest -q`. The suite covers native instructions/flags,
ELF validation, alias semantics, GPIO nets, trace overflow, timer/interrupt/sleep
behavior, nested exceptions and process stacks, UART inspection, Python device
request ordering, I2C/SPI interactions, PWM, ADC, PIO, DMA, two-core synchronization, project persistence, replay,
firmware compilation/cancellation, and offscreen GUI interaction/shutdown.
Playback checks use a controlled host clock to verify speed changes, bounded
catch-up, pause/resume, and sub-instruction slow-motion intervals. They compare
firmware events against headless execution, check exact instruction limits across
batches and early breakpoint stops, and exercise clock reset/persistence in the GUI.

Firmware compiler tests skip if ARM GCC is absent. GUI tests skip if Qt is absent.
The fully prepared environment runs all checks.
The Phase 2 baseline passed 346 tests. Phase 2 adds thirteen
document/desktop/trace checks to the 333-test Phase 1 baseline.
Context-menu checks exercise viewport right clicks, component placement/editing,
selection-aware deletion, connecting/disconnecting ports, mutation guards while
running, clipboard output, standard editor actions, and trace display controls.
Phase 2 checks also cover staged circuit application, undo, safe save/close,
failed replacement, GUI-thread acknowledgements, source breakpoints, runtime flash
preservation, exact trace measurements and preference recovery. Desktop evidence
and remaining usability/accessibility gates are recorded in
[Phase 2 status](../plan/phase-2/implementation-status.md).
The new checks execute bundled SDK 2.2.0 blink/UART through crt0 and runtime init,
validate physical load addresses and RAM vector installation, compare reset and
batch-size traces, and exercise reset, PLL/mux readiness, SIO division and bounded
ROM memory helpers. A local SDK compiler check builds edited UART source through
the same CMake profile used by the editor. See [startup evidence](sdk-startup.md).
The SDK increment preserves ABI version 1 and exports 22 public functions, with
no private helpers exported. The native C contract also loads a synthetic SDK
ELF and inspects its ROM ABI header. An installed Linux wheel runs both SDK
demos and the CLI, and includes verified asset hashes, the SDK CMake profile and
third-party notices. Offscreen GUI checks additionally build, load and execute
edited SDK UART source through F7.
ROM/UF2 add two public loaders, for 24 exported functions and no exported private
helpers. New tests execute real ROM/boot2, reject malformed UF2/CRC, verify serial
flash persistence, and exercise RTC calendar/alarm behavior. MicroPython tests
run arithmetic/math, GPIO/sleep, ADC, RTC, files, raw uploads/errors, deterministic
replay, CLI/export and GUI execution/interruption. Its exact build dependencies
and asset hashes are recorded in [the profile](micropython.md).

### Detachable panels — 2026-11-21

`RP2040_TEST_LANGUAGE_SERVERS=1 .venv/bin/pytest -q` passed **411 tests** in
188.39 seconds. The 17 panel checks cover all fifteen tools, repeated detach/dock,
tab order, empty groups, workspace changes, source/undo preservation, session and
modal shortcut routing, keyboard context menus, preference restoration, invalid
settings, simulated monitor removal, and cancelled/accepted session shutdown.
Real firmware checks build C through floating-editor F7, verify F9 breakpoints
and edits during compilation, and run C/MicroPython temperature dashboards with
floating serial, plot, bus, GPIO and CPU views. MicroPython file upload/open keeps
the editor window and uploaded-program identity intact. Real clangd and Pyright
checks exercise completion, hover, header/stub previews, diagnostics and editor
document/client identity across redocking. `make native` also passed its C engine
contract (1/1).

The styled desktop was checked on **WSLg/Wayland at 1366×768**, switching all
workspaces with floating editor, plot and memory windows at 11, 16 and 24-point
editor text. Redocking and the source/output layout passed at the same sizes.
Offscreen checks also passed with 125% and 150% Qt scaling. The
[desktop guide](desktop.md#separate-panel-windows) includes a WSLg editor capture.
Only one physical display was available: real multi-monitor placement remains
an open external check; removed/secondary monitor recovery has automated geometry
coverage. Physical Pico comparisons and the earlier participant/screen-reader
accessibility checks remain open.

After native source changes, rebuild the extension before running Python checks:

```sh
.venv/bin/python setup.py build_ext --inplace
.venv/bin/python -m pytest -q
```

`make native` separately builds a shared library and a C contract executable.
`engine_test path/to/image.elf` additionally exercises a firmware image through
the C interface, servicing bus requests with a deterministic dummy responder.
Python device-model tests provide the detailed sensor/loopback assertions.

The native module extraction was checked against all 74 existing tests and the
C contract. Before/after captures of blink, workbench, buses, and interrupts
fixtures matched byte for byte, including copied snapshots, timestamped events,
and sampled SRAM after queued GPIO/UART/ADC inputs. The public header was
unchanged, and dynamic-symbol inspection confirmed the same 18 exported C API
functions with no exported private helpers.

PIO adds an independent copied-state API query while retaining ABI version 1
and the original snapshot layout. Its tests cover all instruction families,
FIFO joins/overflow/stalls, automatic transfers, forced execution, divider/delay
waveforms, side-set during WAIT, and all four PIO interrupt lines waking WFI.
The bundled PIO demo executes only 27 CPU instructions over 1.1 virtual seconds,
with GPIO25 high/low widths of 250 ms. See [PIO validation](pio.md#verification).

DMA adds `sim_dma_snapshot` without changing ABI version 1 or the original
snapshot structure. DMA tests check all twelve channels and widths, aliases/reloads,
rings, chaining/control blocks, bus errors, executable SRAM replacement, both IRQ
wake paths, all sixteen PIO DREQs, ADC, and fractional timers. The integrated
`dma_pio` fixture emits six pulses with 250 ms high/low widths, handles a DMA
completion interrupt, and replays the same events after reset. It uses 128 CPU
instructions over 3.1 virtual seconds. See [DMA verification](dma.md#inspection-and-verification).

The two-core increment adds `sim_cores_snapshot` while retaining ABI version 1
and the original snapshot layout. Dynamic-symbol inspection confirms 21 public
functions and no private module exports. Tests cover CPU bank isolation, FIFO
interrupts/capacity/error flags, contended spinlocks, core-1 reset/relaunch,
SEV/WFE, private SysTick/VTOR/PRIMASK/PSP/SVC, both GPIO interrupt banks,
core-1 device requests and DMA setup, breakpoints and aggregate instruction
budgets. Different execution batch sizes produce identical state and traces.
The bundled two-core demo performs four timer-driven SRAM/FIFO exchanges in
1.1 virtual seconds using 1,129 aggregate CPU instructions. Its GUI test inspects
both banks, steps one instruction and resets core 1 to its launch wait state.
See [two-core verification](multicore.md#api-and-verification).

## Address and undefined-behavior sanitizers

```sh
.venv/bin/python -m cmake -S . -B build/sanitize \
    -DPython3_EXECUTABLE="$PWD/.venv/bin/python" \
    -DSIM_SANITIZE=ON -DCMAKE_BUILD_TYPE=Debug
.venv/bin/python -m cmake --build build/sanitize
.venv/bin/python -m cmake --build build/sanitize --target test
build/sanitize/engine_test build/workbench.elf
build/sanitize/engine_test build/pio_blink.elf
build/sanitize/engine_test build/dma_pio.elf
build/sanitize/engine_test build/multicore.elf
```

When running under `ptrace`, LeakSanitizer cannot inspect the process. In that
environment only, prefix the test commands with `ASAN_OPTIONS=detect_leaks=0`.
AddressSanitizer and UndefinedBehaviorSanitizer remain enabled. Leak detection is
not validated by those runs.

All 286 native/runtime tests also pass against the sanitized shared library
through CFFI's ABI mode. On this Ubuntu x86-64 workspace, that check can be reproduced after
building `build/sanitize`:

```sh
ASAN_OPTIONS=detect_leaks=0 LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libasan.so.8 \
    .venv/bin/python - <<'PY'
import os
from pathlib import Path
from cffi import FFI
import rp2040_sim.engine as engine
import pytest

# The parent has loaded ASan; compiler subprocesses use their normal libraries.
os.environ.pop("LD_PRELOAD", None)
ffi = FFI()
header = Path("engine/include/rp2040_sim.h").read_text()
ffi.cdef(header.split("/* CFFI BEGIN */")[1].split("/* CFFI END */")[0])
engine.ffi = ffi
engine.lib = ffi.dlopen(str(Path("build/sanitize/librp2040_sim.so").resolve()))
raise SystemExit(pytest.main([
    "tests/test_engine.py", "tests/test_interrupts.py", "tests/test_multicore.py",
    "tests/test_pio.py", "tests/test_dma.py", "tests/test_devices.py",
    "tests/test_pwm_adc.py", "tests/test_sdk.py", "tests/test_boot.py",
    "tests/test_rtc.py", "tests/test_micropython.py", "-q",
]))
PY
```

## Demos and display validation

```sh
.venv/bin/python tools/prepare_demo.py
.venv/bin/rp2040-sim run --project examples/workbench.json --duration-ms 1000
.venv/bin/rp2040-sim run --project examples/pio_blink.json --duration-ms 1100
.venv/bin/rp2040-sim run --project examples/dma_pio.json --duration-ms 3100
.venv/bin/rp2040-sim run --project examples/multicore.json --duration-ms 1100
.venv/bin/rp2040-sim run --project examples/sdk_blink.json --duration-ms 1100
.venv/bin/rp2040-sim run --project examples/sdk_uart.json --duration-ms 10
.venv/bin/rp2040-sim run --project examples/rom_flash.json --duration-ms 200
.venv/bin/rp2040-sim run --project examples/micropython.json \
    --script firmware/micropython/blink.py --duration-ms 2000
QT_QPA_PLATFORM=offscreen .venv/bin/rp2040-sim gui \
    --project examples/workbench.json --screenshot build/workbench.png
```

The workbench emits sensor ID/temperature, manual ADC readings, and SPI echoes;
holding the button changes GPIO25's blink period. GPIO0 runs PWM at 1 kHz and 25%
duty with the default 1 MHz instruction clock. The I/O inspector shows configured
PWM frequency/duty. Zoom the analyzer to resolve PWM edges.

The two-core increment also rebuilds the wheel and source distribution. An
isolated wheel install runs `examples/multicore.json` through 1.1 simulated
seconds and prints four FIFO reply counts. Package checks include the native
multicore source, Cores inspector and bundled firmware assets.

## Physical and timing limits

The automated suite does not replace an Arm conformance suite or physical Pico
measurements. Real hardware comparisons, accurate bus contention and full-rate
execution at 133 MHz remain unverified. ROM execution is validated against the
official B2 image and named firmware, not measured silicon behavior.

`tools/benchmark.py --gui --output build/benchmark.json` measures busy Thumb
throughput, the active workbench, MicroPython startup, peak process RSS and traced
GUI pause latency. On the Linux WSL2 x86-64/Python 3.12.3 reference environment:

- Busy loop: 1,000,000 instructions in 0.716 s, approximately 1.40 M instructions/s.
- Workbench: 1 virtual second in 0.803 s, 2,159 events and no trace loss.
- MicroPython startup/idle: 1 virtual second in 0.336 s, 393,487 instructions.
- Traced MicroPython `Pin.toggle()` loop: five pause acknowledgements of
  40.8, 21.5, 28.0, 20.1 and 92.2 ms; the 100 ms reference target passed this run.
- Peak RSS for the combined benchmark process, including Qt: 108.9 MiB.

These host-specific samples are not a universal latency guarantee. The broader
GUI regression checks retain a loose 500 ms CI ceiling. Physical Pico and other
OS validation remain open because neither is available in this workspace.


## RP2350 Phases 5 and 6

Target model 10 delivers PIO0–2, sixteen DMA channels/four IRQ outputs and both
M33 cores for the documented privileged Arm Secure direct/SDK C profiles.
The [PIO/DMA contract](rp2350-phase5.md) and [two-core contract](rp2350-phase6.md)
state the functional timing and unsupported mode/protection/boot boundaries.

The complete 1,065-case collection was covered across regression batches and
targeted reruns: **1,047 verified cases, 18 optional skips**. The broad core batch
had one GUI wait timeout; after yielding Python time in the test wait helper,
all 13 GUI tests passed. The MicroPython panel case and remaining panel/target
view batches also passed. Timeouts and functional assertions were retained.
The final two external SPI/I²C DMA requests during WFI were added after the broad
collection; all 142 M33 CPU, PIO/DMA and multicore oracles passed on the final
native build. This records complete case coverage, rather than one monolithic
process result.

Normal and ASan/UBSan C contracts passed, including both SDK PIO2/DMA13/15 and
two-core firmware under each build. A fresh offline source-to-wheel build passed
installed-package SDK builds, snapshots, reset, portable project saving, two-core
recording/replay, stock-Unicorn global-load isolation, RP2040 smoke, CLI and
four-view GUI run/pause/reset/shutdown checks outside the checkout. Native source
and fixture hashes in the source archive match the final checkout.

The [Phase 5/6 validation record](benchmarks/rp2350-phase56-linux.json) retains
raw batch results, resolved GUI node, final focused results, compiler/backend
identity, source and package hashes, and scope limits. No physical Pico 2 or
leak-sanitizer result is claimed. Phase 7 protection/authentic ROM boot and Phase
8 Pico 2 MicroPython remain open.


## RP2350 Phase 7 Secure MPU first step

Model 11 adds the eight-region Secure MPU and MemManage recovery on both Arm
cores. This completes the first Phase 7 step; unprivileged execution, SAU and
security transitions, peripheral access control, and authentic ROM/UF2 boot
remain open. See the [MPU contract and examples](rp2350-phase7-mpu.md).

The selected regression batches passed **706 tests**: 307 MPU/CPU/multicore/
PIO-DMA/target/GUI/backend checks, 185 RP2040 CPU/IRQ/peripheral checks, and 214
SDK/coprocessor/peripheral/project checks. The 50 MPU-specific compiler-built
oracles are included in the 307 count. No complete-suite result is claimed.

Normal and ASan/UBSan native contracts and direct/SDK recovery/reset firmware
oracles passed. A fresh offline source-to-wheel build passed installed-package
MPU builds, fault recovery, reset, portable saves, expected CLI breakpoint exit,
stock-Unicorn isolation, RP2040 smoke and four-view GUI inspection/step/reset/
shutdown checks outside the checkout. Archived source hashes match the final
native/Python/fixture sources.

One host Python 3.14 process crashed during import/pending-call startup before
its selected firmware build ran. The recorded stack showed no simulator frame;
isolated ROM-shortcut and watchdog tests, the subsequent regression batches and
native/sanitizer/package checks passed. No reproduced simulator cause was
established. No core was extracted or system settings changed.

Exact outputs, hashes, scope and limitations are retained in the
[Secure MPU validation record](benchmarks/rp2350-phase7-mpu-linux.json).

## RP2350 Phase 7 Secure unprivileged Thread mode

Model 12 adds Secure user-mode execution on both Arm cores, privileged SVC
services, user MPU/coprocessor permissions and precise PPB BusFault recovery.
The Runner exposes effective Thread/Handler privilege and per-core fault state.
See the [user-mode contract and examples](rp2350-phase7-unprivileged.md).
SAU/Secure–Non-secure transitions, ACCESSCTRL, authentic ROM/UF2 boot and
Phase 8 MicroPython remain open.

The selected regression batches passed **761 tests**: 362 CPU/MPU/multicore/
PIO-DMA/target/GUI/private-backend checks, 185 RP2040 CPU/IRQ/peripheral checks,
and 214 SDK/coprocessor/peripheral/project checks. The 51 new user-mode oracles
and 50 earlier MPU oracles are included in 362. No complete-suite result is
claimed. Nested handler promotion, both Thread stacks, masked SVC, forced user
LDRT/STRT, destination unstack permissions and per-core privilege/fault isolation
have compiler-built checks.

Normal and ASan/UBSan native contracts passed, together with direct/SDK
user-mode/SVC/MPU recovery and reset oracles using two instruction budgets under
both native builds. Leak detection was disabled for sanitizer runs. A fresh
offline source-to-wheel build passed installed-package direct/SDK builds,
recovery, fault snapshots, reset, portable saves, expected CLI breakpoint exit,
stock-Unicorn isolation, RP2040 smoke and four-view GUI inspection/step/reset/
shutdown checks outside the checkout. Archived native/Python/fixture source
hashes match the final checkout. No physical Pico 2 result is claimed.

Exact counts, output hashes, backend identity, source/package hashes and scope
are retained in the [Secure user-mode validation record](benchmarks/rp2350-phase7-unprivileged-linux.json).

## RP2350 Phase 7 protection and authentic A2 ROM boot

Model 13 completes the documented [Phase 7 profile](rp2350-phase7.md): SAU/IDAU,
banked protection/state, integer security gateways/calls, ACCESSCTRL, separate
SIO banks, GPIO filtering and ordinary Arm Secure flash boot through the pinned
real A2 ROM. Cross-domain FP, authenticated boot/provisioning, flash programming,
USB/BOOTSEL and authentic core-1 ROM startup remain explicit exclusions.

The full offscreen regression run reported 1,237 passes, 25 skips and one test
that lacked its SDK path. Rechecking all four startup GUI tests with the pinned
SDK configured passed, resolving that failure and running one previously skipped
SDK test. This gives **1,239 distinct passing checks and 24 optional skips**, with
no unresolved failure. The 88 focused security/access/image/real-ROM cases are
included in these counts. An additional GUI oracle verifies Non-secure mode and
both stack banks in the inspector.

Normal and ASan/UBSan native contracts passed. Separate native oracles ran the
gateway/SecureFault program and the real-ROM SDK SVC/MPU example using instruction
budgets 1 and 4,096, checked expected UART/state and rejected a changed ROM without
replacing the active program. Leak detection was disabled. Source/wheel checks
verify private backend packaging, ROM exclusion, installed builds, reset, portable
saving, CLI output and the four-view GUI outside the checkout.

The inherited desktop Qt platform could not initialize inside the sandbox;
offscreen/Fusion resolved that test-launch abort. RP2040 ROM tests used the
already available, hash-verified local B2 resource. No physical hardware, complete
silicon-errata, cryptographic assurance or leak-sanitizer result is claimed.
Exact logs, hashes, scope and artifact identities are in the
[Phase 7 validation record](benchmarks/rp2350-phase7-linux.json).

## RP2350 Phase 8 Pico 2 UART MicroPython

Model 14 adds the separate [Pico 2 Arm UART profile](rp2350-phase8.md), functional
QMI/NOR erase/program and persistent LittleFS, precise M33 IT-block stopping,
target-aware project assets, editor/REPL/files integration and provenance.
The exact pinned MicroPython UF2 boots through the authentic local A2 ROM.

The broad regression run produced 1,255 passes, 25 optional skips and four
failures. Three worker cases exposed missing guards for REPL operations on
unbuilt C projects and a flash baseline on an unloaded target. These are fixed.
The fourth test lacked its pinned SDK path. All 65 target/startup cases passed
with SDK 2.2.0 explicitly configured, including one previously skipped case.
Three additional menu/flash-protection/QMI-peek checks passed, giving **1,263
distinct passing checks and 24 optional skips**, with no unresolved failure.
Focused GUI tests rerun Python upload/interrupt and file-worker behavior after
the guard fix.

Runtime tests cover arithmetic/math, large raw upload and tracebacks,
GPIO/sleep/ADC, heap bounds and clocks, leap-day RTC rollover, binary/Unicode
files, reset/export/reload and exact replay with different instruction budgets.
Desktop file operations and edits during transfers pass on both boards.
Pico 2 guest file helpers take longer than legacy M0 execution; their GUI
acceptance waits allow that work to finish while individual helper timeouts
remain bounded.

Native CMake/CFFI and ASan/UBSan engine checks pass, including exact Pico 2
MicroPython write/reset/export/reload and the prior SAU/SecureFault/A2 SDK
oracles. Leak detection is disabled. Source/wheel checks use the private backend
and separate runtime assets outside the checkout, with official ROMs supplied
through explicit environment paths. Installed CLI checks cover both targets,
replay, cross-target rejection, C building and 4 MiB flash export. Installed Qt
offscreen/Fusion checks cover all four views, target information, upload,
interrupt, reset and device file listing.

Exact logs, source/binary/toolchain provenance, scope and distribution hashes are
in the [Phase 8 validation record](benchmarks/rp2350-phase8-linux.json). General
Python modules, USB, Python threads, networking, PSRAM, RISC-V, physical-board
comparison, cycle accuracy and cryptographic assurance are not inferred from
these results.
