"""Exercise the actual threaded SD widget and project lifetime."""
import os
import time

import pytest

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
pytest.importorskip('PySide6')
from PySide6.QtCore import QSettings
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox
from rp2040_sim.gui.app import Window
from rp2040_sim.gui.dashboard_layout import preset
from rp2040_sim.project import Project


def wait(condition):
    end = time.monotonic()+12
    while not condition():
        QApplication.processEvents()
        time.sleep(.005)
        assert time.monotonic() < end


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv('RP2040_CODE_ASSIST', '0')
    monkeypatch.setattr(QMessageBox, 'question', lambda *a,**kw: QMessageBox.StandardButton.Yes)
    w = Window(settings=QSettings(str(tmp_path/'ui.ini'), QSettings.Format.IniFormat))
    w.show()
    wait(lambda: w.state is not None and not w.busy)
    try:
        yield w
    finally:
        w._closing = True
        w.close()
        w.deleteLater()
        app.processEvents()


def add_sd(w):
    w.select_workspace('Circuit')
    w.add_part(kind='sdcard')
    assert w.component_choice.currentText() == 'sdcard1'
    w.sd_size.setCurrentIndex(w.sd_size.findData(16))
    w.properties_apply.click()
    w.apply_circuit()
    wait(lambda: not w.busy and not w.circuit_pending)
    w.select_workspace('Runner')
    w.dashboard.load(preset('SD storage'))
    panel = w.dashboard.find('sdcard').body
    wait(lambda: panel.last_list and panel.ticket is None)
    assert panel.info['sectors'] == 32768
    return panel


def test_open_raw_example_from_menu(window):
    w = window
    action = next(a for a in w.findChildren(QAction) if a.text() == 'Raw sectors · Pico 2 C')
    action.trigger()
    wait(lambda: w.project.board == 'pico2' and not w.busy)
    assert 'check_sector' in w.editor.toPlainText()
    w.select_workspace('Runner')
    panel = w.dashboard.find('sdcard').body
    wait(lambda: panel.info and not panel.ticket)
    assert panel.info['temporary'] and panel.info['inserted']


def test_files_raw_and_persistence(window, tmp_path, monkeypatch):
    w = window
    panel = add_sd(w)
    before = w.state.instructions
    assert 'Unformatted' in panel.space.text()
    assert not panel.format_button.isEnabled()
    panel.toggle.click()
    wait(lambda: panel.format_button.isEnabled())
    monkeypatch.setattr(QInputDialog, 'getItem', lambda *a, **kw: ('FAT16', True))
    panel.format_button.click()
    wait(lambda: 'FAT16' in panel.space.text() and not panel.ticket)
    panel.request('create', path='/test.txt', data=b'abc')
    wait(lambda: panel.tree.topLevelItemCount() == 1 and not panel.ticket)
    assert panel.tree.topLevelItem(0).text(0) == 'test.txt'
    panel.tree.setCurrentItem(panel.tree.topLevelItem(0))
    monkeypatch.setattr(QInputDialog, 'getMultiLineText', lambda *a, **kw: ('changed', True))
    panel.edit_file.trigger()
    wait(lambda: not panel.ticket and panel.tree.topLevelItem(0).text(1) == '7 B')
    panel.tabs.setCurrentIndex(1)
    wait(lambda: panel.data and not panel.ticket)
    assert panel.data[510:] == b'\x55\xaa'
    panel.address.setText('0x64')
    panel.goto()
    wait(lambda: panel.last_raw and panel.last_raw[3] == 100 and not panel.ticket)
    second = w.dashboard.add('sdcard').body
    second.tabs.setCurrentIndex(1)
    wait(lambda: second.data and not second.ticket)
    sector0 = second.data
    panel.write(b'W'*512)
    wait(lambda: panel.data == b'W'*512 and not panel.ticket and not second.ticket)
    assert second.data == sector0 and second.sector == 0
    panel.protect.trigger()
    wait(lambda: panel.info['protected'] and not panel.ticket)
    assert not panel.edit_button.isEnabled()
    panel.request('write',sector=1,data=bytes(512))
    wait(lambda: 'protected' in panel.status.text() and not panel.ticket)
    panel.toggle.click()
    wait(lambda: panel.info['inserted'] and not panel.ticket)
    assert not second.edit_button.isEnabled()
    assert w.state.instructions == before
    monkeypatch.setattr(QFileDialog,'getExistingDirectory', lambda *a, **kw: str(tmp_path))
    assert w.save_project()
    assert not w.circuit_pending and not w.document_dirty
    p = Project.load(tmp_path)
    card = p.components[-1].sd
    assert card.image == 'storage/sdcard1.img'
    assert card.bind(tmp_path).read(100) == b'W'*512
    w.send('reset')
    wait(lambda: panel.info['path'] == str(tmp_path/card.image))
    assert panel.info['protected']
    assert panel.options['sector'] == 100


def test_two_cards_layout_and_no_stale_output(window):
    w = window
    panel = add_sd(w)
    w.select_workspace('Circuit')
    w.add_part(kind='sdcard')
    w.apply_circuit()
    wait(lambda: not w.circuit_pending and not w.busy)
    w.select_workspace('Runner')
    wait(lambda: panel.choice.count() == 2 and not panel.ticket)
    panel.choice.setCurrentIndex(1)
    wait(lambda: not panel.ticket)
    assert panel.info['sectors'] == 128*2048
    assert '128 MiB' in panel.summary.text()
    assert panel.info['path'] in panel.details.toPlainText()
    panel.tabs.setCurrentIndex(1)
    panel.by.setCurrentIndex(1)
    panel.address.setText('1025')
    panel.goto()
    wait(lambda: panel.last_raw and panel.last_raw[3] == 2 and not panel.ticket)
    layout = w.dashboard.snapshot()
    w.dashboard.load(layout)
    panel = w.dashboard.find('sdcard').body
    wait(lambda: panel.data is not None)
    assert panel.sector == 2 and panel.choice.currentText() == 'sdcard2'
    assert panel.tabs.currentIndex() == 1
    panel.display({'cards': {}})
    assert not panel.details.toPlainText() and not panel.data and panel.raw.isHidden()
