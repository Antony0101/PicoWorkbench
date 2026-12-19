"""Exercise the real dashboard, verification dialogs and simulation thread."""
import json
import os
import shutil
import time

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')
from PySide6.QtCore import Qt, QSettings, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

from conftest import Thumb
from rp2040_sim.build import ROOT
from rp2040_sim.check_files import encode
from rp2040_sim.engine import Stop
from rp2040_sim.gui.app import Window
from rp2040_sim.gui.check_dialog import CheckDialog
from rp2040_sim.gui.dashboard_layout import preset
from rp2040_sim.gui.worker import Worker
from rp2040_sim.project import Project
from rp2040_sim.controller import Simulation
from rp2040_sim.verification import MemoryComparison


def wait(fn):
    end = time.monotonic()+10
    while not fn():
        QApplication.processEvents()
        time.sleep(.005)
        assert time.monotonic() < end


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv('RP2040_CODE_ASSIST', '0')
    w = Window(settings=QSettings(str(tmp_path/'test.ini'), QSettings.Format.IniFormat))
    w.resize(1300, 800)
    w.show()
    w.select_workspace('Runner')
    wait(lambda: w.state and not w.busy)
    w.dashboard.load(preset('Empty'))
    yield w
    w._closing = True
    w.close()
    w.deleteLater()
    app.processEvents()


def attach(window, folder):
    image = folder/'sample.elf'
    image.write_bytes(Thumb().write(0x20000000,0x11223344).write(0x20000004,0x55667788).elf(loop=True))
    project = Project.demo()
    project.firmware = str(image)
    project.save(folder/'circuit.json')
    window.open_project_path(project.path)
    wait(lambda: window.project.path == project.path and not window.busy)
    window.select_workspace('Runner')
    return window.dashboard.add('verification').body


def run_check(panel):
    assert panel.check.isEnabled(), panel.status.text()
    old = panel.report
    panel.check.click()
    wait(lambda: not panel.ticket)
    assert panel.report and panel.report is not old, panel.status.text()
    return panel.report


@pytest.mark.skipif(not shutil.which('arm-none-eabi-gcc'), reason='ARM GCC required')
def test_open_array_project_build_run_and_check(window, tmp_path):
    w = window
    folder = tmp_path/'sample'
    shutil.copytree(ROOT/'examples/verification/array', folder, ignore=shutil.ignore_patterns('build'))
    w.open_project_path(folder)
    wait(lambda: w.project.path == folder/'circuit.json' and not w.busy)
    w.select_workspace('Runner')
    p = w.dashboard.find('verification').body
    assert p.key == 'processing.json' and not p.check.isEnabled()
    w.build_source()
    wait(lambda: w.build_thread is None and not w.busy and w.state.loaded)
    assert 'output_buffer' in w.symbols.objects
    w.run_action.trigger()
    wait(lambda: w.state.stop == Stop.BREAKPOINT and not w.running)
    assert p.report is None
    assert [r.status for r in run_check(p).results] == ['Passed'] * 5
    path = folder/'checks/output.txt'
    path.write_text(path.read_text().replace('A5', '00', 1))
    wait(lambda: p.stale)
    assert run_check(p).results[1].status == 'Failed'
    assert p.table.currentRow() == 1 and p.memory.mismatches == 1


def test_manual_only_diffs_pause_step_breakpoint_and_reset(window, tmp_path):
    w = window
    p = attach(w, tmp_path)
    p.replace_row(None, dict(name='Buffer', type='memory', address='0x20000000', expected='44 33 22 11 99 77 66 55'))
    p.replace_row(None, dict(name='R1', type='cpu', core=0, register='R1', expected=0x11223344))
    assert p.report is None
    w.step_action.trigger()
    wait(lambda: w.state.instructions == 1)
    assert p.report is None
    report = run_check(p)
    assert report.instructions == 1 and p.current == 0
    p.next.click()
    assert p.current == 1
    p.prev.click()
    assert p.current == 0
    p.only.click()
    assert p.view.rows.rowCount() == 8
    p.view.clicked.emit(p.view.rows.index(6, 1))
    assert p.current == 6 and '0x20000006' in p.status.text()
    w.send('run_instructions', count=2)
    wait(lambda: w.state.instructions == 3 and not w.running)
    assert p.stale and p.report is report
    checked = run_check(p)
    assert checked.results[1].status == 'Passed'
    assert p.memory.mismatches == 4 and p.current == 4
    p.failures.click()
    assert p.table.isRowHidden(1)
    p.failures.click()
    pc = w.state.registers[15]
    w.toggle_address(pc+2)
    w.run_action.trigger()
    wait(lambda: w.state.stop == Stop.BREAKPOINT and not w.running)
    assert p.stale
    assert run_check(p).pc == pc+2
    w.run_action.trigger()
    wait(lambda: w.running)
    assert not p.check.isEnabled() and p.stale
    w.pause_action.trigger()
    wait(lambda: not w.running)
    state = w.state
    report = run_check(p)
    assert state == w.state and report.instructions == state.instructions
    p.table.setCurrentCell(0,0)
    assert p.memory.mismatches == 1 and p.current == 4
    p.open.click()
    assert w.dashboard.cards[-1].body.address.text() == '0x20000004'
    p.copy.trigger()
    assert '0x20000004' in QApplication.clipboard().text()
    w.send('reset')
    wait(lambda: w.state.instructions == 0)
    assert p.report is None and p.memory is None and not p.stale


def test_import_save_reload_and_widget_independence(window, tmp_path, monkeypatch):
    w = window
    source = tmp_path/'other'
    source.mkdir()
    (source/'data.bin').write_bytes(bytes(4))
    path = source/'compare.json'
    path.write_bytes(encode(dict(version=1, name='Suite', checks=[
        dict(name='Check', type='memory', address='0x20000000', file='data.bin', format='binary')
    ])))
    p = w.dashboard.add('verification').body
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a: (str(path),''))
    p.load.click()
    assert w.document_dirty
    before_save = run_check(p)
    assert before_save.results[0].status == 'Passed'
    dest = tmp_path/'saved'
    dest.mkdir()
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a,**kw:str(dest))
    assert w.save_project()
    assert not w.document_dirty
    assert not p.stale and p.report is before_save
    assert (dest/'checks/compare.json').is_file()
    assert (dest/'checks/data.bin').read_bytes() == bytes(4)
    report = run_check(p)
    new = w.dashboard.add('verification', w.dashboard.find('verification').snapshot())
    new.detach()
    duplicate = new.body
    assert duplicate.key == p.key and not duplicate.report
    assert run_check(duplicate).results[0].status == 'Passed'
    (dest/'checks/data.bin').write_bytes(b'\xff'*4)
    wait(lambda: duplicate.stale and p.stale)
    assert p.report is report
    assert run_check(duplicate).results[0].status == 'Failed'
    report_file = dest/'report.json'
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a:(str(report_file),'JSON (*.json)'))
    duplicate.export.trigger()
    wait(lambda: duplicate.export_job is None)
    assert len(json.loads(report_file.read_text())['checks'][0]['differences']) == 4
    assert p.report is report and p.stale
    new.dock()
    p.duplicate.trigger()
    assert len(p.entries) == len(duplicate.entries) == 2
    p.table.item(0,0).setCheckState(Qt.CheckState.Unchecked)
    assert not p.entries[0]['enabled']
    assert run_check(p).results[0] is None
    assert p.table.currentRow() == 1  # Check now focuses the first failure.
    p.table.setCurrentCell(0, 0)
    assert p.delete.isEnabled()
    monkeypatch.setattr(QMessageBox, 'question', lambda *a,**kw: QMessageBox.StandardButton.Yes)
    p.delete.trigger()
    assert len(p.entries) == 1
    p.save.click()
    assert not w.document_dirty
    changed = json.loads((dest/'checks/compare.json').read_text())
    changed['checks'][0]['name'] = 'External'
    (dest/'checks/compare.json').write_bytes(encode(changed))
    wait(lambda: p.entries[0]['name'] == 'External')
    (dest/'checks/data.bin').unlink()
    assert run_check(p).results[0].status == 'Error'
    (dest/'checks/compare.json').write_text('{')
    wait(lambda: p.issue)
    assert not p.check.isEnabled() and 'JSON' in p.status.text()
    (dest/'checks/compare.json').write_bytes(encode(changed))
    wait(lambda: not p.issue)
    layout = w.dashboard.snapshot()
    w.dashboard.load(layout)
    assert w.dashboard.find('verification').body.key == 'compare.json'
    assert (source/'data.bin').read_bytes() == bytes(4)


def test_form_capture_and_external_conflicts(window, tmp_path, monkeypatch):
    w = window
    p = attach(w, tmp_path)

    def add():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, CheckDialog)
        dialog.name.setText('Captured')
        dialog.length.setText('16')
        dialog.sync_range('length')
        assert dialog.end.text() == '0x2000000F'
        dialog.source.setCurrentIndex(dialog.source.findData('capture'))
        dialog.ok.click()

    monkeypatch.setattr(QInputDialog, 'getText', lambda *a, **kw: ('snap.bin', True))
    QTimer.singleShot(10, add)
    p.add.click()
    wait(lambda: p.entries and not p.ticket)
    assert p.entries[0]['file'] == 'snap.bin'
    p.save.click()
    assert (tmp_path/'checks/snap.bin').read_bytes() == bytes(16)
    assert run_check(p).results[0].status == 'Passed'
    p.duplicate_check()
    path = tmp_path/'checks/Verification.json'
    original = path.read_bytes()
    path.write_bytes(original+b'\n')
    wait(lambda: p.conflict)
    assert not p.check.isEnabled()
    p.save.click()
    assert 'External change' in p.status.text() and path.read_bytes() == original+b'\n'
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **kw: QMessageBox.StandardButton.Discard)
    p.reload.click()
    assert len(p.entries) == 1 and not p.conflict and not w.checks.pending

    for row in [
        dict(name='Text', type='memory', format='text', expected='α\nβ', address=0x20000002),
        dict(name='Pin', type='gpio', pin=25, field='direction', expected='OUT'),
        dict(name='CPU', type='cpu', core=1, register='R5', expected=12, mask=0xff),
        dict(name='SPI', type='peripheral', address='0x4003c000', expected=7),
    ]:
        d = CheckDialog(p, row)
        assert d.build_row()['type'] == row['type']
        d.deleteLater()


def test_virtual_model_navigation_across_empty_pages(window):
    view = window.dashboard.add('verification').body.view
    data = bytearray(300000)
    for i in (4098, 4105, 299999):
        data[i] = 255
    m = MemoryComparison.compare(0x20000000, bytes(len(data)), bytes(data), b'\xff'*len(data))
    view.show_memory(m, True, 0, 4098)
    model = view.rows
    assert model.rowCount() == 3
    assert [model.offset(i) for i in range(3)] == [4098,4105,299999]
    assert model.row_for(299999) == 2
    view.go(299999)
    assert model.index(2,3).data() == 'FF'
    view.show_memory(m, False, 1, 4098)
    assert model.rowCount() == 37500 and '255' in model.index(512,2).data()
    view.show_memory(m, False, 2, 4098)
    assert '·' in model.index(512,2).data()
    window.dashboard.apply_appearance(14, 21)
    assert view.verticalHeader().defaultSectionSize() >= view.fontMetrics().height()


def test_disk_edit_during_checkbox_change_is_never_overwritten(window, tmp_path):
    p = attach(window, tmp_path)
    p.replace_row(None, dict(name='RAM', type='memory', address='0x20000000', expected='00'))
    p.save.click()
    suite = tmp_path/'checks/Verification.json'
    external = suite.read_text().replace('"RAM"', '"Saved outside Runner"')
    suite.write_text(external)
    # Act before Qt has a chance to run the file refresh timer.
    p.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert p.entries[0]['name'] == 'Saved outside Runner'
    assert not window.checks.pending
    assert suite.read_text() == external


def test_worker_rejects_late_checks_without_stopping_a_run(thumb):
    worker = Worker()
    worker.sim = Simulation()
    try:
        worker.sim.load(thumb.elf(loop=True))
        replies = []
        worker.verification_result.connect(replies.append)
        worker.running = True
        worker.command(dict(name='verify', ticket='bad', revision=0))
        assert worker.running and 'Pause' in replies[0]['error']
        worker.running = False
        worker.command(dict(name='verify', ticket='old', revision=3))
        assert 'changed' in replies[-1]['error']
        assert worker.sim.engine.snapshot().instructions == 0
    finally:
        worker.sim.close()

