"""Build the private, pinned Arm backend used by CMake and CFFI.

The archive is verified before extraction. Builds never modify an installed
Unicorn library. Set PICOWORKBENCH_UNICORN_ARCHIVE to an existing archive for an
offline build; PICOWORKBENCH_OFFLINE=1 forbids the fallback download.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tarfile
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
VERSION = "2.1.4"
ARCHIVE_SHA256 = "ea8863f095a0136388694e5a6063afd9bb7650e30243dd6251af59c5ce5601f4"
SOURCE_URL = f"https://codeload.github.com/unicorn-engine/unicorn/tar.gz/refs/tags/{VERSION}"
PATCHES = Path(__file__).with_name("unicorn")
HEADER = ROOT / "engine/include/mclass_backend.h"
ACCESS_HEADER = ROOT / "engine/include/rp2350_access.h"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_archive(cache: Path) -> Path:
    selected = os.environ.get("PICOWORKBENCH_UNICORN_ARCHIVE")
    candidates = ([Path(selected).expanduser()] if selected else [
        ROOT / f"build/rp2350-phase0-resources/unicorn-{VERSION}.tar.gz",
        ROOT / f".tools/unicorn-{VERSION}.tar.gz",
        cache / f"unicorn-{VERSION}.tar.gz",
    ])
    for path in candidates:
        if path.is_file():
            if digest(path) != ARCHIVE_SHA256:
                raise RuntimeError(f"Unicorn {VERSION} source SHA256 mismatch: {path}")
            return path.resolve()
    if selected:
        raise RuntimeError(f"PICOWORKBENCH_UNICORN_ARCHIVE does not exist: {selected}")
    if os.environ.get("PICOWORKBENCH_OFFLINE") == "1":
        raise RuntimeError(f"Offline backend build requires PICOWORKBENCH_UNICORN_ARCHIVE pointing to the pinned Unicorn {VERSION} source archive")
    destination = cache / f"unicorn-{VERSION}.tar.gz"
    temporary = destination.with_suffix(".download")
    try:
        with urllib.request.urlopen(SOURCE_URL, timeout=45) as source, temporary.open("wb") as output:
            total = 0
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > 32 * 1024 * 1024:
                    raise RuntimeError("Unicorn source download exceeds the pinned archive size limit")
                output.write(chunk)
        if digest(temporary) != ARCHIVE_SHA256:
            raise RuntimeError("Downloaded Unicorn source SHA256 mismatch")
        temporary.replace(destination)
    except (OSError, RuntimeError) as error:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"Cannot prepare the pinned Arm backend: {error}. Set PICOWORKBENCH_UNICORN_ARCHIVE for an offline build.") from error
    return destination


def prepare(cache: Path | None = None, *, jobs: int = 4) -> dict:
    """Return static archive/include paths after a deterministic private build."""
    if sys.platform != "linux":
        raise RuntimeError("The private Arm backend currently supports Linux builds")
    cache = (cache or ROOT / "build/unicorn-private").resolve()
    cache.mkdir(parents=True, exist_ok=True)
    # CFFI and CMake may run together. Never let them patch/configure one tree
    # concurrently or publish an incomplete archive to another build.
    with (cache / "build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _prepare_locked(cache, jobs)


def _prepare_locked(cache: Path, jobs: int) -> dict:
    for name in ("cmake", "ninja"):
        if not shutil.which(name):
            raise RuntimeError(f"Private Arm backend requires {name}; install the build dependencies")
    archive = source_archive(cache)
    patch_inputs = [Path(__file__), HEADER, PATCHES / "mclass_state.c", PATCHES / "fp_permission.c",
                    PATCHES / "ppb_permission.c", PATCHES / "security_lookup.c",
                    ACCESS_HEADER, PATCHES / 'bus_permission.c']
    patch_hash = hashlib.sha256(b"".join(path.read_bytes() for path in patch_inputs)).hexdigest()
    identity = f"unicorn-{VERSION}:{ARCHIVE_SHA256}:mclass-{patch_hash}"
    compiler_command = shlex.split(os.environ.get('CC') or 'cc')
    compiler = shutil.which(compiler_command[0])
    if not compiler:
        raise RuntimeError('Private Arm backend requires a host C compiler')
    compiler_version = subprocess.check_output([*compiler_command, '--version'], text=True).splitlines()[0]
    settings = {"archive_sha256": ARCHIVE_SHA256, "patch_sha256": patch_hash,
                "host_machine": platform.machine(),
                "host_compiler": str(Path(compiler).resolve()),
                "host_compiler_sha256": digest(Path(compiler)),
                "host_compiler_version": compiler_version,
                "build_environment": {name: os.environ.get(name, "") for name in
                                      ("CC", "CFLAGS", "CPPFLAGS", "LDFLAGS")},
                "root": str(cache)}
    source = cache / "source" / f"unicorn-{VERSION}"
    build = cache / "native-build"
    stamp = cache / "source.json"
    try:
        previous = json.loads(stamp.read_text())
    except (OSError, ValueError):
        previous = None
    if previous != settings:
        for path in (source.parent, build):
            if path.exists():
                shutil.rmtree(path)
        source.parent.mkdir(parents=True)
        with tarfile.open(archive) as bundle:
            for member in bundle.getmembers():
                parts = Path(member.name).parts
                if (not parts or parts[0] != f"unicorn-{VERSION}" or
                        Path(member.name).is_absolute() or ".." in parts or
                        not (member.isfile() or member.isdir())):
                    raise RuntimeError(f"Unexpected entry in pinned Unicorn archive: {member.name}")
            if sys.version_info >= (3, 12):
                bundle.extractall(source.parent, filter="data")
            else:
                bundle.extractall(source.parent)
        arm = source / "qemu/target/arm"
        shutil.copyfile(HEADER, arm / "mclass_backend.h")
        shutil.copyfile(ACCESS_HEADER, arm / 'rp2350_access.h')
        cpu_header = arm / 'cpu.h'
        cpu_text = cpu_header.read_text()
        original = '    uint32_t hflags;'
        if cpu_text.count(original) != 1:
            raise RuntimeError('Pinned Unicorn bus-state declaration did not match')
        cpu_header.write_text(cpu_text.replace(original, original + '\n    struct { uint32_t enabled, core, force, xip, permission[64]; } probe_bus;'))
        with (arm / "unicorn_arm.c").open("a") as output:
            output.write("\n" + (PATCHES / "mclass_state.c").read_text())
        helper = arm / "helper.c"
        text = helper.read_text()
        original = "int fp_exception_el(CPUARMState *env, int cur_el)\n{\n    return 0;\n}"
        if text.count(original) != 1:
            raise RuntimeError("Pinned Unicorn FP-permission source did not match")
        helper.write_text(text.replace(original, (PATCHES / "fp_permission.c").read_text().rstrip()))
        text = helper.read_text()
        original = "        /* Default system address map for M profile cores."
        if text.count(original) != 1:
            raise RuntimeError("Pinned Unicorn PPB-permission source did not match")
        helper.write_text(text.replace(original, (PATCHES / "ppb_permission.c").read_text() + original))
        text = helper.read_text()
        start = text.index('void v8m_security_lookup(')
        end = text.index('\nbool pmsav8_mpu_lookup(', start)
        helper.write_text(text[:start] + (PATCHES / 'security_lookup.c').read_text() + text[end:])
        text = helper.read_text()
        start = text.index('static bool get_phys_addr_pmsav8(')
        text = text[:start] + (PATCHES / 'bus_permission.c').read_text() + '\n' + text[start:]
        start = text.index('static bool get_phys_addr_pmsav8(')
        point = text.index('    ret = pmsav8_mpu_lookup(', start)
        text = text[:point] + '''    if (probe_bus_denied(env,address,access_type,mmu_idx)) {
        fi->type=ARMFault_SyncExternal; *page_size=1; *phys_ptr=address; *prot=0;
        return true;
    }
''' + text[point:]
        text = text.replace('*page_size = sattrs.subpage || mpu_is_subpage ? 1 : TARGET_PAGE_SIZE;',
                            '*page_size = env->probe_bus.enabled || sattrs.subpage || mpu_is_subpage ? 1 : TARGET_PAGE_SIZE;')
        helper.write_text(text)
        # M33's controller stops at each architectural instruction. Upstream
        # Unicorn treats an entire IT block as one counted instruction and can
        # lose its IT state at a host stop. Preserve precise boundaries while
        # leaving the legacy M0 translator behavior unchanged.
        translator = arm / 'translate.c'
        text = translator.read_text()
        text = text.replace('    if (s->condexec_mask) {\n        uint32_t val =',
                            '    if (s->condexec_mask || s->uc->cpu_model == UC_CPU_ARM_CORTEX_M33) {\n        uint32_t val =', 1)
        start = text.index('    if (dc->condexec_mask && !thumb_insn_is_unconditional(dc, insn)) {',
                           text.index('static void thumb_tr_translate_insn'))
        end = text.index('    tcg_ctx->pc_start =', start)
        original = text[start:end]
        condition_end = original.index('    // Unicorn:')
        conditional = original[:condition_end]
        hooks = original[condition_end:]
        precise_hooks = hooks.replace('uc->no_exit_request = (dc->condexec_mask != 0);',
                                     'uc->no_exit_request = false;')
        precise_hooks = precise_hooks.replace('        // Sync PC in advance',
                                             '        gen_set_condexec(dc);\n        // Sync PC in advance')
        precise_hooks += '''    /* The hook may stop before this instruction. Once it continues,
     * restore the translator's zero-state invariant until TB exit. */
    {
        TCGv_i32 zero = tcg_temp_new_i32(tcg_ctx);
        tcg_gen_movi_i32(tcg_ctx, zero, 0);
        store_cpu_field(tcg_ctx, zero, condexec_bits);
    }
'''
        text = text[:start] + ('    if (uc->cpu_model == UC_CPU_ARM_CORTEX_M33) {\n' +
            precise_hooks + conditional + '    } else {\n' + original + '    }\n\n') + text[end:]
        translator.write_text(text)
        stamp.write_text(json.dumps(settings, indent=2, sort_keys=True) + "\n")
    commands = []
    if not (build / "CMakeCache.txt").exists():
        commands.append(["cmake", "-S", str(source), "-B", str(build), "-G", "Ninja",
                         "-DUNICORN_ARCH=arm", "-DUNICORN_BUILD_TESTS=OFF", "-DUNICORN_INSTALL=OFF",
                         "-DBUILD_SHARED_LIBS=OFF", "-DUNICORN_LEGACY_STATIC_ARCHIVE=ON",
                         "-DCMAKE_POSITION_INDEPENDENT_CODE=ON", "-DCMAKE_BUILD_TYPE=Release"])
    commands.append(["cmake", "--build", str(build), "--target", "unicorn_archive", "--parallel", str(jobs)])
    log_path = cache / "build.log"
    with log_path.open("w") as log:
        for command in commands:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
            if result.returncode:
                raise RuntimeError(f"Private Arm backend build failed ({result.returncode}); see {log_path}")
    library = build / "libunicorn.a"
    if not library.is_file():
        raise RuntimeError("Private backend build did not produce its combined static archive")
    result = {**settings, "identity": identity, "archive": str(library),
              "archive_binary_sha256": digest(library), "include": str(source / "include"),
              "source_url": SOURCE_URL, "version": VERSION, "log": str(log_path)}
    (cache / "backend.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--cmake-output", type=Path)
    args = parser.parse_args()
    result = prepare(args.cache)
    if args.cmake_output:
        # CMake paths in the supported Linux checkout need quoted escaping.
        def quoted(value):
            return str(value).replace("\\", "/").replace('"', '\\"').replace(";", "\\;")
        args.cmake_output.parent.mkdir(parents=True, exist_ok=True)
        args.cmake_output.write_text("\n".join(
            f'set(PICOWORKBENCH_BACKEND_{key.upper()} "{quoted(result[key])}")'
            for key in ("archive", "include", "identity")) + "\n")
    else:
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
