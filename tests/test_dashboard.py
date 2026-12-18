"""End-to-end Runner layout, simultaneous watches and widget independence."""
import os
from pathlib import Path
import time

import pytest

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
pytest.importorskip('PySide6')
from PySide6.QtCore import Qt, QSettings
from PySide6.QtWidgets import QApplication, QMessageBox
from rp2040_sim.gui.app import Window
from rp2040_sim.gui.dashboard_layout import CATALOG, preset
from rp2040_sim.gui.debug_views import instructions
from rp2040_sim.project import Project
from conftest import Thumb


def wait(condition, timeout=10):
    end = time.monotonic()+timeout
    while not condition():
        QApplication.processEvents()
        time.sleep(.005)
        assert time.monotonic() < end


@pytest.fixture
def make_window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv('RP2040_CODE_ASSIST', '0')
    views = []
    def make(project=None):
        settings = QSettings(str(tmp_path/'ui.ini'), QSettings.IniFormat)
        w = Window(project, settings=settings)
        views.append(w)
        w.show()
        w.select_workspace('Runner')
        wait(lambda: w.state and not w.busy)
        return w
    yield make
    for w in views:
        if w.thread.isRunning():
            w._closing = True
            w.close()
        w.deleteLater()
        app.processEvents()


def test_simultaneous_memory_and_step(make_window, tmp_path):
    elf = tmp_path/'demo.elf'
    elf.write_bytes(Thumb().write(0x20000000,0x11223344).write(0x20000004,0x55667788).elf(loop=True))
    project = Project.demo()
    project.firmware = str(elf)
    project.save(tmp_path/'circuit.json')
    w = make_window(project.path)
    d = w.dashboard
    a = d.find('memory').body
    b = d.add('memory').body
    b.address.setText('0x20000004')
    b.width.setCurrentIndex(2)
    asm = d.find('assembly').body
    cpu = d.find('cpu').body
    wait(lambda: '20000004' in b.text.toPlainText() and asm.grid.rowCount())
    a.length.setCurrentIndex(0)
    wait(lambda: '16 bytes' in a.note.text())
    before = d.verticalScrollBar().value()
    for i in range(1, 4):
        w.step_action.trigger()
        wait(lambda: w.state.instructions == i)
    assert '44 33 22 11' in a.text.toPlainText()
    assert a.text.extraSelections()
    assert '55667788' not in b.text.toPlainText()
    assert asm.grid.item(0,0).data(Qt.ItemDataRole.UserRole) == w.state.registers[15]
    assert 'bytes' in asm.grid.item(0,1).toolTip()
    assert int(cpu.grid.item(7,3).text(),16) == w.state.registers[15]
    assert d.verticalScrollBar().value() == before
    w.run_action.trigger()
    wait(lambda: w.running and '55667788' in b.text.toPlainText())
    b.address.setText('0x60000000')
    wait(lambda: 'unavailable' in b.note.text().lower())
    assert w.running and '44 33 22 11' in a.text.toPlainText()
    w.pause_action.trigger()
    wait(lambda: not w.running)
    d.load(preset('Empty'))
    wait(lambda: not d.subscription)
    assert d.empty.isVisible()


def test_multicore_example_shows_both_live_program_counters(make_window):
    w = make_window(Path(__file__).resolve().parents[1] / 'examples/multicore.json')
    d = w.dashboard
    assert d.name == 'Multicore'
    w.run_action.trigger()
    wait(lambda: w.running and 'Core 1 count:' in w.serial.toPlainText())
    w.pause_action.trigger()
    wait(lambda: not w.running and '20000000' in d.find('memory').body.text.toPlainText())
    for i, core in enumerate(d.packet['cores'].core):
        assert core.instructions > 0
        cpu = [c.body for c in d.cards if c.kind == 'cpu'][i]
        asm = [c.body for c in d.cards if c.kind == 'assembly'][i]
        assert int(cpu.grid.item(7, 3).text(), 16) == core.registers[15]
        assert asm.grid.item(0, 0).data(Qt.ItemDataRole.UserRole) == core.registers[15] & ~1


def test_presets_and_controls(make_window):
    w = make_window()
    d = w.dashboard
    initial = w.state
    for name in preset(None):
        d.load(preset(name))
        QApplication.processEvents()
        assert d.name == name
    for kind in CATALOG:
        d.add(kind)
    QApplication.processEvents()
    assert len(d.cards) == len(CATALOG)
    assert len({c.spec['id'] for c in d.cards}) == len(CATALOG)
    d.load(preset('GPIO monitoring'))
    gpio = d.find('gpio')
    gpio.body.filter.setText('0,2-4')
    assert gpio.body.grid.rowCount() == 4
    assert gpio.width() >= d.viewport().width() - 30
    second = d.add('dma')
    second.body.filter.setText('2')
    assert second.body.grid.rowCount() == 1
    d.move_card(second, 0)
    assert d.cards[0] == second
    second.collapse()
    assert second.frame.isHidden()
    d.maximize(gpio)
    assert not second.isVisible()
    d.maximize(gpio)
    d.load(preset('Multicore'))
    first, second = [c.body for c in d.cards if c.kind == 'cpu']
    assert first.core.currentIndex() == 0 and second.core.currentIndex() == 1
    first.core.setCurrentIndex(2)
    assert second.core.currentIndex() == 1
    assert initial == w.state and not w.document_dirty


def test_restore_and_detach(make_window):
    w = make_window()
    d = w.dashboard
    d.load(preset('Empty'))
    m = d.add('memory')
    m.body.address.setText('0x20000020')
    m.detach()
    w.select_workspace('Code')
    wait(lambda: '20000020' in m.body.text.toPlainText())
    assert w.panels.owns_widget(m.body)
    d.add('dma').collapse()
    d.apply_appearance(15, 14, True)
    d.lock(True)
    w._closing = True
    w.close()
    w = make_window()
    d = w.dashboard
    assert (d.font_px, d.data_pt, d.spacing) == (15, 14, 6)
    assert d.locked and not w.add_widget_button.isEnabled()
    assert d.find('dma').spec['collapsed']
    m = d.find('memory')
    assert m.host and m.host.isVisible()
    assert m.body.address.text() == '0x20000020'
    m.host.close()
    assert m.host is None and m.isVisible()
    before = d.snapshot()
    with pytest.raises(ValueError):
        d.load(dict(version=1, widgets=[dict(kind='invalid')]))
    assert before == d.snapshot()


def test_saved_selection_survives_collapsed_inspectors(make_window):
    d = make_window().dashboard
    widgets = [
        dict(kind='pio', collapsed=True, options=dict(block=1, machine=2)),
        dict(kind='cores', collapsed=True, options=dict(core=1)),
        dict(kind='dma_detail', collapsed=True, options=dict(channel=3)),
    ]
    d.load(dict(version=1, widgets=widgets))
    expected = [item['options'] for item in widgets]
    assert [item['options'] for item in d.snapshot()['widgets']] == expected
    for card in d.cards:
        card.collapse()
    assert [item['options'] for item in d.snapshot()['widgets']] == expected


def test_instruction_widths():
    pytest.importorskip('capstone')
    for m33 in (False, True):
        rows = instructions(0x10000008, bytes.fromhex('072000f000f800bf'), m33)
        assert [r[0] for r in rows] == [0x10000008,0x1000000a,0x1000000e]
        assert rows[0][2].startswith('movs') and rows[1][2].startswith('bl')


def test_layout_menu_project_switch_and_resize(make_window, tmp_path):
    first, second = tmp_path/'one.json', tmp_path/'two.json'
    Project.demo().save(first)
    Project.demo().save(second)
    w = make_window(first)
    d = w.dashboard
    d.layout_menu()
    next(a for a in w.layout_button.menu().actions() if a.text() == 'GPIO monitoring').trigger()
    d.find('gpio').body.filter.setText('14, 25')
    w.open_project_path(second)
    wait(lambda: w.project.path == second and not w.busy)
    assert d.name == 'General debugging'
    w.resize(1920,1080)
    wait(lambda: d.columns == 3)
    w.resize(770,700)
    wait(lambda: d.columns < 3)
    w.open_project_path(first)
    wait(lambda: w.project.path == first and not w.busy)
    assert d.name == 'GPIO monitoring' and len(d.cards) == 1
    assert d.find('gpio').body.filter.text() == '14, 25'


def test_mapped_source_survives_edits(make_window, tmp_path):
    import shutil
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('ARM compiler required')
    w = make_window()
    w.project.path = tmp_path/'circuit.json'
    original = w.editor.toPlainText()
    w.build_source()
    source = w.dashboard.find('source').body
    wait(lambda: not w.build_thread and not w.busy and source.text.execution_line > 0)
    assert source.text.isReadOnly() and source.text.toPlainText() == original
    w.editor.insertPlainText('// not loaded\n')
    assert source.text.toPlainText() == original and 'differs' in source.note.text()


def test_files_widget_does_not_run_code_on_script_completion(make_window, monkeypatch):
    from rp2040_sim.images import bootrom
    try:
        bootrom(board='pico')
    except RuntimeError:
        pytest.skip('Requires B2 ROM')
    w = make_window()
    w.new_micropython()
    wait(lambda: w.project.builtin == 'micropython' and not w.busy)
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **kw: QMessageBox.StandardButton.Yes)
    w.trace_action.trigger()
    wait(lambda: not w.busy and w._runtime_packet.get('python_tracing'))
    w.editor.setPlainText('import time\ntime.sleep_ms(150)\nraise ValueError("expected")\n')
    w.build_source()
    source = w.dashboard.find('source').body
    wait(lambda: source.text.execution_line == 2 and 'Live Python' in source.note.text())
    wait(lambda: w.python_status == 'error')
    assert source.text.execution_line == 3 and 'Traceback' in source.note.text()
    assert not w.files_busy and not w.files_panel.pending
    assert w.serial.toPlainText().count('ValueError: expected') == 1


def test_drag_resize_and_step_shortcut(make_window):
    from PySide6.QtTest import QTest
    from PySide6.QtCore import QPoint
    w = make_window()
    w.activateWindow()
    d = w.dashboard
    d.load(preset('Empty'))
    a = d.add('gpio')
    b = d.add('cpu')
    QApplication.processEvents()
    button = Qt.MouseButton.LeftButton
    start = a.handle.rect().center()
    target = a.handle.mapFromGlobal(b.mapToGlobal(b.rect().center()))
    QTest.mousePress(a.handle, button, pos=start)
    QTest.mouseMove(a.handle, target)
    QTest.mouseRelease(a.handle, button, pos=target)
    assert d.cards == [b, a]
    before = b.height()
    QTest.mousePress(b.grip, button, pos=QPoint(7,7))
    QTest.mouseMove(b.grip, QPoint(7,67))
    QTest.mouseRelease(b.grip, button, pos=QPoint(7,7))
    assert b.height() >= before+50
    w.start_stepping()
    wait(lambda: not w.busy and w.execution_mode == 'step')
    QTest.keyClick(w, Qt.Key.Key_F10)
    wait(lambda: w.state.instructions == 1)
    assert not w.running


def test_layout_json_round_trip(make_window,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    w = make_window()
    d = w.dashboard
    d.load(preset('Multicore'))
    d.find('memory').body.address.setText('0x20001000')
    path = tmp_path/'layout.json'
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a: (str(path), ''))
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a: (str(path), ''))
    d.transfer(True)
    d.load(preset('Empty'))
    d.transfer(False)
    assert d.find('memory').body.address.text() == '0x20001000'
    assert w.editor.toPlainText() not in path.read_text()
