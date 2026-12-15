# Pico 2 Phase 7: protection and A2 ROM boot

Model **13** adds SAU attribution, bounded Secure/Non-secure execution and
ACCESSCTRL enforcement to the earlier Secure MPU/user-mode profile. Ordinary,
unsigned Arm Secure flash images can now start at the real pinned A2 ROM reset
vector and reach their application. This remains a deterministic functional
simulator, without a secure-boot assurance claim.

## Run the examples

For the security example, open `examples/pico2-security.json`, press **F7** to
build with Arm GCC, then **F5** to run. Non-secure RAM code calls a Secure Gateway
to increment a Secure SRAM word. A subsequent forbidden overwrite delivers
SecureFault, the handler skips that store, GP25 lights, and UART reports
`SAU gateway + SecureFault recovered`. Inspect both security banks and SAU
regions in Runner's Cores tool. This direct-load example needs no ROM or SDK.

For real ROM boot, prepare the ROM locally:

```sh
.venv/bin/python tools/prepare_rp2350_bootrom.py
```

An existing official binary can be supplied with `--image path/to/bootrom-combined.bin`.
Open `examples/pico2-rom-unprivileged.json` and build with Pico SDK 2.2.0 / Arm
GCC using F7. F5 executes A2 reset, power/access initialization, flash setup,
PICOBIN scanning, application entry and SDK startup. The application then runs
its SVC/MPU example and prints
`User MPU: SVC=2 faults=1 CFSR=00000082 value=55667788`.

Select another local ROM with **File → Select boot ROM**, or set
`PICO2350_BOOTROM_PATH`. Pico / RP2040 continues using its separate B2 ROM and
`PICO_BOOTROM_PATH`. The simulator never downloads a ROM during load or run.

## ROM and image contract

The pinned resource is the official RP2350 **A2** combined ROM, 32,768 bytes,
SHA256 `196c503fbb17b2ad21a1f496574786af698f9376af9a5f79e5e75293c9e12191`.
The native and Python loaders independently verify this identity. ROM bytes
are local resources and are not included in source or wheel packages.

Execution begins at PC `0x88`, using the ROM's initial dummy SP `0xf0000000`.
The ROM establishes its BOOTRAM stack before ordinary stack use. The engine
does not replace this sequence with an application-entry jump. Reset repeats
the ROM path. The tested normal path uses blank, unprovisioned OTP, deterministic
TRNG samples, the RCP model, SHA256, QMI direct commands and flash XIP. BOOTRAM
has byte write lanes, atomic aliases, boot locks and sticky write-once registers.
Physical ROM ignores diagnostic writes without modifying its bytes.

Accepted containers are raw flash, Arm Secure UF2 family `0xe48bff59`, or an
ELF whose initialized physical load addresses form a valid flash image. PICOBIN
metadata must contain exactly one ordinary Arm Secure RP2350 IMAGE_DEF, valid
item sizes/end markers and a bounded block loop. Stack, Thumb entry, vector
alignment and flash bounds are checked before replacement. UF2 checks include
all block magics, flash-only flags, family, aligned 256-byte pages, consistent
numbering, completeness and conflicting duplicates. Matching duplicate blocks
and out-of-order blocks are accepted.

Standalone Non-secure and RISC-V UF2 families, partition tables, signatures,
encrypted/hashed images, load maps and unsupported metadata are rejected.
Non-secure code embedded in an accepted Secure application can execute after
that application establishes its SAU, stack and access policy. This does not
enable standalone Non-secure boot images.

SDK ROM builds use `rp2350-rom-a2-v1`; the existing SDK shortcut remains
`rp2350-sdk-coproc-v2`. Caches, manifests, folder saves and recordings include
board, compiler profile, model 13, startup and ROM identity. Rebuild old Pico 2
artifacts and recordings. A2 and B2 are never interchangeable.

## Protection and exception contract

Each M33 core has eight SAU regions, Secure and Non-secure MPU banks, separate
stacks/limits, CONTROL, masks, VTOR, CPACR and system-fault state. Unlisted SAU
memory is Secure; overlapping regions resolve Secure. RP2350's IDAU contributes
ROM attribution, fixed gateway space and exempt peripheral windows. Secure code
can inspect the Non-secure PPB at `0xe002e000`; Non-secure accesses to that alias
deliver BusFault.

SG, BXNS, BLXNS and function returns preserve the supported security/stack state.
NSC entry requires SG. SecureFault exposes SFSR/SFAR, enable/priority/mask handling
and HardFault escalation. Exception entry/return uses the interrupted domain's
stack, validates destination permissions and preserves the supported callee
save/integrity frame. NVIC ITNS routes external IRQs to their domain. SysTick,
PendSV, configurable faults, SVC and mask state are banked. AIRCR.PRIS and
BFHFNMINS implement the accepted domain priority/fault routing controls.

ACCESSCTRL checks the actual CPU core, privilege and bus security attribute
before device effects or instruction writeback. DMA and debugger have separate
master permissions. Bad passwords and forbidden user writes cause precise
BusFaults. Locking, configuration reset, FORCE_CORE_NS and restricted Non-secure
NSU writes are modeled. GPIO masks filter SIO/coprocessor reads and writes,
IO/pad access, mux eligibility, GPIO IRQ21/22 routing and inputs to Non-secure
accessible PIO. The A2 QFN-60 pad-mask remapping erratum E3 is modeled; use Secure
pad configuration or the documented hardware workaround.

The Non-secure SIO has separate mailboxes, spinlocks and doorbells. Its IRQs are
27/28; the Secure SIO uses 25/26. Secure code can use the `0xd0020000` alias to
access the Non-secure bank. A Non-secure access to that alias faults. The
existing core-1 launch handshake remains a simulator service; authentic core-1
ROM startup is not inferred from core-0 ROM acceptance.

`Engine.security(core)` and additive size-checked `sim_security_snapshot_v2`
report both banks, all SAU regions, NSACR, SecureFault state and ITNS without
switching the running guest's domain. Existing native struct layouts are kept.
Runner shows the active domain and both banks; reading inspectors has no FIFO
or spinlock side effects.

## Explicit limits

Secure-only eager floating-point execution remains supported. Non-secure FPU
sharing and domain transitions/interrupts with live Secure FP context stop with
an explicit diagnostic. Lazy FP, arbitrary exception-frame replacement and
derived stacking/unstacking fault recovery retain their earlier exclusions.

ROM boot covers the ordinary, single-image flash path on Pico 2. OTP provisioning,
authenticated/encrypted boot, USB/BOOTSEL, flash programming/erase, arbitrary ROM
APIs and cache-accurate behavior are excluded. QMI translations must remain
identity mappings; unsupported remapping is rejected. Cache maintenance is
immediate and the ROM's fixed scratch/cache window is functional memory.
TRNG output is reproducible test data. No entropy, timing, cryptographic isolation,
hardware certification or complete silicon-errata result is claimed. Pico 2
MicroPython and persistent filesystem writes belong to Phase 8.

## Evidence

Compiler-built tests cover gateway calls, both domain stacks, forbidden memory
and aliases, banked MPU/fault recovery, NSACR, Non-secure IRQ preemption, register
preservation, SIO banks, GPIO filtering, reset and independent core state.
Image/security rejection checks preserve the previous engine. Real-ROM tests
exercise raw/UF2 reset-to-application entry, rebuilt SDK execution, reset,
relocated project saving and replay identity across instruction budgets.
The [validation record](benchmarks/rp2350-phase7-linux.json) records the actual
regression, native, sanitizer and packaging results.

Primary references: [official A2 ROM release](https://github.com/raspberrypi/pico-bootrom-rp2350/releases/tag/A2),
[A2 source](https://github.com/raspberrypi/pico-bootrom-rp2350/tree/A2),
[RP2350 datasheet](https://datasheets.raspberrypi.com/rp2350/rp2350-datasheet.pdf),
[Pico SDK 2.2.0](https://github.com/raspberrypi/pico-sdk/tree/2.2.0) and
[Cortex-M33 guide](https://documentation-service.arm.com/static/63e653688e13d11599a91c2a).
