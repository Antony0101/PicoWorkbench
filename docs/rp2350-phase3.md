# Pico 2 SDK shortcut and coprocessors

Pico 2 can build and run a defined Pico SDK 2.2.0 C profile on Arm Secure core 0.
Both single-file builds and imported CMake projects use the same profile,
`rp2350-sdk-coproc-v2` (target model 8 after Phase 4). The simulator runs SDK crt0 and runtime initialization,
then the application's `main()`. This is a startup shortcut with bounded ROM
services; it does not execute an RP2350 ROM or initialize QMI/XIP by booting it.

## Run it

Install a complete ARM GCC/Newlib/C++ toolchain and the pinned Pico SDK 2.2.0.
Use **Help → Pico SDK setup…** to choose the SDK and tools. A clean SDK core is
required: C, headers, assembly, CMake and root initialization files are checked
against the pinned archive. Optional third-party submodules are not required.

Open **File → Examples → Pico 2 SDK blink** or **Pico 2 SDK UART**, press
**F7 / Build + Load**, then **F5 / Run**. Blink toggles GP25 every 250 virtual
milliseconds using SDK `sleep_ms()`. UART prints `Pico SDK UART ready` and sleeps.
Run, pause, step, reset, breakpoints, registers, memory and source mapping use
the same Runner controls as the direct C preview. ROM startup is disabled for
this board; changing startup does not convert direct C into SDK `main()` source.

From the repository root:

```sh
export PICO_SDK_PATH=/path/to/pico-sdk-2.2.0
.venv/bin/rp2040-sim build firmware/sdk/sdk_uart.c --board pico2 --startup sdk -o build/pico2/uart.elf
.venv/bin/rp2040-sim run build/pico2/uart.elf --board pico2 --startup sdk --duration-ms 100
```

For an existing CMake project, select Pico 2 as the circuit board, then use
**File → Open Pico SDK project…**, Configure, select the executable and source,
and press F7. The CLI accepts the same board:

```sh
.venv/bin/rp2040-sim build-project /path/to/application --board pico2 --list-targets
.venv/bin/rp2040-sim build-project /path/to/application --board pico2 --target blink -o build/pico2/blink.elf
```

## Exact configuration

| Setting | Accepted profile |
| --- | --- |
| SDK / board / platform | 2.2.0 / `pico2` / `rp2350-arm-s` |
| Processor / ABI | Cortex-M33, Armv8-M Mainline FP/DSP, Thumb, softfp, CMSE |
| Startup / memory | Flash ELF; vectors at `0x10000000`, 4 MiB flash and 520 KiB SRAM |
| Entry | Vector reset handler, bypassing `_entry_point`'s real-ROM debugger re-entry |
| GPIO | Upstream `PICO_USE_GPIO_COPROCESSOR=1` default; CP0 accesses the same state as SIO MMIO |
| XIP | Upstream `PICO_EMBED_XIP_SETUP=0` default; no boot2/QMI setup runs |
| Stack guard | Upstream default off; explicit `PICO_USE_STACK_GUARDS=1` uses real MSPLIM instructions |
| Math | Upstream `pico_float_pico` / `pico_double_pico` defaults; VFP single precision and CP4 DCP helpers |
| Stdio | USB disabled; standalone UART enabled, imported projects can select UART stdio |
| Build type | Standalone RelWithDebInfo; imported Debug or RelWithDebInfo |
| Timing | Deterministic functional CPU clock; immediate clock readiness, 12 MHz reference TICKS; UART byte events |

The CMake hook validates imported executable targets and disables USB stdio.
It injects no GPIO, XIP, stack-guard or compiler-math overrides.
Conflicting float/double target properties, board/platform, CPU/ABI flags and
managed macro definitions are rejected. Cache keys and manifests include the
board, model, startup and profile. Multilib probes use the selected M33 flags
for both Newlib and C++ libraries; SDK setup and clangd use that same target.

The native loader preserves flash load addresses so SDK crt0 performs `.data`
copying and `.bss` clearing itself. It subsequently installs the SDK's RAM
vector table, clocks, TICKS, resets, optional stack guard and software locks. ACTLR's
EXTEXCLALL configuration is accepted for this single-core profile: actual SRAM
exclusive instructions use the backend's local monitor. This is not a claim
about inter-core exclusive access.

The synthetic RP2350 ROM lookup uses its halfword pointer at `0x16` and Secure
lookup flag. `SR` (`bootrom_state_reset`) is accepted for global/current core flags;
Phase 4 adds a bounded `GS(SYS_INFO_BOOT_INFO)` shortcut for watchdog reset
diagnostics, returning configured normal-flash entry metadata in five SRAM words.
`SR` resets the modeled ROM service/boot-lock state without clearing application
SRAM. Boot locks implement read-to-claim/write-to-release and
side-effect-free peeks. No flash, OTP, permission-transition or authentication
service is provided. CP10 alone enables FP,
matching the SDK and RP2350's ignored CP11 field.

## Coprocessor behavior

CP0 supports the documented low-bank mask, indexed, single-bit and paired GPIO
output/OE/input forms. Writes use the same mux, pad isolation, output-enable,
net resolution and event/IRQ paths as SIO MMIO. Paired reads return zero for the
unmodeled high bank; nonzero high-bank writes and single-pin indices outside
0–29 stop explicitly. Reserved instruction forms stop with a diagnostic.

CP4 executes the SDK canned add, subtract, multiply, divide, square root,
comparison and 32-bit conversion sequences, including their CPU-side integer
arithmetic. Normalization, nearest-even rounding and input/output denormal
flushing use integer operations independent of host floating-point settings.
Signed zero, infinities and quiet NaNs are covered by numeric oracles. Normal
and peek reads maintain the engaged state, and the SDK's six-word save/restore
sequence survives an interrupt during an unfinished calculation. The default
SDK `fma` path is exercised too.

The public datasheet describes some DCP internals only in outline. Intermediate
exponents/status save-word layout and reciprocal/reciprocal-square-root seeds
are model-defined; the seeds use accurate integer approximations instead of
the undocumented silicon lookup tables. These are functional canned-operation
results, not bit-identical intermediate-state or exhaustive math-library
conformance claims. NaN payload preservation is not modeled.

Secure CP7 supports one-time salts for both core slots, status/flags, canary
generation/checks, boolean and integer assertions, sequence-count checking and
the documented deterministic PRNG. An integrity failure latches and enters
core 0's NMI handler without setting UsageFault state. A subsequent RCP access
after that fault, or explicit RCP panic, stops with a reset-required stall
diagnostic. Core 1 execution/cross-core NMI delivery remain Phase 6. The shortcut
does not supply true random boot salts: callers initialize them explicitly.
PRNG state advances for delayed instructions, but random instruction stalls
are omitted from functional timing. This is not a fault-injection or secure-
boot assurance model.

CPACR permissions apply to CP0/4/7. Disabled access raises NOCP UsageFault or
its HardFault escalation. MRC-to-APSR transfers preserve unrelated flags.
Conditional instructions, including custom coprocessors, are evaluated at
individual `IT` boundaries; skipped instructions have no effects, and exception
entry/return preserves the interrupted IT state. CP5 and Non-secure execution
remain outside the supported domain.

## Work protection and limits

Pico 2 SDK ELFs require a matching verified `.manifest.json` alongside the
binary. Manifests bind its hash, target/model/profile, compiler, SDK and inputs.
Bare/stock SDK ELFs without that profile are rejected before replacing the
running program. Rebuild them through the supported builder. These checks
provide artifact consistency; they are not cryptographic firmware attestation.

The standalone builder snapshots source before copying it, checks hashes and
file-change stamps after compilation, and publishes ELF/manifest together with
rollback. Failed, stale or cancelled builds preserve the previous artifacts
and running session. Imported builds retain their dependency/watch and stale
result checks. **Ctrl+S** saves the source, ELF, manifest and project together.
Reopening a moved folder can run its compiled image; unavailable or changed
original inputs make source provenance stale and require rebuilding for a
fresh source association. Replay and circuit/clock reconstruction retain the
original validated SDK image/profile.

This closes the Phase 3 gate for the selected C workloads with ordinary SDK
GPIO and math settings. Earlier `rp2350-sdk-mmio-v1` / model-3 through model-7 artifacts and
recordings require a rebuild or new recording; they are rejected before
replacing the session. Real ROM boot, RAM/no-flash entry, UF2/PICOBIN boot validation,
QMI/flash programming, core 1, security transitions, lazy FP, USB, MicroPython
and the later PIO/DMA peripherals remain outside this profile.
I²C, SPI and PWM support are described in the [I²C milestone](rp2350-phase4-i2c.md),
[SPI milestone](rp2350-phase4-spi.md) and [PWM milestone](rp2350-phase4-pwm.md).
ADC, watchdog and POWMAN support complete [Phase 4](rp2350-phase4.md).
UART DREQ enable storage is accepted because SDK `uart_init()` sets it during
polled stdio; no DMA engine or transfer is implemented.

## Validation

Compiler-built tests exercise SDK data/BSS, RAM vectors, optional stack guards,
software locks, blink/reset/budget determinism, UART and repeating timer callbacks
with single-precision FP context and default DCP math. They cover imported
projects, contradictory settings, rejected ROM/coprocessor/lazy-FP operations,
folder relocation, replay, source changes restored during compilation, and
GUI build/run/pause/save/reopen. Pinned, unmodified upstream `blink`,
`hello_serial` and `hello_dcp` sources run with no GPIO/math/XIP/guard overrides.
The DCP example has independent dot-product, filter recurrence and FFT oracles.
The compiler-built instruction suite additionally checks thousands of numeric
cases, conversions, permission/IT faults, RCP checks and reset determinism.

The complete suite passed **847 tests**, with 18 optional skips, including the
Phase 0 feasibility probes. A final 17-test SDK rerun also passed after adding
the explicit `pico_double_default` alias. Normal and ASan/UBSan C contracts run
SDK UART and interrupted DCP math twice with reset and different budgets. An
offline source-to-wheel build and installed-wheel CLI/math/GUI checks passed.

The earlier configured-profile application tests passed **764 checks** with
18 optional skips across disjoint batches; the 45 unchanged Phase 0 feasibility
probes were not rerun. One MicroPython floating-panel timing check timed out
under parallel build load and passed when rerun serially. No test timeout was
relaxed. Normal and ASan/UBSan C API contracts also ran the compiled Pico 2 SDK
UART image twice with reset and different budgets. LeakSanitizer was disabled
because of the environment's ptrace limitation.

An offline source-to-wheel build passed. The extracted wheel built/ran Pico 2
SDK UART through the public CLI, reset/repeated its execution, retained Pico
blink, remained isolated after globally loading stock Unicorn, and opened the
saved SDK project in the offscreen GUI. Exact identities and batch coverage are
in the [initial milestone evidence](benchmarks/rp2350-phase3-linux.json).
The coprocessor/default-settings validation is recorded separately in
[the follow-up evidence](benchmarks/rp2350-phase3-coproc-linux.json).
