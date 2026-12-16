"""Project-location CLI routing, folder saves and per-user launcher installation."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from rp2040_sim.cli import main
from rp2040_sim.project import Project
from rp2040_sim.project_files import save_folder
from rp2040_sim import demo

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('prefix', [[], ['gui'], ['gui','--project'], ['--project']])
def test_cli_project_location(prefix,tmp_path,monkeypatch):
    app=pytest.importorskip('rp2040_sim.gui.app')
    calls=[]
    monkeypatch.setattr(app,'launch',lambda *args:calls.append(args) or 0)
    assert main(prefix+[str(tmp_path)])==0
    assert calls==[(tmp_path.resolve(),None)]


def test_cli_default_and_invalid_path(tmp_path,monkeypatch,capsys):
    app=pytest.importorskip('rp2040_sim.gui.app');calls=[]
    monkeypatch.setattr(app,'launch',lambda *args:calls.append(args) or 0)
    assert main([])==0 and calls==[(None,None)]
    calls.clear()
    assert main([str(tmp_path/'missing')])==1
    assert 'does not exist' in capsys.readouterr().err and not calls
    assert main(['gui',str(tmp_path),'--project',str(tmp_path)])==1
    assert 'not both' in capsys.readouterr().err


def test_new_folder_is_staged_and_save_preserves_unrelated_files(tmp_path):
    originals={'main.c':b'user source','firmware.elf':b'user firmware','direct.ld':b'user linker'}
    for name,data in originals.items():(tmp_path/name).write_bytes(data)
    project=Project.open_location(tmp_path)
    assert project.path==tmp_path/'circuit.json' and project.folder_project
    assert not project.path.exists()
    saved=save_folder(project,tmp_path,demo.source())
    for name,data in originals.items():assert (tmp_path/name).read_bytes()==data
    assert saved.resolve(saved.source).read_text()==demo.source()
    assert saved.source=='main-2.c' and saved.firmware=='firmware-2.elf' and saved.linker=='direct-2.ld'
    reopened=Project.open_location(tmp_path)
    assert reopened==Project.load(tmp_path/'circuit.json')


def test_gui_folder_startup_and_ctrl_s(tmp_path):
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QSettings
    from rp2040_sim.gui.app import Window
    app=QApplication.instance() or QApplication([])
    folder=tmp_path/'project';folder.mkdir()
    window=Window(folder,settings=QSettings(str(tmp_path/'ui.ini'),QSettings.IniFormat))
    try:
        end=time.monotonic()+10
        while window.state is None or window.busy:
            app.processEvents();time.sleep(.005)
            assert time.monotonic()<end
        assert window.document_dirty and not (folder/'circuit.json').exists()
        window.editor.setPlainText('// saved from located workspace\n')
        assert window.save_project()
        assert (folder/'main.c').read_text()=='// saved from located workspace\n'
        assert Project.load(folder).folder_project and not window.document_dirty
    finally:
        window._closing=True;window.close();app.processEvents()
        assert not window.thread.isRunning()


def test_installer_command_arguments_and_idempotence(tmp_path):
    spec=importlib.util.spec_from_file_location('installer',ROOT/'tools/install_desktop.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    interpreter=tmp_path/'Python env $special'/'python';interpreter.parent.mkdir()
    interpreter.write_text(f'#!{sys.executable}\nimport json,sys\nprint(json.dumps(sys.argv[1:]))\n')
    interpreter.chmod(0o755)
    bindir=tmp_path/'bin with spaces';data=tmp_path/'data';desktop=tmp_path/'Desktop'
    args=['--python',str(interpreter),'--bin-dir',str(bindir),'--data-dir',str(data),'--desktop-dir',str(desktop)]
    assert module.main(args)==0 and module.main(args)==0
    command=bindir/'picoworkbench'
    location=str(tmp_path/'project with spaces; $literal')
    result=subprocess.run([str(command),location],capture_output=True,text=True,check=True)
    assert json.loads(result.stdout)==['-m','rp2040_sim',location]
    assert os.access(command,os.X_OK) and os.access(desktop/'picoworkbench.desktop',os.X_OK)
    if shutil.which('desktop-file-validate'):
        subprocess.run(['desktop-file-validate',str(data/'applications/picoworkbench.desktop')],check=True)
    command.write_text('unrelated command')
    with pytest.raises(SystemExit):module.main(args)
    assert command.read_text()=='unrelated command'
