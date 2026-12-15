"""Public build/load/debug acceptance for the single-core Pico 2 preview."""
from pathlib import Path
from contextlib import closing
import json
import shutil

import pytest

from rp2040_sim.build import build, SdkFirmwareBuild
from rp2040_sim.controller import Simulation
from rp2040_sim.engine import Drive, Engine, SimulationError, Stop
from rp2040_sim.project import Project
from rp2040_sim.project_files import save_folder
from rp2040_sim.symbols import Symbols
from rp2040_sim.targets import get_target, starter_linker, starter_source


@pytest.fixture(scope='module')
def image(tmp_path_factory):
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('Arm cross compiler needed for the Pico 2 fixture')
    root = tmp_path_factory.mktemp('pico2-preview')
    source, linker, output = root/'main.c', root/'direct.ld', root/'firmware.elf'
    source.write_text(starter_source('pico2'))
    linker.write_text(starter_linker('pico2'))
    build(source, output, linker, target=get_target('pico2'))
    return output


def finish(engine, deadline, budget):
    events = []
    for _ in range(100000):
        reason = engine.run(deadline, budget)
        events.extend(engine.events())
        if reason == Stop.DEADLINE:
            return events
        assert reason == Stop.BUDGET, reason
    pytest.fail('Preview did not reach its bounded virtual deadline')


def test_compiled_starter_blinks_prints_and_resets(image):
    with Engine(board='pico2') as engine:
        engine.load(image)
        for _ in range(2):
            events = finish(engine, 800_000_000, 257)
            text = bytes(e.value for e in events if e.kind == 2)
            assert text == b'Pico 2 timer tick\n' * 3
            assert engine.snapshot().gpio_out & (1 << 25)
            assert engine.cores().core[0].available
            assert engine.cores().core[1].available and not engine.cores().core[1].launched
            assert engine.peek(0x20080000, 4) == bytes(4)
            engine.reset()


def test_budget_independent_trace_and_cpu_state(image):
    traces, states = [], []
    for budget in (17, 257, 4096):
        with Engine(board='pico2') as engine:
            engine.load(image)
            traces.append(finish(engine, 800_000_000, budget))
            states.append(engine.snapshot())
    assert traces[0] == traces[1] == traces[2]
    assert states[0] == states[1] == states[2]


def test_debug_breakpoint_step_memory_and_symbols(image):
    debug = Symbols(image.read_bytes())
    entry = debug.names['reset_handler'] & ~1
    with Engine(board='pico2') as engine:
        engine.load(image)
        engine.breakpoint(entry)
        assert engine.run(budget=1000) == Stop.BREAKPOINT
        assert engine.snapshot().instructions == 0
        assert engine.step() == Stop.BUDGET
        assert engine.snapshot().instructions == 1
        assert debug.location(entry) is not None
        assert engine.peek(0x10000000, 4) == (0x20082000).to_bytes(4, 'little')
        assert engine.pio(2).available and engine.dma().available


def test_wrong_image_and_startup_keep_current_program(image):
    with Engine(board='pico2') as engine:
        engine.load(image)
        engine.run(budget=5)
        before = engine.snapshot()
        for startup in ('sdk', 'rom'):
            with pytest.raises(SimulationError, match='build profile|PICOBIN'):
                engine.load(image, startup=startup)
            assert engine.snapshot() == before
        malformed = bytearray(image.read_bytes())
        malformed[18:20] = (243).to_bytes(2, 'little')
        with pytest.raises(SimulationError, match='RISC-V'):
            engine.load(bytes(malformed))
        assert engine.snapshot() == before


def test_saved_pico2_project_uses_its_own_compiled_program(image, tmp_path):
    project = Project.for_board('pico2')
    project.firmware = str(image)
    saved = save_folder(project, tmp_path, project.source_text)
    reopened = Project.load(tmp_path)
    assert reopened.target == get_target('pico2')
    assert reopened.resolve(reopened.firmware).read_bytes() == image.read_bytes()
    assert '520K' in reopened.resolve(reopened.linker).read_text()
    with pytest.raises(ValueError, match='ROM'):
        SdkFirmwareBuild(tmp_path/'main.c', tmp_path/'sdk.elf', target=reopened.target, startup='rom',rom_sha256='0'*64)


def test_pico2_recording_replays_on_same_backend_and_rejects_other_identity(image, tmp_path):
    recording = tmp_path / 'inputs.json'
    with closing(Simulation(Project.for_board('pico2'))) as sim:
        sim.load(image)
        sim.gpio_input(4, Drive.HIGH)
        first = finish(sim.engine, 800_000_000, 257)
        before = sim.engine.snapshot()
        sim.export_recording(recording)
        assert sim.replay(recording, 800_000_000, budget=17) == first
        assert sim.engine.snapshot() == before
        document = json.loads(recording.read_text())
        assert document['target']['backend'] == sim.engine.backend_identity
        unsupported = dict(document, inputs=[{'time_ns': 0, 'kind': 'adc', 'channel': 5, 'value': 1}])
        recording.write_text(json.dumps(unsupported))
        with pytest.raises(ValueError, match='Invalid recorded ADC'):
            sim.replay(recording, 800_000_000)
        assert sim.engine.snapshot() == before
        document['target']['backend'] = 'a different CPU backend'
        recording.write_text(json.dumps(document))
        with pytest.raises(ValueError, match='different target'):
            sim.replay(recording, 800_000_000)
        assert sim.engine.snapshot() == before


def test_pico2_cli_build_and_run(tmp_path, capsys):
    from rp2040_sim.cli import main
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('Arm cross compiler required for CLI acceptance')
    source, output = tmp_path / 'main.c', tmp_path / 'out' / 'firmware.elf'
    source.write_text(starter_source('pico2'))
    output.parent.mkdir()
    sidecar = Path(str(output)+'.manifest.json')
    sidecar.write_text('{"sdk_profile": "stale SDK provenance"}')
    assert main(['build', str(source), '-o', str(output), '--board', 'pico2']) == 0
    assert not sidecar.exists()
    assert '520K' in (output.parent / 'direct.ld').read_text()
    capsys.readouterr()
    assert main(['run', str(output), '--board', 'pico2', '--duration-ms', '800']) == 0
    captured = capsys.readouterr()
    assert captured.out == 'Pico 2 timer tick\n' * 3


def test_pico2_cli_rejects_empty_and_sdk_projects_before_writes(tmp_path, capsys):
    from rp2040_sim.cli import main
    assert main(['run', '--board', 'pico2']) == 1
    assert 'built direct-load ELF' in capsys.readouterr().err
    output = tmp_path / 'uncreated' / 'firmware.elf'
