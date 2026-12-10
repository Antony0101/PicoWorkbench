"""Pinned SDK startup inventory and experimental instruction-dispatch probe.

This module never launches an SDK ELF or changes the application's CPU engine.
Its tiny custom-opcode model proves instruction boundaries and state routing;
it does not implement DCP arithmetic, RCP security, ROM services or an RP2350.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "firmware/rp2350_probe/sdk"
SDK_VERSION = "2.2.0"
SDK_ARCHIVE_SHA256 = "dbd8db79015aced4ef35cbaa88051b0d451775010d20202e1c7d2bee69c25b35"
SDK_SOURCE_TREE_SHA256 = "23f1f17a706a902911cd1a8192a3dec5c91f5967f112823eeadc21e01204d58c"
# Hashes obtained from the archive with SDK_ARCHIVE_SHA256. Additional compiled
# sources are recorded below; this list pins the startup/encoding audit inputs.
SOURCE_PINS = {
    "pico_sdk_version.cmake": "df7304a9ce75b3f2b339166a9a61ebaa3bfda480754940499ea1ef2c4c99717a",
    "pico_sdk_init.cmake": "bec5428ff3d720cca82497a71f0c327fa99b7296a2d268073f0ddc2f64241518",
    "CMakeLists.txt": "e852ac5752f0aebb025576534eb0e9c35bf554c6fedea6813e799478f3d71ac4",
    "tools/CMakeLists.txt": "e8526e60eac953db230fcfa90b36a6a097236db7db121a33223c4a21691795f9",
    "docs/CMakeLists.txt": "195175d17c0a19b5be31a848b1e4640a00155a0f244b7f99213a45efbdc57dd3",
    "src/boards/include/boards/pico2.h": "6d32916eea833abcef7e7d10321853a5c23eb7366b893aba4d5354d6ddc6b76c",
    "cmake/preload/platforms/rp2350-arm-s.cmake": "9aaa4182a704b945016b590491e38b1cba64649a445887bf2909bc656ef95dad",
    "cmake/preload/toolchains/pico_arm_cortex_m33_gcc.cmake": "ac97a7c80a324d366f41bf02599776e321e1f050a095b374b6b5b8625bd26f19",
    "src/rp2_common/pico_crt0/crt0.S": "60e945d9c1abe0e31a304a4228de36093deb03b442f67fd3d31509c2ff8aec4d",
    "src/rp2_common/pico_crt0/embedded_start_block.inc.S": "fe3f9b6bcb750caf5d4ba8fd48e5ec238c55b2572c41d646afbd0b07717e3e71",
    "src/rp2_common/pico_runtime_init/runtime_init.c": "8f27e869e89fd761675ea9ab7acf253cd961e63c087243d1fdf21de87fcc6a0a",
    "src/rp2_common/pico_runtime_init/runtime_init_stack_guard.c": "c48efafbeabf30b85c4e461d9f096389cd160a6d60e315586303436abcadbe43",
    "src/rp2_common/pico_runtime_init/runtime_init_clocks.c": "b7d77028b775d89660488ba0b872c82f28402daca910c1cfbd9bdc0eb55502d8",
    "src/rp2_common/hardware_gpio/include/hardware/gpio_coproc.h": "3e5132fd0f526a28d3b51d8cdca89d2c7e2325e90e3feef03b6687fc7ad585d2",
    "src/rp2_common/hardware_dcp/include/hardware/dcp_instr.inc.S": "5ace1dbf10e5c71f52f01e9698952c044e63c0bc8e3c0174a9534bb14ad87f9d",
    "src/rp2_common/hardware_rcp/include/hardware/rcp.h": "b840e47c9c7cc27f1ab17d2c844173c7c0bb14ccdb1c8df781457afc40717dea",
    "src/rp2_common/pico_bootrom/include/pico/bootrom.h": "89f245b1c2b61f9b88a72cf84750d5cd2b8d61454a1274a1bcac10967b3cb566",
    "src/rp2350/hardware_regs/include/hardware/regs/addressmap.h": "b94bbb237a45c34fb38aeeb5fa57892ca69682ba391c232f2e733fbdad71947d",
    "src/rp2350/hardware_regs/include/hardware/platform_defs.h": "c3f1953fb779e142eb15db8915c1a8ef46ae489d354fcaf8d023a42d8d4ab7b2",
}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(command: list[str], timeout: int = 180) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"SDK probe command failed: {command[0]}: {error}") from error
    if result.returncode:
        raise RuntimeError(f"SDK probe command failed: {' '.join(command)}\n{result.stdout[-3000:]}\n{result.stderr[-3000:]}")
    return result.stdout + result.stderr


def discover_sdk(selected: Path | None = None) -> Path:
    candidates = [selected, os.environ.get("PICO_SDK_PATH"),
                  ROOT / ".tools/pico-sdk-2.2.0",
                  Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) /
                  "picoworkbench/tools/pico-sdk-2.2.0"]
    for candidate in candidates:
        if candidate and (Path(candidate).expanduser() / "external/pico_sdk_import.cmake").is_file():
            return Path(candidate).expanduser().resolve()
        if candidate and candidate in (selected, os.environ.get("PICO_SDK_PATH")):
            raise RuntimeError(f"Selected SDK directory is invalid: {candidate}")
    raise RuntimeError("Pico SDK 2.2.0 is required: supply --sdk-path or PICO_SDK_PATH; this probe never downloads it")


def verify_sdk(sdk: Path) -> dict:
    actual = {}
    for name, expected in SOURCE_PINS.items():
        path = sdk / name
        if not path.is_file() or _sha(path) != expected:
            raise RuntimeError(f"SDK startup source differs from pinned SDK 2.2.0: {name}")
        actual[name] = expected
    # Pin the full SDK core source/header/CMake trees used for these fixtures.
    # Optional third-party submodules in lib/ are outside this ELF-only profile.
    source_hash = hashlib.sha256()
    for directory in ("src", "cmake", "external"):
        for path in sorted((sdk / directory).rglob("*")):
            if path.is_file():
                source_hash.update(path.relative_to(sdk).as_posix().encode() + b"\0")
                source_hash.update(bytes.fromhex(_sha(path)))
    if source_hash.hexdigest() != SDK_SOURCE_TREE_SHA256:
        raise RuntimeError("SDK core source tree differs from the pinned 2.2.0 archive; use a clean SDK checkout")
    return {"version": SDK_VERSION, "path": str(sdk),
            "upstream_archive_sha256": SDK_ARCHIVE_SHA256,
            "audit_source_sha256": actual, "local_source_tree_sha256": source_hash.hexdigest()}


def decode_coprocessor(data: bytes) -> dict | None:
    """Decode Thumb MRC/MCR, MRRC/MCRR and CDP, including *2 variants.

    Return None for other instructions, including coprocessor load/store forms.
    CP10/11 FPU encodings overlap this space; callers must use the CP number.
    """
    if len(data) < 4:
        return None
    first = int.from_bytes(data[:2], "little")
    second = int.from_bytes(data[2:4], "little")
    variant = bool(first & 0x1000)
    common = {"coprocessor": (second >> 8) & 15, "variant2": variant,
              "crm": second & 15}
    if first & 0xEFE0 == 0xEC40:
        return {**common, "kind": "mrrc" if first & 0x10 else "mcrr",
                "opcode1": (second >> 4) & 15,
                "rt": second >> 12, "rt2": first & 15}
    if first & 0xEF00 != 0xEE00:
        return None
    if second & 0x10:
        return {**common, "kind": "mrc" if first & 0x10 else "mcr",
                "opcode1": (first >> 5) & 7, "opcode2": (second >> 5) & 7,
                "crn": first & 15, "rt": second >> 12}
    return {**common, "kind": "cdp", "opcode1": (first >> 4) & 15,
            "opcode2": (second >> 5) & 7, "crn": first & 15, "crd": second >> 12}


def inventory(disassembly: str) -> dict:
    """Decode instruction bytes, even when objdump labels SDK opcodes undefined."""
    function = ""
    custom, system, indirect, rom = [], [], [], []
    for line in disassembly.splitlines():
        label = re.match(r"^[0-9a-f]+ <([^>]+)>:", line)
        if label:
            function = label[1]
            if "bootrom" in function or function.startswith("rom_"):
                rom.append(function)
        instruction = re.match(r"^\s*([0-9a-f]+):\s+([0-9a-f]{4})\s+([0-9a-f]{4})\s+(.*)$", line)
        if instruction:
            raw = int(instruction[2], 16).to_bytes(2, "little") + int(instruction[3], 16).to_bytes(2, "little")
            decoded = decode_coprocessor(raw)
            if decoded and decoded["coprocessor"] in (0, 4, 7):
                custom.append({"address": "0x" + instruction[1], "function": function,
                               "bytes": raw.hex(), **decoded})
        if re.search(r"\b(?:mrs|msr|cpsid|cpsie)\b", line):
            system.append({"function": function, "instruction": line.strip()})
        if re.search(r"\bblx\s+(?:r[0-9]+|ip|lr)\b", line):
            indirect.append({"function": function, "instruction": line.strip()})
    return {"custom_instructions": custom,
            "custom_counts": dict(Counter(f"cp{x['coprocessor']}:{x['kind']}{'2' if x['variant2'] else ''}" for x in custom)),
            "system_instructions": system, "rom_related_functions": sorted(set(rom)),
            "indirect_call_sites": indirect,
            "call_analysis_limit": "Indirect calls are sites, not resolved ROM callees or proof of ROM execution."}


def startup_source_inventory(sdk: Path) -> dict:
    """Record ROM service/entry dependencies from the pinned startup sources.

    Source references are not a call-graph oracle: conditionals can remove code.
    The image inventory independently records the functions actually linked.
    """
    references = []
    for name in ("src/rp2_common/pico_runtime_init/runtime_init.c", "src/rp2_common/pico_crt0/crt0.S"):
        for number, line in enumerate((sdk / name).read_text().splitlines(), 1):
            if re.search(r"\b(?:rom_func_lookup|ROM_FUNC_BOOTROM_STATE_RESET|BOOTROM_STATE_RESET_(?:GLOBAL_STATE|CURRENT_CORE)|BOOTROM_VTABLE_OFFSET)\b", line):
                references.append({"source": name, "line": number, "text": line.strip()})
    return {"rom_references": references,
            "required_runtime_service": "ROM_FUNC_BOOTROM_STATE_RESET: global and per-core state reset",
            "flash_debug_entry": "CRT0 loads BOOTROM_VTABLE_OFFSET; ordinary ELF debugger entry needs ROM/XIP initialization.",
            "ram_entry": "NO_FLASH avoids flash re-entry but still initializes CP7, MSPLIM and calls runtime ROM reset services."}


class UnsupportedCoprocessor(RuntimeError):
    pass


class DispatchModel:
    """Bounded harness model; no production DCP/RCP or security claim."""
    def __init__(self):
        self.gpio_out = 0
        self.dcp_engaged = True
        self.seeds = {}
        self.events = []

    def execute(self, instruction: dict, registers: list[int]) -> tuple[int | None, int | None]:
        """Return (written core register, NZCV value), recording routed fields."""
        op = instruction
        self.events.append(dict(op))
        cp, kind, opcode, crm = op["coprocessor"], op["kind"], op["opcode1"], op["crm"]
        if op["variant2"]:
            raise UnsupportedCoprocessor(f"No semantics for {op}")
        if cp == 0 and kind == "mcrr" and opcode == 4 and crm == 0:
            pin, value = registers[op["rt"]], registers[op["rt2"]]
            if pin >= 30:
                raise UnsupportedCoprocessor("GPIO pin outside RP2350A probe contract")
            self.gpio_out = ((self.gpio_out & ~(1 << pin)) | ((value & 1) << pin))
            return None, None
        if cp == 4 and kind == "mrc" and opcode == 0 and op["crn"] == 0 and crm == 0 and op["opcode2"] == 1:
            # RCMP's returned value is deliberately outside this tiny model:
            # runtime_init discards it. We only model its engaged-flag effect.
            if op["rt"] == 15:
                raise UnsupportedCoprocessor("RCMP flags require complete DCP semantics")
            self.dcp_engaged = False
            return None, None
        if cp == 7 and kind == "mcrr" and opcode == 8 and crm in (0, 1):
            if crm in self.seeds:
                raise UnsupportedCoprocessor("Repeated RCP seed initialization rejected")
            self.seeds[crm] = (registers[op["rt"]], registers[op["rt2"]])
            return None, None
        if cp == 7 and kind == "mrc" and opcode == 1 and op["crn"] == 0 and crm == 0 and op["opcode2"] == 0 and op["rt"] == 15:
            return None, (1 << 31 if len(self.seeds) == 2 else 0)
        raise UnsupportedCoprocessor(f"No semantics for {op}")


def dispatch_probe(directory: Path, compiler: str) -> dict:
    """Prove exact instruction routing outside the application's engine."""
    from unicorn import Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS
    from unicorn import arm_const as arm

    directory.mkdir(parents=True, exist_ok=True)
    elf, binary = directory / "dispatch.elf", directory / "dispatch.bin"
    _run([compiler, "-mcpu=cortex-m33", "-mthumb", "-nostdlib", "-Wl,-Ttext=0x1000",
          "-Wl,--entry=_start", str(FIXTURES / "dispatch.S"), "-o", str(elf)])
    objcopy, nm = _tool(compiler, "objcopy"), _tool(compiler, "nm")
    _run([objcopy, "-O", "binary", str(elf), str(binary)])
    symbols = {line.split()[2]: int(line.split()[0], 16) for line in _run([nm, "-n", str(elf)]).splitlines() if len(line.split()) == 3}
    code = binary.read_bytes()
    core_registers = [getattr(arm, f"UC_ARM_REG_R{x}") for x in range(13)] + [arm.UC_ARM_REG_SP, arm.UC_ARM_REG_LR, arm.UC_ARM_REG_PC]

    def machine():
        cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        cpu.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_M33)
        cpu.mem_map(0x1000, 0x1000)
        cpu.mem_write(0x1000, code)
        return cpu

    # Observe raw backend handling independently of the adapter. Different
    # instruction families can stop translation before UC_HOOK_CODE is called.
    native = []
    for address in (0x1004, 0x1008, 0x100C):
        cpu = machine()
        decoded = decode_coprocessor(code[address - 0x1000:address - 0x1000 + 4])
        try:
            cpu.emu_start(address | 1, address + 4, count=1)
            outcome = "executed"
        except UcError as error:
            outcome = str(error)
        native.append({"instruction": decoded, "outcome": outcome})

    # Stop at each instruction boundary in this feasibility harness. This
    # deliberately bounded adapter is slower than the future native dispatcher.
    cpu, model = machine(), DispatchModel()
    pc = 0x1000
    for _ in range(32):
        if pc == symbols["unsupported_dcp"]:
            break
        raw = bytes(cpu.mem_read(pc, 4))
        decoded = decode_coprocessor(raw)
        if decoded:
            registers = [cpu.reg_read(r) for r in core_registers]
            _, nzcv = model.execute(decoded, registers)
            if nzcv is not None:
                cpu.reg_write(arm.UC_ARM_REG_APSR_NZCV, nzcv)
            cpu.reg_write(arm.UC_ARM_REG_PC, pc + 4)
        else:
            cpu.emu_start(pc | 1, 0x2000, count=1)
        pc = cpu.reg_read(arm.UC_ARM_REG_PC)
    else:
        raise RuntimeError("Dispatch fixture did not reach its boundary")

    expected = (model.gpio_out == 1 << 25 and not model.dcp_engaged and
                model.seeds == {0: (25, 1), 1: (1, 25)} and
                bool(cpu.reg_read(arm.UC_ARM_REG_APSR_NZCV) & (1 << 31)))
    forms, rejections = [], []
    for address in range(symbols["unsupported_dcp"], symbols["done"], 4):
        decoded = decode_coprocessor(code[address - 0x1000:address - 0x1000 + 4])
        if decoded is None:
            raise RuntimeError(f"Custom fixture instruction not decoded at {address:#x}")
        forms.append(decoded)
        try:
            model.execute(decoded, [0] * 16)
        except UnsupportedCoprocessor:
            rejections.append(address)
    return {"passed": expected and len(rejections) == len(forms),
            "native_outcomes": native, "routed_events": model.events,
            "native_permissions": "Backend reset/default permissions; CPACR/SCS semantics are not supplied by this harness.",
            "gpio_out": model.gpio_out, "dcp_engaged": model.dcp_engaged,
            "seed_pairs": model.seeds, "decoded_unsupported_forms": forms,
            "rejected_unsupported_count": len(rejections),
            "scope": "Instruction routing and bounded startup effects only; no DCP arithmetic/RCP security/ROM compatibility."}


def _tool(compiler: str, suffix: str) -> str:
    name = str(Path(compiler).with_name(Path(compiler).name.removesuffix("gcc") + suffix))
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"Required ARM tool not found: {name}")
    return found


def run_probe(output_dir: Path, sdk_path: Path | None = None, compiler: str = "arm-none-eabi-gcc") -> dict:
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    sdk = discover_sdk(sdk_path)
    provenance = verify_sdk(sdk)
    cc = shutil.which(compiler)
    if not cc:
        raise RuntimeError(f"Compiler not found: {compiler}")
    cc = str(Path(cc).resolve())
    provenance["compiler"] = {"path": cc, "version": _run([cc, "--version"]).splitlines()[0], "sha256": _sha(Path(cc))}
    provenance["tools"] = {}
    for suffix in ("as", "ld", "objdump", "objcopy", "nm"):
        tool = Path(_tool(cc, suffix)).resolve()
        provenance["tools"][suffix] = {"path": str(tool), "version": _run([str(tool), "--version"]).splitlines()[0], "sha256": _sha(tool)}
    architecture_flags = ["-mcpu=cortex-m33", "-mthumb", "-march=armv8-m.main+fp+dsp", "-mfloat-abi=softfp"]
    provenance["multilib"] = {}
    for name in ("libgcc.a", "libc.a", "libstdc++.a"):
        library = Path(_run([cc, *architecture_flags, "-print-file-name=" + name]).strip())
        if not library.is_file():
            raise RuntimeError(f"Required M33 target library not found: {name}")
        provenance["multilib"][name] = {"path": str(library.resolve()), "sha256": _sha(library)}
    build = output_dir / "build"
    configure = ["cmake", "-S", str(FIXTURES), "-B", str(build), "-G", "Ninja",
                 f"-DPICO_SDK_PATH={sdk}", "-DPICO_BOARD=pico2", "-DPICO_PLATFORM=rp2350-arm-s",
                 f"-DPICO_TOOLCHAIN_PATH={Path(cc).parent}", "-DPICO_COMPILER=pico_arm_cortex_m33_gcc",
                 "-DPICO_NO_PICOTOOL=1", "-DPICO_BUILD_DOCS=0", "-DPICO_SDK_TESTS_ENABLED=0",
                 "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"]
    (output_dir / "configure.log").write_text(_run(configure))
    (output_dir / "build.log").write_text(_run(["cmake", "--build", str(build), "--parallel", "4"]))
    cache = (build / "CMakeCache.txt").read_text()
    for name, value in (("PICO_BOARD", "pico2"), ("PICO_PLATFORM", "rp2350-arm-s")):
        if not re.search(rf"^{name}:[^=]+={re.escape(value)}$", cache, re.M):
            raise RuntimeError(f"SDK CMake target mismatch: {name}")
    commands = json.loads((build / "compile_commands.json").read_text())
    (output_dir / "compile_commands.json").write_text(json.dumps(commands, indent=2) + "\n")
    main_commands = [shlex.split(item["command"]) for item in commands if Path(item["file"]) == FIXTURES / "main.c"]
    if len(main_commands) != 3 or any(not set(architecture_flags + ["-mcmse"]) <= set(command) or
                                     Path(command[0]).resolve() != Path(cc) for command in main_commands):
        raise RuntimeError("SDK did not use the selected M33 Arm Secure compiler/float ABI profile")
    compiled_sources = {}
    for item in commands:
        path = Path(item["file"])
        if path.is_file():
            if path.is_relative_to(sdk):
                key = "sdk/" + path.relative_to(sdk).as_posix()
            elif path.is_relative_to(ROOT):
                key = path.relative_to(ROOT).as_posix()
            elif path.is_relative_to(build):
                key = "generated/" + path.relative_to(build).as_posix()
            else:
                key = str(path)
            compiled_sources[key] = _sha(path)
    provenance["compiled_source_sha256"] = compiled_sources
    provenance["fixture_source_sha256"] = {p.name: _sha(p) for p in sorted(FIXTURES.iterdir()) if p.is_file()}
    images = {}
    for name in ("startup_flash", "startup_ram", "startup_mmio"):
        elf = build / f"{name}.elf"
        disassembly = _run([_tool(cc, "objdump"), "-d", str(elf)])
        (output_dir / f"{name}.dis").write_text(disassembly)
        images[name] = {"elf_sha256": _sha(elf), "inventory": inventory(disassembly)}
    decoded = dispatch_probe(output_dir / "dispatch", cc)
    counts = {name: {x["coprocessor"] for x in item["inventory"]["custom_instructions"]} for name, item in images.items()}
    checks = [
        {"id": "sdk.audit_pins", "status": "pass", "detail": "SDK 2.2.0 audit files and full core source trees match archive pins; compiled inputs recorded."},
        {"id": "sdk.build_profiles", "status": "pass", "detail": "Pico 2 Arm Secure flash, no_flash and explicit MMIO/compiler-double ELFs compiled; no SDK ELF executed."},
        {"id": "sdk.compiler_profile", "status": "pass", "detail": "All main fixtures use the selected M33 Armv8-M FP/DSP softfp CMSE compiler; tool and multilib hashes recorded."},
        {"id": "sdk.startup_inventory", "status": "pass" if counts["startup_flash"] >= {0, 4} and counts["startup_ram"] >= {0, 4, 7} and counts["startup_mmio"] == {4, 7} else "fail", "detail": "Default GPIO CP0, independent CP4 runtime and RAM-entry CP7 remain visible in decoded ELF instructions.", "observed": {k: sorted(v) for k, v in counts.items()}},
        {"id": "sdk.custom_dispatch", "status": "pass" if decoded["passed"] else "fail", "detail": "Instruction-boundary adapter routes exact custom fields and bounded GPIO/startup effects; unsupported DCP forms rejected."},
        {"id": "sdk.native_custom_instructions", "status": "gap", "detail": "Stock Unicorn cannot supply complete RP2350 custom coprocessor semantics; native outcomes recorded independently."},
        {"id": "sdk.rom_execution", "status": "gap", "detail": "ROM lookup/initialization and indirect call sites inventoried; SDK/ROM execution requires later SoC and ROM models."},
    ]
    return {"checks": checks, "provenance": provenance, "configure_command": configure,
            "profiles": {"startup_flash": {"binary_type": "default", "gpio": "coprocessor", "double": "SDK default"},
                         "startup_ram": {"binary_type": "no_flash", "gpio": "coprocessor", "double": "SDK default"},
                         "startup_mmio": {"binary_type": "no_flash", "PICO_USE_GPIO_COPROCESSOR": 0, "double": "compiler"}},
            "images": images, "dispatch": decoded, "startup_sources": startup_source_inventory(sdk)}
