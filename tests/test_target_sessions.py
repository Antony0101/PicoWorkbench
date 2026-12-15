"""Target identities protect active sessions, build results and replay inputs."""
from copy import deepcopy
import json

import pytest

from rp2040_sim import demo
from rp2040_sim.controller import Simulation
from rp2040_sim.engine import SimulationError
from rp2040_sim.project import Project


def test_pico2_simulation_is_editable_metadata_without_loading_pico_assets():
    project = Project.for_board('pico2')
    project.components = deepcopy(Project.demo().components)
    project.wires = deepcopy(Project.demo().wires)
    sim = Simulation(project)
    try:
        assert sim.engine.target.board == 'pico2'
        assert sim.engine.snapshot().available
        assert not sim.image
        assert sim.pin_for_component['led1'] == 25
        before = sim.engine.snapshot()
        sim.button('button1', True)
        assert 'button1' in sim.pressed
        assert sim.engine.snapshot() == before
    finally:
        sim.close()


@pytest.mark.parametrize('field,value', [('board', 'pico2'), ('chip', 'rp2350a'),
    ('arm_profile', 'rp2350-arm-s'), ('model_version', 99), ('compiler_flags', ['-mcpu=cortex-m33'])])
def test_replay_rejects_target_changes_before_reset(tmp_path, field, value):
    sim = Simulation()
    try:
        sim.load(demo.image())
        sim.run(budget=80)
        before = sim.engine.snapshot()
        path = tmp_path / 'inputs.json'
        sim.export_recording(path)
        document = json.loads(path.read_text())
        assert document['schema'] == 2
        document['target'][field] = value
        path.write_text(json.dumps(document))
        with pytest.raises(ValueError, match='different target'):
            sim.replay(path, 100_000)
        assert sim.engine.snapshot() == before
    finally:
        sim.close()


def test_legacy_recordings_remain_rp2040_only(tmp_path):
    path = tmp_path / 'legacy.json'
    sim = Simulation()
    try:
        sim.load(demo.image())
        sim.export_recording(path)
        document = json.loads(path.read_text())
        document['schema'] = 1
        document.pop('target')
        path.write_text(json.dumps(document))
        sim.replay(path, 100_000)
        assert sim.engine.snapshot().time_ns == 100_000
    finally:
        sim.close()
    sim = Simulation(Project.for_board('pico2'))
    try:
        before = sim.engine.snapshot()
        with pytest.raises(ValueError, match='RP2040 only'):
            sim.replay(path, 100_000)
        assert sim.engine.snapshot() == before
    finally:
        sim.close()


def test_worker_rejects_invalid_target_without_replacing_session():
    pytest.importorskip('PySide6')
    from rp2040_sim.gui.worker import Worker
    worker = Worker()
    worker.sim = Simulation()
    worker.sim.load(demo.image())
    original = worker.sim
    project = deepcopy(original.project)
    project.board = 'unknown-board'
    errors = []
    worker.failed.connect(errors.append)
    worker.command({'name': 'project', 'project': project})
    assert errors and 'board' in errors[-1].lower()
    assert worker.sim is original and worker.sim.engine.snapshot().loaded
    worker.command({'name': 'shutdown'})


def test_worker_switches_to_pico2_without_firmware_fallback():
    pytest.importorskip('PySide6')
    from rp2040_sim.gui.worker import Worker
    worker = Worker()
    worker.sim = Simulation()
    worker.sim.load(demo.image())
    errors, packets = [], []
    worker.failed.connect(errors.append)
    worker.updated.connect(packets.append)
    worker.command({'name': 'project', 'project': Project.for_board('pico2')})
    assert not errors, errors
    assert worker.sim.project.board == 'pico2'
    assert worker.sim.image == b''
    assert packets[-1]['target'].board == 'pico2'
    assert len(packets[-1]['pio']) == 3
    assert len(packets[-1]['dma'].channels) == 16
    assert packets[-1]['state'].available and not packets[-1]['state'].loaded
    worker.command({'name': 'shutdown'})


def test_worker_does_not_load_previous_boards_late_build(tmp_path):
    pytest.importorskip('PySide6')
    from rp2040_sim.gui.worker import Worker
    worker = Worker()
    worker.sim = Simulation()
    worker.sim.load(demo.image())
    original = worker.sim
    errors = []
    worker.failed.connect(errors.append)
    path = tmp_path / 'old.elf'
    path.write_bytes(demo.image())
    worker.command({'name': 'load', 'path': path, 'target': 'pico2:rp2350-arm-s:1'})
    assert worker.sim is original
    assert errors and 'different target' in errors[-1]
    worker.command({'name': 'shutdown'})


@pytest.mark.parametrize('operation', ['load', 'reset', 'run', 'step', 'button', 'uart',
    'adc', 'gpio', 'circuit', 'identity', 'export', 'replay'])
def test_mutated_project_target_cannot_retag_or_execute_active_engine(tmp_path, operation):
    sim = Simulation()
    try:
        sim.load(demo.image())
        sim.run(budget=80)
        before = sim.engine.snapshot()
        image = sim.image
        path = tmp_path / 'recording.json'
        path.write_text('preserve this existing document')
        sim.project.board = 'pico2'
        sim.project.arm_profile = 'rp2350-arm-s'
        actions = {
            'load': lambda: sim.load(image), 'reset': sim.reset, 'run': lambda: sim.run(budget=1),
            'step': sim.step, 'button': lambda: sim.button('button1', True),
            'uart': lambda: sim.uart(b'A'), 'adc': lambda: sim.adc(0, 1),
            'gpio': lambda: sim.gpio_input(0, 1), 'circuit': sim._circuit,
            'identity': sim._target_identity, 'export': lambda: sim.export_recording(path),
            'replay': lambda: sim.replay(path, 100_000),
        }
        with pytest.raises(ValueError, match='new simulation'):
            actions[operation]()
        assert sim.engine.target.board == 'pico'
        assert sim.engine.snapshot() == before and sim.image == image
        assert not sim.recording and not sim.pressed
        assert path.read_text() == 'preserve this existing document'
    finally:
        sim.close()


@pytest.mark.parametrize('command', [
    {'name': 'run'}, {'name': 'run_instructions', 'count': 100}, {'name': 'step'},
 {'name': 'python', 'source': 'print(1)'}, {'name': 'interrupt_python'},

    {'name': 'adc', 'channel': 0, 'value': 1},
])
def test_worker_guards_execution_and_accepts_manual_inputs(command):
    pytest.importorskip('PySide6')
    from rp2040_sim.gui.worker import Worker
    worker = Worker()
    worker.sim = Simulation(Project.for_board('pico2'))
    errors, packets = [], []
    worker.failed.connect(errors.append)
    worker.updated.connect(packets.append)
    before = worker.sim.engine.snapshot()
    original = worker.sim
    worker.command(command)
    adc = command['name'] == 'adc'
    if adc:
        assert not errors
    else:
        assert len(errors) == 1 and ('unavailable' in errors[-1] or 'firmware' in errors[-1])
    assert worker.sim is original and worker.sim.engine.snapshot() == before
    assert not worker.running and not packets[-1]['running']
    assert worker.remaining_instructions is None and worker.python_transfer is None
    assert worker.upload_source is None and not worker.repl_connect
    assert not worker.python_interrupt_pending and not worker.sim.pressed
    assert worker.sim.recording == ([{'time_ns': 0, 'kind': 'adc', 'channel': 0, 'value': 1}] if adc else [])
    worker.command({'name': 'shutdown'})


def test_worker_updates_metadata_clock_without_loading_an_empty_firmware_image():
    pytest.importorskip('PySide6')
    from rp2040_sim.gui.worker import Worker
    worker = Worker()
    worker.sim = Simulation(Project.for_board('pico2'))
    worker.loaded_source = 'Preserve the editor source identity'
    worker.loaded_name = 'unbuilt Pico 2 project'
    errors = []
    worker.failed.connect(errors.append)
    original = worker.sim
    worker.command({'name': 'clock', 'hz': 150_000_000})
    assert not errors, errors
    assert worker.sim is not original and worker.sim.project.clock_hz == 150_000_000
    assert worker.sim.engine.snapshot().clock_hz == 150_000_000
    assert worker.sim.engine.snapshot().available and not worker.sim.engine.snapshot().loaded
    assert not worker.sim.image
    assert worker.loaded_source == 'Preserve the editor source identity'
    assert worker.loaded_name == 'unbuilt Pico 2 project' and worker.flash_baseline is None
    worker.command({'name': 'shutdown'})


def test_worker_preserves_same_target_metadata_and_applies_circuit_without_loading():
    pytest.importorskip('PySide6')
    from rp2040_sim.gui.worker import Worker
    worker = Worker()
    worker.sim = Simulation(Project.for_board('pico2'))
    worker.loaded_source = 'Preserved source identity'
    project = deepcopy(worker.sim.project)
    project.name = 'Updated Pico 2 circuit'
    project.components = deepcopy(Project.demo().components)
    project.wires = deepcopy(Project.demo().wires)
    errors = []
    worker.failed.connect(errors.append)
    original = worker.sim
    worker.command({'name': 'project', 'project': project, 'preserve': True})
    assert not errors, errors
    assert worker.sim is not original and worker.sim.project.name == project.name
    assert worker.sim.project.target.board == 'pico2' and not worker.sim.image
    assert worker.sim.pin_for_component['led1'] == 25
    assert worker.loaded_source == 'Preserved source identity'
    assert worker.sim.engine.snapshot().available and not worker.sim.engine.snapshot().loaded
    worker.command({'name': 'shutdown'})


def test_replacing_runtime_with_metadata_clears_stale_flash_dirty_flag():
    pytest.importorskip('PySide6')
    from rp2040_sim.gui.worker import Worker
    worker = Worker()
    worker.sim = Simulation()
    worker.sim.load(demo.image())
    worker.flash_baseline = worker.flash_hash()
    worker.flash_dirty = True
    errors = []
    worker.failed.connect(errors.append)
    worker.command({'name': 'project', 'project': Project.for_board('pico2'), 'discard_flash': True})
    assert not errors and not worker.flash_dirty
    assert worker.flash_baseline is None and worker.exported_flash is None
    worker.command({'name': 'shutdown'})


@pytest.mark.parametrize('deadline', [True, False, -1, 1 << 64, 0.5, float('nan'), '100000'])
def test_invalid_replay_deadline_is_rejected_before_reset(tmp_path, deadline):
    sim = Simulation()
    try:
        sim.load(demo.image())
        sim.run(budget=80)
        path = tmp_path / 'inputs.json'
        sim.export_recording(path)
        before = sim.engine.snapshot()
        with pytest.raises(ValueError, match='Replay deadline'):
            sim.replay(path, deadline)
        assert sim.engine.snapshot() == before
    finally:
        sim.close()


@pytest.mark.parametrize('event', [
    {'kind': 'button', 'component': 'button1', 'pressed': True, 'time_ns': True},
    {'kind': 'button', 'component': 'button1', 'pressed': True, 'time_ns': False},
    {'kind': 'button', 'component': 'button1', 'pressed': True, 'time_ns': -1},
    {'kind': 'button', 'component': 'button1', 'pressed': True, 'time_ns': 1 << 64},
    {'kind': 'button', 'component': 'button1', 'pressed': True, 'time_ns': '1'},
    *[{'kind': 'uart', 'port': port, 'hex': '41', 'time_ns': 0} for port in (True, False, -1, 2, 0.5)],
    *[{'kind': 'adc', 'channel': channel, 'value': 1, 'time_ns': 0} for channel in (True, False, -1, 5, 0.5)],
    *[{'kind': 'adc', 'channel': 0, 'value': value, 'time_ns': 0} for value in (True, False, -1, 4096, 0.5)],
])
def test_invalid_replay_scalar_inputs_preserve_active_session(tmp_path, event):
    sim = Simulation()
    try:
        sim.load(demo.image())
        sim.run(budget=80)
        path = tmp_path / 'inputs.json'
        sim.export_recording(path)
        document = json.loads(path.read_text())
        document['inputs'] = [event]
        path.write_text(json.dumps(document))
        before = sim.engine.snapshot()
        with pytest.raises(ValueError):
            sim.replay(path, 100_000)
        assert sim.engine.snapshot() == before
        assert not sim.pressed and not sim.recording
    finally:
        sim.close()


@pytest.mark.parametrize('field', ['schema', 'model_version'])
def test_boolean_recording_version_cannot_masquerade_as_integer(tmp_path, field):
    sim = Simulation()
    try:
        sim.load(demo.image())
        sim.run(budget=80)
        path = tmp_path / 'inputs.json'
        sim.export_recording(path)
        document = json.loads(path.read_text())
        if field == 'schema':
            document['schema'] = True
        else:
            document['target']['model_version'] = True
        path.write_text(json.dumps(document))
        before = sim.engine.snapshot()
        with pytest.raises(ValueError):
            sim.replay(path, 100_000)
        assert sim.engine.snapshot() == before
    finally:
        sim.close()


def test_empty_replay_still_accepts_zero_deadline(tmp_path):
    sim = Simulation()
    try:
        sim.load(demo.image())
        sim.run(budget=80)
        path = tmp_path / 'inputs.json'
        sim.export_recording(path)
        assert sim.replay(path, 0) == []
        assert sim.engine.snapshot().time_ns == 0
    finally:
        sim.close()
