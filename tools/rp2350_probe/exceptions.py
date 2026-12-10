"""Phase 0 synthetic M33 exception integration probe, not a production NVIC.

The host deliberately owns frames, arbitration and exception returns. Unicorn
executes the compiler-built handler bodies and exposes the selected architectural
registers. A pass proves this boundary is usable, not native exception support.
Only same-Secure-world, default-callee-rule returns are in this harness.
Frame/token reference: Arm 100235_0100_05_en, figures 3-6/3-8, table 3-25:
https://documentation-service.arm.com/static/63e653688e13d11599a91c2a
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess

from elftools.elf.elffile import ELFFile
import unicorn
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_MCLASS, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn import arm_const as arm


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "firmware/rp2350_probe/exceptions.S"
LINKER = ROOT / "firmware/rp2350_probe/exceptions.ld"
REGS = [getattr(arm, f"UC_ARM_REG_R{i}") for i in range(13)] + [
    arm.UC_ARM_REG_SP, arm.UC_ARM_REG_LR, arm.UC_ARM_REG_PC]
STACKED = REGS[:4] + [REGS[12], arm.UC_ARM_REG_LR]
FP_REGS = [getattr(arm, f"UC_ARM_REG_S{i}") for i in range(16)]
T_BIT = 1 << 24
# S=1, ES=1, DCRS=1: no Secure/Non-secure transition is synthesized.
RETURN_TOKENS = {0xFFFFFFF1, 0xFFFFFFF9, 0xFFFFFFFD,
                 0xFFFFFFE1, 0xFFFFFFE9, 0xFFFFFFED}


@dataclass
class ReturnInstruction:
    token: int
    form: str
    restores: list[tuple[int, int]]
    stack_after: int | None = None


def decode_return(cpu: Uc, address: int, size: int) -> ReturnInstruction | None:
    """Decode only documented fixture return forms; ordinary targets stay normal.

    POP restoration is delayed until the target is validated by the controller.
    The explicit 32-bit patterns avoid assuming every return is a 16-bit BX.
    """
    data = bytes(cpu.mem_read(address, size))
    first = int.from_bytes(data[:2], "little")
    if size == 2 and first & 0xFF87 == 0x4700:  # BX Rm, excluding BLX
        return ReturnInstruction(cpu.reg_read(REGS[(first >> 3) & 15]), "bx16", [])
    mask = None
    if size == 2 and first & 0xFF00 == 0xBD00:
        mask = (first & 0xFF) | (1 << 15)
        form = "pop16"
    elif size == 4 and first == 0xE8BD:
        second = int.from_bytes(data[2:], "little")
        if second & (1 << 15):
            mask, form = second, "pop32"
    if mask is not None:
        sp = cpu.reg_read(arm.UC_ARM_REG_SP)
        registers = [i for i in range(16) if mask & (1 << i)]
        words = struct.unpack("<" + "I" * len(registers),
                              cpu.mem_read(sp, 4 * len(registers)))
        return ReturnInstruction(words[-1], form,
                                 [(REGS[i], value) for i, value in zip(registers[:-1], words[:-1])],
                                 sp + 4 * len(registers))
    # LDR.W PC, [SP], #4 emitted by the independent assembly fixture.
    if size == 4 and data == bytes.fromhex("5df804fb"):
        sp = cpu.reg_read(arm.UC_ARM_REG_SP)
        token, = struct.unpack("<I", cpu.mem_read(sp, 4))
        return ReturnInstruction(token, "ldr32", [], sp + 4)
    return None


class SyntheticController:
    """Small harness-owned same-Secure-world exception boundary."""

    def __init__(self, elf: Path):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        self.cpu.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_M33)
        self.cpu.mem_map(0x10000000, 0x10000)
        self.cpu.mem_map(0x20000000, 0x10000)
        with elf.open("rb") as stream:
            image = ELFFile(stream)
            for segment in image.iter_segments():
                if segment["p_type"] == "PT_LOAD":
                    self.cpu.mem_write(segment["p_vaddr"], segment.data())
            self.symbols = {symbol.name: symbol["st_value"] & ~1
                            for symbol in image.get_section_by_name(".symtab").iter_symbols()}
        self.active: list[dict] = []
        self.forms: list[str] = []
        self.fp_at_return: list[list[int]] = []
        self.returned = False
        self.cpu.hook_add(UC_HOOK_CODE, self._hook)
        self.reset()

    def reset(self, *, psp: bool = False, unaligned: bool = False):
        cpu = self.cpu
        cpu.reg_write(arm.UC_ARM_REG_XPSR, T_BIT)
        cpu.reg_write(arm.UC_ARM_REG_CONTROL, 2 if psp else 0)
        cpu.reg_write(arm.UC_ARM_REG_MSP, 0x2000F000 + (4 if unaligned else 0))
        cpu.reg_write(arm.UC_ARM_REG_PSP, 0x20008000 + (4 if unaligned else 0))
        cpu.reg_write(arm.UC_ARM_REG_PRIMASK, 0)
        cpu.reg_write(arm.UC_ARM_REG_BASEPRI, 0)
        cpu.reg_write(arm.UC_ARM_REG_FAULTMASK, 0)
        cpu.reg_write(arm.UC_ARM_REG_PC, self.symbols["thread_resume"] | 1)
        for i, register in enumerate(REGS[:13]):
            cpu.reg_write(register, 0x100 + i)
        cpu.reg_write(arm.UC_ARM_REG_LR, 0x77777777)
        for i, register in enumerate(FP_REGS):
            cpu.reg_write(register, 0x3F800000 + i)
        cpu.reg_write(arm.UC_ARM_REG_FPSCR, 0)
        self.active.clear()
        self.forms.clear()
        self.fp_at_return.clear()

    def eligible(self, priority: int) -> bool:
        cpu = self.cpu
        if cpu.reg_read(arm.UC_ARM_REG_PRIMASK) or cpu.reg_read(arm.UC_ARM_REG_FAULTMASK):
            return False
        basepri = cpu.reg_read(arm.UC_ARM_REG_BASEPRI)
        if basepri and priority >= basepri:
            return False
        return not self.active or priority < self.active[-1]["priority"]

    def enter(self, handler: str, *, exception: int = 49,
              priority: int = 0x80, fp: bool = False) -> bool:
        if not self.eligible(priority):
            return False
        cpu = self.cpu
        xpsr = cpu.reg_read(arm.UC_ARM_REG_XPSR)
        thread = not (xpsr & 0x1FF)
        control = cpu.reg_read(arm.UC_ARM_REG_CONTROL)
        use_psp = thread and bool(control & 2)
        stack_reg = arm.UC_ARM_REG_PSP if use_psp else arm.UC_ARM_REG_MSP
        old_sp = cpu.reg_read(stack_reg)
        core = [cpu.reg_read(register) for register in STACKED] + [
            cpu.reg_read(arm.UC_ARM_REG_PC), xpsr | ((old_sp & 4) << 7)]
        extended = [cpu.reg_read(register) for register in FP_REGS] + [
            cpu.reg_read(arm.UC_ARM_REG_FPSCR), 0] if fp else []
        words = core + extended
        frame_sp = (old_sp - len(words) * 4) & ~7
        if frame_sp < 0x20000000:
            raise ValueError("Synthetic frame outside fixture RAM")
        cpu.mem_write(frame_sp, struct.pack("<" + "I" * len(words), *words))
        cpu.reg_write(stack_reg, frame_sp)
        token = 0xFFFFFFF1 if not thread else 0xFFFFFFFD if use_psp else 0xFFFFFFF9
        if fp:
            token &= ~(1 << 4)
        self.active.append({"priority": priority, "token": token, "control": control,
                            "frame_sp": frame_sp, "old_sp": old_sp, "fp": fp,
                            "exception": exception})
        cpu.reg_write(arm.UC_ARM_REG_XPSR, (xpsr & 0xF8000000) | T_BIT | exception)
        cpu.reg_write(arm.UC_ARM_REG_LR, token)
        cpu.reg_write(arm.UC_ARM_REG_PC, self.symbols[handler] | 1)
        return True

    def _hook(self, cpu: Uc, address: int, size: int, _):
        instruction = decode_return(cpu, address, size)
        if not self.active or not instruction:
            return
        if instruction.token not in RETURN_TOKENS:
            if instruction.token & 0xFF000000 == 0xFF000000:
                raise ValueError("Unsupported Secure/Non-secure or reserved return token")
            return
        state = self.active[-1]
        if instruction.token != state["token"]:
            raise ValueError("Unexpected return token for synthetic frame")
        for register, value in instruction.restores:
            cpu.reg_write(register, value)
        if instruction.stack_after is not None:
            cpu.reg_write(arm.UC_ARM_REG_SP, instruction.stack_after)
        stack_reg = arm.UC_ARM_REG_PSP if instruction.token & 4 else arm.UC_ARM_REG_MSP
        sp = cpu.reg_read(stack_reg)
        if sp != state["frame_sp"]:
            raise ValueError("Unbalanced handler stack")
        word_count = 26 if state["fp"] else 8
        words = struct.unpack("<" + "I" * word_count, cpu.mem_read(sp, word_count * 4))
        if not words[7] & T_BIT:
            raise ValueError("Synthetic exception return without Thumb state")
        for register, value in zip(STACKED, words[:6]):
            cpu.reg_write(register, value)
        if state["fp"]:
            self.fp_at_return.append([cpu.reg_read(FP_REGS[0]), cpu.reg_read(FP_REGS[15])])
            for register, value in zip(FP_REGS, words[8:24]):
                cpu.reg_write(register, value)
            cpu.reg_write(arm.UC_ARM_REG_FPSCR, words[24])
        cpu.reg_write(stack_reg, sp + word_count * 4 + (4 if words[7] & (1 << 9) else 0))
        cpu.reg_write(arm.UC_ARM_REG_CONTROL, state["control"])
        cpu.reg_write(arm.UC_ARM_REG_XPSR, words[7] & ~(1 << 9))
        cpu.reg_write(arm.UC_ARM_REG_PC, words[6] | 1)
        self.forms.append(instruction.form)
        self.active.pop()
        self.returned = True
        cpu.emu_stop()

    def finish_handler(self):
        self.returned = False
        self.cpu.emu_start(self.cpu.reg_read(arm.UC_ARM_REG_PC) | 1,
                           0x10010000, count=64)
        if not self.returned:
            raise AssertionError("Handler did not reach an intercepted exception return")

    def snapshot(self):
        cpu = self.cpu
        return {"core": [cpu.reg_read(register) for register in REGS],
                "xpsr": cpu.reg_read(arm.UC_ARM_REG_XPSR),
                "msp": cpu.reg_read(arm.UC_ARM_REG_MSP),
                "psp": cpu.reg_read(arm.UC_ARM_REG_PSP),
                "control": cpu.reg_read(arm.UC_ARM_REG_CONTROL),
                "fp": [cpu.reg_read(register) for register in FP_REGS],
                "fpscr": cpu.reg_read(arm.UC_ARM_REG_FPSCR)}


def _check(identifier, action, detail):
    try:
        observed = action()
        return {"id": identifier, "status": "pass", "detail": detail, "observed": observed}
    except (AssertionError, ValueError, unicorn.UcError) as error:
        return {"id": identifier, "status": "fail", "detail": str(error)}


def run(output_dir: Path, compiler: str = "arm-none-eabi-gcc", **_) -> dict:
    """Build independent inputs and return machine-readable integration evidence."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    tool = shutil.which(compiler)
    if not tool:
        raise RuntimeError(f"Missing M33 compiler: {compiler}")
    elf = output_dir / "exceptions.elf"
    command = [tool, "-mcpu=cortex-m33", "-mthumb", "-mfpu=fpv5-sp-d16",
               "-mfloat-abi=softfp", "-nostdlib", "-Wl,--build-id=none",
               f"-Wl,-T,{LINKER}", str(SOURCE), "-o", str(elf)]
    subprocess.run(command, check=True, capture_output=True, text=True)
    controller = SyntheticController(elf)
    checks = []

    def round_trip(handler, psp=False, unaligned=False, fp=False):
        controller.reset(psp=psp, unaligned=unaligned)
        before = controller.snapshot()
        assert controller.enter(handler, fp=fp)
        state = controller.active[-1].copy()
        assert controller.cpu.reg_read(arm.UC_ARM_REG_IPSR) == 49
        controller.finish_handler()
        after = controller.snapshot()
        assert before == after, {"before": before, "after": after}
        expected_form = {"irq_bx": "bx16", "irq_pop16": "pop16", "irq_pop32": "pop32",
                         "irq_ldr32": "ldr32", "irq_fp": "bx16"}[handler]
        assert controller.forms == [expected_form], controller.forms
        if fp:
            assert controller.fp_at_return == [[0x40000000, 0x40800000]], controller.fp_at_return
        return {"form": list(controller.forms), "stack": "PSP" if psp else "MSP",
                "frame_bytes": 104 if fp else 32, "token": f"0x{state['token']:08x}",
                "alignment_padding": 4 if unaligned else 0}

    for handler, form in [("irq_bx", "bx16"), ("irq_pop16", "pop16"),
                          ("irq_pop32", "pop32"), ("irq_ldr32", "ldr32")]:
        for psp in (False, True):
            checks.append(_check(f"synthetic_{form}_{'psp' if psp else 'msp'}",
                                 lambda h=handler, p=psp: round_trip(h, psp=p),
                                 "Harness-owned same-Secure basic frame; compiled handler executes in Unicorn."))
    checks.append(_check("synthetic_alignment", lambda: round_trip("irq_bx", psp=True, unaligned=True),
                         "Harness records/restores the xPSR stack-alignment padding bit."))

    def nested():
        controller.reset(psp=True)
        before = controller.snapshot()
        assert controller.enter("irq_pop16", priority=0x80, exception=49)
        controller.cpu.emu_start(controller.cpu.reg_read(arm.UC_ARM_REG_PC) | 1,
                                  0x10010000, count=1)
        interrupted = controller.snapshot()
        assert not controller.enter("irq_bx", priority=0xA0, exception=50)
        assert controller.enter("irq_pop32", priority=0x40, exception=50)
        controller.finish_handler()
        assert controller.snapshot() == interrupted
        controller.finish_handler()
        assert controller.snapshot() == before
        assert controller.forms == ["pop32", "pop16"], controller.forms
        return {"return_forms": list(controller.forms), "nested_handler_token": "0xfffffff1"}

    checks.append(_check("synthetic_nested", nested,
                         "Harness arbitrates preemption; public IPSR/MSP/PSP state survives nested compiled handlers."))

    def masks():
        controller.reset()
        cpu = controller.cpu
        observations = {}
        for name in ("PRIMASK", "FAULTMASK"):
            register = getattr(arm, f"UC_ARM_REG_{name}")
            cpu.reg_write(register, 1)
            assert not controller.eligible(0x40)
            cpu.reg_write(register, 0)
            assert controller.eligible(0x40)
            observations[name] = "blocks configurable IRQ in host arbiter"
        cpu.reg_write(arm.UC_ARM_REG_BASEPRI, 0x80)
        assert controller.eligible(0x40) and not controller.eligible(0x80)
        assert not controller.eligible(0xA0)
        observations["BASEPRI"] = "0x80 masks 0x80/0xa0, permits 0x40 in host arbiter"
        return observations

    checks.append(_check("synthetic_masks", masks,
                         "Public mask registers drive harness-owned configurable interrupt arbitration; no native NVIC claim."))
    checks.append(_check("synthetic_eager_fp", lambda: round_trip("irq_fp", psp=True, fp=True),
                         "Harness-owned eager 104-byte extended frame restores S0-S15/FPSCR after compiled FP handler."))
    checks.append({"id": "native_exception_ownership", "status": "gap",
                   "detail": "These tests intercept exception returns before backend execution. Native NVIC, architectural fault delivery, lazy FP stacking, security transitions, tail chaining and late arrival are not established; Phase 2/7 must implement or reject them."})
    checks.append({"id": "hidden_system_state_api", "status": "gap",
                   "detail": "Unicorn 2.1.4 public register IDs expose MSP/PSP/CONTROL/masks/XPSR/FPU but no named MSPLIM/PSPLIM/security-bank/FPCCR/CPACR IDs. Guest instructions or mapped PPB bytes are diagnostic evidence, not a production host state-control API."})
    return {"stage": "exceptions", "ownership": "synthetic host controller; same-Secure only",
            "unicorn": unicorn.__version__, "command": command,
            "fixture_sha256": hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
            "elf_sha256": hashlib.sha256(elf.read_bytes()).hexdigest(), "checks": checks}
