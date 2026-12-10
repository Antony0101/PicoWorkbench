# RP2350 Arm Phase 0: backend feasibility

Status: implemented and validated on Linux, 2026-12-10. The feasibility study
selects **Unicorn 2.1.4 with a bounded M33 extension and a simulator-owned system
controller**. The application does not yet offer RP2350 execution. Phase 1 target
plumbing can proceed; the production M33 adapter remains a Phase 2 prerequisite.

The combined probe records **29 passing checks, eight explicit integration gaps
and zero failed checks**. The [recorded evidence](benchmarks/rp2350-phase0-linux.json)
identifies the tools, host harness, fixtures, backend patch and measured results.
The complete generated report also retains instruction inventories and build
paths under `build/rp2350-phase0/`.

## Reproduce the study

Use the development environment with Unicorn 2.1.4 and pyelftools installed,
Arm GNU GCC **16.2.0** with its M33 Newlib/C++ multilibs and binutils, CMake,
Ninja, and a host C compiler. The recorded run used Python 3.14.8 and host
GCC 16.2.1. The [profile](../tools/rp2350_probe/profile.json) pins the compiler,
SDK, source archives, silicon revision, security contract and reference documents.
The strict compiler pin makes a changed toolchain an explicit baseline update.

Provide a clean [Pico SDK 2.2.0 source tree](https://github.com/raspberrypi/pico-sdk/tree/2.2.0)
and the [Unicorn 2.1.4 source archive](https://codeload.github.com/unicorn-engine/unicorn/tar.gz/refs/tags/2.1.4).
Their expected archive SHA256 values are:

| Input | SHA256 |
| --- | --- |
| Pico SDK 2.2.0 | `dbd8db79015aced4ef35cbaa88051b0d451775010d20202e1c7d2bee69c25b35` |
| Unicorn 2.1.4 | `ea8863f095a0136388694e5a6063afd9bb7650e30243dd6251af59c5ce5601f4` |

```sh
.venv/bin/python tools/probe_rp2350.py \
  --sdk-path /path/to/pico-sdk-2.2.0 \
  --backend-source-archive /path/to/unicorn-2.1.4.tar.gz
```

The runner downloads nothing. SDK discovery also checks `PICO_SDK_PATH`, the
repository's `.tools` directory and the managed SDK location. It verifies the SDK
core source trees and 19 audit inputs before compiling. Backend extraction occurs
only after the archive hash matches. The prototype is built in a private source
copy; it never patches the supplied tree or replaces an installed library.

The report defaults to `build/rp2350-phase0/report.json`. Each stage runs in a
separate process with logs and a timeout. A crash, timeout, missing prerequisite,
missing required check or incorrect oracle prevents completion. Stale result
files cannot be reused. `--stage cpu` and other partial runs are useful during
development, but return an incomplete study. Exit code zero means the full
feasibility study passed, including the extension prototype; it does not mean
an RP2350 program can run in the desktop.

```sh
PICO_SDK_PATH=/path/to/pico-sdk-2.2.0 \
RP2350_PROBE_BACKEND_ARCHIVE=/path/to/unicorn-2.1.4.tar.gz \
  .venv/bin/python -m pytest -q tests/test_rp2350_probe_*.py
```

Optional integration tests skip absent source/tool prerequisites. Use the full
runner when checking the Phase 0 gate; it cannot pass with those stages absent.

## What was proved

| Stage | Passing checks | Evidence and limits |
| --- | ---: | --- |
| CPU | 7 | Compiler-built Thumb-2, divide, DSP, C arithmetic, single-precision FP, masks, MSP/PSP selection, two alternating contexts and stack-limit trap detection |
| Synthetic exceptions | 12 | Same-Secure MSP/PSP frames, alignment, nested interrupts, mask selection, BX/POP/POP.W/LDR.W return forms and eager FP frame restoration |
| SDK startup audit | 5 | Pinned sources, three real SDK builds, compiler profile, decoded startup inventory and bounded custom instruction dispatch |
| Backend extension | 5 | Secure reset state, guest-visible banked limits, CPACR-controlled FP execution, hidden-state context isolation and invalid API rejection |

The CPU fixtures use the real cross compiler and independent expected results.
A deliberately corrupted C function fails its result oracle. All 32 FP registers,
FPSCR, masks and stack selection survive alternating contexts. Guest MRS/MSR
checks show that hidden banked state survives too; these diagnostic instructions
are not used as a production host control interface.

The exception harness owns arbitration, stacking and unstacking. It executes
compiled handlers through Unicorn, intercepting supported exception-return forms
at their instruction boundaries. Its basic and eager FP frames are checked
against the pinned Arm guide. Corrupt frames and unsupported security returns
are rejected. This demonstrates a usable host/backend boundary rather than
native Unicorn NVIC or complete Arm exception semantics.

## Backend findings and selected extension

The source audit and runtime tests identified these important limits in stock
Unicorn 2.1.4:

- Public register IDs omit banked stack limits and important M-profile FP/system
  controls. A mapped CPACR/FPCCR memory cell has no automatic CPU effect.
- The legacy `C1_C0_2` register accesses the A-profile CP15 CPACR field, not
  `v7m.cpacr`. The FP access helper also returns "enabled" unconditionally.
- Native NVIC callbacks and fault delivery do not supply the complete controller
  required here. Stack-limit crossing yields a backend exception; architectural
  STKOF status, escalation and handler delivery still need a host implementation.
- MCLASS initialization forces the internal model to M33. A requested M0 model
  therefore cannot serve as an independent M0 instruction-availability oracle.
  Preserve existing RP2040 behavior and audit this before a production backend
  migration; the prototype does not change that selection behavior.

The isolated prototype adds a versioned, validated, stopped-M33 state API using
named backend fields. It exposes banked MSPLIM/PSPLIM, CPACR, FPCCR/FPCAR/FPDSCR
and fault-status storage, with a read-only security-state query. It restores the
M-profile CPACR permission check and rebuilds translation flags/flushes translated
blocks after host state writes. The caller never guesses offsets into an opaque
context. The extension header and source fragments live under
[`tools/rp2350_probe/backend/`](../tools/rp2350_probe/backend/).

Tests show actual FP instructions trap with CPACR disabled, produce `3.0` with
access enabled, and trap again at the same translated address after disabling.
Host-written limits are visible to independent Secure and Non-secure-bank MRS
instructions. Fifteen hidden field values survive alternating saved contexts.
Ten invalid API cases, including writes during execution and security-state
mutation, fail without changing state/output.

This is a raw state-access prototype. Production PPB register masks, read-only
bits, write-one-to-clear behavior and fault semantics belong to the M33 system
controller. The prototype does not make Non-secure execution or lazy FP safe.

## State ownership decision

| State or operation | Owner and boundary |
| --- | --- |
| Instructions, general/FP registers, execution flags and special registers used by instructions | Unicorn; public register API plus the pinned extension for hidden state |
| NVIC pending/enabled/active state, priorities, SysTick, interrupt selection | Simulator, per core; no competing native NVIC controller |
| Exception frames, entry/return, nesting and fault escalation | Simulator; inspect/mutate backend state only at stopped instruction boundaries |
| PPB register behavior and architectural control updates | Simulator decodes MMIO and applies architectural rules; mirror backend-used fields through the extension |
| CPU context switching | Saved backend contexts plus explicit per-core simulator state; shared SRAM/peripherals remain outside CPU contexts |
| CP0 GPIO, CP4 double-precision/DCP and CP7 redundancy operations | Simulator dispatch with an explicit supported instruction set and real modeled effects |
| Security transitions and protection-dependent execution | Reject until implemented and tested; no host setter silently changes the security flag |

The initial contract is **RP2350A A4, Arm Secure, privileged Thread/Handler,
same-domain returns**. No Non-secure transition is accepted. Banked-state access
tests establish storage/control feasibility, not a security-isolation claim.
The reference pins are RP2350 Datasheet RP-008373-DS-4, Release 9, build
`f6dffdf503a8`, and Arm guide `100235_0100_05_en`, issue 05. ROM execution and
ROM-binary identity are deferred to the ROM milestone.

## SDK startup findings

All three SDK ELFs use `PICO_BOARD=pico2`, `PICO_PLATFORM=rp2350-arm-s`, M33,
Armv8-M FP/DSP, softfp and CMSE settings. The probe records compile commands,
tool/library/source/ELF hashes, disassembly and source references.

| Build | Custom coprocessors observed |
| --- | --- |
| Default flash | CP0 and CP4 |
| Default RAM/no-flash | CP0, CP4 and CP7 |
| RAM with GPIO MMIO and compiler double arithmetic | CP4 and CP7 |

Changing GPIO to MMIO does not eliminate independent startup requirements.
The inventory decodes instruction bytes, including `*2` forms that objdump may
label undefined. A small adapter proves field decoding and routing for bounded
GPIO/startup effects and rejects seven unsupported DCP forms. It does not
implement general DCP arithmetic, RCP security or complete coprocessor behavior.

Startup also depends on ROM state-reset services. The ordinary flash debugger
entry can route through ROM initialization; RAM startup still has custom
instructions and ROM dependencies. No SDK ELF or real ROM is claimed to execute
successfully by this study.

## Integration gates still required

Phase 2 must turn the prototype boundary into a tested production adapter, with
correct exception/fault state and defined FP stacking behavior. Unsupported lazy
FP, security and exception configurations must be rejected. Phase 3 must supply
the required SDK coprocessor and ROM-service semantics. Protection/transitions
and real ROM execution retain their later gates in the
[implementation plan](../plan/rp2350-arm.md).

Maintaining the selected backend requires pinning the source and extension,
building it in distribution/CI, testing host state access and permission changes,
and running RP2040 regressions on each backend update. The tested extension is
small enough to keep this boundary practical. A different backend is not needed
for the first single-domain preview on the current evidence.

The eight recorded gaps stay visible because the unmodified backend and a
synthetic controller do not establish a complete RP2350 machine. They are
assigned to explicit later gates rather than converted into successful
compatibility results.
