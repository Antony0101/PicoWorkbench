# Pico 2 Phase 7, first step: Secure MPU

The first Phase 7 step adds an eight-region Secure MPU on each Arm core and
MemManage fault delivery/recovery. It extends the existing privileged Arm Secure
C profile. The [next protection step](rp2350-phase7-unprivileged.md) now adds
Secure unprivileged Thread mode and SVC. SAU/Secure–Non-secure transitions,
ACCESSCTRL and authentic ROM/flash boot remain open.

## Run the examples

Restart the GUI after upgrading. Open `examples/pico2-mpu.json` for direct C
(ARM GCC only), or `examples/pico2-sdk-mpu.json` for SDK 2.2.0. Press **F7** to
build/load and **F5** to run.

The program protects one aligned 32-byte SRAM block as read-only and
execute-never, then attempts to write it. MemManage exception 4 records the
original word, CFSR, MMFAR and fault PC, disables the MPU, and returns to retry
the blocked store. The original word is `11223344`; after recovery it is
`aabbccdd`. GP25 lights on successful recovery, UART reports success, and the
program halts at a breakpoint with the MPU enabled again for inspection.
Select either core in Runner's **Cores** panel to inspect its MPU and fault state.

## Registers and enforcement

The MPU type is `0x800`: eight unified regions. Secure MPU registers are at
`0xe000ed90..0xe000edc4`: TYPE, CTRL, RNR, RBAR/RLAR, the three register alias
pairs, and MAIR0/1. RNR selects regions 0–7; aliases select the corresponding
region in the current group of four. RBAR/RLAR supply 32-byte aligned inclusive
bounds, access permissions, execute-never, shareability and attribute index.
Reserved RLAR bit 4 reads zero. Reserved CTRL/shareability combinations fail
explicitly.

The pinned Cortex-M33 backend enforces CPU load/store permissions before RAM or
MMIO side effects. Disabled regions, global disable, privileged default
background, read-only regions and PMSAv8 overlapping-region faults are tested.
Instruction checks also cover operations dispatched by the simulator, such as
IT, SEV and breakpoints; XN cannot be bypassed through those paths. A branch
whose destination fetch faults records the destination instruction PC. Whole
Thumb-2 fetches and host-emulated exception frames are permission checked.

Region/control changes and switches between cores invalidate translated
permissions. CPU/FPU, MPU arrays, attributes and fault registers stay local to
each core while SRAM and devices remain shared. PROC1 reset/relaunch clears
only its protection state. Cold reset and the watchdog ELF restart clear both
MPUs, including regions and fault status.

MAIR and shareability are stored and inspectable. Memory/cache ordering,
cache maintenance, electrical behavior and cycle timing are not modeled. Program
instruction addresses must still belong to the accepted ELF/SDK shortcut profile.

## Fault contract

SHCSR.MEMFAULTENA enables MemManage, and SHPR1 supplies its priority. Disabled
or masked delivery escalates to HardFault with HFSR.FORCED; faults that cannot
preempt HardFault/NMI or are blocked by FAULTMASK stop with a lockup diagnostic.
CFSR records IACCVIOL for denied fetches, or DACCVIOL/MMARVALID for data accesses;
MMFAR supplies the data fault address. Fault status supports write-one-to-clear.
SHCSR reports active exceptions. Handlers can adjust permissions and return to
retry the instruction.

HFNMIENA controls protection in NMI, HardFault and negative-priority execution.
The backend's missing NVIC priority integration is supplied by the controller:
the effective backend MPU is bypassed when required while the guest-visible
CTRL register retains its programmed value. FAULTMASK transitions restore the
correct permissions.

Derived MPU stacking/unstacking recovery is not implemented. Such accesses stop
before the emulated frame operation, with MSTKERR/MUNSTKERR and a specific
diagnostic. Existing stack-limit/lazy-FP/security restrictions remain.

Debugger peeks and DMA are separate bus masters and do not inherit CPU MPU
permissions. The SDK `GS` shortcut's CPU buffer write is checked; a denied
shortcut buffer is not modified before its handler runs. The ROM services remain
shortcuts, not authentic boot ROM execution. MPU support does not establish
peripheral security, Non-secure isolation, authenticated boot or OTP support.

## Interfaces and validation

`sim_mpu_snapshot_v2` is an additive, size-checked native query. `Engine.mpu(core)`
and each M33 core snapshot expose raw region registers, decoded bounds, attributes
and fault status. RP2040 reports this optional MPU query as unavailable; its
existing native layouts and execution path remain unchanged.

This first step used model **11**; the user-mode extension uses **12**. SDK
profile remains `rp2350-sdk-coproc-v2`. Rebuild older
Pico 2 firmware/manifests and create new recordings. RP2040 identities are stable.

Compiler-built tests cover all eight regions, aliases, 32-byte limits, live
permission changes, overlapping regions, XN, fault priorities/masks, MMIO side
effects, two-core isolation, resets, DMA/debugger separation and direct/SDK
recovery. The [validation record](benchmarks/rp2350-phase7-mpu-linux.json) records
exact regression, native sanitizer, private-backend and installed-package checks.
No physical Pico 2 comparison or leak-sanitizer result is claimed.
