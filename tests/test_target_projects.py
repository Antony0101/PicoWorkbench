"""Target metadata, legacy migration and portable target-specific project saves."""
from dataclasses import FrozenInstanceError, replace
import json
import struct

import pytest

from conftest import make_elf
from rp2040_sim import demo
from rp2040_sim.project import Project
from rp2040_sim.project_files import save_folder
from rp2040_sim.targets import get_target, resolve_target, starter_linker, starter_source


def test_chip_and_board_geometry_are_explicit_and_immutable():
    pico, pico2 = get_target(), get_target('pico2')
    assert (pico.board, pico.chip, pico.arm_profile, pico.native_id) == ('pico', 'rp2040', 'rp2040-arm', 0)
    assert (pico2.board, pico2.chip, pico2.arm_profile, pico2.native_id) == ('pico2', 'rp2350a', 'rp2350-arm-s', 1)
    assert (pico.ram_end, pico.flash_size, pico.max_clock_hz) == (0x20042000, 2 * 1024 * 1024, 133_000_000)
    assert (pico2.ram_end, pico2.flash_size, pico2.max_clock_hz) == (0x20082000, 4 * 1024 * 1024, 150_000_000)
    assert (pico2.irq_count, pico2.irq_banks, pico2.pwm_slices, pico2.pio_blocks,
            pico2.dma_channels, pico2.dma_irq_count, pico2.timer_count) == (52, 2, 12, 3, 16, 4, 2)
    assert pico.gpio_count == pico2.gpio_count == 30
    assert pico.execution_supported and pico2.execution_supported
    assert pico2.model_version == 14 and pico2.startup_modes == ('direct', 'sdk', 'rom')
    assert pico.identity != pico2.identity
    with pytest.raises(FrozenInstanceError):
        pico2.flash_size = pico.flash_size


@pytest.mark.parametrize('board,profile', [
    ('pico2', 'rp2040-arm'), ('pico', 'rp2350-arm-s'),
    ('pico2', 'rp2350-riscv'), ('pico2', 'rp2350-arm-ns'),
    ('unknown', None), ('', None), (False, None), ('pico2', False),
])
def test_invalid_or_contradictory_targets_are_rejected(board, profile):
    with pytest.raises(ValueError):
        get_target(board, profile)
    with pytest.raises(ValueError):
        resolve_target(board=board, arm_profile=profile)


def test_normalization_rejects_forged_or_conflicting_descriptors():
    pico2 = get_target('pico2')
    assert resolve_target(pico2) is pico2
    assert resolve_target('pico2') is pico2
    assert resolve_target(board='pico2', arm_profile='rp2350-arm-s') is pico2
    with pytest.raises(ValueError, match='descriptor'):
        resolve_target(replace(pico2, flash_size=1))
    with pytest.raises(ValueError, match='disagree'):
        resolve_target(pico2, board='pico')
    with pytest.raises(ValueError):
        resolve_target(pico2, arm_profile='rp2040-arm')


def test_schema1_is_rp2040_and_new_save_is_explicit_schema2(tmp_path):
    path = tmp_path / 'legacy.json'
    path.write_text(json.dumps({'schema': 1, 'board': 'pico', 'name': 'Legacy'}))
    project = Project.load(path)
    assert project.target is get_target()
    project.save(path)
    document = json.loads(path.read_text())
    assert (document['schema'], document['board'], document['arm_profile']) == (2, 'pico', 'rp2040-arm')
    assert Project.load(path).target is get_target()


@pytest.mark.parametrize('document', [
    {'schema': 1, 'board': 'pico2'},
    {'schema': 1, 'board': 'pico', 'arm_profile': 'rp2040-arm'},
    {'schema': True, 'board': 'pico'},
    {'schema': 2, 'board': 'pico2'},
    {'schema': 2, 'board': 'pico2', 'arm_profile': None},
    {'schema': 2, 'board': 'pico2', 'arm_profile': 'rp2040-arm'},
    {'schema': 2, 'board': 'pico2', 'arm_profile': 'rp2350-riscv'},
    {'schema': 2, 'board': 'pico2', 'arm_profile': 'rp2350-arm-s', 'chip': 'rp2040'},
])
def test_unsupported_schema_and_profile_metadata_are_rejected(tmp_path, document):
    path = tmp_path / 'invalid.json'
    path.write_text(json.dumps(document))
    with pytest.raises(ValueError):
        Project.load(path)


def test_pico2_new_project_has_target_source_but_no_bundled_firmware():
    project = Project.for_board('pico2')
    project.validate()
    assert project.builtin == project.firmware == project.bootrom == ''
    assert project.source_text == starter_source(project.target)
    assert '0x20082000u' in project.source_text
    assert project.endpoints() == Project().endpoints()
    assert all(endpoint.startswith('pico:GP') for endpoint in project.endpoints())
    project.builtin = 'blink'
    with pytest.raises(ValueError, match='no bundled firmware'):
        project.validate()


def test_virtual_clock_limit_comes_from_the_chip():
    project = Project.for_board('pico2')
    project.clock_hz = 150_000_000
    project.validate()
    project.clock_hz += 1
    with pytest.raises(ValueError, match='clock'):
        project.validate()
    project = Project.demo()
    project.clock_hz = 150_000_000
    with pytest.raises(ValueError, match='clock'):
        project.validate()


def test_pico2_folder_save_never_requests_rp2040_image_or_linker(tmp_path, monkeypatch):
    def wrong_target_fallback(*args):
        pytest.fail('Pico 2 attempted to fall back to an RP2040 asset')
    monkeypatch.setattr(demo, 'image', wrong_target_fallback)
    monkeypatch.setattr(demo, 'linker', wrong_target_fallback)
    project = Project.for_board('pico2')
    saved = save_folder(project, tmp_path, project.source_text)
    assert saved.target is get_target('pico2')
    assert saved.firmware == saved.bootrom == ''
    assert not list(tmp_path.glob('*.elf')) and not list(tmp_path.glob('*.uf2'))
    assert saved.resolve(saved.source).read_text() == project.source_text
    linker = saved.resolve(saved.linker).read_text()
    assert linker == starter_linker(project.target)
    assert 'LENGTH = 4M' in linker and 'LENGTH = 520K' in linker
    document = json.loads((tmp_path / 'circuit.json').read_text())
    assert document['board'] == 'pico2' and document['arm_profile'] == 'rp2350-arm-s'
    assert project.path is None and project.source_text is not None


def test_pico2_save_open_save_as_and_folder_move_preserve_target(tmp_path):
    first, second = tmp_path / 'first', tmp_path / 'second'
    first.mkdir(); second.mkdir()
    project = Project.for_board('pico2')
    source = project.source_text + '\n/* custom editor source */\n'
    saved = save_folder(project, first, source)
    (first / 'helper.h').write_text('/* project helper */\n')
    reopened = Project.load(first)
    assert reopened.arm_profile == 'rp2350-arm-s'
    copied = save_folder(reopened, second, source)
    assert copied.board == 'pico2' and (second / 'helper.h').is_file()
    moved = tmp_path / 'moved'
    second.rename(moved)
    restored = Project.load(moved)
    assert restored.target is get_target('pico2')
    assert restored.resolve(restored.source).read_text() == source
    assert restored.resolve(restored.linker).read_text() == starter_linker(restored.target)
    assert restored.firmware == ''


def _pico2_elf():
    image = bytearray(make_elf(b'\x00\xbe'))
    struct.pack_into('<I', image, 256, 0x20082000)
    return bytes(image)


def test_explicit_pico2_elf_is_copied_without_modifying_original(tmp_path):
    origin, destination = tmp_path / 'origin', tmp_path / 'destination'
    origin.mkdir(); destination.mkdir()
    image = origin / 'program.elf'
    image.write_bytes(_pico2_elf())
    project = Project.for_board('pico2')
    project.firmware = str(image)
    saved = save_folder(project, destination, project.source_text)
    assert image.read_bytes() == _pico2_elf()
    assert saved.resolve(saved.firmware).read_bytes() == _pico2_elf()
    assert saved.firmware == 'firmware.elf'


@pytest.mark.parametrize('kind', ['riscv', 'uf2', 'rom'])
def test_wrong_or_unsupported_image_does_not_replace_saved_project(tmp_path, kind):
    saved = save_folder(Project.for_board('pico2'), tmp_path, 'original source')
    before = (tmp_path / 'circuit.json').read_bytes()
    if kind == 'riscv':
        data = bytearray(_pico2_elf())
        struct.pack_into('<H', data, 18, 243)  # EM_RISCV
        path = tmp_path / 'wrong.elf'
        path.write_bytes(data)
        saved.firmware = str(path)
    elif kind == 'uf2':
        from rp2040_sim.images import uf2
        path = tmp_path / 'wrong.uf2'
        path.write_bytes(uf2(bytes(256)))
        saved.firmware = str(path)
    else:
        path = tmp_path / 'b2.bin'
        path.write_bytes(bytes(16384))
        saved.bootrom = str(path)
    with pytest.raises(ValueError):
        save_folder(saved, tmp_path, 'replacement source')
    assert (tmp_path / 'main.c').read_text() == 'original source'
    assert (tmp_path / 'circuit.json').read_bytes() == before


def test_pico2_save_rollback_retains_source_target_and_working_files(tmp_path, monkeypatch):
    import rp2040_sim.project_files as storage
    project = Project.for_board('pico2')
    saved = save_folder(project, tmp_path, project.source_text)
    before = (tmp_path / 'circuit.json').read_bytes()
    original_replace = storage.os.replace
    calls = []
    def fail_once(source, target):
        calls.append(target)
        if len(calls) == 2:
            raise OSError('disk full')
        return original_replace(source, target)
    monkeypatch.setattr(storage.os, 'replace', fail_once)
    saved.name = 'Edited name'
    with pytest.raises(OSError, match='disk full'):
        save_folder(saved, tmp_path, 'new source')
    assert saved.board == 'pico2' and saved.arm_profile == 'rp2350-arm-s'
    assert (tmp_path / 'main.c').read_text() == project.source_text
    assert (tmp_path / 'circuit.json').read_bytes() == before
    assert not list(tmp_path.glob('.picoworkbench-save-*'))
