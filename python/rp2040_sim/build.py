"""Cancelable, shell-free builds with an explicit chip/startup identity."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]


def selected_target(target=None, *, board=None, arm_profile=None):
    from .targets import resolve_target
    return resolve_target(target, board=board, arm_profile=arm_profile)


def require_build_target(target, *, sdk=False):
    selected_target(target)


def target_build_identity(target=None, *, board=None, arm_profile=None, startup='direct', rom_sha256='') -> dict:
    """Stable target portion of caches/manifests, including future board profiles."""
    profile = selected_target(target, board=board, arm_profile=arm_profile)
    if startup not in ('direct', 'sdk', 'rom'):
        raise ValueError('Invalid build startup contract')
    import re
    if not isinstance(rom_sha256, str) or (rom_sha256 and not re.fullmatch('[0-9a-f]{64}', rom_sha256)):
        raise ValueError('Invalid ROM identity')
    from .sdk_profile import sdk_profile
    if profile.native_id == 1 and startup == 'rom':
        from .rp2350_images import ROM_SHA256
        if rom_sha256 and rom_sha256!=ROM_SHA256:
            raise ValueError('Pico 2 ROM build requires the pinned RP2350 A2 ROM identity')
        rom_sha256=ROM_SHA256
    identity = {'board': profile.board, 'chip': profile.chip, 'arm_profile': profile.arm_profile,
            'startup': startup, 'model_version': profile.model_version,
            'compiler_flags': list(profile.compiler_flags), 'rom_sha256': rom_sha256}
    if profile.native_id == 1 and startup in ('sdk','rom'):
        identity['sdk_profile'] = sdk_profile(profile, startup)
    return identity


def sdk_cache_directory(directory: Path, target=None, *, board=None, arm_profile=None,
                        startup='sdk', rom_sha256='') -> Path:
    """Standalone SDK cache path; retain the legacy Pico/SDK analysis location."""
    identity = target_build_identity(target, board=board, arm_profile=arm_profile,
                                     startup=startup, rom_sha256=rom_sha256)
    if startup not in ('sdk', 'rom'):
        raise ValueError('SDK build startup must be sdk or rom')
    if identity['board'] == 'pico' and startup == 'sdk' and not rom_sha256:
        return Path(directory) / 'sdk-editor'
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]
    return Path(directory) / ('sdk-editor-' + key)


def compiler(configured='') -> str:
    from .sdk_tools import executable
    try:
        return executable(configured, 'ARM_CC', [ROOT / '.tools/arm/usr/bin/arm-none-eabi-gcc'], ['arm-none-eabi-gcc'])
    except ValueError as error:
        raise RuntimeError(str(error)) from error


def compile_flags(target=None, *, board=None, arm_profile=None) -> list[str]:
    """The same target and language settings drive builds and editor analysis."""
    profile = selected_target(target, board=board, arm_profile=arm_profile)
    require_build_target(profile)
    return [*profile.compiler_flags, "-std=c11", "-O1", "-g3",
            "-ffreestanding", "-fno-builtin", "-fno-unwind-tables", "-nostdlib",
            "-Wall", "-Wextra", "-Werror"]


def build_command(source: Path, output: Path, linker: Path, cc=None, *, target=None, board=None, arm_profile=None) -> list[str]:
    flags = compile_flags(target, board=board, arm_profile=arm_profile)
    return [cc or compiler(), *flags, "-fdiagnostics-color=never", "-fdiagnostics-column-unit=byte",
            "-Wl,--build-id=none",
            "-T", str(linker.resolve()), str(source.resolve()), "-o", str(output.resolve())]


class FirmwareBuild:
    def __init__(self, source: Path, output: Path, linker: Path, *, options=None, target=None, board=None, arm_profile=None,
                 startup='direct', rom_sha256=''):
        self.target = selected_target(target, board=board, arm_profile=arm_profile)
        require_build_target(self.target)
        self.target_identity = self.target.identity
        if startup != 'direct':
            raise ValueError('Freestanding builds require direct startup')
        self.build_identity = target_build_identity(self.target, startup=startup, rom_sha256=rom_sha256)
        output.parent.mkdir(parents=True, exist_ok=True)
        self.output = output
        self.process = subprocess.Popen(build_command(source, output, linker, compiler((options or {}).get('compiler', '')), target=self.target),
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, start_new_session=True)

    def finish(self, timeout: float = 60) -> str:
        try:
            log, _ = self.process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.cancel()
            try:
                self.process.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.communicate()
            raise RuntimeError("Firmware build timed out") from None
        if self.process.returncode:
            raise RuntimeError(log.strip() or "Firmware build failed")
        if self.build_identity['startup'] == 'direct':
            # A successful direct build can intentionally replace an SDK ELF
            # at the same output path. Its previous SDK provenance is stale.
            Path(str(self.output)+'.manifest.json').unlink(missing_ok=True)
        return log

    def cancel(self):
        if self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


def build(source: Path, output: Path, linker: Path, *, target=None, board=None, arm_profile=None) -> str:
    return FirmwareBuild(source, output, linker, target=target, board=board, arm_profile=arm_profile).finish()


class SdkFirmwareBuild(FirmwareBuild):
    def __init__(self, source: Path, output: Path, linker: Path | None = None, *, options=None, target=None, board=None, arm_profile=None,
                 startup='sdk', rom_sha256=''):
        from .sdk_build import sdk_path
        self.target = selected_target(target, board=board, arm_profile=arm_profile)
        require_build_target(self.target, sdk=True)
        self.target_identity = self.target.identity
        self.build_identity = target_build_identity(self.target, startup=startup, rom_sha256=rom_sha256)
        self.cache_directory = sdk_cache_directory(output.parent, self.target, startup=startup, rom_sha256=rom_sha256)
        options = options or {}
        sdk = sdk_path(options.get('sdk_path', ''))
        cc = compiler(options.get('compiler', ''))
        toolchain = Path(shutil.which(cc) or cc).resolve().parent.parent
        output.parent.mkdir(parents=True, exist_ok=True)
        self.output = output
        env = os.environ.copy()
        for key, variable in [('cmake', 'CMAKE'), ('make', 'RP2040_SDK_MAKE'), ('host_cc', 'CC'), ('host_cxx', 'CXX')]:
            if options.get(key):
                env[variable] = options[key]
        self.process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("sdk_build.py")),
             str(source.resolve()), str(output.resolve()), str(sdk), str(toolchain),
             '--board', self.target.board, '--arm-profile', self.target.arm_profile,
             '--startup', startup, '--rom-sha256', rom_sha256],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True, env=env)

    def finish(self, timeout: float = 180) -> str:
        return super().finish(timeout)
