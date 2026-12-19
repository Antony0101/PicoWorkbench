"""Boot actual ARM programs, including MicroPython's two-channel SPI DMA path."""
from contextlib import closing
from pathlib import Path
import shutil

import pytest

from rp2040_sim import demo
from rp2040_sim.build import build, ROOT
from rp2040_sim.controller import Simulation
from rp2040_sim.engine import Stop
from rp2040_sim.images import bootrom
from rp2040_sim.project import Project, Component
from rp2040_sim.repl import PythonTransfer
from rp2040_sim.sd_storage import SDConfig
from rp2040_sim.targets import starter_linker


def example(name, board):
    project = Project.load(ROOT / f'examples/sdcard-{name}.json')
    project.board, project.arm_profile = board, None
    if name != 'micropython':
        project.builtin = 'blink' if board == 'pico' else ''
    return project


@pytest.mark.parametrize('board', ['pico', 'pico2'])
@pytest.mark.parametrize('index', [0, 1])
def test_raw_firmware_and_shared_bus(tmp_path, board, index):
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('ARM compiler required')
    project = example('raw-c', board)
    source = project.resolve(project.source).read_text()
    pins = [19, 16, 18]
    if index:
        pins = [11, 8, 10]
        for i, pin in enumerate(pins):
            project.wires[i][0] = f'pico:GP{pin}'
        source = source.replace('0x40080000u', '0x40088000u').replace('0x4003c000u', '0x40040000u')
        source = source.replace('p = 16; p <= 19', 'p = 8; p <= 11').replace('p == 17', 'p == 9')
        source = source.replace('1u << 17', '1u << 9')
        project.wires[3][0] = 'pico:GP9'
        project.components[0].sd = SDConfig(4096)
    # A second card shares data pins but has an independent CS held high.
    source = source.replace('    success = check_sector();', '''
    R(IO + 5*8) = 5;
#ifdef __ARM_ARCH_8M_MAIN__
    R(0x40038004u + 5*4) = 0x58;
#endif
    R(DESELECT) = 1u << 5;
    R(ENABLE) = 1u << 5;
    success = check_sector();''')
    project.components.append(Component('other', 'sdcard'))
    for p, signal in zip(pins+[5], ('mosi','miso','sck','cs')):
        project.wires.append((f'pico:GP{p}', f'other:{signal}'))
    src, elf, ld = [tmp_path / name for name in ('test.c','test.elf','test.ld')]
    src.write_text(source)
    ld.write_text(starter_linker(board))
    build(src, elf, ld, board=board)
    project.save(tmp_path / 'circuit.json')
    with closing(Simulation(project)) as sim:
        sim.load(elf)
        assert sim.run(budget=200000) == Stop.BREAKPOINT
        card = sim.cards['sdcard0']
        assert card.reads == card.writes == 1
        assert card.media.read(100) == bytes(range(256))*2
        assert sim.cards['other'].media.read(100) == bytes(512)
        assert any(e.device == 'sdcard0' for e in sim.bus_capture.records)
        sim.reset()
        assert sim.cards['sdcard0'].media.read(100) == bytes(range(256))*2


@pytest.mark.parametrize('board', ['pico', 'pico2'])
def test_micropython_mount_and_dma(tmp_path, board):
    try:
        bootrom(board=board)
    except RuntimeError:
        pytest.skip('Requires corresponding boot ROM')
    p = example('micropython', board)
    source = p.resolve(p.source).read_text()
    p.save(tmp_path/'circuit.json')
    with closing(Simulation(p)) as sim:
        sim.load(demo.image('micropython', board=board))
        card = sim.cards['sdcard0']
        card.manage('eject')
        card.manage('format', fmt=16)
        card.manage('insert')
        t = PythonTransfer(source)
        for _ in range(2500):
            t.advance(sim)
            sim.run(sim.engine.snapshot().time_ns+2_000_000, 16000)
            t.consume(sim, sim.engine.events())
            if t.done:
                break
        assert t.done and not t.stderr, t.stderr
        assert b'Hello from MicroPython!' in t.stdout
        assert card.reads and card.writes
        assert card.manage('preview', path='/python.txt') == b'Hello from MicroPython!\n'


@pytest.mark.parametrize('board', ['pico', 'pico2'])
def test_sdk_fatfs_reads_host_file_and_returns_data(tmp_path, board):
    import os
    from rp2040_sim.sdk_projects import ProjectBuilder
    from rp2040_sim.sdk_tools import ToolchainProfile
    sdk = Path(os.environ.get('PICO_SDK_PATH', ROOT/'build/rp2350-phase2-resources/pico-sdk-2.2.0'))
    if not sdk.is_dir() or not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('Requires Pico SDK and ARM compiler')
    p = example('fat-c', board)
    p.sdk_project.root = str(p.resolve(p.sdk_project.root))
    profile = ToolchainProfile.discover(sdk_path=str(sdk), board=board)
    result = ProjectBuilder(p.sdk_project, profile, target=board, cache_root=tmp_path/'cache').build()
    p.save(tmp_path/'circuit.json')
    with closing(Simulation(p)) as sim:
        sim.load(result.path)
        card = sim.cards['sdcard0']
        card.manage('eject')
        card.manage('format', fmt=32)
        card.manage('create', path='/host.txt', data=b'hello world')
        card.manage('insert')
        serial = bytearray()
        for _ in range(200):
            sim.run(sim.engine.snapshot().time_ns+100_000_000, 16000)
            serial.extend(e.value for e in sim.engine.events() if e.kind == 2)
            if b'FatFs result 0' in serial:
                break
        assert b'From Runner: hello world' in serial and b'FatFs result 0' in serial
        assert card.manage('preview', path='/hello.txt') == b'Hello from FatFs!\n'
