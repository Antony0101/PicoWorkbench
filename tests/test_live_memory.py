"""Visible memory ranges follow worker snapshots without extra CPU execution."""
import os
import time

import pytest

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
pytest.importorskip('PySide6')
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from rp2040_sim.controller import Simulation
from rp2040_sim.engine import Stop
from rp2040_sim.project import Project
from rp2040_sim.gui.app import Window
from rp2040_sim.gui.worker import Worker
from conftest import Thumb


def wait(app,predicate):
    end=time.monotonic()+10
    while not predicate():
        app.processEvents();time.sleep(.005)
        assert time.monotonic()<end


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def image():
    return Thumb().write(0x20000000,0x11223344).write(0x20000004,0x55667788).elf(loop=True)


@pytest.mark.parametrize('board',['pico','pico2'])
def test_worker_watch_tracks_steps_reset_and_nonfatal_errors(app,board):
    worker=Worker();worker.sim=Simulation(Project.for_board(board))
    packets=[];errors=[]
    worker.updated.connect(packets.append);worker.failed.connect(errors.append)
    try:
        worker.sim.load(image())
        worker.command({'name':'memory_watch','region':(0x20000000,8)})
        assert packets[-1]['memory_watch']['data']==bytes(8)
        for _ in range(3):worker.command({'name':'step'})
        assert packets[-1]['memory_watch']['data']==bytes.fromhex('4433221100000000')
        state=worker.sim.engine.snapshot();worker.publish()
        assert worker.sim.engine.snapshot()==state
        worker.command({'name':'reset'})
        assert packets[-1]['memory_watch']['data']==bytes(8)
        worker.command({'name':'memory_watch','region':(0x60000000,4)})
        assert packets[-1]['memory_watch']['error'] and not errors
        assert worker.sim.engine.snapshot().stop!=Stop.FAULT
        worker.command({'name':'memory_watch','region':None})
        assert packets[-1]['memory_watch'] is None
    finally:worker.sim.close()


def test_fifo_debug_watch_is_not_consuming(app):
    worker=Worker();worker.sim=Simulation()
    try:
        worker.sim.load(image())
        worker.sim.uart(b'Q')
        worker.sim.run(budget=1)
        worker.command({'name':'memory_watch','region':(0x40034000,4)})
        first=worker.sim.engine.peek(0x40034000,4)
        for _ in range(3):worker.publish()
        assert worker.sim.engine.peek(0x40034000,4)==first
        assert int.from_bytes(first,'little')==ord('Q')
    finally:worker.sim.close()


@pytest.fixture
def view(app,tmp_path,monkeypatch):
    monkeypatch.setenv('RP2040_CODE_ASSIST','0')
    elf=tmp_path/'program.elf';elf.write_bytes(image())
    p=Project.demo();p.firmware=str(elf);p.save(tmp_path/'circuit.json')
    w=Window(p.path,settings=QSettings(str(tmp_path/'ui.ini'),QSettings.IniFormat))
    w.show();wait(app,lambda:w.state is not None and not w.busy)
    w.panels.reveal('memory')
    yield w
    w._closing=True;w.close();app.processEvents()


def test_visible_memory_auto_updates_after_step_and_reset(app,view):
    w=view
    wait(app,lambda:'20000000' in w.memory_text.toPlainText())
    w.start_stepping();wait(app,lambda:w.execution_mode=='step' and not w.busy)
    for count in range(1,4):
        w.step_action.trigger();wait(app,lambda:w.state.instructions==count)
    wait(app,lambda:'44 33 22 11' in w.memory_text.toPlainText())
    w.reset_action.trigger();wait(app,lambda:w.state.instructions==0)
    assert '44 33 22 11' not in w.memory_text.toPlainText()
    w.memory_address.setText('0x10000000')
    wait(app,lambda:w.memory_text.toPlainText().startswith('10000000'))


def test_running_invalid_address_and_detached_view(app,view):
    w=view
    w.run_action.trigger();wait(app,lambda:w.running)
    wait(app,lambda:'44 33 22 11' in w.memory_text.toPlainText())
    w.memory_address.setText('0x60000000')
    wait(app,lambda:'unavailable' in w.memory_text.toPlainText().lower())
    assert w.running and w.state.stop!=Stop.FAULT and w.current_workspace=='Runner'
    w.memory_address.setText('invalid')
    wait(app,lambda:'valid' in w.memory_live_label.text())
    assert w.running
    w.memory_address.setText('0x20000004')
    w.panels.detach('memory');w.select_workspace('Code')
    wait(app,lambda:w.memory_text.toPlainText().startswith('20000004'))
    assert '88 77 66 55' in w.memory_text.toPlainText()
    w.panels.dock('memory');w.select_workspace('Code')
    wait(app,lambda:w._memory_watch_key is None)
