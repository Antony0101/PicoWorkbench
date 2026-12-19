"""SD protocol, persistence, and host tools operate on the same sectors."""
from binascii import crc_hqx
from contextlib import closing
import shutil
import subprocess

import pytest

from rp2040_sim import demo
from rp2040_sim.controller import Simulation
from rp2040_sim.project import Component, Project
from rp2040_sim.project_files import save_folder
from rp2040_sim.sd_storage import SDConfig, CHUNK, SIZES
from rp2040_sim.sdcard import SDCard, crc7


def device(tmp_path, size=128):
    p = Project(components=[Component('sd', 'sdcard', sd=SDConfig(size))])
    p.save(tmp_path/'circuit.json')
    return SDCard(p.components[0].sd)


def command(card, number, arg=0, bad=False):
    cmd = bytes([0x40 | number]) + arg.to_bytes(4, 'big')
    for b in cmd + bytes([crc7(cmd) ^ (2 if bad else 0)]):
        assert card.exchange(b) == 255
    if number == 12:
        assert card.exchange(255) == 255
    return card.exchange(255)


def read(card, n):
    return bytes(card.exchange(255) for _ in range(n))


def setup(card):
    for i in range(10):
        assert not card.select(1, False)
    assert card.select(2, True)
    assert command(card, 0, bad=True) == 9
    assert command(card, 0) == 1
    assert command(card, 8, 0x1aa) == 1
    assert read(card, 4) == b'\0\0\x01\xaa'
    assert command(card, 55) == 1
    card.select(3, False)
    card.select(4, True)
    assert command(card, 41, 1 << 30) == 0
    assert command(card, 58) == 0
    assert read(card, 4)[0] == (192 if card.high_capacity else 128)
    assert command(card, 16, 512) == 0


def send(card, data, token=0xfe, bad=False):
    crc = crc_hqx(data, 0) ^ int(bad)
    for v in bytes([token])+data+crc.to_bytes(2, 'big'):
        assert card.exchange(v) == 255
    result = card.exchange(255)
    assert read(card, 3) == b'\0\0\xff'
    return result


def receive(card, n=512):
    assert read(card, 2) == b'\xff\xfe'
    data = read(card, n)
    assert read(card, 2) == crc_hqx(data, 0).to_bytes(2, 'big')
    return data


@pytest.mark.parametrize('size', SIZES)
def test_init_registers_and_addressing(tmp_path, size):
    card = device(tmp_path, size)
    assert card.exchange(64) == 255
    setup(card)
    assert command(card, 9) == 0
    csd = receive(card, 16)
    assert crc7(csd[:-1]) == csd[-1]
    bits = int.from_bytes(csd, 'big')
    if card.high_capacity:
        sectors = (((bits >> 48) & 0x3fffff)+1)*1024
    else:
        sectors = (((bits >> 62) & 4095)+1) << (((bits >> 47) & 7)+2)
    assert sectors == size*2048
    assert command(card, 10) == 0 and receive(card, 16) == card.cid
    assert command(card, 16, 127) == 64
    scale = 1 if card.high_capacity else 512
    assert command(card, 17, sectors*scale) == 0x20
    if not card.high_capacity:
        assert command(card, 17, 1) == 0x20
    assert command(card, 24, (sectors-1)*scale) == 0
    assert send(card, b'X'*512) == 5
    assert command(card, 17, (sectors-1)*scale) == 0
    assert receive(card) == b'X'*512
    assert card.media.path.stat().st_blocks*512 < CHUNK


def test_multiblock_crc_stop_erase_protection(tmp_path):
    card = device(tmp_path)
    setup(card)
    assert command(card, 59, 1) == 0
    assert command(card, 18, bad=True) == 8
    assert command(card, 55) == command(card, 23, 2) == 0
    assert command(card, 25, 512) == 0
    assert send(card, b'!'*512, 252, bad=True) == 11
    assert send(card, b'A'*512, 252) == 5
    assert send(card, b'B'*512, 252) == 5
    assert card.exchange(253) == 255
    assert read(card, 3) == b'\xff\0\xff'
    assert command(card, 18, 512) == 0
    assert receive(card) == b'A'*512
    assert receive(card) == b'B'*512
    assert command(card, 12) == 0
    assert read(card, 2) == b'\0\xff'
    assert card.reads == card.writes == 2
    assert command(card, 18, 512) == 0
    assert receive(card) == b'A'*512
    assert card.exchange(255) == 255
    assert command(card, 12) == 0
    assert read(card, 2) == b'\0\xff'
    assert command(card, 38) == 0x10
    assert command(card, 32, 512) == command(card, 33, 1024) == command(card, 38) == 0
    read(card, 3)
    assert card.media.read(1, 2) == b'\xff'*1024
    assert card.erased == 2
    card.manage('eject')
    card.manage('protect', enabled=True)
    card.manage('insert')
    setup(card)
    assert command(card, 24) == 0
    assert send(card, b'!'*512) == 13
    assert command(card, 13) == 0 and card.exchange(255) & 32
    assert card.media.read(0) == bytes(512)
    assert card.crc_errors == 4


def test_early_cs_release_and_removal(tmp_path):
    card = device(tmp_path)
    setup(card)
    assert command(card, 24) == 0
    card.exchange(254)
    read(card, 300)
    card.select(6, True)  # CS pulse between SPI bytes
    assert command(card, 24) == 0
    card.exchange(254)
    read(card, 513)
    card.manage('eject')
    assert card.exchange(0) == 255
    assert card.media.read(0) == bytes(512)
    card.manage('insert')
    assert card.idle
    setup(card)
    assert command(card, 24) == 0
    card.select(5, False)
    card.select(6, True)
    assert send(card, bytes(range(256))*2) == 5


@pytest.mark.parametrize('size, fmt', [(16,16), (128,32), (4096,32)])
def test_fat_round_trip(tmp_path, size, fmt):
    card = device(tmp_path, size)
    with pytest.raises(ValueError, match='Eject'):
        card.manage('format', fmt=fmt)
    card.manage('eject')
    card.manage('format', fmt=fmt)
    before = card.manage('list')
    assert before['fat'] == fmt
    card.manage('mkdir', path='/logs')
    source = tmp_path/'input'
    source.write_bytes(bytes(range(256))*513)
    card.manage('upload', path='/logs/long file.bin', host=source)
    card.manage('rename', path='/logs/long file.bin', new='/logs/new.bin')
    assert card.manage('list', path='/logs')['items'] == [['new.bin', source.stat().st_size, False]]
    assert card.manage('preview', path='/logs/new.bin') == source.read_bytes()[:8192]
    card.manage('download', path='/logs/new.bin', host=tmp_path/'out')
    assert (tmp_path/'out').read_bytes() == source.read_bytes()
    card.manage('create', path='/read me.txt', data=b'hello')
    with pytest.raises(ValueError):
        card.manage('delete', path='/logs')
    card.manage('delete', path='/logs/new.bin')
    card.manage('delete', path='/logs')
    card.manage('insert')
    assert card.manage('preview', path='/read me.txt') == b'hello'
    card.manage('eject')
    card.manage('replace', path='/read me.txt', data=b'changed')
    assert card.manage('edit_text', path='/read me.txt') == b'changed'
    card.manage('insert')
    with pytest.raises(ValueError):
        card.manage('delete', path='/read me.txt')
    if shutil.which('fsck.fat'):
        subprocess.run(['fsck.fat','-n',card.media.path], check=True)


def test_mbr_and_unformatted_card(tmp_path):
    card = device(tmp_path)
    card.manage('eject')
    with pytest.raises(ValueError,match='Unformatted'):
        card.manage('list')
    with pytest.raises(ValueError):
        card.manage('write', sector=0, data=b'bad')
    subdir = tmp_path/'sub'
    subdir.mkdir()
    volume = device(subdir, 16)
    volume.manage('eject')
    volume.manage('format', fmt=16)
    volume.manage('create', path='/inner.txt', data=b'partition')
    mbr = bytearray(512)
    mbr[450] = 6
    mbr[454:458] = (2048).to_bytes(4, 'little')
    mbr[458:462] = volume.media.sectors.to_bytes(4, 'little')
    mbr[510:] = b'\x55\xaa'
    card.media.write(0,mbr)
    card.media.write(2048,volume.media.read(0,2048))
    assert card.manage('preview', path='/inner.txt') == b'partition'


def test_save_as_reset_import_and_recording(tmp_path):
    p = Project(components=[Component('sd', 'sdcard', sd=SDConfig(4096))])
    first, second = tmp_path/'a', tmp_path/'b'
    first.mkdir()
    second.mkdir()
    with closing(Simulation(p)) as sim:
        sim.load(demo.image())
        card = sim.cards['sd']
        card.manage('eject')
        card.manage('write',sector=10,data=b'X'*512)
        with pytest.raises(ValueError, match='Reset'):
            sim.export_recording(tmp_path/'invalid.json')
        saved = save_folder(p,first,'test')
        sim.reset()
        assert not sim.cards['sd'].inserted
        sim.cards['sd'].manage('insert')
        sim.reset()
        recording = tmp_path/'r.json'
        sim.export_recording(recording)
        sim.cards['sd'].media.write(1,b'Z'*512)
        with pytest.raises(ValueError,match='different circuit'):
            sim.replay(recording,1000)
        save_folder(saved,second,'test')
        sim.cards['sd'].media.write(10,b'Y'*512)
    for folder, expected in ((first,b'X'),(second,b'Y')):
        assert (folder/'storage/sd.img').stat().st_blocks*512 < 8*CHUNK
        with closing(Simulation(Project.load(folder))) as restored:
            card = restored.cards['sd']
            assert card.media.read(10) == expected*512
    card.manage('eject')
    card.manage('import',host=first/'storage/sd.img')
    card.manage('write',sector=10,data=b'Q'*512)
    with closing(Simulation(Project.load(first))) as original:
        assert original.cards['sd'].media.read(10) == b'X'*512
    bad = tmp_path/'bad.img'
    bad.write_bytes(b'malformed')
    with pytest.raises(ValueError):
        card.manage('import',host=bad)
    assert card.media.read(10) == b'Q'*512
    (second/'storage/sd.img').unlink()
    with pytest.raises(ValueError,match='Missing'):
        Simulation(Project.load(second))
    assert not (second/'storage/sd.img').exists()
    with pytest.raises(ValueError):
        SDConfig(image='../outside.img')


def test_sector_file_round_trip(tmp_path):
    card = device(tmp_path)
    host = tmp_path/'sector.bin'
    with pytest.raises(ValueError, match='active SD image'):
        card.manage('export_sector', host=card.media.path, sector=10)
    card.manage('eject')
    host.write_bytes(b'Z'*513)
    with pytest.raises(ValueError, match='512'):
        card.manage('import_sector', host=host, sector=10)
    assert card.media.read(10) == bytes(512)
    host.write_bytes(b'Z'*512)
    card.manage('import_sector', host=host, sector=10)
    card.manage('insert')
    card.manage('export_sector', host=tmp_path/'out.bin', sector=10)
    assert (tmp_path/'out.bin').read_bytes() == b'Z'*512
    card.manage('export', host=tmp_path/'out.img')
    with (tmp_path/'out.img').open('rb') as f:
        f.seek(10*512)
        assert f.read(512) == host.read_bytes()
