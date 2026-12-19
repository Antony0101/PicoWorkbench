"""Golden data checks against real, stopped Pico and Pico 2 engines."""
from contextlib import closing
import csv
import json
from pathlib import Path
import shutil

import pytest

from rp2040_sim import demo
from rp2040_sim.build import ROOT, build
from rp2040_sim.check_files import CheckStore, Inputs, encode
from rp2040_sim.controller import Simulation
from rp2040_sim.engine import Stop
from rp2040_sim.project import Project
from rp2040_sim.project_files import save_folder
from rp2040_sim.targets import starter_linker
from rp2040_sim.verification import capture, export_report, parse_suite, prepare_memory, verify


HERE = ROOT / 'examples/verification'
RAM = 0x20000000


def mem(**kwargs):
    return dict(name='RAM', type='memory', address=RAM, **kwargs)


def suite(*rows):
    return dict(version=1, name='Check', checks=list(rows))


def test_hex_literal_and_bit_masks():
    address, pattern, mask = prepare_memory(
        mem(expected='FF ?? # checksum\n42 11', mask='F0 FF 0F 00', repeat=True, end='0x20000007'), {}, None)
    assert address == RAM
    assert pattern == b'\xff\x00B\x11'*2
    assert mask == b'\xf0\0\x0f\0'*2
    row = mem(format='text', file='data.txt')
    expected = '✓\r\n'.encode()
    assert prepare_memory(row, {}, lambda _:expected)[1] == expected
    assert prepare_memory(mem(format='text', expected='✓\r\n'), {}, None)[1] == expected
    assert prepare_memory(mem(expected='01 02', mask='F0'), {}, None)[2] == b'\xf0\xf0'


@pytest.mark.parametrize('fields', [
    dict(expected=''), dict(expected='??'), dict(expected='?? 00', mask='FF 00'),
    dict(expected='AA', mask='FF 00'), dict(expected='3?'), dict(expected='GG'),
    dict(expected='ff', length=2), dict(expected='aa55', length=3, repeat=True),
    dict(expected='00', length=0), dict(expected='00', end=RAM-1),
    dict(expected='00', end=RAM, length=1), dict(expected='00', file='x'),
    dict(expected='AA', repeat='yes'), dict(expected='AA', symbol='unknown'),
])
def test_invalid_patterns_never_pass(fields):
    with pytest.raises(ValueError):
        prepare_memory(mem(**fields), {}, None)


def test_large_exact_range_mismatch_at_boundary_and_export(tmp_path, thumb):
    data = bytearray(131073)
    data[65536] = 0xaa
    with closing(Simulation(Project())) as sim:
        sim.load(thumb.elf(loop=True))
        checks = suite(mem(file='data.bin', format='binary'), mem(expected='00', repeat=True, length=len(data)))
        report = verify(sim, checks, lambda _: bytes(data))
        failed, passed = report.results
        assert [failed.status, passed.status] == ['Failed', 'Passed']
        assert list(failed.memory.offsets()) == [65536]
        assert failed.memory.stats()['matched'] == 131072
        assert capture(sim, mem(length=len(data)), None) == bytes(len(data))
        assert sim.engine.snapshot().instructions == 0
    export_report(tmp_path/'report.json', report)
    export_report(tmp_path/'report.csv', report)
    row = json.loads((tmp_path/'report.json').read_text())['checks'][0]
    assert row['differences'] == [dict(address='0x20010000', offset=65536, actual='00',
                                       expected='AA', xor='AA', mask='FF')]
    with (tmp_path/'report.csv').open() as stream:
        csv_rows = list(csv.DictReader(stream))
    assert len(csv_rows) == 3 and csv_rows[1]['address'] == '0x20010000'


def test_isolated_errors_and_no_partial_reads(tmp_path, thumb):
    with closing(Simulation(Project())) as sim:
        sim.load(thumb.write(RAM, 0xa0f20011).elf())
        sim.run()
        rows = [
            dict(name='End', type='memory', address=sim.project.target.ram_end-1, expected='00 00'),
            dict(name='Overflow', type='memory', address=0xffffffff, expected='00 00'),
            dict(name='Missing', type='memory', symbol='no_variable', expected='00'),
            mem(file='missing.bin', format='binary'),
            dict(name='GPIO', type='gpio', pin=30, expected='HIGH'),
            dict(name='Inactive', type='cpu', core=1, register='R0', expected=0),
            dict(name='Bad register', type='peripheral', address='0x40034001', expected=1),
            dict(name='Unavailable', type='peripheral', address='0x40037ffc', expected=0),
            dict(name='Zero mask', type='cpu', register='R1', core=0, mask=0, expected=0),
            mem(expected='?? 00 F1 AA', mask='FF FF F0 F0'),
            mem(expected='00', enabled=False),
        ]
        report = verify(sim, suite(*rows), Inputs(tmp_path, {}).read)
        assert all(r.status == 'Error' and r.error for r in report.results[:-2])
        assert report.results[-2].status == 'Passed'
        assert report.results[-2].memory.stats()['ignored'] == 1
        assert report.results[-1] is None


def test_check_never_advances_or_consumes_uart(thumb):
    with closing(Simulation(Project())) as sim:
        sim.load(thumb.write(0x40034030, 0x301).op(0xbe00).read(0x40034000).elf())
        assert sim.run() == Stop.BREAKPOINT
        sim.uart(b'A')
        sim.run(sim.engine.snapshot().time_ns, 1)
        before = sim.engine.snapshot(), sim.engine.cores(), sim.engine.dma()
        rows = suite(dict(name='UART0 DR', type='peripheral', address=0x40034000, expected=65),
                     dict(name='PC', type='cpu', register='PC', core=0, expected=before[0].registers[15]))
        for _ in range(2):
            assert all(r.status == 'Passed' for r in verify(sim, rows, None).results)
        assert before == (sim.engine.snapshot(), sim.engine.cores(), sim.engine.dma())
        sim.run()
        assert sim.engine.snapshot().registers[2] == 65


def test_masked_register_reports_include_target_and_mask(tmp_path, thumb):
    with closing(Simulation(Project())) as sim:
        sim.load(thumb.elf(loop=True))
        report = verify(sim, suite(
            dict(name='Flash', type='cpu', core=0, register='PC', expected=0x10000000, mask='0xff000000'),
            dict(name='SIO', type='peripheral', address=0xd0000010, expected=0, mask=1),
        ), None)
    assert [r.status for r in report.results] == ['Passed', 'Passed']
    assert report.results[0].expected != report.results[0].actual
    export_report(tmp_path/'check.json', report)
    export_report(tmp_path/'check.csv', report)
    checks = json.loads((tmp_path/'check.json').read_text())['checks']
    assert checks[0]['mask'] == '0xFF000000' and checks[0]['location'] == 'CPU0 · PC'
    with (tmp_path/'check.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    assert rows[1]['location'] == '0xD0000010' and rows[1]['mask'] == '0x00000001'


def test_file_collisions_and_linked_check_directory(tmp_path):
    project = Project.demo()
    project.save(tmp_path/'circuit.json')
    store = CheckStore(project)
    source = tmp_path/'ref.bin'
    source.write_bytes(b'initial')
    additions = {}
    assert store.import_pattern(source, additions) == 'ref.bin'
    assert store.import_pattern(source, additions) == 'ref-2.bin'
    store.stage(additions)
    store.save()
    assert store.available_name('ref.bin') == 'ref-3.bin'
    assert store.import_pattern(tmp_path/'checks/ref.bin', {}) == 'ref.bin'
    (tmp_path/'checks').rename(tmp_path/'archive')
    (tmp_path/'checks').symlink_to(tmp_path/'archive', target_is_directory=True)
    with pytest.raises(ValueError, match='inside this project'):
        store.create('new suite')
    with pytest.raises(ValueError, match='inside this project'):
        store.inputs().read('ref.bin')


def test_suite_import_external_edits_save_as_and_conflict(tmp_path):
    source, dest, other = [tmp_path/name for name in ('input', 'project', 'copy')]
    for directory in source, dest, other:
        directory.mkdir()
    (source/'sub').mkdir()
    original = source/'sub/pattern.bin'
    original.write_bytes(b'abc')
    config = source/'suite.json'
    config.write_bytes(encode(suite(mem(file='sub/pattern.bin', format='binary'))))
    project = Project.demo()
    store = CheckStore(project)
    key = store.import_suite(config)
    assert store.suite(key)['checks'][0]['file'] == 'pattern.bin'
    original.write_bytes(b'new')
    project = save_folder(project, dest, 'source', checks=store)
    assert not store.pending
    assert store.inputs().read('pattern.bin') == b'abc'
    store.update(key, store.suite(key), [mem(expected='aa')])
    (dest/'checks'/key).write_bytes(encode(suite(mem(expected='bb'))))
    with pytest.raises(ValueError, match='External change'):
        save_folder(project, dest, 'source', checks=store)
    assert store.conflicts() == [key]
    saved = save_folder(project, other, 'source', checks=store)
    assert CheckStore(Project.load(other)).suite(key)['checks'][0]['expected'] == 'aa'
    assert CheckStore(Project.load(dest)).suite(key)['checks'][0]['expected'] == 'bb'
    assert (other/'checks/pattern.bin').read_bytes() == b'abc'
    assert original.read_bytes() == b'new'
    assert saved.path.parent == other


def test_malformed_and_escaping_files(tmp_path):
    for data in [b'{', b'{}', b'{"version":1,"name":"a","checks":[null]}',
                 json.dumps(suite(mem(file='../target'))).encode(), json.dumps(suite(mem(file='/target'))).encode()]:
        with pytest.raises(ValueError):
            parse_suite(data)
    config = tmp_path/'suite.json'
    config.write_bytes(encode(suite(mem(file='missing'))))
    store = CheckStore(Project.demo())
    with pytest.raises(ValueError, match='Missing'):
        store.import_suite(config)
    (tmp_path/'missing').symlink_to(config)
    with pytest.raises(ValueError, match='Symbolic'):
        store.import_suite(config)
    assert not store.pending


@pytest.mark.parametrize('board,example', [('pico','array'), ('pico2','array'), ('pico','multicore'), ('pico2','sd-readback')])
def test_example_at_breakpoint_or_pause(tmp_path, board, example):
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('ARM GCC required')
    if example == 'array':
        project = Project.load(HERE/'array')
        project.board, project.arm_profile = board, None
        project.builtin = '' if board == 'pico2' else 'blink'
        config = HERE/'array/checks/processing.json'
    else:
        project = Project.load(ROOT / ('examples/multicore.json' if example == 'multicore'
                               else 'examples/sdcard-raw-c.json'))
        config = HERE/(example+'.json')
    spec = parse_suite(config.read_bytes())
    inputs = Inputs(config.parent, {})
    src, elf, ld = [tmp_path / name for name in ('test.c','test.elf','test.ld')]
    src.write_text(project.resolve(project.source).read_text() if project.source else demo.source('multicore'))
    ld.write_text(starter_linker(board))
    build(src, elf, ld, board=board)
    project.save(tmp_path/'circuit.json')
    with closing(Simulation(project)) as sim:
        sim.load(elf)
        if example == 'multicore':
            assert sim.run(300_000_000, 200000) == Stop.DEADLINE
        else:
            assert sim.run(budget=100000) == Stop.BREAKPOINT
        before = sim.engine.snapshot(), sim.engine.cores()
        report = verify(sim, spec, inputs.read)
        assert all(r.status == 'Passed' for r in report.results), report
        assert before == (sim.engine.snapshot(), sim.engine.cores())
        if example == 'array':
            assert capture(sim, {'symbol':'output_buffer'}, None) == b'\xa5\x5a'*32
            report = verify(sim, suite(dict(name='Flash', type='memory', address=0x10000000,
                                           format='binary', file='vector')), lambda _:sim.engine.peek(0x10000000))
            assert report.results[0].status == 'Passed'

