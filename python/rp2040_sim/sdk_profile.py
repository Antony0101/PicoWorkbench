"""Pico 2 SDK shortcut and A2 ROM identities shared by builders and loaders."""
from pathlib import Path
import hashlib

RP2350_SDK_PROFILE = 'rp2350-sdk-coproc-v2'
RP2350_ROM_PROFILE = 'rp2350-rom-a2-v1'
# Explicit overrides are validated, but these are SDK defaults, not injected
# definitions. Stack guards are optional; the M33 implements either choice.
RP2350_SDK_DEFINITIONS = {'PICO_USE_GPIO_COPROCESSOR': '1', 'PICO_EMBED_XIP_SETUP': '0'}
SDK_CORE_SHA256 = '23f1f17a706a902911cd1a8192a3dec5c91f5967f112823eeadc21e01204d58c'
SDK_ROOT_FILES = ('CMakeLists.txt', 'pico_sdk_init.cmake', 'pico_sdk_version.cmake',
                  'tools/CMakeLists.txt', 'docs/CMakeLists.txt')
SDK_ROOT_SHA256 = '623bb4954d39de71d43d60296f0da3fce5c6a8b552611050c9038a3a9fb9c8e9'


def sdk_profile(target, startup='sdk'):
    return {'sdk':RP2350_SDK_PROFILE,'rom':RP2350_ROM_PROFILE}.get(startup,'') if target.native_id == 1 else ''


def verify_sdk_core(sdk):
    """Pin assembly and CMake as well as C/headers; no git/network dependency."""
    sdk = Path(sdk)
    digest = hashlib.sha256()
    for directory in ('src', 'cmake', 'external'):
        for path in sorted((sdk / directory).rglob('*')):
            if path.is_file():
                digest.update(path.relative_to(sdk).as_posix().encode() + b'\0')
                digest.update(hashlib.sha256(path.read_bytes()).digest())
    if digest.hexdigest() != SDK_CORE_SHA256:
        raise ValueError('Pico 2 SDK shortcut requires the clean pinned Pico SDK 2.2.0 core source')
    digest = hashlib.sha256()
    for name in SDK_ROOT_FILES:
        digest.update(name.encode()+b'\0')
        digest.update(hashlib.sha256((sdk/name).read_bytes()).digest())
    if digest.hexdigest() != SDK_ROOT_SHA256:
        raise ValueError('Pico 2 SDK initialization files differ from pinned SDK 2.2.0')


def profile_cmake():
    return Path(__file__).with_name('assets') / 'rp2350-sdk.cmake'


def validate_commands(commands):
    """Reject conflicting target/ABI/managed options after CMake generation."""
    import shlex
    for entry in commands:
        args = entry.get('arguments') or shlex.split(entry['command'])
        if not any(arg.startswith('-mcpu=') for arg in args):
            if args and 'arm-none-eabi' in Path(args[0]).name:
                raise ValueError('Pico 2 SDK firmware command is missing its M33 CPU flags')
            continue  # host helpers are not firmware compilation commands
        if any(arg.startswith('@') for arg in args):
            raise ValueError('Pico 2 SDK profile does not accept uninspected compiler response files')
        required = {'-mcpu=cortex-m33', '-mthumb', '-mfloat-abi=softfp', '-march=armv8-m.main+fp+dsp'}
        if not required <= set(args) or any(a.startswith('-mcpu=') and a != '-mcpu=cortex-m33' for a in args):
            raise ValueError('Pico 2 SDK compile command contradicts M33/Thumb/softfp profile')
        if '-mcmse' not in args or '-mno-cmse' in args or '-marm' in args or any(a.startswith('-mfloat-abi=') and a != '-mfloat-abi=softfp' for a in args):
            raise ValueError('Pico 2 SDK compile command contradicts Secure softfp profile')
        if any(a.startswith('-march=') and a != '-march=armv8-m.main+fp+dsp' for a in args) or any(a.startswith('-mfpu=') and a != '-mfpu=fpv5-sp-d16' for a in args):
            raise ValueError('Pico 2 SDK compile command contradicts the FP/DSP profile')
        for name, expected in RP2350_SDK_DEFINITIONS.items():
            values = [a.split('=', 1)[1] if '=' in a else '1' for a in args if a == '-D'+name or a.startswith('-D'+name+'=')]
            if any(v != expected for v in values) or '-U'+name in args:
                raise ValueError(f'Pico 2 SDK compile command contradicts {name}={expected}')
        for arg in args:
            if arg.startswith('-DPICO_USE_STACK_GUARDS=') and arg.split('=', 1)[1] not in ('0', '1'):
                raise ValueError('Pico 2 SDK PICO_USE_STACK_GUARDS must be 0 or 1')
