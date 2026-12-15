"""Target identity survives direct builds while later SDK/ROM paths remain gated."""
from pathlib import Path
import json
import shutil
import struct
import subprocess

import pytest

from conftest import make_elf
from rp2040_sim.build import (FirmwareBuild, SdkFirmwareBuild, compile_flags,
                             target_build_identity, sdk_cache_directory)
from rp2040_sim.images import bootrom, elf_flash, uf2, validate_elf, validate_image
from rp2040_sim.sdk_projects import BuildManifest, ProjectBuilder, SdkProjectSpec, digest
from rp2040_sim.sdk_tools import ToolchainProfile
from rp2040_sim.targets import get_target


def profile():
    return ToolchainProfile('/sdk', '/arm/bin/arm-none-eabi-gcc', ('cmake',), '/usr/bin/make',
        '/usr/bin/gcc', '/usr/bin/g++', '2.2.0', 'test gcc', 'cmake 3.25', '/libc.a', 'test-profile')


def project_root(tmp_path):
    root = tmp_path / 'source'
    root.mkdir()
    (root / 'CMakeLists.txt').write_text('project(example C)\n')
    return root


def manifest(tmp_path, target=None, *, schema=2, startup='sdk', rom_sha256=''):
    selected = target or get_target()
    elf = tmp_path / 'firmware.elf'
    elf.write_bytes(make_elf(bytes.fromhex('00be')))
    value = BuildManifest('session', 1, str(tmp_path), 'app', 'Debug', {}, {}, digest(elf), True,
        schema=schema, board=selected.board, chip=selected.chip, arm_profile=selected.arm_profile,
        startup=startup, model_version=selected.model_version, compiler_flags=selected.compiler_flags,
        rom_sha256=rom_sha256)
    if selected.native_id == 1 and startup == 'sdk':
        from dataclasses import replace
        from rp2040_sim.sdk_profile import RP2350_SDK_PROFILE
        value = replace(value, sdk_profile=RP2350_SDK_PROFILE)
    path = Path(str(elf) + '.manifest.json')
    path.write_text(json.dumps(value.to_dict()))
    return elf, path, value


def test_target_and_startup_identity_are_separate():
    pico = target_build_identity()
    pico2 = target_build_identity(get_target('pico2'))
    assert pico != pico2
    assert pico2['board'] == 'pico2' and pico2['arm_profile'] == 'rp2350-arm-s'
    assert '-mcpu=cortex-m33' in pico2['compiler_flags']
    assert target_build_identity(startup='sdk') != target_build_identity(startup='rom')
    assert target_build_identity(startup='rom', rom_sha256='a' * 64) != target_build_identity(startup='rom', rom_sha256='b' * 64)
    assert compile_flags()[:2] == ['-mcpu=cortex-m0plus', '-mthumb']


def test_standalone_sdk_cache_preserves_legacy_and_separates_contracts(tmp_path):
    assert sdk_cache_directory(tmp_path) == tmp_path / 'sdk-editor'
    paths = {sdk_cache_directory(tmp_path), sdk_cache_directory(tmp_path, startup='rom'),
             sdk_cache_directory(tmp_path, startup='rom', rom_sha256='a' * 64),
             sdk_cache_directory(tmp_path, startup='rom', rom_sha256='b' * 64),
             sdk_cache_directory(tmp_path, get_target('pico2'))}
    assert len(paths) == 5
    assert not list(tmp_path.iterdir())
    with pytest.raises(ValueError, match='startup'):
        sdk_cache_directory(tmp_path, startup='direct')


@pytest.mark.parametrize('builder', [SdkFirmwareBuild])
def test_pico2_wrong_rom_build_identity_rejected_before_process_or_output_mutation(tmp_path, monkeypatch, builder):
    def forbidden(*args, **kwargs):
        pytest.fail('Unsupported target invoked a subprocess')
    monkeypatch.setattr(subprocess, 'Popen', forbidden)
    output = tmp_path / 'missing' / 'program.elf'
    with pytest.raises(ValueError, match='pinned RP2350 A2'):
        builder(tmp_path / 'main.c', output, tmp_path / 'main.ld', target=get_target('pico2'), startup='rom',rom_sha256='a'*64)
    assert not output.parent.exists()



def test_pico2_direct_c_build_uses_target_flags_and_image_bounds(tmp_path):
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('ARM compiler required for direct C fixture')
    from rp2040_sim.targets import starter_source, starter_linker
    source, linker, output = tmp_path/'main.c', tmp_path/'direct.ld', tmp_path/'main.elf'
    source.write_text(starter_source('pico2'))
    linker.write_text(starter_linker('pico2'))
    job = FirmwareBuild(source, output, linker, target=get_target('pico2'))
    job.finish()
    info = validate_elf(output.read_bytes(), target=get_target('pico2'))
    assert info['attributes']['TAG_CPU_ARCH'] == 17
    assert '-mcpu=cortex-m33' in compile_flags(get_target('pico2'))


def test_pico2_toolchain_requires_sdk_before_compiler_probe(monkeypatch, tmp_path):
    monkeypatch.setenv('PICO_SDK_PATH', str(tmp_path/'missing-sdk'))
    monkeypatch.setattr('rp2040_sim.sdk_tools.executable', lambda *args: pytest.fail('Tool discovery ran'))
    with pytest.raises(ValueError, match='Phase|phase|SDK|not enabled|unavailable'):
        ToolchainProfile.discover(target=get_target('pico2'))


def test_sdk_cache_separates_chip_startup_rom_and_configuration(tmp_path):
    root = project_root(tmp_path)
    spec = SdkProjectSpec(str(root), 'app')
    options = {'cache_root': tmp_path / 'cache'}
    jobs = [ProjectBuilder(spec, profile(), **options),
            ProjectBuilder(spec, profile(), target=get_target('pico2'), **options),
            ProjectBuilder(spec, profile(), startup='rom', **options),
            ProjectBuilder(spec, profile(), startup='rom', rom_sha256='a' * 64, **options),
            ProjectBuilder(SdkProjectSpec(str(root), 'app', cache_variables={'EXTRA': 'ON'}), profile(), **options)]
    assert len({job.cache for job in jobs}) == len(jobs)
    assert not options['cache_root'].exists()
    for operation in (jobs[1].configure, jobs[1].build):
        with pytest.raises(ValueError, match='SDK toolchain profile'):
            operation()
    assert not options['cache_root'].exists()


def test_manifest_schema2_requires_and_matches_target_identity(tmp_path):
    elf, path, value = manifest(tmp_path, get_target('pico2'))
    assert BuildManifest.load(elf) is None
    loaded = BuildManifest.load(elf, target=get_target('pico2'), startup='sdk')
    assert loaded and loaded.target_identity == get_target('pico2').identity
    assert not loaded.matches_target(get_target())
    assert BuildManifest.load(elf, target=get_target('pico2'), startup='rom') is None
    data = value.to_dict()
    del data['arm_profile']
    path.write_text(json.dumps(data))
    assert BuildManifest.load(elf, target=get_target('pico2')) is None


def test_legacy_manifest_is_rp2040_only(tmp_path):
    elf, path, value = manifest(tmp_path, schema=1)
    data = value.to_dict()
    for key in ('board', 'chip', 'arm_profile', 'startup', 'model_version', 'compiler_flags', 'rom_sha256', 'cache_variables'):
        data.pop(key)
    path.write_text(json.dumps(data))
    assert BuildManifest.load(elf)
    assert BuildManifest.load(elf, target=get_target('pico2')) is None
    data.update(board='pico2', chip='rp2350a', arm_profile='rp2350-arm-s',
                compiler_flags=get_target('pico2').compiler_flags)
    path.write_text(json.dumps(data))
    assert BuildManifest.load(elf, target=get_target('pico2')) is None


def test_manifest_rom_and_model_identity_are_validated(tmp_path):
    elf, path, value = manifest(tmp_path, startup='rom', rom_sha256='a' * 64)
    assert BuildManifest.load(elf, startup='rom', rom_sha256='a' * 64)
    assert BuildManifest.load(elf, startup='rom', rom_sha256='b' * 64) is None
    for changes in ({'model_version': True}, {'schema': True}, {'compiler_flags': ['-mcpu=cortex-m33']},
                    {'rom_sha256': 'bad'}, {'toolchain': {'board': 'pico2'}},
                    {'cache_variables': {'PICO_BOARD': 'pico2'}}):
        path.write_text(json.dumps({**value.to_dict(), **changes}))
        assert BuildManifest.load(elf) is None


def test_explicit_pico2_elf_uses_larger_ram_without_auto_identification():
    data = bytearray(make_elf(bytes.fromhex('00be'), ram=b'\0' * 4))
    # Second PT_LOAD has explicit initialized SRAM at an RP2350-only address.
    struct.pack_into('<II', data, 52 + 32 + 8, 0x20070000, 0x20070000)
    assert validate_elf(bytes(data), target=get_target('pico2'))['target'] == get_target('pico2').identity
    with pytest.raises(ValueError, match='bounds'):
        validate_elf(bytes(data))
    with pytest.raises(ValueError, match='contradicts'):
        validate_elf(bytes(data), target=get_target('pico2'), provenance={'board': 'pico'})
    struct.pack_into('<II', data, 52 + 32 + 8, 0x20081FFE, 0x20081FFE)
    with pytest.raises(ValueError, match='bounds'):
        validate_elf(bytes(data), target=get_target('pico2'))


def test_riscv_elf_and_uf2_are_unconditionally_rejected():
    elf = bytearray(make_elf(bytes.fromhex('00be')))
    struct.pack_into('<H', elf, 18, 243)
    for selected in (get_target(), get_target('pico2')):
        with pytest.raises(ValueError, match='RISC-V'):
            validate_elf(bytes(elf), target=selected)
        image = bytearray(uf2(b'\0' * 256))
        struct.pack_into('<I', image, 28, 0xe48bff5a)
        with pytest.raises(ValueError, match='RISC-V'):
            validate_image(bytes(image), target=selected)


def test_rp2350_missing_rom_and_invalid_containers_are_rejected():
    selected = get_target('pico2')
    with pytest.raises(RuntimeError,match='RP2350 A2'):
        bootrom('/absent',target=selected)
    for operation in (lambda: elf_flash(b'invalid', target=selected),
                      lambda: uf2(b'\0' * 256, target=selected),
                      lambda: validate_image(uf2(b'\0' * 256), target=selected),
                      lambda: validate_image(b'\0' * 256, target=selected)):
        with pytest.raises(ValueError):
            operation()


def test_compiler_attributes_reject_m33_on_rp2040(tmp_path):
    cc = shutil.which('arm-none-eabi-gcc')
    if not cc:
        pytest.skip('ARM cross compiler required for independent ELF attribute fixture')
    source = tmp_path / 'start.S'
    source.write_text('.syntax unified\n.thumb\n.global _start\n.thumb_func\n_start:\n bkpt #0\n')
    output = tmp_path / 'm33.elf'
    subprocess.run([cc, *get_target('pico2').compiler_flags, '-nostdlib', '-Wl,-Ttext=0x10000000',
                    '-Wl,--entry=_start', str(source), '-o', str(output)], check=True, capture_output=True)
    data = output.read_bytes()
    assert validate_elf(data, target=get_target('pico2'))['attributes']['TAG_CPU_ARCH'] == 17
    with pytest.raises(ValueError, match='architecture attributes'):
        validate_elf(data)
