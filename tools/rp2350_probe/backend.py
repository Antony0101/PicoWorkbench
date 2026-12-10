"""Build and probe an isolated, additive Unicorn M33 state API prototype.

No installed library is changed. The archive is pinned, extraction and patching
occur beneath output_dir, and a fresh subprocess loads the resulting library.
This proves access feasibility; it does not implement a production NVIC/security
controller or architectural PPB register side effects.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile


ROOT = Path(__file__).resolve().parents[2]
FILES = Path(__file__).with_suffix("")
ARCHIVE_SHA256 = "ea8863f095a0136388694e5a6063afd9bb7650e30243dd6251af59c5ce5601f4"
FIELDS = {"MSPLIM": 1, "PSPLIM": 2, "CPACR": 3, "FPCCR": 4,
          "FPCAR": 5, "FPDSCR": 6, "CFSR": 7, "HFSR": 8, "SECURE": 9}


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def prepare(output_dir: Path, source_archive: Path, *, jobs: int = 4) -> dict:
    """Verify/copy/extend pinned sources and build only the Arm shared library."""
    output_dir = Path(output_dir).resolve()
    source_archive = Path(source_archive).resolve()
    if _sha256(source_archive) != ARCHIVE_SHA256:
        raise ValueError("Unicorn source archive SHA256 does not match pinned 2.1.4")
    for tool in ("cmake", "ninja"):
        if not shutil.which(tool):
            raise RuntimeError(f"Required backend build tool unavailable: {tool}")
    output_dir.mkdir(parents=True, exist_ok=True)
    source_dir = output_dir / "source/unicorn-2.1.4"
    build_dir = output_dir / "native-build"
    patch_hash = hashlib.sha256(b"".join((FILES / name).read_bytes() for name in
                                        ("probe_mclass.h", "probe_mclass.c", "fp_permission.c"))).hexdigest()
    stamp = output_dir / "prototype-source.json"
    expected = {"archive_sha256": ARCHIVE_SHA256, "patch_sha256": patch_hash}
    if not stamp.exists() or json.loads(stamp.read_text()) != expected:
        # Never touch the caller's archive/extracted source or any installed file.
        if source_dir.parent.exists():
            shutil.rmtree(source_dir.parent)
        if build_dir.exists():
            shutil.rmtree(build_dir)
        source_dir.parent.mkdir(parents=True)
        with tarfile.open(source_archive) as archive:
            # The known archive has no links; reject paths outside our private copy.
            for member in archive.getmembers():
                if (not (member.name == "unicorn-2.1.4" or member.name.startswith("unicorn-2.1.4/")) or
                    Path(member.name).is_absolute() or ".." in Path(member.name).parts or
                    member.issym() or member.islnk()):
                    raise ValueError(f"Unexpected archive member: {member.name}")
            if sys.version_info >= (3, 12):
                archive.extractall(source_dir.parent, filter="data")
            else:
                archive.extractall(source_dir.parent)
        destination = source_dir / "qemu/target/arm"
        shutil.copyfile(FILES / "probe_mclass.h", destination / "probe_mclass.h")
        target = destination / "unicorn_arm.c"
        with target.open("a") as stream:
            stream.write("\n" + (FILES / "probe_mclass.c").read_text())
        helper = destination / "helper.c"
        text = helper.read_text()
        original = "int fp_exception_el(CPUARMState *env, int cur_el)\n{\n    return 0;\n}"
        if text.count(original) != 1:
            raise RuntimeError("Pinned FP-permission stub did not match exactly")
        helper.write_text(text.replace(original, (FILES / "fp_permission.c").read_text().rstrip()))
        stamp.write_text(json.dumps(expected, indent=2) + "\n")
    configure = ["cmake", "-S", str(source_dir), "-B", str(build_dir), "-G", "Ninja",
                 "-DUNICORN_ARCH=arm", "-DUNICORN_BUILD_TESTS=OFF", "-DUNICORN_INSTALL=OFF",
                 "-DCMAKE_BUILD_TYPE=Release"]
    build = ["cmake", "--build", str(build_dir), "--target", "unicorn", "--parallel", str(jobs)]
    commands = [build] if (build_dir / "CMakeCache.txt").exists() else [configure, build]
    with (output_dir / "backend-build.log").open("w") as log:
        for command in commands:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
            if result.returncode:
                raise RuntimeError(f"Backend build failed ({result.returncode}); see {output_dir / 'backend-build.log'}")
    library = build_dir / "libunicorn.so.2"
    if not library.exists():
        raise RuntimeError("Arm backend build did not produce libunicorn.so.2")
    cache = dict(line.split("=", 1) for line in (build_dir / "CMakeCache.txt").read_text().splitlines()
                 if "=" in line and not line.startswith(("//", "#")))
    host_compiler = next((value for key, value in cache.items() if key.split(":")[0] == "CMAKE_C_COMPILER"), None)
    host_version = subprocess.check_output([host_compiler, "--version"], text=True).splitlines()[0] if host_compiler else None
    return {**expected, "library": str(library), "library_sha256": _sha256(library),
            "configure_command": configure, "build_command": build,
            "host_compiler": host_compiler, "host_compiler_version": host_version,
            "source_changes": ["additive stopped-M33 named state API", "M-profile CPACR check in fp_exception_el",
                               "rebuild hflags and flush translated blocks after host state writes"],
            "log": str(output_dir / "backend-build.log")}


def _runtime(output_dir: Path, compiler: str) -> dict:
    # Import only inside the isolated interpreter after LIBUNICORN_PATH is set.
    import ctypes
    from elftools.elf.elffile import ELFFile
    import unicorn
    from unicorn import arm_const as arm
    from unicorn.unicorn_py3.unicorn import uclib

    output_dir = Path(output_dir)
    expected_dir = Path(os.environ["LIBUNICORN_PATH"]).resolve()
    loaded = Path(uclib._name).resolve()
    if loaded.parent != expected_dir:
        raise RuntimeError(f"Isolated interpreter loaded unexpected library: {loaded}")
    read = uclib.uc_probe_mclass_read
    write = uclib.uc_probe_mclass_write
    read.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                     ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
    write.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                      ctypes.c_uint32, ctypes.c_uint32]
    read.restype = write.restype = ctypes.c_int

    def engine(model=arm.UC_CPU_ARM_CORTEX_M33):
        cpu = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB | unicorn.UC_MODE_MCLASS)
        cpu.ctl_set_cpu_model(model)
        cpu.reg_read(arm.UC_ARM_REG_CONTROL)  # public API initializes lazy state
        return cpu

    def get(cpu, field, bank=1):
        value = ctypes.c_uint32()
        error = read(cpu._uch, 1, FIELDS[field], bank, ctypes.byref(value))
        if error:
            raise RuntimeError(f"Prototype read {field}[{bank}] failed: {error}")
        return value.value

    def put(cpu, field, value, bank=1):
        error = write(cpu._uch, 1, FIELDS[field], bank, value)
        if error:
            raise RuntimeError(f"Prototype write {field}[{bank}] failed: {error}")

    command = [compiler, "-mcpu=cortex-m33", "-mthumb", "-mfpu=fpv5-sp-d16",
               "-mfloat-abi=softfp", "-nostdlib", "-Wl,--build-id=none",
               f"-Wl,-T,{FILES / 'state.ld'}", str(FILES / "state.S"),
               "-o", str(output_dir / "backend-state.elf")]
    subprocess.run(command, capture_output=True, check=True, text=True)
    cpu = engine()
    cpu.mem_map(0x10000000, 0x10000)
    cpu.mem_map(0x20000000, 0x10000)
    cpu.reg_write(arm.UC_ARM_REG_MSP, 0x2000F000)
    with (output_dir / "backend-state.elf").open("rb") as stream:
        image = ELFFile(stream)
        for segment in image.iter_segments():
            if segment["p_type"] == "PT_LOAD":
                cpu.mem_write(segment["p_vaddr"], segment.data())
        symbols = {symbol.name: symbol["st_value"] & ~1
                   for symbol in image.get_section_by_name(".symtab").iter_symbols()}
    checks = []

    def check(identifier, detail, action):
        try:
            observed = action()
            checks.append({"id": identifier, "status": "pass", "detail": detail,
                           "observed": observed})
        except (AssertionError, RuntimeError, unicorn.UcError) as error:
            checks.append({"id": identifier, "status": "fail", "detail": str(error)})

    def reset_state():
        value = get(cpu, "SECURE", 0)
        assert value == 1, f"Unexpected reset security state: {value}"
        return {"secure": value, "cpacr_secure": f"0x{get(cpu, 'CPACR'):08x}",
                "cpacr_nonsecure": f"0x{get(cpu, 'CPACR', 0):08x}"}
    check("prototype_reset_security", "Named backend state confirms reset Secure execution; no security-state setter is exposed.", reset_state)

    def stack_limits():
        for bank in (0, 1):
            put(cpu, "MSPLIM", 0x20001000 + bank * 0x100, bank)
            put(cpu, "PSPLIM", 0x20002000 + bank * 0x100, bank)
        observed = {}
        for label, bank in (("read_limits", 1), ("read_ns_limits", 0)):
            cpu.emu_start(symbols[label] | 1, 0x10010000, count=2)
            values = [cpu.reg_read(arm.UC_ARM_REG_R0), cpu.reg_read(arm.UC_ARM_REG_R1)]
            assert values == [0x20001000 + bank * 0x100, 0x20002000 + bank * 0x100], values
            observed[str(bank)] = [f"0x{value:08x}" for value in values]
        return observed
    check("prototype_guest_stack_limits", "Host API writes are visible to independent compiler-built MRS instructions in both banks.", stack_limits)

    def fpu_gate():
        put(cpu, "FPCCR", 0)
        put(cpu, "CPACR", 0)
        try:
            cpu.emu_start(symbols["fp_operation"] | 1, 0x10010000, count=3)
        except unicorn.UcError as error:
            denied = error.errno
        else:
            raise AssertionError("FPU instruction executed with actual M-profile CPACR=0")
        assert denied == unicorn.UC_ERR_EXCEPTION, denied
        put(cpu, "CPACR", 0x00F00000)
        cpu.emu_start(symbols["fp_operation"] | 1, 0x10010000, count=3)
        value = cpu.reg_read(arm.UC_ARM_REG_S2)
        assert value == 0x40400000, hex(value)
        # Reuse the translated address after disabling permission again.
        put(cpu, "CPACR", 0)
        try:
            cpu.emu_start(symbols["fp_operation"] | 1, 0x10010000, count=1)
        except unicorn.UcError as error:
            assert error.errno == unicorn.UC_ERR_EXCEPTION
        else:
            raise AssertionError("Stale translated FP permission after host CPACR write")
        return {"disabled_error": denied, "enabled_s2_bits": "0x40400000",
                "permission_change_invalidates_translation": True}
    check("prototype_actual_cpacr", "Accesses v7m.cpacr, not the unrelated legacy cp15 field; permission toggles affect real FP execution.", fpu_gate)

    def alternating_contexts():
        snapshots = []
        expected = []
        for index in (0, 1):
            values = {}
            for bank in (0, 1):
                for name, value in (("MSPLIM", 0x20003000 + index * 0x100 + bank * 8),
                                    ("PSPLIM", 0x20004000 + index * 0x100 + bank * 8),
                                    ("CPACR", 0x00F00000 if index else 0),
                                    ("FPCCR", 0x80000000 if index else 0),
                                    ("FPCAR", 0x20005000 + index * 0x100 + bank * 8),
                                    ("FPDSCR", index << 22),
                                    ("CFSR", index << 16)):
                    put(cpu, name, value, bank)
                    values[(name, bank)] = value
            put(cpu, "HFSR", index << 30, 0)
            values[("HFSR", 0)] = index << 30
            snapshots.append(cpu.context_save())
            expected.append(values)
        order = [0, 1, 0, 1, 1, 0]
        for index in order:
            cpu.context_restore(snapshots[index])
            for (name, bank), value in expected[index].items():
                assert get(cpu, name, bank) == value, (index, name, bank)
            assert get(cpu, "SECURE", 0) == 1
        return {"context_order": order, "fields_per_context": len(expected[0]),
                "both_security_banks": True}
    check("prototype_hidden_contexts", "Existing saved contexts preserve the named hidden state across two alternating M33 contexts.", alternating_contexts)

    def invalid_api():
        value = ctypes.c_uint32(0x12345678)
        arg = unicorn.UC_ERR_ARG
        cases = {
            "bad_version": read(cpu._uch, 2, 1, 1, ctypes.byref(value)),
            "bad_field": read(cpu._uch, 1, 99, 1, ctypes.byref(value)),
            "bad_bank": read(cpu._uch, 1, 1, 2, ctypes.byref(value)),
            "null_output": read(cpu._uch, 1, 1, 1, None),
            "null_engine": read(None, 1, 1, 1, ctypes.byref(value)),
            "security_write": write(cpu._uch, 1, FIELDS["SECURE"], 0, 0),
            "unbanked_hfsr": write(cpu._uch, 1, FIELDS["HFSR"], 1, 0),
        }
        aprofile = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM,
                             cpu=arm.UC_CPU_ARM_926)
        aprofile.reg_read(arm.UC_ARM_REG_R0)
        cases["wrong_model"] = read(aprofile._uch, 1, 1, 1, ctypes.byref(value))
        uninitialized = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB | unicorn.UC_MODE_MCLASS,
                                   cpu=arm.UC_CPU_ARM_CORTEX_M33)
        cases["uninitialized"] = read(uninitialized._uch, 1, 1, 1, ctypes.byref(value))
        running_error = []
        def during_execution(current, address, size, _):
            running_error.append(write(current._uch, 1, FIELDS["CPACR"], 1, 0))
        handle = cpu.hook_add(unicorn.UC_HOOK_CODE, during_execution)
        cpu.emu_start(symbols["read_limits"] | 1, 0x10010000, count=1)
        cpu.hook_del(handle)
        assert running_error == [arg], running_error
        cases["during_execution"] = running_error[0]
        assert all(error == arg for error in cases.values()), cases
        assert value.value == 0x12345678
        assert get(cpu, "SECURE", 0) == 1
        return cases
    check("prototype_api_rejections", "Version/selector/bank/model/null and read-only security errors fail without changing output/state.", invalid_api)
    return {"stage": "backend", "checks": checks, "loaded_library": str(loaded),
            "unicorn": unicorn.__version__, "fixture_command": command,
            "fixture_sha256": _sha256(FILES / "state.S"),
            "elf_sha256": _sha256(output_dir / "backend-state.elf")}


def run_probe(output_dir: Path, source_archive: Path, compiler="arm-none-eabi-gcc", **kwargs) -> dict:
    output_dir = Path(output_dir).resolve()
    build = prepare(output_dir, source_archive, jobs=kwargs.get("jobs", 4))
    environment = os.environ.copy()
    environment["LIBUNICORN_PATH"] = str(Path(build["library"]).parent)
    command = [sys.executable, str(Path(__file__).resolve()), "--runtime", str(output_dir), compiler]
    process = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=60)
    (output_dir / "backend-runtime.stderr").write_text(process.stderr)
    if process.returncode:
        raise RuntimeError(f"Isolated backend probe exited {process.returncode}: {process.stderr[-2000:]}")
    report = json.loads(process.stdout)
    report["build"] = build
    return report


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--runtime":
        print(json.dumps(_runtime(Path(sys.argv[2]), sys.argv[3])))
    else:
        raise SystemExit("Run through the Phase 0 runner; --runtime is internal.")
