"""Independent PICOBIN/UF2 container and native transactional-load oracles."""
import hashlib
import os
from pathlib import Path
import struct

import pytest

from rp2040_sim import _native
from rp2040_sim.engine import Engine
from rp2040_sim.rp2350_images import inspect_flash, uf2_flash, ROM_SHA256

ROOT=Path(__file__).resolve().parents[1]


def flash_image():
    image=bytearray(256)
    struct.pack_into('<2I',image,0,0x20082000,0x10000081)
    struct.pack_into('<H',image,0x80,0xbe00)
    struct.pack_into('<5I',image,0x90,0xffffded3,0x10210142,0x1ff,0,0xab123579)
    return image


def container(image, family=0xe48bff59):
    count=(len(image)+255)//256
    blocks=[]
    for n in range(count):
        block=bytearray(512)
        struct.pack_into('<8I',block,0,0x0a324655,0x9e5d5157,0x2000,0x10000000+256*n,256,n,count,family)
        block[32:288]=image[n*256:(n+1)*256].ljust(256,b'\xff')
        struct.pack_into('<I',block,508,0x0ab16f30)
        blocks.append(bytes(block))
    return blocks


@pytest.fixture(scope='module')
def rom():
    path=Path(os.environ.get('PICO_RP2350_BOOTROM_PATH',ROOT/'.tools/bootrom-rp2350-a2.bin'))
    if not path.is_file():pytest.skip('Prepare the official RP2350 A2 ROM locally')
    data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==ROM_SHA256
    return data


def test_minimal_image_and_out_of_order_duplicate_uf2():
    image=flash_image()
    result=inspect_flash(image)
    assert result['image_type']==0x1021 and result['entry']==0x10000081
    assert result['vector_table']==0x10000000 and result['stack']==0x20082000 and result['blocks']==1
    image.extend(bytes(256));blocks=container(image)
    assert uf2_flash(blocks[1]+blocks[0]+blocks[1])==bytes(image)


@pytest.mark.parametrize('offset,value',[(0,0),(0,0x20082004),(4,0x10000080),(4,0x10400001),
    (0x94,0x11210142),(0x94,0x10110142),(0x94,0x21_0142),(0x94,0x10210042),
    (0x98,0x2ff),(0x9c,4),(0x9c,0xfffffffc),(0xa0,0),
    (0x94,0x10210147),(0x94,0x10210109),(0x94,0x10210106),
    (0x94,0x1021010a),(0x94,0x10210144)])
def test_malformed_and_unsupported_picobin_never_replaces_engine(rom,offset,value):
    image=flash_image();struct.pack_into('<I',image,offset,value)
    with pytest.raises(ValueError):inspect_flash(image)
    with Engine(board='pico2') as engine:
        before=engine.snapshot();memory=engine.peek(0x10000000,256)
        assert _native.lib.sim_load_flash(engine.handle,bytes(image),len(image),rom,len(rom))<0
        assert engine.snapshot()==before and engine.peek(0x10000000,256)==memory


@pytest.mark.parametrize('family',[0xe48bff56,0xe48bff57,0xe48bff5a,0xe48bff5b,0])
def test_wrong_uf2_family_is_rejected_by_python_and_native(rom,family):
    data=container(flash_image(),family)[0]
    with pytest.raises(ValueError):uf2_flash(data)
    with Engine(board='pico2') as engine:
        before=engine.snapshot()
        assert _native.lib.sim_load_uf2(engine.handle,data,len(data),rom,len(rom))<0
        assert engine.snapshot()==before


@pytest.mark.parametrize('offset,value',[(0,0),(8,0x2001),(12,0x10000001),(16,255),
    (20,2),(24,0),(24,16385),(508,0)])
def test_invalid_uf2_headers_are_transactional(rom,offset,value):
    data=bytearray(container(flash_image())[0]);struct.pack_into('<I',data,offset,value)
    with pytest.raises(ValueError):uf2_flash(data)
    with Engine(board='pico2') as engine:
        before=engine.snapshot()
        assert _native.lib.sim_load_uf2(engine.handle,bytes(data),len(data),rom,len(rom))<0
        assert engine.snapshot()==before


def test_rom_pin_rejects_changed_bytes_before_image_replacement(rom):
    image=bytes(flash_image())
    for offset in (0,4,0x13,0x100,0x7e00,0x7fff):
        changed=bytearray(rom);changed[offset]^=1
        with Engine(board='pico2') as engine:
            before=engine.snapshot()
            assert _native.lib.sim_load_flash(engine.handle,image,len(image),bytes(changed),len(changed))<0
            assert engine.snapshot()==before
    with Engine(board='pico2') as engine:
        assert _native.lib.sim_load_flash(engine.handle,image,len(image),rom,len(rom))==0
        state=engine.snapshot()
        assert state.registers[15]==0x88 and state.registers[13]==0xf0000000 and state.instructions==0


def test_native_uf2_loader_starts_at_rom_reset_not_application(rom):
    data=container(flash_image())[0]
    with Engine(board='pico2') as engine:
        assert _native.lib.sim_load_uf2(engine.handle,data,len(data),rom,len(rom))==0
        assert engine.snapshot().registers[15]==0x88
        assert engine.peek(0x10000000,256)==bytes(flash_image())


@pytest.mark.parametrize('size',[0,4,255,4*1024*1024+1])
def test_flash_size_bounds(size):
    with pytest.raises(ValueError):inspect_flash(bytes(size))
