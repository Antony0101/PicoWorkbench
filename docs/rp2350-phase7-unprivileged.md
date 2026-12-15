# Pico 2 Phase 7: Secure unprivileged Thread mode

Model **12** extends the [Secure MPU step](rp2350-phase7-mpu.md) with
unprivileged Thread execution on both Cortex-M33 cores. Secure handlers run
privileged; SVC and recoverable MPU/PPB faults connect the two privilege levels.
This is the second protection step. SAU, Secure/Non-secure transitions,
peripheral ACCESSCTRL and authentic ROM/UF2 boot remain Phase 7 work.

## Run the examples

Restart the GUI, open `examples/pico2-unprivileged.json` (ARM GCC only) or
`examples/pico2-sdk-unprivileged.json` (Pico SDK 2.2.0), press **F7** to build/load,
then **F5** to run. Rebuild older Pico 2 firmware/manifests and recordings for
model 12. SDK profile remains `rp2350-sdk-coproc-v2`; RP2040 identity is unchanged.

The example maps flash and ordinary SRAM for user access, reserving one aligned
32-byte SRAM block for privileged code. It then:

1. Sets `CONTROL.nPRIV` to enter unprivileged Thread mode.
2. Executes `SVC #0`. The privileged handler writes `55667788` to the block and
   returns to user mode.
3. Attempts a user store of `aabbccdd`. MemManage records CFSR `00000082`, MMFAR
   and the unchanged word. The handler skips this store and returns to user mode.
4. Executes `SVC #1`. That handler clears nPRIV, so Thread mode resumes privileged.
5. Lights GP25, reports success on UART and stops at a breakpoint.

The final word stays `55667788`; both user-mode observations have nPRIV set,
and the two service calls run in exception 11. The SDK report is
`User MPU: SVC=2 faults=1 CFSR=00000082 value=55667788`. The direct example prints
`Unprivileged MPU + SVC recovered`. SRAM outside the protected block remains
executable for SDK RAM functions. This example demonstrates permission behavior;
it is not a complete OS isolation policy.

## Privilege and exception contract

Thread mode starts privileged. Privileged code can set nPRIV and select MSP/PSP.
Unprivileged guest MRS reads of stack, stack-limit and mask registers return zero;
guest MSR/CPS attempts to change those privileged controls are ignored. An
unprivileged write cannot clear nPRIV. Native instruction execution supplies
these rules; the controller continues to own exception delivery and frames.

Exception entry uses the interrupted context's stack and MPU permissions before
switching to privileged Handler mode on MSP. SVC resumes at the following
instruction. MPU/PPB faults preserve the faulting PC for retry or explicit frame
adjustment. nPRIV is live Thread policy, so changes made by an SVC/fault handler
survive exception return, including nested handlers. The supported frame fixes
the destination stack and FP context. This step does not add arbitrary task/frame
replacement or derived stacking-fault recovery.

Exception unstacking checks destination privilege and MPU state, including a
return from HardFault/NMI MPU bypass. A forbidden derived stack access stops with
MSTKERR/MUNSTKERR, retaining the previous documented recovery limit. Eager FP,
stack limits, PRIMASK, BASEPRI and FAULTMASK retain their existing contract.

MPU AP encodings distinguish privileged RW/user denied (`00`), RW at both levels
(`01`), privileged RO/user denied (`10`) and RO at both levels (`11`). XN applies
at either level. PRIVDEFENA supplies no user background mapping. Native LDRT/STRT
instructions request user permissions even when the thread is privileged.
CPACR `01` permits privileged coprocessor use only; `11` also permits user use.
This applies to the modeled GPIO CP0, DCP CP4, RCP CP7 and FPU CP10/11 paths.

## PPB faults and inspection

Unprivileged access to the modeled privileged system registers on the Private
Peripheral Bus is blocked before device callbacks or CPU load/store writeback.
This applies with the MPU disabled as well as enabled. BusFault exception 5
reports CFSR.PRECISERR/BFARVALID (`00008200`), BFAR and the faulting PC. SHCSR bit
17 enables delivery, SHPR1 sets its priority, and disabled/masked delivery escalates
to HardFault with HFSR.FORCED. SHCSR includes BusFault active state; CFSR/HFSR are
write-one-to-clear. BFAR is readable/writable and resets per core.

The private backend enforces the PPB bus permission before a memory operation;
the simulator normalizes its data abort into BusFault. Raw stopped-state access
lets the controller/debugger see real stacks and masks while the guest's MRS
view is restricted. The patch is private, pinned and source-hashed with the
existing backend changes. RP2040's PPB behavior is unchanged.

Runner's Cores inspector shows Secure Thread/Handler mode, effective privilege,
user permission for each MPU region, and CFSR/HFSR/MMFAR/BFAR. Selecting the other
core changes the inspection only. `Engine.faults(core)` and
`CoreSnapshot.faults` use the additive size-checked `sim_fault_snapshot_v2` query;
RP2040 reports it unavailable. Existing native layouts are unchanged.

## Scope and validation

The accepted domain remains Secure. Non-secure instructions/banked transitions,
SAU, ACCESSCTRL and unsupported register modes still fail explicitly. This step
does not claim peripheral security isolation, arbitrary PPB debug support,
USERSETMPEND/ITM exceptions, complete BusFault coverage of every unmapped bus,
authentic ROM entry or authenticated boot. SDK ROM shortcut calls require
privileged execution; their buffer and side-effect contract remains bounded.
Debug reads and DMA remain separate bus masters.

Compiler-built oracles cover both stack choices, all MPU AP encodings, denied
PPB reads/writes and their side effects, restricted guest special registers,
masked SVC, coprocessor permissions, SysTick while user code runs, destination
unstack checks, forced user memory operations, per-core isolation/reset, direct
and SDK examples, and instruction-budget determinism. The
[validation record](benchmarks/rp2350-phase7-unprivileged-linux.json) records the
actual selected regression, native sanitizer and distribution checks. No physical
Pico 2, cycle-accuracy or leak-sanitizer result is claimed.

References: the pinned [RP2350 datasheet](https://datasheets.raspberrypi.com/rp2350/rp2350-datasheet.pdf)
and [Arm Cortex-M33 guide](https://documentation-service.arm.com/static/63e653688e13d11599a91c2a)
describe the privilege, PPB, MPU, SVC and fault registers. Backend state ownership
is documented in [the backend guide](backend.md).
