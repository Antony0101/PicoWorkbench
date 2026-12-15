"""Acceptance of the separate, shipped Pico 2 Arm UART runtime."""
from contextlib import closing
import hashlib
import json
import shutil

import pytest

from rp2040_sim import demo
from rp2040_sim.controller import Simulation
from rp2040_sim.engine import Engine, SimulationError
from rp2040_sim.images import bootrom, validate_image
from rp2040_sim.project import Project
from rp2040_sim.project_files import save_folder
from rp2040_sim.rp2350_images import ROM_SHA256
from rp2040_sim.targets import get_target
from test_runtime_tools import execute, file_job


@pytest.fixture
def pico2():
    try:bootrom(board='pico2')
    except RuntimeError:pytest.skip('Prepare the pinned A2 ROM')
    with closing(Simulation(Project.micropython('pico2'))) as sim:
        sim.load(demo.image('micropython',board='pico2'))
        yield sim


def test_profile_identity_memory_and_wrong_chip_rejection():
    metadata=demo.provenance(board='pico2');target=get_target('pico2')
    data=demo.image('micropython',target=target)
    assert metadata['uf2_sha256']==hashlib.sha256(data).hexdigest()
    assert data!=demo.image('micropython')
    assert metadata['rom_sha256']==ROM_SHA256
    assert metadata['model_version']==target.model_version
    assert metadata['build_identity']['platform']=='rp2350-arm-s'
    assert metadata['build_identity']['git_tag']=='v1.26.1'
    assert metadata['filesystem_offset']==1024*1024
    assert metadata['filesystem_size']==3*1024*1024
    memory=metadata['memory_symbols']
    assert target.ram_base<=memory['__GcHeapStart']<memory['__GcHeapEnd']<=memory['__StackBottom']<memory['__StackTop']<=target.ram_end
    assert validate_image(data,board='pico2',startup='rom')['target']==target.identity
    with pytest.raises(ValueError,match='family'):validate_image(data,board='pico')
    with pytest.raises(ValueError,match='target-specific'):demo.image('blink',board='pico2')
    with Engine(board='pico2') as e:
        with pytest.raises((ValueError,SimulationError),match='family'):e.load(demo.image('micropython'),startup='rom')
        assert not e.snapshot().loaded


def test_heap_clock_and_python_profile(pico2):
    transfer,_=execute(pico2,'''import gc, machine, sys
print("heap", gc.mem_free() > 400000)
print("clock", machine.freq())
machine.freq(125000000)
print("changed", machine.freq())
print("implementation", sys.implementation.name)
try:
 import _thread
except ImportError:
 print("threads disabled")
''')
    assert b'heap True' in transfer.stdout
    assert b'clock 150000000' in transfer.stdout
    assert b'changed 125000000' in transfer.stdout
    assert b'implementation micropython' in transfer.stdout
    assert b'threads disabled' in transfer.stdout
    assert not pico2.engine.faults().cfsr


def test_binary_unicode_files_reset_export_and_reopen(pico2,tmp_path):
    execute(pico2,'print("ready")\n')
    data=bytes(range(256))*2+b'\x00\x04\xff'
    file_job(pico2,'mkdir','/lib')
    file_job(pico2,'upload','/lib/μ.bin',data=data)
    entries=file_job(pico2,'list','/lib').value['entries']
    assert entries[0]['name']=='μ.bin' and entries[0]['size']==len(data)
    assert file_job(pico2,'read','/lib/μ.bin').value==data
    file_job(pico2,'rename','/lib/μ.bin',destination='/lib/saved.bin')
    image=pico2.engine.flash_image()
    assert all(pico2.engine.peek(base+1024*1024,256)==image[1024*1024:1024*1024+256]
               for base in (0x10000000,0x14000000,0x1c000000))
    path=tmp_path/'flash.bin';path.write_bytes(image)
    pico2.reset();execute(pico2,'print("reset")\n')
    assert file_job(pico2,'read','/lib/saved.bin').value==data
    pico2.load(path);execute(pico2,'print("reopen")\n')
    assert file_job(pico2,'read','/lib/saved.bin').value==data
    file_job(pico2,'delete','/lib/saved.bin');file_job(pico2,'delete','/lib')


def test_portable_folder_contains_correct_runtime_and_provenance(tmp_path):
    project=Project.micropython('pico2')
    folder=tmp_path/'saved';folder.mkdir()
    save_folder(project,folder,demo.source('micropython',board='pico2'))
    moved=tmp_path/'moved';shutil.move(folder,moved)
    reopened=Project.load(moved/'circuit.json')
    assert reopened.board=='pico2' and reopened.startup=='rom' and reopened.builtin=='micropython'
    assert (moved/'main.py').read_text()==demo.source('micropython',board='pico2')
    assert (moved/'firmware.uf2').read_bytes()==demo.image('micropython',board='pico2')
    assert json.loads((moved/'firmware.uf2.provenance.json').read_text())==demo.provenance(board='pico2')
    assert not (moved/'direct.ld').exists()
