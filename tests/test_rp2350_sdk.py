"""Pico 2 SDK acceptance with upstream GPIO and math settings."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import struct

import pytest

from rp2040_sim import demo
from rp2040_sim.build import ROOT, SdkFirmwareBuild
from rp2040_sim.controller import Simulation
from rp2040_sim.engine import Engine, SimulationError, Stop
from rp2040_sim.project import Project
from rp2040_sim.project_files import save_folder
from rp2040_sim.sdk_profile import RP2350_SDK_PROFILE, validate_commands
from rp2040_sim.sdk_projects import BuildManifest, ProjectBuilder, SdkProjectSpec
from rp2040_sim.sdk_tools import ToolchainProfile
from rp2040_sim.symbols import Symbols


@pytest.fixture(scope='module')
def sdk():
    path = Path(os.environ.get('PICO_SDK_PATH', ROOT/'build/rp2350-phase2-resources/pico-sdk-2.2.0'))
    if not path.is_dir() or not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('Pinned SDK 2.2.0 and complete ARM toolchain required for Pico 2 SDK acceptance')
    return path


@pytest.fixture(scope='module')
def images(tmp_path_factory, sdk):
    root = tmp_path_factory.mktemp('pico2-sdk')
    result = {}
    for name in ('blink', 'uart', 'timer', 'math'):
        directory = root/name
        directory.mkdir()
        source, output = directory/'main.c', directory/'firmware.elf'
        source.write_text((ROOT/f'firmware/rp2350_phase3/{name}.c').read_text() if name in ('timer','math') else demo.source('sdk_'+name))
        SdkFirmwareBuild(source, output, target='pico2', options={'sdk_path': str(sdk)}).finish()
        result[name] = output
    return result


def run_to(engine, deadline, budget=257, stop=Stop.DEADLINE):
    events = []
    for _ in range(10000):
        reason = engine.run(deadline, budget)
        events.extend(engine.events())
        if reason != Stop.BUDGET:
            assert reason == stop
            return events
    pytest.fail('SDK program exceeded bounded execution budget')


def word(engine, address):
    return int.from_bytes(engine.peek(address), 'little')


def object_address(image, name):
    from io import BytesIO
    from elftools.elf.elffile import ELFFile
    symbols = ELFFile(BytesIO(image.read_bytes())).get_section_by_name('.symtab')
    return symbols.get_symbol_by_name(name)[0]['st_value']


def test_crt0_data_bss_stack_guards_and_ram_vectors(images):
    image = images['blink']
    symbols = Symbols(image.read_bytes())
    with Engine(board='pico2') as engine:
        engine.load(image, startup='sdk')
        assert engine.snapshot().registers[15] == symbols.names['_reset_handler'] & ~1
        assert word(engine, object_address(image, 'initialized_data')) == 0
        engine.breakpoint(symbols.names['main'] & ~1)
        run_to(engine, 100_000_000, stop=Stop.BREAKPOINT)
        assert word(engine, object_address(image, 'initialized_data')) == 0x12345678
        assert word(engine, object_address(image, 'zeroed_bss')) == 0
        core = engine.cores().core[0]
        assert 0x20000000 <= core.vtor < 0x20082000
        assert core.msplim == 0 and core.msp <= 0x20082000  # SDK default guards off
        assert word(engine, 0xe000ed88) & 0x00300303 == 0x00300303
        assert word(engine, 0xe000e008) == 0x20000000
        locks = word(engine, 0x400e0808)
        engine.peek(0x400e080c)
        assert word(engine, 0x400e0808) == locks
        assert engine.cores().core[1].available and not engine.cores().core[1].launched and engine.dma().available


def test_blink_reset_and_budget_determinism(images):
    traces = []
    for budget in (17, 4096):
        with Engine(board='pico2') as engine:
            engine.load(images['blink'], startup='sdk')
            first = run_to(engine, 1_100_000_000, budget)
            engine.reset()
            assert run_to(engine, 1_100_000_000, budget) == first
            edges = [e for e in first if e.kind == 1 and e.source == 25]
            assert [e.value for e in edges] == [1, 0, 1, 0, 1]
            assert all(249_000_000 <= b.time_ns-a.time_ns <= 251_000_000 for a,b in zip(edges, edges[1:]))
            traces.append(first)
    assert traces[0] == traces[1]


def test_uart_and_timer_interrupts(images):
    with Engine(board='pico2') as engine:
        engine.load(images['uart'], startup='sdk')
        events = run_to(engine, 100_000_000)
        assert bytes(e.value for e in events if e.kind == 2) == b'Pico SDK UART ready\r\n'
        engine.load(images['timer'], startup='sdk')
        events = run_to(engine, 200_000_000, stop=Stop.BREAKPOINT)
        assert bytes(e.value for e in events if e.kind == 2) == b'SDK timer tick\r\n'*4
        symbols = Symbols(images['timer'].read_bytes())
        assert word(engine, object_address(images['timer'], 'ticks')) == 4
        assert word(engine, object_address(images['timer'], 'zeroed_bss')) == 0x600d
        assert word(engine, object_address(images['timer'], 'fc')) == 0x40700000
        assert engine.peek(object_address(images['timer'], 'dc'), 8) == struct.pack('<d', 3.75)
        assert engine.cores().core[0].control & 4
        assert word(engine, 0xe000ed28) == 0


def test_sdk_default_math_and_interrupt_state_restore(images):
    import math
    with Engine(board='pico2') as engine:
        engine.load(images['math'], startup='sdk')
        run_to(engine, 100_000_000, stop=Stop.BREAKPOINT)
        actual = struct.unpack('<7d', engine.peek(object_address(images['math'], 'results'), 56))
        assert actual == (3.75, -1.25, 3.125, .5, math.sqrt(2.5), 3.25, 3.75)
        assert engine.peek(object_address(images['math'], 'nested'), 8) == struct.pack('<d',3.125)
        assert word(engine, 0xe000ed28) == 0


@pytest.mark.parametrize('field,value', [('sdk_profile','stock'), ('verified',False), ('model_version',2), ('compiler_flags',['-mcpu=cortex-m0plus'])])
def test_bad_sdk_identity_preserves_running_program(images, field, value):
    image = images['uart']
    metadata = json.loads(Path(str(image)+'.manifest.json').read_text())
    with Engine(board='pico2') as engine:
        engine.load(image, startup='sdk')
        engine.run(budget=19)
        before = engine.snapshot()
        metadata[field] = value
        with pytest.raises(SimulationError):
            engine.load(image.read_bytes(), startup='sdk', provenance=metadata)
        assert engine.snapshot() == before
        with pytest.raises(SimulationError, match='build profile'):
            engine.load(image.read_bytes(), startup='sdk')
        assert engine.snapshot() == before


def test_sdk_folder_and_replay_keep_profile(images, tmp_path):
    project = Project.pico2_sdk(uart=True)
    project.firmware = str(images['uart'])
    save_folder(project, tmp_path, project.source_text)
    restored = Project.load(tmp_path)
    assert restored.startup == 'sdk' and restored.board == 'pico2'
    with closing(Simulation(restored)) as sim:
        sim.load(restored.resolve(restored.firmware))
        recording = tmp_path/'recording.json'
        sim.export_recording(recording)
        assert json.loads(recording.read_text())['target']['sdk_profile'] == RP2350_SDK_PROFILE
        first = run_to(sim.engine, 100_000_000)
        assert sim.replay(recording, 100_000_000, budget=17) == first


def test_imported_project_uses_same_profile_and_debug_metadata(sdk, tmp_path):
    source = tmp_path/'application'
    source.mkdir()
    (source/'main.c').write_text(demo.source('sdk_uart'))
    (source/'CMakeLists.txt').write_text('''cmake_minimum_required(VERSION 3.25)
include("${PICO_SDK_PATH}/external/pico_sdk_import.cmake")
project(imported C CXX ASM)
pico_sdk_init()
add_executable(hello main.c)
target_link_libraries(hello pico_stdlib)
pico_enable_stdio_uart(hello 1)
target_compile_definitions(hello PRIVATE PICO_USE_STACK_GUARDS=1)
pico_set_double_implementation(hello default)
''')
    profile = ToolchainProfile.discover(sdk_path=str(sdk), board='pico2')
    builder = ProjectBuilder(SdkProjectSpec(str(source), 'hello'), profile, target='pico2', cache_root=tmp_path/'cache')
    result = builder.build()
    assert result.manifest.verified, result.manifest.reasons
    assert result.manifest.sdk_profile == RP2350_SDK_PROFILE
    assert BuildManifest.load(result.path, target='pico2', startup='sdk').current()
    assert any('-mcpu=cortex-m33' in c['arguments'] for c in result.target.compile_commands)
    with Engine(board='pico2') as engine:
        engine.load(result.path, startup='sdk')
        assert bytes(e.value for e in run_to(engine, 100_000_000) if e.kind == 2) == b'Pico SDK UART ready\r\n'
        assert engine.cores().core[0].msplim > 0
    before = result.path.read_bytes()
    cmake = source/'CMakeLists.txt'
    cmake.write_text(cmake.read_text()+'target_compile_definitions(hello PRIVATE PICO_USE_GPIO_COPROCESSOR=0)\n')
    with pytest.raises(ValueError, match='PICO_USE_GPIO_COPROCESSOR'):
        builder.configure()
    assert result.path.read_bytes() == before


@pytest.mark.parametrize('code,diagnostic', [
    ('__asm volatile("cdp p4, #15, c0, c0, c0, #0");', 'coprocessor CP4'),
    ('*(volatile unsigned *)0xe000ef34u = 0xc0000000u;', 'lazy FP'),
    ('(void)rom_func_lookup(0x5858);', 'ROM lookup'),
])
def test_unsupported_sdk_operations_stop_explicitly(sdk, tmp_path, code, diagnostic):
    source, output = tmp_path/'main.c', tmp_path/'firmware.elf'
    source.write_text('#include "pico/stdlib.h"\n#include "pico/bootrom.h"\nint main(void) { '+code+' for (;;) {} }\n')
    SdkFirmwareBuild(source, output, target='pico2', options={'sdk_path': str(sdk)}).finish()
    with Engine(board='pico2') as engine:
        engine.load(output, startup='sdk')
        with pytest.raises(SimulationError, match=diagnostic):
            run_to(engine, 100_000_000)


def test_managed_configuration_cannot_be_overridden():
    command = ['arm-none-eabi-gcc', '-mcpu=cortex-m33', '-mthumb', '-mfloat-abi=softfp', '-mcmse', '-march=armv8-m.main+fp+dsp',
               '-DPICO_USE_GPIO_COPROCESSOR=1', '-DPICO_EMBED_XIP_SETUP=0', '-DPICO_USE_STACK_GUARDS=1']
    validate_commands([{'arguments': command}])
    for extra in ('-DPICO_USE_GPIO_COPROCESSOR=0', '-mfloat-abi=hard', '-mcpu=cortex-m0plus', '-march=armv7-m', '-mno-cmse', '@uninspected.rsp'):
        with pytest.raises(ValueError):
            validate_commands([{'arguments': command+[extra]}])


def test_source_changed_and_restored_during_build_preserves_previous_artifacts(sdk, tmp_path):
    import sys
    import time
    source, output = tmp_path/'main.c', tmp_path/'firmware.elf'
    original = demo.source('sdk_uart')
    source.write_text(original)
    output.write_bytes(b'previous firmware')
    sidecar = Path(str(output)+'.manifest.json')
    sidecar.write_bytes(b'previous manifest')
    marker, wrapper = tmp_path/'configured', tmp_path/'cmake-wrapper'
    real_cmake = shutil.which('cmake')
    wrapper.write_text(f'''#!{sys.executable}
import os,sys,time
from pathlib import Path
if '-S' in sys.argv:
 Path({str(marker)!r}).write_text('ready')
 time.sleep(1)
os.execv({real_cmake!r}, [{real_cmake!r}, *sys.argv[1:]])
''')
    wrapper.chmod(0o755)
    job = SdkFirmwareBuild(source, output, target='pico2', options={'sdk_path': str(sdk), 'cmake': str(wrapper)})
    try:
        until = time.monotonic()+30
        while not marker.exists():
            assert job.process.poll() is None and time.monotonic() < until
            time.sleep(.01)
        source.write_text(original+'\n/* intermediate change */\n')
        source.write_text(original)
        with pytest.raises(RuntimeError, match='inputs changed'):
            job.finish()
        assert output.read_bytes() == b'previous firmware'
        assert sidecar.read_bytes() == b'previous manifest'
    finally:
        job.cancel()


@pytest.mark.parametrize('operation', ['clock', 'circuit'])
def test_worker_keeps_sdk_provenance_during_reconstruction(images, operation):
    pytest.importorskip('PySide6')
    from copy import deepcopy
    from rp2040_sim.gui.worker import Worker
    worker = Worker()
    worker.sim = Simulation(Project.pico2_sdk(uart=True))
    worker.sim.load(images['uart'])
    errors = []
    worker.failed.connect(errors.append)
    try:
        if operation == 'clock':
            worker.command({'name': 'clock', 'hz': 2_000_000})
        else:
            project = deepcopy(worker.sim.project)
            project.name += ' · reapplied'
            worker.command({'name': 'project', 'project': project, 'preserve': True})
        assert not errors, errors
        assert worker.sim.provenance['sdk_profile'] == RP2350_SDK_PROFILE
        assert bytes(e.value for e in run_to(worker.sim.engine, 100_000_000) if e.kind == 2) == b'Pico SDK UART ready\r\n'
    finally:
        worker.command({'name': 'shutdown'})
