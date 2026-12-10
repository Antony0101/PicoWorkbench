"""Firmware/ROM provenance must be checked before replacing a loaded program."""
from pathlib import Path
import hashlib
import json
import struct

import pytest

from conftest import make_elf
from rp2040_sim import demo, images
from rp2040_sim.engine import Engine, SimulationError
from rp2040_sim.sdk_projects import BuildManifest
from rp2040_sim.targets import get_target


def sha(data):
    return hashlib.sha256(data).hexdigest()


def metadata(data, *, startup='direct', rom_sha256=''):
    target = get_target()
    return {'schema': 2, 'board': target.board, 'chip': target.chip,
            'arm_profile': target.arm_profile, 'model_version': target.model_version,
            'compiler_flags': list(target.compiler_flags), 'startup': startup,
            'rom_sha256': rom_sha256, 'elf_sha256': sha(data)}


@pytest.fixture
def loaded():
    with Engine() as engine:
        engine.load(demo.image())
        engine.run(budget=11)
        yield engine


def state(engine):
    return engine.snapshot(), engine.peek(0x10000000, 64)


def fake_rom():
    # A local, independently bounded reset-vector fixture. The tests patch only
    # ROM discovery/validation; native replacement/loading remains real.
    result = bytearray(16384)
    struct.pack_into('<II', result, 0, 0x20041F00, 0x101)
    result[16:20] = b'Mu\x01\x03'
    result[0x100:0x104] = bytes.fromhex('2a2000be')
    return bytes(result)


def test_explicit_dict_wrong_firmware_hash_preserves_program(loaded):
    candidate = make_elf(bytes.fromhex('2a2000be'))
    provenance = {**metadata(candidate), 'elf_sha256': '0' * 64}
    before = state(loaded)
    with pytest.raises(SimulationError, match='manifest|hash|firmware'):
        loaded.load(candidate, provenance=provenance)
    assert state(loaded) == before


def test_explicit_manifest_object_wrong_firmware_hash_preserves_program(loaded, tmp_path):
    candidate = demo.image('sdk_uart')
    provenance = BuildManifest('session', 0, str(tmp_path), 'app', 'Debug', {}, {}, '0' * 64, True)
    before = state(loaded)
    with pytest.raises(SimulationError, match='manifest|hash|firmware'):
        loaded.load(candidate, startup='sdk', provenance=provenance)
    assert state(loaded) == before


def test_explicit_manifest_object_matching_firmware_loads(loaded, tmp_path):
    candidate = demo.image('sdk_uart')
    provenance = BuildManifest('session', 0, str(tmp_path), 'app', 'Debug', {}, {}, sha(candidate), True)
    loaded.load(candidate, startup='sdk', provenance=provenance)
    assert loaded.snapshot().loaded
    assert loaded.snapshot().instructions == 0
    assert loaded.cores().core[0].vtor == 0x10000100


def test_path_sidecar_wrong_hash_preserves_program(loaded, tmp_path):
    candidate = make_elf(bytes.fromhex('2a2000be'))
    path = tmp_path / 'replacement.elf'
    path.write_bytes(candidate)
    Path(str(path) + '.manifest.json').write_text(json.dumps({**metadata(candidate), 'elf_sha256': '0' * 64}))
    before = state(loaded)
    with pytest.raises(SimulationError, match='manifest|hash|firmware'):
        loaded.load(path)
    assert state(loaded) == before


def test_matching_path_sidecar_loads_new_firmware(loaded, tmp_path):
    candidate = make_elf(bytes.fromhex('2a2000be'))
    path = tmp_path / 'replacement.elf'
    path.write_bytes(candidate)
    Path(str(path) + '.manifest.json').write_text(json.dumps(metadata(candidate)))
    loaded.load(path)
    assert loaded.snapshot().loaded and loaded.snapshot().instructions == 0
    assert loaded.peek(0x10000008, 4) == bytes.fromhex('2a2000be')


def test_wrong_target_sidecar_preserves_program(loaded, tmp_path):
    candidate = make_elf(bytes.fromhex('2a2000be'))
    path = tmp_path / 'replacement.elf'
    path.write_bytes(candidate)
    target = get_target('pico2')
    provenance = {**metadata(candidate), 'board': target.board, 'chip': target.chip,
                  'arm_profile': target.arm_profile, 'compiler_flags': list(target.compiler_flags)}
    Path(str(path) + '.manifest.json').write_text(json.dumps(provenance))
    before = state(loaded)
    with pytest.raises(SimulationError, match='target|contradict'):
        loaded.load(path)
    assert state(loaded) == before


@pytest.mark.parametrize('startup', ['direct', 'sdk'])
def test_non_rom_startup_rejects_claimed_rom_identity(loaded, startup):
    candidate = demo.image('sdk_uart') if startup == 'sdk' else make_elf(bytes.fromhex('2a2000be'))
    provenance = metadata(candidate, startup=startup, rom_sha256='a' * 64)
    before = state(loaded)
    with pytest.raises(SimulationError, match='ROM|rom'):
        loaded.load(candidate, startup=startup, provenance=provenance)
    assert state(loaded) == before


@pytest.mark.parametrize('path_sidecar', [False, True])
def test_rom_hash_mismatch_rejected_before_native_replacement(loaded, monkeypatch, tmp_path, path_sidecar):
    candidate = demo.image('sdk_blink')
    rom = fake_rom()
    monkeypatch.setattr(images, 'bootrom', lambda *_args, **_kwargs: rom)
    provenance = metadata(candidate, startup='rom', rom_sha256='a' * 64)
    assert provenance['rom_sha256'] != sha(rom)
    before = state(loaded)
    if path_sidecar:
        path = tmp_path / 'replacement.elf'
        path.write_bytes(candidate)
        Path(str(path) + '.manifest.json').write_text(json.dumps(provenance))
        action = lambda: loaded.load(path, startup='rom')
    else:
        action = lambda: loaded.load(candidate, startup='rom', provenance=provenance)
    with pytest.raises(SimulationError, match='ROM|rom'):
        action()
    assert state(loaded) == before


def test_matching_rom_identity_loads_with_local_fixture(loaded, monkeypatch):
    candidate = demo.image('sdk_blink')
    rom = fake_rom()
    monkeypatch.setattr(images, 'bootrom', lambda *_args, **_kwargs: rom)
    loaded.load(candidate, startup='rom', provenance=metadata(candidate, startup='rom', rom_sha256=sha(rom)))
    assert loaded.snapshot().loaded and loaded.snapshot().instructions == 0
    assert loaded.peek(0, len(rom)) == rom
    assert loaded.peek(0x10000000, 256) == images.elf_flash(candidate)[:256]


@pytest.mark.parametrize('declared', [None, ''])
def test_schema2_rom_requires_known_rom_identity(loaded, monkeypatch, declared):
    candidate = demo.image('sdk_blink')
    rom = fake_rom()
    monkeypatch.setattr(images, 'bootrom', lambda *_args, **_kwargs: rom)
    provenance = metadata(candidate, startup='rom')
    if declared is None:
        provenance.pop('rom_sha256')
    else:
        provenance['rom_sha256'] = declared
    before = state(loaded)
    with pytest.raises(SimulationError, match='ROM|rom'):
        loaded.load(candidate, startup='rom', provenance=provenance)
    assert state(loaded) == before


def test_legacy_schema1_unknown_rom_hash_remains_compatible(loaded, monkeypatch):
    candidate = demo.image('sdk_blink')
    rom = fake_rom()
    monkeypatch.setattr(images, 'bootrom', lambda *_args, **_kwargs: rom)
    provenance = {'schema': 1, 'elf_sha256': sha(candidate)}
    loaded.load(candidate, startup='rom', provenance=provenance)
    assert loaded.snapshot().loaded
    assert loaded.peek(0, len(rom)) == rom
