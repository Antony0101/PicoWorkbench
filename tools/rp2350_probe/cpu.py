"""Isolated raw-Unicorn Cortex-M33 capability probes (not an RP2350 engine).

Run this through the Phase 0 runner, which supplies process isolation. In
particular, a raw backend's fault path can abort its host process. The probe's
``gap`` results are measured missing integration, not successful hardware tests.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import subprocess

from elftools.elf.elffile import ELFFile
import unicorn
from unicorn import arm_const as arm


ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = ROOT / "firmware" / "rp2350_probe"
CODE = 0x10000000
RAM = 0x20000000
RETURN = CODE + 0xFFF0
SCS = 0xE000E000
CPACR = 0xE000ED88
FPCCR = 0xE000EF34
REGISTER_NAMES = ("R0", "R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10", "R11", "R12")
BANKED_NAMES = ("MSPLIM", "PSPLIM", "MSP_NS", "PSP_NS", "CONTROL_NS", "MSPLIM_NS", "PSPLIM_NS")


def _reg(name: str) -> int:
    return getattr(arm, "UC_ARM_REG_" + name)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build(build_dir: Path, cc: str) -> tuple[dict, dict, dict]:
    resolved_cc = shutil.which(cc)
    if not resolved_cc:
        raise RuntimeError(f"Cortex-M33 probe compiler not found: {cc}")
    build_dir.mkdir(parents=True, exist_ok=True)
    sources = [SOURCE_DIR / "cpu_instructions.S", SOURCE_DIR / "cpu_compiler.c"]
    image = build_dir / "cpu.elf"
    flags = ["-mcpu=cortex-m33", "-mthumb", "-mfpu=fpv5-sp-d16", "-mfloat-abi=softfp",
             "-O2", "-g", "-nostdlib", "-ffreestanding", "-fno-stack-protector",
             "-Wl,--entry=cpu_thumb", f"-Wl,-Ttext={CODE:#x}", "-Wl,--build-id=none"]
    command = [resolved_cc, *flags, *(str(path) for path in sources), "-o", str(image)]
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=60)
    with image.open("rb") as stream:
        elf = ELFFile(stream)
        segments = {int(segment["p_vaddr"]): segment.data() for segment in elf.iter_segments()
                    if segment["p_type"] == "PT_LOAD"}
        table = elf.get_section_by_name(".symtab")
        symbols = {symbol.name: int(symbol["st_value"]) & ~1 for symbol in table.iter_symbols()
                   if symbol.name.startswith("cpu_") and symbol["st_info"]["type"] == "STT_FUNC"}
    return segments, symbols, {
        "compiler": subprocess.check_output([resolved_cc, "--version"], text=True, timeout=10).splitlines()[0],
        "compiler_path": str(Path(resolved_cc).resolve()), "flags": flags,
        "sources_sha256": {str(path.relative_to(ROOT)): _digest(path) for path in sources},
        "elf_sha256": _digest(image), "elf": str(image),
    }


def _machine(segments: dict) -> unicorn.Uc:
    uc = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB | unicorn.UC_MODE_MCLASS)
    uc.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_M33)
    uc.mem_map(CODE, 0x10000)
    uc.mem_map(RAM, 0x10000)
    # Deliberately plain mapped RAM, not an architectural SCB implementation.
    # Reads/writes here cannot establish that CPACR/FPCCR control the backend.
    uc.mem_map(SCS, 0x2000)
    for address, data in segments.items():
        uc.mem_write(address, data)
    uc.reg_write(_reg("XPSR"), 1 << 24)
    uc.reg_write(_reg("MSP"), RAM + 0xF000)
    uc.reg_write(_reg("PSP"), RAM + 0xE000)
    return uc


def _call(uc: unicorn.Uc, symbols: dict, name: str) -> None:
    uc.reg_write(_reg("LR"), RETURN | 1)
    uc.emu_start(symbols[name] | 1, RETURN, timeout=100_000, count=256)
    if uc.reg_read(_reg("PC")) != RETURN:
        raise AssertionError(f"{name} did not reach its bounded return sentinel")


def _read(uc: unicorn.Uc, names: tuple[str, ...]) -> dict:
    return {name: uc.reg_read(_reg(name)) for name in names}


def _normal(checks: list, identifier: str, detail: str, operation) -> None:
    try:
        observed = operation()
        checks.append({"id": identifier, "status": "pass", "detail": detail, "observed": observed})
    except (unicorn.UcError, AssertionError) as error:
        checks.append({"id": identifier, "status": "fail", "detail": str(error)})


def _equals(observed: dict, expected: dict) -> dict:
    if observed != expected:
        raise AssertionError(f"Observed {observed!r}; expected {expected!r}")
    return observed


def run_cpu_probe(build_dir: Path, *, cc: str = "arm-none-eabi-gcc", objcopy: str | None = None) -> dict:
    """Build independent fixtures and measure instruction/state capabilities.

    ``objcopy`` is accepted for runner symmetry; ELF segments/symbols are read
    directly, so this module does not need that tool. Never run production
    firmware through this probe or treat its diagnostic MRS/MSR calls as a
    supported host register interface.
    """
    segments, symbols, provenance = _build(Path(build_dir), cc)
    checks: list[dict] = []

    def instructions():
        uc = _machine(segments)
        _call(uc, symbols, "cpu_thumb")
        return _equals(_read(uc, REGISTER_NAMES[:8]), {
            "R0": 0x12345678, "R1": 6, "R2": 3, "R3": 2,
            "R4": 2, "R5": 127, "R6": 9, "R7": 20,
        })
    _normal(checks, "cpu.thumb2_divide_dsp", "MOVW/MOVT, signed/unsigned divide, saturation and packed DSP.", instructions)

    def compiler_code():
        uc = _machine(segments)
        uc.reg_write(_reg("R0"), (-23) & 0xFFFFFFFF)
        uc.reg_write(_reg("R1"), 5)
        _call(uc, symbols, "cpu_compiler_arithmetic")
        return _equals(_read(uc, ("R0",)), {"R0": (-7) & 0xFFFFFFFF})
    _normal(checks, "cpu.compiler_arithmetic", "Compiler-emitted signed quotient/remainder agrees with independent C result.", compiler_code)

    def fp():
        uc = _machine(segments)
        _call(uc, symbols, "cpu_fpu")
        return _equals(_read(uc, ("R0", "R1", "S0", "S1", "S2", "S3")), {
            "R0": 0x40400000, "R1": 0x40000000, "S0": 0x3F800000,
            "S1": 0x40000000, "S2": 0x40400000, "S3": 0x40000000,
        })
    _normal(checks, "cpu.fpu_arithmetic", "Single-precision VMOV/VADD/VMUL and host-visible FP registers.", fp)

    def masks():
        uc = _machine(segments)
        for name, value in {"R0": 0x80, "R2": 0x40, "R4": 0xC0, "R6": 1, "R8": 1}.items():
            uc.reg_write(_reg(name), value)
        _call(uc, symbols, "cpu_masks")
        return _equals(_read(uc, ("R1", "R3", "R5", "R7", "R9", "BASEPRI", "PRIMASK", "FAULTMASK")), {
            "R1": 0x80, "R3": 0x40, "R5": 0x40, "R7": 1, "R9": 1,
            "BASEPRI": 0x40, "PRIMASK": 1, "FAULTMASK": 1,
        })
    _normal(checks, "cpu.mask_registers", "MSR/MRS plus host access for masks, including BASEPRI_MAX semantics.", masks)

    def stack_select():
        uc = _machine(segments)
        uc.reg_write(_reg("R0"), 2)
        _call(uc, symbols, "cpu_select_psp")
        return _equals(_read(uc, ("R1", "R2", "R3", "R4", "CONTROL")), {
            "R1": 2, "R2": RAM + 0xF000, "R3": RAM + 0xE000,
            "R4": RAM + 0xE000, "CONTROL": 2,
        })
    _normal(checks, "cpu.stack_selection", "Privileged CONTROL.SPSEL selects PSP without losing MSP.", stack_select)

    def context_isolation():
        uc = _machine(segments)
        states = []
        for index in range(2):
            offset = index * 0x100
            banked = [RAM + 0x1000 + offset, RAM + 0x2000 + offset,
                      RAM + 0xC000 + offset, RAM + 0xB000 + offset,
                      2 if index else 0, RAM + 0x3000 + offset, RAM + 0x4000 + offset]
            for name, value in zip(REGISTER_NAMES, banked):
                uc.reg_write(_reg(name), value)
            _call(uc, symbols, "cpu_write_banked")
            public = {f"S{register}": 0x3F800000 + index * 0x800000 + register * 0x1000
                      for register in range(32)}
            public.update({"FPSCR": 0x01000000 if index == 0 else 0x02000000,
                      "BASEPRI": 0x40 + index * 0x40,
                      "PRIMASK": index, "FAULTMASK": 1 - index,
                      "MSP": RAM + 0xF000 + offset, "PSP": RAM + 0xE000 + offset,
                      "CONTROL": index * 2, "R8": 0x12340000 + index})
            for name, value in public.items():
                uc.reg_write(_reg(name), value)
            states.append((uc.context_save(), public, dict(zip(BANKED_NAMES, banked))))
        observations = []
        for index in (0, 1, 0, 1):
            context, public, banked = states[index]
            uc.context_restore(context)
            _equals(_read(uc, tuple(public)), public)
            _call(uc, symbols, "cpu_read_banked")
            observed_banked = dict(zip(BANKED_NAMES, (uc.reg_read(_reg(name)) for name in REGISTER_NAMES[:7])))
            _equals(observed_banked, banked)
            observations.append({"context": index, "public": public, "guest_observed_banked": observed_banked})
        return {"alternations": observations, "banked_access": "diagnostic guest MRS/MSR only; not a production state API"}
    _normal(checks, "cpu.two_context_isolation", "Alternate two contexts twice, checking FP/masks/stacks/control and guest-observed banked limits.", context_isolation)

    missing = [name for name in (*BANKED_NAMES, "CPACR", "FPCCR") if not hasattr(arm, "UC_ARM_REG_" + name)]
    checks.append({"id": "cpu.extended_state_api", "status": "gap" if missing else "pass",
                   "detail": "Named public register access is missing; guest MRS/MSR success is diagnostic only. A supported state bridge is required.",
                   "observed": {"missing_named_registers": missing, "available": ["MSP", "PSP", "CONTROL", "BASEPRI", "FAULTMASK", "S0-S31", "FPSCR"]}})

    # Deliberately do not equate a mapped SCB cell with internal CPU controls.
    uc = _machine(segments)
    uc.mem_write(CPACR, (0).to_bytes(4, "little"))
    try:
        _call(uc, symbols, "cpu_fpu")
        checks.append({"id": "cpu.fp_disabled_access", "status": "gap",
                       "detail": "FP executes while mapped CPACR is zero. Raw Unicorn has no SCB adapter here; this cannot establish CPACR gating or NOCP fault semantics.",
                       "observed": {"mapped_cpacr": int.from_bytes(uc.mem_read(CPACR, 4), "little"),
                                    "control_after_fp": uc.reg_read(_reg("CONTROL")), "s2": uc.reg_read(_reg("S2"))}})
    except unicorn.UcError as error:
        checks.append({"id": "cpu.fp_disabled_access", "status": "gap",
                       "detail": "Backend rejected FP but architectural NOCP/fault routing remains unproven without an SCB adapter.",
                       "observed": {"error": str(error)}})

    uc = _machine(segments)
    uc.reg_write(_reg("CONTROL"), 4)
    checks.append({"id": "cpu.fp_context_control", "status": "gap",
                   "detail": "CONTROL.FPCA is publicly observable; FPCCR/lazy and extended frame behavior require the separate exception adapter. Mapped FPCCR is ordinary memory.",
                   "observed": {"control_fpca_readback": uc.reg_read(_reg("CONTROL")),
                                "fpccr_named_api": hasattr(arm, "UC_ARM_REG_FPCCR")}})

    uc = _machine(segments)
    limit = RAM + 0x7FF8
    banked = [limit, 0, 0, 0, 0, 0, 0]
    for name, value in zip(REGISTER_NAMES, banked):
        uc.reg_write(_reg(name), value)
    _call(uc, symbols, "cpu_write_banked")
    _call(uc, symbols, "cpu_read_banked")
    actual_limit = uc.reg_read(_reg("R0"))
    if actual_limit != limit:
        raise AssertionError(f"Stack-limit fixture read back {actual_limit:#x}, expected {limit:#x}")
    uc.reg_write(_reg("MSP"), RAM + 0x8000)
    try:
        _call(uc, symbols, "cpu_cross_stack_limit")
        checks.append({"id": "cpu.stack_limit_detection", "status": "gap",
                       "detail": "A PUSH crossing guest-configured MSPLIM completed without trapping.",
                       "observed": {"msplim": limit, "before_sp": RAM + 0x8000, "after_sp": uc.reg_read(_reg("MSP"))}})
    except unicorn.UcError as error:
        pc = uc.reg_read(_reg("PC"))
        matches = error.errno == unicorn.UC_ERR_EXCEPTION and pc == symbols["cpu_cross_stack_limit"]
        checks.append({"id": "cpu.stack_limit_detection", "status": "pass" if matches else "fail",
                       "detail": "Crossing guest-configured MSPLIM traps at the PUSH; this is a raw-backend detection test, not architectural fault delivery.",
                       "observed": {"msplim": limit, "error": str(error), "error_code": error.errno, "pc": pc,
                                    "expected_faulting_pc": symbols["cpu_cross_stack_limit"],
                                    "before_sp": RAM + 0x8000, "after_sp": uc.reg_read(_reg("MSP"))}})
    checks.append({"id": "cpu.stack_limit_fault", "status": "gap",
                   "detail": "Architectural STKOF status, fault selection/escalation and handler delivery require the system adapter; a raw backend trap is insufficient."})

    return {"stage": "cpu", "backend": {"name": "unicorn", "version": unicorn.__version__, "model": "Cortex-M33"},
            "provenance": provenance, "checks": checks,
            "limitations": ["No RP2350 MMIO, ROM, MPU/SAU or security-domain transitions are modeled.",
                            "Banked-state guest MRS/MSR tests do not supply a supported production host API.",
                            "This raw-backend fixture does not implement an NVIC, SCB or FP exception stacking."]}
