"""Step mode restarts at instruction zero and never silently runs continuously."""
import os
import struct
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
from conftest import make_elf


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def wait(app, predicate):
    end=time.monotonic()+10
    while not predicate():
        app.processEvents();time.sleep(.005)
        assert time.monotonic()<end


@pytest.mark.parametrize('board',['pico','pico2'])
def test_worker_step_mode_starts_at_reset_and_f5_steps(app,board,tmp_path):
    worker=Worker();worker.sim=Simulation(Project.for_board(board))
    # MOVS R0,#7; ADDS R0,#1; infinite branch. Both Arm profiles support it.
    image=make_elf(struct.pack('<3H',0x2007,0x3001,0xe7fe))
    errors=[];worker.failed.connect(errors.append)
    try:
        worker.sim.load(image);worker.sim.run(budget=12)
        assert worker.sim.engine.snapshot().instructions==12
        worker.command({'name':'execution_mode','mode':'step'})
        initial=worker.sim.engine.snapshot()
        assert initial.instructions==initial.time_ns==0 and initial.registers[15]==0x10000008
        assert not worker.running and worker.execution_mode=='step'
        worker.tick();assert worker.sim.engine.snapshot()==initial
        worker.command({'name':'run'})
        first=worker.sim.engine.snapshot()
        assert first.instructions==1 and first.registers[0]==7 and not worker.running
        worker.command({'name':'step'})
        assert worker.sim.engine.snapshot().instructions==2
        assert worker.sim.engine.snapshot().registers[0]==8
        worker.command({'name':'reset'})
        assert worker.sim.engine.snapshot().instructions==0 and worker.execution_mode=='step'
        path=tmp_path/'firmware.elf';path.write_bytes(image)
        worker.command({'name':'load','path':path})
        assert not errors and worker.sim.engine.snapshot().instructions==0
        assert worker.execution_mode=='step' and not worker.running
    finally:worker.sim.close()


def test_switch_to_normal_preserves_position_and_guards_bounded_runs(app):
    worker=Worker();worker.sim=Simulation()
    errors=[];worker.failed.connect(errors.append)
    try:
        worker.sim.load(make_elf(struct.pack('<2H',0x2007,0xe7fe)))
        worker.command({'name':'execution_mode','mode':'step'})
        worker.command({'name':'step'});state=worker.sim.engine.snapshot()
        worker.command({'name':'run_instructions','count':100})
        assert errors and worker.sim.engine.snapshot()==state and not worker.running
        worker.command({'name':'execution_mode','mode':'normal'})
        assert worker.sim.engine.snapshot()==state
        worker.command({'name':'run'})
        assert worker.running
        worker._wall_ns-=1_000_000
        worker.tick();assert worker.sim.engine.snapshot().instructions>1
    finally:worker.sim.close()


def test_gui_modes_restart_step_and_reset(app,tmp_path):
    w=Window(settings=QSettings(str(tmp_path/'prefs.ini'),QSettings.IniFormat))
    try:
        wait(app,lambda:w.state is not None and not w.busy)
        w.send('run_instructions',count=15)
        wait(app,lambda:not w.running and w.state.instructions==15)
        w.execution_mode_combo.setCurrentIndex(1)
        wait(app,lambda:not w.busy and w.execution_mode=='step' and w.state.instructions==0)
        assert w.current_workspace=='Runner' and not w.running
        assert not w.run_n_button.isEnabled() and w.run_action.text()=='Step'
        for count,action in [(1,w.step_action),(2,w.run_action)]:
            action.trigger();wait(app,lambda:w.state.instructions==count)
            assert not w.running
        w.reset_action.trigger();wait(app,lambda:w.state.instructions==0)
        assert w.execution_mode=='step'
        w.step_action.trigger();wait(app,lambda:w.state.instructions==1)
        w.step_mode_action.trigger();wait(app,lambda:w.state.instructions==0)
        w.execution_mode_combo.setCurrentIndex(0)
        wait(app,lambda:not w.busy and w.execution_mode=='normal')
        assert w.state.instructions==0 and not w.running and w.run_action.text()=='▶ Run'
        w.run_action.trigger();wait(app,lambda:w.running)
        w.execution_mode_combo.setCurrentIndex(1)
        wait(app,lambda:not w.busy and w.execution_mode=='step' and w.state.instructions==0)
        time.sleep(.05);app.processEvents()
        assert not w.running and w.state.instructions==0
    finally:w._closing=True;w.close();app.processEvents()


def test_step_mode_can_be_selected_before_loading(app):
    worker=Worker();worker.sim=Simulation(Project.for_board('pico2'))
    errors=[];worker.failed.connect(errors.append)
    try:
        worker.command({'name':'execution_mode','mode':'step'})
        assert not errors and not worker.running and worker.execution_mode=='step'
        worker.command({'name':'project','project':Project.demo()})
        assert not errors and worker.sim.engine.snapshot().instructions==0
        assert worker.execution_mode=='step'
        worker.command({'name':'run'})
        assert worker.sim.engine.snapshot().instructions==1 and not worker.running
    finally:worker.sim.close()


@pytest.mark.parametrize('board',['pico','pico2'])
def test_rom_step_mode_begins_inside_rom_not_application(app,board):
    from rp2040_sim import demo
    from rp2040_sim.images import bootrom
    try:bootrom(board=board)
    except RuntimeError:pytest.skip('Prepare the pinned ROM for this board')
    worker=Worker();worker.sim=Simulation(Project.micropython(board))
    try:
        worker.sim.load(demo.image('micropython',board=board))
        worker.sim.step()
        worker.command({'name':'execution_mode','mode':'step'})
        state=worker.sim.engine.snapshot()
        assert state.instructions==0 and state.registers[15]<0x8000
        worker.command({'name':'step'})
        assert worker.sim.engine.snapshot().instructions==1 and not worker.running
        errors=[];worker.failed.connect(errors.append)
        worker.command({'name':'python','source':'print(1)'})
        assert errors and 'Normal mode' in errors[-1]
        assert worker.sim.engine.snapshot().instructions==1
    finally:worker.sim.close()


def test_c_build_in_step_mode_loads_without_executing(app,tmp_path):
    import shutil
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('ARM compiler required for build acceptance')
    w=Window(settings=QSettings(str(tmp_path/'build.ini'),QSettings.IniFormat))
    text='''typedef unsigned int u32;
void reset_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20042000,(u32)reset_handler};
void reset_handler(void) {__asm volatile("nop\nnop\nbkpt #0");for(;;){}}
'''
    # Keep literal assembly newlines escaped in the C source string.
    text=text.replace('nop\nnop\nbkpt',r'nop\nnop\nbkpt')
    try:
        wait(app,lambda:w.state is not None and not w.busy)
        w.start_stepping();wait(app,lambda:not w.busy and w.execution_mode=='step')
        w.project.path=tmp_path/'circuit.json'
        w.editor.setPlainText(text);w.build_source()
        wait(app,lambda:w.build_thread is None and not w.busy and w.loaded_source==text)
        assert not w.running and w.state.instructions==0 and w.execution_mode=='step'
        w.step_action.trigger();wait(app,lambda:w.state.instructions==1)
        assert not w.running
    finally:w._closing=True;w.close();app.processEvents()
