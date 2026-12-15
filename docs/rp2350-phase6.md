# Pico 2 Phase 6: both Arm cores

Both Cortex-M33 cores execute in the RP2350A Arm Secure direct/SDK C profile.
Open `examples/pico2-sdk-multicore.json`, press **F7** to build/load and **F5**
to run. With SDK 2.2.0, core 0 sends work every 250 ms. Core 1 increments shared
SRAM under spinlock 31, toggles GP25, and returns eight replies through FIFO
IRQ25. A doorbell announces readiness on IRQ26. UART prints counts 1–8 and the
example stops at a breakpoint. Runner's Cores inspector exposes both CPUs,
FPU/stack-limit state, FIFOs, lock owners and pending doorbells.

The direct C port of the original two-core demo is
`examples/pico2-multicore.json`; it needs ARM GCC and no SDK. Its source shows the
RP2350 timer, pad, GPIO, FIFO, doorbell and launch registers explicitly.

## Launch and synchronization

The pinned SDK's Arm launch command consists of six echoed words:
`0, 0, 1, VTOR, SP, Thumb-entry`. A direct-load service models this ROM interface;
it does not execute an embedded ROM. VTOR must be 512-byte aligned in mapped
flash/SRAM, SP word aligned inside SRAM, and entry an executable Thumb address.
SDK `multicore_launch_core1`, custom stacks and its per-core wrapper initialization
use this same audited path.

SIO CPUID reports the executing core. Each incoming FIFO has eight words and
sticky overflow/underflow errors. FIFO IRQ25 is local to each core; both cores
use the same IRQ number. All 32 spinlocks arbitrate access to shared state.
Eight doorbells per core use OUT_SET/CLR (`+0x180/184`) for the other core and
IN_SET/CLR (`+0x188/18c`) for the current core, asserting local IRQ26. SEV sets
both event flags; WFE consumes its own event. WFI wakes for a local enabled
pending interrupt, subject to the existing exception-dispatch mask semantics.

PSM at `0x40018000` resets/releases PROC1 through FRCE_OFF bit 24, including
atomic aliases. Release drains core 1's incoming FIFO and returns the ROM-style
zero readiness notification. Reset clears core 1's CPU, FPU and interrupt state;
shared SRAM, peripherals, locks and doorbells remain shared. Software must handle
held locks and stale messages. Cold chip reset clears synchronization state;
watchdog ELF restart resets both cores and returns core 1 to boot wait. A direct
core-1 entry that returns is parked until reset/relaunch.

## CPU ownership and timing

A shared backend memory map supplies coherent SRAM/peripherals, with saved
backend contexts and separate M33 controllers for each core. General registers,
MSP/PSP, CONTROL, masks, stack limits, FPU registers/status, CPACR/coprocessor
state, exceptions, SysTick and all 52 NVIC slots are local. Peripheral interrupts
are presented to both NVICs; GPIO interrupt enables/forces and FIFO/doorbell
sources route independently. PROC0/PROC1 TICKS generators independently supply
SysTick's external reference.

The deterministic scheduler alternates one retired instruction per runnable
core, preserving its next-core choice across run budgets. A sleeping/held core
is skipped. Global time and peripherals advance at the configured instruction
clock; both launched SysTicks advance with elapsed chip time. This is serialized
functional timing, with no claim of parallel-cycle accuracy or hardware bus
arbitration. Exclusive reservations are preserved per context and invalidated
by overlapping writes from the other core or DMA, including ABA writes.

Breakpoints stop the chip and record the triggering core. Step executes the next
runnable core's instruction. Selecting an inspector row only changes inspection.
Root CPU snapshots and banked memory peeks retain the core-0 view; indexed core
snapshots expose either CPU without consuming FIFO words or claiming locks.
The additive, size-checked `sim_multicore_snapshot_v2` supplies shared metadata;
ABI-1 remains RP2040-only.

The single privileged Secure-domain/eager-FP contract remains. Non-secure
execution, protection transitions, lazy FP and derived exception-stacking
limit recovery are still rejected. General power sequencing, authentic ROM boot,
UF2/QMI/OTP and MicroPython are later phases. RISC-V is excluded. SDK startup
may program its unused RISC-V tick generator; no RISC-V CPU executes.

## Verification

Direct firmware and the SDK example exercise work/replies, both CPUIDs, IRQ25/26,
spinlocks 0/31, reset/relaunch, independent SysTick/GPIO routing, FPU/stack-limit
and mask isolation, exclusive reservations, invalid launches and core-1 debugging.
Different run budgets produce identical output, state and traces. Combined
regression, native sanitizer and installed-package evidence is in
[the validation record](benchmarks/rp2350-phase56-linux.json).

Target model is **10**; SDK profile remains `rp2350-sdk-coproc-v2`. Rebuild older
Pico 2 firmware/manifests and start new recordings. RP2040 identities are unchanged.
