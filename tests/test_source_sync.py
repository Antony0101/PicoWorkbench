"""External editor saves must reach builds without discarding either editor."""
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox, QFileDialog
from rp2040_sim import demo
from rp2040_sim.gui.app import Window
from rp2040_sim.project import Project
from rp2040_sim.project_files import save_folder


def wait(app, predicate, seconds=10):
    end=time.monotonic()+seconds
    while not predicate():
        app.processEvents();time.sleep(.005)
        assert time.monotonic()<end


@pytest.fixture
def view(tmp_path,monkeypatch):
    monkeypatch.setenv('RP2040_CODE_ASSIST','0')
    app=QApplication.instance() or QApplication([])
    folder=tmp_path/'project';folder.mkdir()
    saved=save_folder(Project.demo(),folder,demo.source())
    window=Window(saved.path,settings=QSettings(str(tmp_path/'ui.ini'),QSettings.IniFormat))
    wait(app,lambda:window.state is not None and not window.busy)
    yield app,window
    window._closing=True;window.close();app.processEvents()
    assert not window.thread.isRunning()


def test_auto_reload_atomic_replace_and_keep_execution(view):
    app,w=view
    state,loaded=w.state,w.loaded_source
    w.editor.go_to_line(3)
    path=w.source_path
    replacement=path.with_suffix('.replacement')
    replacement.write_text('// external save\n'+path.read_text())
    replacement.replace(path)
    wait(app,lambda:w.editor.toPlainText()==path.read_text())
    assert not w.document_dirty and w.source_saved==path.read_text()
    assert w.state==state and w.loaded_source==loaded
    assert not w.source_sync.pending
    path.write_text('// another external save\n')
    wait(app,lambda:w.editor.toPlainText()=='// another external save\n')


def test_conflict_cancel_reload_and_preserve_circuit_changes(view,monkeypatch):
    _,w=view
    w.editor.insertPlainText('// local edit\n');local=w.editor.toPlainText()
    w.project.components[0].label='Changed circuit label'
    w.source_path.write_text('// external edit\n')
    w.source_sync.check()
    assert w.source_sync.pending and w.editor.toPlainText()==local
    assert 'Unsaved' in w.source_sync.message.text()
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.StandardButton.Cancel)
    assert not w.reload_source() and w.editor.toPlainText()==local
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.StandardButton.Yes)
    assert w.reload_source() and w.editor.toPlainText()=='// external edit\n'
    assert w.document_dirty and w.project.components[0].label=='Changed circuit label'
    assert w.source_path.read_text()=='// external edit\n'


def test_auto_disabled_and_missing_or_invalid_file(view):
    app,w=view
    original=w.editor.toPlainText();path=w.source_path
    w.auto_reload_source_action.setChecked(False)
    path.write_text('// changed\n');w.source_sync.check()
    assert w.editor.toPlainText()==original and not w.source_sync.before_build()
    assert w.reload_source() and w.editor.toPlainText()=='// changed\n'
    path.unlink();w.source_sync.check()
    assert w.source_sync.error and w.editor.toPlainText()=='// changed\n'
    assert not w.source_sync.before_build()
    path.write_bytes(b'\xff');w.source_sync.check()
    assert w.source_sync.error and w.editor.toPlainText()=='// changed\n'
    w.auto_reload_source_action.setChecked(True)
    path.write_text('// recreated\n')
    wait(app,lambda:w.editor.toPlainText()=='// recreated\n')


def test_build_reads_latest_file_even_before_watcher_event(view,monkeypatch):
    _,w=view
    captured=[]
    # Use the Python upload dispatch to verify the exact text handed to Runner.
    w.project.builtin='micropython';w.project.startup='rom'
    from rp2040_sim.gui.document import fingerprint
    w.applied=fingerprint(w.project,circuit=True)
    w.source_path.write_text('print("external Python")\n')
    monkeypatch.setattr(w,'request',lambda name,callback,**fields:captured.append((name,fields)))
    w.build_source()
    assert captured==[('python',{'source':'print("external Python")\n'})]
    w.editor.insertPlainText('# local\n');w.source_path.write_text('print("conflict")\n')
    w.build_source()
    assert len(captured)==1 and w.source_sync.pending


def test_save_source_does_not_overwrite_external_conflict(view,monkeypatch):
    _,w=view
    w.editor.insertPlainText('// local\n')
    w.source_path.write_text('// external\n')
    monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *a,**k:(str(w.source_path),''))
    assert not w.save_source()
    assert w.source_path.read_text()=='// external\n'


def test_busy_build_defers_reload_and_device_buffer_not_watched(view):
    _,w=view
    original=w.editor.toPlainText()
    w.build_thread=object()
    w.source_path.write_text('// build-time change\n');w.source_sync.check()
    assert w.editor.toPlainText()==original and w.source_sync.pending
    w.build_thread=None;w.source_sync.check()
    assert w.editor.toPlainText()=='// build-time change\n'
    w.device_source_path='/main.py'
    w.source_path.write_text('// host change\n');w.source_sync.check()
    assert w.editor.toPlainText()=='// build-time change\n'
    assert not w.reload_source_action.isEnabled()


def test_external_c_source_builds_and_runs(view):
    import shutil
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('ARM compiler required for external C build acceptance')
    app,w=view
    text='''typedef unsigned int u32;
#define R(a) (*(volatile u32 *)(a))
void reset_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20042000,(u32)reset_handler};
void reset_handler(void) {R(0x40034030u)=0x101;R(0x40034000u)='X';__asm volatile("bkpt #0");for(;;){}}
'''
    w.source_path.write_text(text)
    w.build_source()
    wait(app,lambda:w.build_thread is None and not w.busy and w.loaded_source==text,30)
    w.send('run')
    wait(app,lambda:'X' in w.serial.toPlainText())
