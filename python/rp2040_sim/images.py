"""Target-aware firmware containers and local, hash-checked boot ROMs."""
from io import BytesIO
from pathlib import Path
import hashlib
import os
import struct

FLASH_BASE = 0x10000000
FLASH_SIZE = 2 * 1024 * 1024
B2_SHA256 = '9c19b46f068c21f90d200c514faad4a0d5cecfc978f155b8c9d25cb6bc2efd81'

def rom_sha256(target=None, *, board=None):
    if _target(target,board=board).native_id==1:
        from .rp2350_images import ROM_SHA256
        return ROM_SHA256
    return B2_SHA256


def _target(target=None, *, board=None, arm_profile=None):
    from .targets import resolve_target
    return resolve_target(target, board=board, arm_profile=arm_profile)


def _rp2040_only(target, operation):
    if target.native_id != 0:
        raise ValueError(f'{operation} is not supported for {target.display_name}; RP2350 image/ROM boot is gated until a later phase')


def validate_elf(data: bytes, *, target=None, board=None, arm_profile=None, provenance=None, startup=None) -> dict:
    """Validate an explicit target's image bounds and contradictory identity.

    EM_ARM is not chip identification. Attribute-free files are accepted only
    against the caller's explicitly selected/default legacy RP2040 profile;
    any available contradictory attributes/provenance are rejected.
    This performs no engine mutation and does not claim execution support.
    """
    from elftools.elf.elffile import ELFFile
    from elftools.common.exceptions import ELFError
    selected = _target(target, board=board, arm_profile=arm_profile)
    if selected.native_id == 1 and startup == 'sdk':
        from .sdk_profile import RP2350_SDK_PROFILE
        metadata = provenance.to_dict() if hasattr(provenance, 'to_dict') else provenance
        if not isinstance(metadata, dict) or metadata.get('sdk_profile') != RP2350_SDK_PROFILE:
            raise ValueError(f'Pico 2 SDK ELF requires the verified {RP2350_SDK_PROFILE} build profile; rebuild with PicoWorkbench')
        required = {'board', 'chip', 'arm_profile', 'model_version', 'compiler_flags', 'startup', 'elf_sha256'}
        if metadata.get('schema') != 2 or metadata.get('verified') is not True or not required <= metadata.keys():
            raise ValueError('Pico 2 SDK ELF is missing verified build identity')
        if metadata['elf_sha256'] != hashlib.sha256(data).hexdigest():
            raise ValueError('Pico 2 SDK ELF no longer matches its manifest')
    if provenance is not None:
        metadata = provenance.to_dict() if hasattr(provenance, 'to_dict') else provenance
        if not isinstance(metadata, dict):
            raise ValueError('Invalid firmware target provenance')
        for key, expected in [('board', selected.board), ('chip', selected.chip),
                              ('arm_profile', selected.arm_profile), ('model_version', selected.model_version)]:
            if key in metadata and metadata[key] != expected:
                raise ValueError(f'Firmware {key} contradicts selected target {selected.identity}')
        if startup is not None and metadata.get('startup', startup) != startup:
            raise ValueError('Firmware startup contract contradicts the selected startup')
        if 'compiler_flags' in metadata:
            if not isinstance(metadata['compiler_flags'], (tuple, list)) or tuple(metadata['compiler_flags']) != selected.compiler_flags:
                raise ValueError('Firmware compiler profile contradicts the selected target')
    try:
        elf = ELFFile(BytesIO(data))
        if elf['e_machine'] == 'EM_RISCV':
            raise ValueError('RISC-V firmware is unsupported; select an Arm image')
        if elf.elfclass != 32 or not elf.little_endian or elf['e_machine'] != 'EM_ARM' or elf['e_type'] != 'ET_EXEC':
            raise ValueError('Expected a little-endian ELF32 ARM executable')
        attributes = {}
        section = elf.get_section_by_name('.ARM.attributes')
        if section is not None:
            for subsection in section.iter_subsections():
                for record in subsection.iter_subsubsections():
                    for attribute in record.iter_attributes():
                        attributes[attribute.tag] = attribute.value
        if attributes.get('TAG_CPU_ARCH_PROFILE', 77) not in (0, 77):
            raise ValueError('ELF architecture profile is not Arm M-profile')
        if selected.native_id == 0 and (
            attributes.get('TAG_CPU_ARCH', 0) > 12 or
            attributes.get('TAG_THUMB_ISA_USE', 0) > 1 or
            attributes.get('TAG_FP_ARCH', 0)):
            raise ValueError('ELF architecture attributes require a CPU beyond the selected RP2040 Cortex-M0+')
        if selected.native_id == 1 and startup == 'sdk' and (
                attributes.get('TAG_CPU_ARCH') != 17 or attributes.get('TAG_ABI_VFP_ARGS', 0) != 0):
            raise ValueError('Pico 2 SDK ELF requires Armv8-M Mainline and softfp ABI attributes')
        regions = ((selected.flash_base, selected.flash_size), (selected.ram_base, selected.ram_size))
        def contains(address, length):
            return isinstance(address, int) and isinstance(length, int) and length >= 0 and any(
                base <= address and address + length <= base + size for base, size in regions)
        count = 0
        for segment in elf.iter_segments():
            if segment['p_type'] != 'PT_LOAD':
                continue
            address, memory, load, size = (segment[key] for key in ('p_vaddr', 'p_memsz', 'p_paddr', 'p_filesz'))
            if size > memory or (memory and not contains(address, memory)) or (size and not contains(load, size)):
                raise ValueError(f'ELF load segment exceeds {selected.display_name} flash/SRAM bounds')
            if len(segment.data()) != size:
                raise ValueError('Truncated ELF load segment')
            count += 1
        if not count:
            raise ValueError('ELF has no load segments')
        return {'target': selected.identity, 'attributes': attributes, 'load_segments': count}
    except (ELFError, struct.error, IndexError, KeyError, TypeError) as error:
        raise ValueError(f'Invalid ELF image: {error}') from error


def validate_image(data: bytes, *, target=None, board=None, arm_profile=None, provenance=None, startup=None) -> dict:
    """Check container/profile identity before a caller replaces its engine."""
    selected = _target(target, board=board, arm_profile=arm_profile)
    if data.startswith(b'\x7fELF'):
        return validate_elf(data, target=selected, provenance=provenance, startup=startup)
    if selected.native_id == 1:
        from .rp2350_images import inspect_flash, uf2_flash
        if startup not in (None, 'rom'):
            raise ValueError('RP2350 raw/UF2 images require ROM startup')
        is_uf2=data[:4] == struct.pack('<I',0x0a324655)
        result=inspect_flash(uf2_flash(data) if is_uf2 else data)
        return {**result,'target':selected.identity,'container':'uf2' if is_uf2 else 'raw'}
    if data[:4] == struct.pack('<I', 0x0a324655):
        if len(data) % 512:
            raise ValueError('Malformed UF2 length')
        for offset in range(0, len(data), 512):
            if len(data) - offset < 512:
                raise ValueError('Truncated UF2 block')
            first, second, flags, address, size, number, count, family = struct.unpack_from('<8I', data, offset)
            if family == 0xe48bff5a:
                raise ValueError('RISC-V firmware is unsupported; select an Arm image')
            _rp2040_only(selected, 'UF2 loading')
            if (first, second) != (0x0a324655, 0x9e5d5157) or struct.unpack_from('<I', data, offset + 508)[0] != 0x0ab16f30:
                raise ValueError('Invalid UF2 block magic')
            if flags != 0x2000 or family != 0xe48bff56:
                raise ValueError('UF2 family does not match the selected RP2040 target')
            if size > 476 or not size or address < selected.flash_base or address + size > selected.flash_end:
                raise ValueError('UF2 payload exceeds target flash bounds')
        return {'target': selected.identity, 'container': 'uf2'}
    _rp2040_only(selected, 'Raw flash loading')
    if not 256 <= len(data) <= selected.flash_size:
        raise ValueError('Raw flash image exceeds the target size contract')
    return {'target': selected.identity, 'container': 'raw'}


def bootrom(image=None, *, target=None, board=None, arm_profile=None) -> bytes:
    selected=_target(target,board=board,arm_profile=arm_profile)
    if selected.native_id==1:
        from .rp2350_images import ROM_SHA256
        if image is None:
            image=os.environ.get('PICO2350_BOOTROM_PATH') or Path(__file__).resolve().parents[2]/'.tools/bootrom-rp2350-a2.bin'
        try:
            data=image if isinstance(image,bytes) else Path(image).read_bytes()
        except OSError as error:
            raise RuntimeError('Prepare the official RP2350 A2 ROM with tools/prepare_rp2350_bootrom.py or set PICO2350_BOOTROM_PATH') from error
        if len(data)!=32768 or hashlib.sha256(data).hexdigest()!=ROM_SHA256:
            raise ValueError('Boot ROM does not match the validated official RP2350 A2 image')
        return data
    if image is None:
        image = os.environ.get('PICO_BOOTROM_PATH')
        if image is None:
            image = Path(__file__).resolve().parents[2] / '.tools/bootrom-b2.bin'
    try:
        data = image if isinstance(image, bytes) else Path(image).read_bytes()
    except OSError as error:
        raise RuntimeError('Select the official B2 ROM binary or set PICO_BOOTROM_PATH; see docs/boot.md') from error
    if hashlib.sha256(data).hexdigest() != B2_SHA256:
        raise ValueError('Boot ROM does not match the validated official RP2040 B2 image')
    return data


def elf_flash(data: bytes, *, target=None, board=None, arm_profile=None) -> bytes:
    selected = _target(target, board=board, arm_profile=arm_profile)
    validate_elf(data, target=selected)
    from elftools.elf.elffile import ELFFile
    from elftools.common.exceptions import ELFError
    try:
        elf = ELFFile(BytesIO(data))
        if elf.elfclass != 32 or not elf.little_endian or elf['e_machine'] != 'EM_ARM' or elf['e_type'] != 'ET_EXEC':
            raise ValueError('Expected a little-endian ELF32 ARM executable')
        parts = []
        for segment in elf.iter_segments():
            if segment['p_type'] != 'PT_LOAD' or not segment['p_filesz']:
                continue
            address, size = segment['p_paddr'], segment['p_filesz']
            if size > segment['p_memsz'] or address < selected.flash_base or address + size > selected.flash_end:
                raise ValueError('ROM boot requires all initialized ELF segments to have flash load addresses')
            content = segment.data()
            if len(content) != size:
                raise ValueError('Truncated ELF load segment')
            parts.append((address - selected.flash_base, content))
        parts.sort()
        if not parts or parts[0][0] != 0 or (selected.native_id==0 and len(parts[0][1])<256):
            raise ValueError('ROM boot requires an image at the flash base (including boot2 for RP2040)')
        result = bytearray(b'\xff' * (parts[-1][0] + len(parts[-1][1])))
        end = 0
        for offset, content in parts:
            if offset < end:
                raise ValueError('Overlapping ELF flash load segments')
            result[offset:offset + len(content)] = content
            end = offset + len(content)
        if selected.native_id==1:
            from .rp2350_images import inspect_flash
            inspect_flash(bytes(result))
        return bytes(result)
    except (ELFError, struct.error, IndexError) as error:
        raise ValueError(f'Invalid ELF image: {error}') from error


def uf2(data: bytes, *, target=None, board=None, arm_profile=None) -> bytes:
    """Encode a flash binary as target-specific UF2, with 256-byte payloads."""
    selected=_target(target,board=board,arm_profile=arm_profile)
    if not 256 <= len(data) <= selected.flash_size:
        raise ValueError('Flash image exceeds target bounds')
    family=0xe48bff56
    if selected.native_id==1:
        from .rp2350_images import inspect_flash,ARM_S_FAMILY
        inspect_flash(data)
        family=ARM_S_FAMILY
    count = (len(data) + 255) // 256
    result = bytearray()
    for number in range(count):
        block = bytearray(512)
        struct.pack_into('<8I', block, 0, 0x0a324655, 0x9e5d5157, 0x2000,
                         selected.flash_base + 256 * number, 256, number, count, family)
        block[32:288] = data[number * 256:(number + 1) * 256].ljust(256, b'\xff')
        struct.pack_into('<I', block, 508, 0x0ab16f30)
        result.extend(block)
    return bytes(result)
