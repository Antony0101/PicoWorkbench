"""Target-aware views expose complete geometry without inventing runtime state."""
import os
from pathlib import Path
from types import SimpleNamespace
import time

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['QT_QPA_PLATFORMTHEME'] = ''
pytest.importorskip('PySide6')
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog, QGraphicsTextItem, QListWidget

from rp2040_sim.gui.canvas import CircuitScene, UNAVAILABLE_COLOR
from rp2040_sim.gui.cores import CoresInspector
from rp2040_sim.gui.dma import DmaInspector
from rp2040_sim.gui.pio import PioInspector
from rp2040_sim.project import Component, Project
from rp2040_sim.project_files import save_folder
from rp2040_sim.targets import get_target
from test_rp2350_adc import dashboard_image


def test_security_inspector_shows_nonsecure_domain_and_both_stack_banks(application,tmp_path):
    from rp2040_sim.engine import Engine,Stop
    from test_rp2350_security import image
    from test_rp2350_mpu import finish
    with Engine(board='pico2') as engine:
        engine.load(image(tmp_path,'bkpt #0'))
        assert finish(engine)==Stop.BREAKPOINT
        state=engine.cores();assert not state.core[0].security.secure
        view=CoresInspector()
        try:
            view.display(state)
            text=view.details.toPlainText()
            assert 'Mode: Thread · privileged · Non-secure' in text
            assert 'Non-secure: MSP=20081000' in text and 'Secure: MSP=20081' in text
            assert 'SAU CTRL=1' in text and 'SFSR=00000000' in text
            view.selected.setCurrentIndex(1)
            assert 'Mode: Thread · privileged · Secure' in view.details.toPlainText()
        finally:view.close()
from test_rp2350_sdk import sdk


@pytest.fixture
def application():
    return QApplication.instance() or QApplication([])


def _pio(available=True):
    machine = SimpleNamespace(enabled=False, pc=0, x=0, y=0, isr=0, osr=0,
        in_count=0, out_count=0, clkdiv=256, execctrl=0, shiftctrl=0, pinctrl=0,
        delay=0, stalled=0, exec_pending=False, tx=(), rx=())
    return SimpleNamespace(available=available, irq=0, fdebug=0, out=0, oe=0,
                           instructions=(0,) * 32, sm=(machine,) * 4)


def _dma(available=True, channels=12, irqs=2):
    channel = SimpleNamespace(ctrl=0, busy=False, waiting=False, remaining=0,
                              reload=0, read_addr=0, write_addr=0)
    return SimpleNamespace(available=available, intr=0, ints=(0,) * irqs,
                           timers=(0,) * 4, channels=(channel,) * channels)


def _cores(available=True, banks=1):
    core = SimpleNamespace(available=available, launched=False, sleeping=0,
        instructions=0, registers=(0,) * 16, xpsr=0, primask=0, control=0, msp=0,
        psp=0, vtor=0, scr=0, nvic_enable=0, nvic_pending=0, irq_levels=0,
        systick_ctrl=0, systick_load=0, systick_value=0, fifo_status=0, rx=(),
        irq_banks=((0, 0, 0, 0),) * banks)
    return SimpleNamespace(available=available, core=(core, core), boot_stage=0,
        next_core=0, proc1_off=False, spinlocks=0, spinlock_owner=(0,) * 32)


def test_pio_lists_all_three_blocks_without_decoding_unavailable_words(application):
    view = PioInspector()
    try:
        view.display((_pio(False),) * 3, 1_000_000)
        assert [view.block.itemText(index) for index in range(view.block.count())] == ['PIO0', 'PIO1', 'PIO2']
        view.block.setCurrentIndex(2)
        assert 'PIO2' in view.summary.text() and 'unavailable' in view.summary.text()
        assert view.machines.rowCount() == 4
        assert view.machines.item(3, 1).text() == 'Unavailable'
        assert view.program.item(31, 1).text() == view.program.item(31, 2).text() == 'Unavailable'
        assert 'not implemented' in view.registers.toPlainText()
        view.display((_pio(),) * 2, 1_000_000)
        assert view.block.count() == 2
        assert view.machines.item(0, 2).text() == 'Disabled'
        assert view.program.item(0, 2).text() == 'JMP 0'
    finally:
        view.close()


def test_dma_lists_last_channel_and_every_irq_without_fake_idle_state(application):
    view = DmaInspector()
    try:
        state = _dma(False, channels=16, irqs=4)
        # No register attributes exist. A metadata view must never decode them.
        state.channels = (object(),) * 16
        view.display(state)
        assert view.channels.rowCount() == 16
        view.channels.setCurrentCell(15, 0)
        assert view.channels.item(15, 1).text() == 'Unavailable'
        assert view.channels.item(15, 4).text() == 'Unavailable'
        assert all(f'IRQ{index}: Unavailable' in view.summary.text() for index in range(4))
        assert 'Channel 15' in view.details.toPlainText()
        assert '4 IRQ outputs' in view.details.toPlainText()
        assert 'READ_ADDR' not in view.details.toPlainText()
        view.display(_dma())
        assert view.channels.rowCount() == 12
        assert view.channels.item(0, 1).text() == 'Idle'
    finally:
        view.close()


def test_cores_show_both_banks_without_interpreting_a_zero_launch_state(application):
    view = CoresInspector()
    try:
        state = _cores(False, banks=2)
        state.core = (SimpleNamespace(irq_banks=(object(), object())),) * 2
        view.display(state)
        view.selected.setCurrentIndex(1)
        assert view.cores.rowCount() == 2
        assert view.cores.item(1, 1).text() == 'Unavailable'
        assert view.cores.item(1, 3).text() == 'Unavailable'
        assert 'Launch' not in view.summary.text()
        assert view.registers.item(7, 3).text() == 'Unavailable'
        details = view.details.toPlainText()
        assert 'Core 1' in details
        assert 'IRQ bank 0: Unavailable' in details and 'IRQ bank 1: Unavailable' in details
        assert 'PRIMASK=0' not in details
        view.display(_cores())
        assert view.cores.item(1, 1).text() == 'Boot wait'
        assert view.registers.item(7, 3).text() == '00000000'
    finally:
        view.close()


def test_canvas_uses_board_identity_and_neutral_unknown_logic(application):
    project = Project.for_board('pico2')
    project.components = [Component('led1', 'led'), Component('button1', 'button')]
    project.wires = [('pico:GP25', 'led1:signal')]
    scene = CircuitScene()
    scene.set_project(project)
    def forbidden_pin_read(pin):
        pytest.fail('Unavailable target must not supply a fabricated logic state')
    scene.display(SimpleNamespace(available=False, pin=forbidden_pin_read), {'led1': 25}, False)
    labels = {item.toPlainText() for item in scene.items() if isinstance(item, QGraphicsTextItem)}
    assert {'PICO 2', 'RP2350A', 'Cortex-M33'} <= labels
    assert 'pico:GP29' in scene.ports and 'pico:GP30' not in scene.ports
    assert scene.ports['pico:GP25'].brush().color().name() == UNAVAILABLE_COLOR
    assert scene.onboard_led.brush().color().name() == UNAVAILABLE_COLOR
    assert 'Unavailable' in scene.ports['pico:GP25'].toolTip()
    assert not scene.parts['led1'].available
    assert scene.parts['led1'].device_text == 'Execution unavailable'
    assert scene.wire_items[0][2].data(1) == UNAVAILABLE_COLOR


def _wait(app, condition, timeout=10):
    deadline = time.monotonic() + timeout
    while not condition():
        app.processEvents()
        time.sleep(.005)
        assert time.monotonic() < deadline


@pytest.fixture
def window(application, tmp_path, monkeypatch):
    from rp2040_sim.gui.app import Window
    monkeypatch.setenv('RP2040_CODE_ASSIST', '0')
    view = Window(settings=QSettings(str(tmp_path / 'target-views.ini'), QSettings.IniFormat))
    view.show()
    _wait(application, lambda: view.state is not None and not view.busy)
    yield application, view
    view._closing = True
    view.close()
    application.processEvents()
    assert not view.thread.isRunning()


def test_pico2_starter_entry_loads_metadata_views_and_saves_target_folder(window, tmp_path, monkeypatch):
    app, view = window
    def pick_pico2(dialog):
        choices = dialog.findChild(QListWidget)
        index = next(index for index in range(choices.count()) if choices.item(index).text().startswith('Pico 2 Arm'))
        choices.setCurrentRow(index)
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(QDialog, 'exec', pick_pico2)
    view.choose_example()
    _wait(app, lambda: view.project.board == 'pico2' and not view.busy and view.state.available and not view.state.loaded)
    assert 'Pico 2' in view.circuit_summary.text()
    view.component_choice.setCurrentText('pico')
    assert 'RP2350A' in view.component_summary.text()
    assert '520 KiB' in view.component_summary.text()
    assert 'RP2350A' in view.component_summary.text()
    view.endpoint_choice.setCurrentText('pico:GP25')
    assert 'GP25' in view.net_details.toPlainText()
    assert view.pio_inspector.block.count() == 3
    assert view.pwm_table.rowCount() == 12
    assert view.pwm_table.item(11, 1).text() == '0.0'
    assert view.dma_inspector.channels.rowCount() == 16
    view.cores_inspector.selected.setCurrentIndex(1)
    assert 'Doorbells:' in view.cores_inspector.details.toPlainText()
    assert view.cores_inspector.cores.item(1,1).text() == 'Boot wait'
    assert '0x20082000u' in view.editor.toPlainText()
    folder = tmp_path / 'saved-pico2'
    folder.mkdir()
    saved = save_folder(view.project, folder, view.editor.toPlainText())
    restored = Project.load(folder)
    assert restored.board == 'pico2' and restored.arm_profile == 'rp2350-arm-s'
    assert restored.resolve(restored.source).read_text() == view.editor.toPlainText()
    assert restored.firmware == '' and not (folder / 'firmware.elf').exists()


def test_pico2_pwm_frequency_display_understands_phase_correct_and_div256(window, tmp_path, monkeypatch):
    from dataclasses import replace
    app, view = window
    monkeypatch.setattr(view, 'confirm_unsaved', lambda: True)
    project = Project.for_board('pico2')
    project.path = tmp_path/'circuit.json'
    view.replace_document(project)
    _wait(app, lambda: view.project.board == 'pico2' and not view.busy and view.state.available)
    pwm = ((0, 16, 0, 65535),)*11 + ((3, 0, (2<<16)|1, 3),)
    packet = dict(view._runtime_packet, pwm=pwm, state=replace(view.state, pwm=pwm))
    view.update_state(packet)
    assert view.pwm_table.rowCount() == 12
    assert view.pwm_table.item(11, 1).text() == f'{view.state.clock_hz/256/8:.1f}'
    assert view.pwm_table.item(11, 2).text() == '25.0'
    assert view.pwm_table.item(11, 3).text() == '50.0'


def test_pico2_dashboard_runner_sliders_oled_plot_and_bus(window, dashboard_image, monkeypatch):
    from rp2040_sim.build import ROOT
    app, view = window
    monkeypatch.setattr(view, 'confirm_unsaved', lambda: True)
    project = Project.load(ROOT/'examples/pico2-sdk-dashboard.json')
    project.firmware = str(dashboard_image)
    view.replace_document(project)
    _wait(app, lambda: view.project.board == 'pico2' and not view.busy and view.state.loaded)
    assert len(view.adc_sliders) == 5 and all(slider.isEnabled() for slider, _, _ in view.adc_sliders)
    view.adc_sliders[0][0].setValue(2048)
    view.adc_sliders[4][0].setValue(876)
    assert 'temperature raw sample: 876' in view.adc_sliders[4][1].text()
    view.select_workspace('Runner'); view.send('run')
    _wait(app, lambda: bool(view.plotter.latest.get('temperature')) and bool(view._display_frames), timeout=30)
    view.send('pause'); _wait(app, lambda: not view.running and not view.busy)
    assert view.plotter.latest['temperature'][0].value == 50
    assert 'temperature:50,voltage:1.650' in view.serial.toPlainText()
    assert any(r.bus == 'SPI' for r in view.bus_inspector.records)
    assert any(r.status == 'NACK' for r in view.bus_inspector.records)


def _record_replacements(monkeypatch):
    """Record session identity inside its owning worker thread."""
    from rp2040_sim.gui.worker import Worker
    original = Worker.replace_simulation
    replacements = []
    def replace(worker, project, image):
        previous = worker.sim
        original(worker, project, image)
        replacements.append((id(previous), id(worker.sim), project.board))
    monkeypatch.setattr(Worker, 'replace_simulation', replace)
    return replacements


def test_pico2_build_run_pause_step_reset_in_runner(window, tmp_path, monkeypatch):
    import shutil
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('Arm cross compiler required for GUI build acceptance')
    app, view = window
    monkeypatch.setattr(view, 'confirm_unsaved', lambda: True)
    project = Project.for_board('pico2')
    project.path = tmp_path / 'circuit.json'
    view.replace_document(project)
    _wait(app, lambda: view.project.board == 'pico2' and not view.busy and not view.state.loaded)
    assert view.build_action.isEnabled() and not view.run_action.isEnabled()
    assert view.startup_combo.isEnabled()
    assert view.startup_combo.model().item(view.startup_combo.findData('rom')).isEnabled()
    view.build_source()
    _wait(app, lambda: view.build_thread is None and not view.busy and view.state.loaded, timeout=20)
    assert view.symbols and view.loaded_source == view.editor.toPlainText()
    view.select_workspace('Runner')
    assert not view.scene.editable
    view.send('run')
    _wait(app, lambda: view.state.time_ns >= 300_000_000)
    view.send('pause')
    _wait(app, lambda: not view.running and not view.busy)
    assert 'Pico 2 timer tick' in view.serial.toPlainText()
    assert view.cores_inspector.cores.item(1, 1).text() == 'Boot wait'
    assert 'FIFO status=' in view.cores_inspector.details.toPlainText()
    before = view.state.instructions
    view.send('step')
    _wait(app, lambda: view.state.instructions == before + 1)
    view.send('reset')
    _wait(app, lambda: not view.busy and view.state.instructions == 0)
    assert view.state.time_ns == 0 and view.state.loaded


def test_pico2_sdk_build_run_and_save_in_gui(window, tmp_path, monkeypatch):
    import shutil
    from rp2040_sim.build import ROOT
    from rp2040_sim.sdk_profile import RP2350_SDK_PROFILE
    from rp2040_sim.sdk_projects import BuildManifest
    sdk = ROOT/'build/rp2350-phase2-resources/pico-sdk-2.2.0'
    if not sdk.is_dir() or not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('Pinned SDK and ARM toolchain needed for GUI SDK build acceptance')
    monkeypatch.setenv('PICO_SDK_PATH', str(sdk))
    app, view = window
    monkeypatch.setattr(view, 'confirm_unsaved', lambda: True)
    project = Project.pico2_sdk(uart=True)
    project.path = tmp_path/'circuit.json'
    view.replace_document(project)
    _wait(app, lambda: view.project.board == 'pico2' and not view.busy and not view.state.loaded)
    assert view.startup_combo.currentData() == 'sdk' and view.build_action.isEnabled()
    view.build_source()
    _wait(app, lambda: view.build_thread is None and not view.busy and view.state.loaded, timeout=60)
    manifest = BuildManifest.load(view.project.firmware, target='pico2', startup='sdk')
    assert manifest and manifest.sdk_profile == RP2350_SDK_PROFILE
    assert view.loaded_source == view.editor.toPlainText() and view.symbols
    view.select_workspace('Runner')
    view.send('run')
    _wait(app, lambda: 'Pico SDK UART ready' in view.serial.toPlainText())
    view.send('pause')
    _wait(app, lambda: not view.running and not view.busy)
    folder = tmp_path/'saved'
    folder.mkdir()
    save_folder(view.project, folder, view.editor.toPlainText())
    view.replace_document(Project.load(folder))
    _wait(app, lambda: not view.busy and view.state.loaded and view.state.instructions == 0)
    assert view.project.startup == 'sdk' and view.project.board == 'pico2'


def test_board_properties_replace_session_preserve_work_and_require_save(window, tmp_path, monkeypatch):
    from rp2040_sim.gui import targets as chooser
    from rp2040_sim.sdk_projects import SdkProjectSpec
    from PySide6.QtWidgets import QFileDialog

    app, view = window
    folder = tmp_path / 'saved-project'
    folder.mkdir()
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *_: str(folder))
    custom_source = view.editor.toPlainText() + '\n/* authored board-porting source */\n'
    view.editor.setPlainText(custom_source)
    def add_probe(project):
        project.components.append(Component('probe_extra', 'probe', label='Retain me'))
        project.wires.append(('pico:GP29', 'probe_extra:signal'))
    view.edit_circuit(add_probe, 'Add custom probe')
    assert view.save_project()
    assert not view.document_dirty
    components = list(view.project.components)
    wires = list(view.project.wires)
    assert view.project.firmware and view.project.linker

    # These are pending project associations, not a change to the running image.
    sdk = tmp_path / 'sdk-source'
    sdk.mkdir()
    (sdk / 'CMakeLists.txt').write_text('project(porting_source)\n')
    view.project.sdk_project = SdkProjectSpec(str(sdk))
    view.project.build_startup = 'sdk'
    view.project.bootrom = str(tmp_path / 'old-b2.bin')
    view.project.validate()
    checks = []
    monkeypatch.setattr(view, 'confirm_unsaved', lambda: checks.append('unsaved') or True)
    monkeypatch.setattr(view, 'confirm_flash', lambda continuation: (checks.append('flash'), continuation()))
    monkeypatch.setattr(chooser, 'choose_target', lambda *_: get_target('pico2'))
    replacements = _record_replacements(monkeypatch)
    view.change_board()
    _wait(app, lambda: view.project.board == 'pico2' and not view.busy and view.state.available and not view.state.loaded)
    assert checks == ['unsaved', 'flash']
    assert replacements[0][0] != replacements[0][1] and replacements[0][2] == 'pico2'
    assert view.project.components == components and view.project.wires == wires
    assert view.editor.toPlainText() == custom_source
    assert view.project.firmware == view.project.linker == view.project.bootrom == ''
    assert view.project.sdk_project is None and view.project.build_startup is None
    assert view.project.startup == 'direct' and view.project.builtin == ''
    assert view.document_dirty
    assert not view.run_action.isEnabled() and view.build_action.isEnabled()
    assert view.save_project()
    assert not view.document_dirty
    restored = Project.load(folder)
    assert restored.board == 'pico2' and restored.arm_profile == 'rp2350-arm-s'
    assert restored.resolve(restored.source).read_text() == custom_source
    assert 'LENGTH = 520K' in restored.resolve(restored.linker).read_text()
    assert not restored.firmware and not restored.bootrom and restored.sdk_project is None

    monkeypatch.setattr(chooser, 'choose_target', lambda *_: get_target('pico'))
    view.change_board()
    _wait(app, lambda: view.project.board == 'pico' and not view.busy and view.state.available)
    assert replacements[1][0] == replacements[0][1]
    assert replacements[1][0] != replacements[1][1] and replacements[1][2] == 'pico'
    assert view.editor.toPlainText() == custom_source
    assert view.project.components == components and view.project.wires == wires
    assert view.document_dirty and view.build_action.isEnabled()
    assert view.pio_inspector.block.count() == 2 and view.dma_inspector.channels.rowCount() == 12


@pytest.mark.parametrize('cancel_at', ['chooser', 'unsaved', 'flash'])
def test_cancelled_board_properties_preserve_current_project_and_session(window, monkeypatch, cancel_at):
    from rp2040_sim.gui import targets as chooser
    app, view = window
    project, state, source = view.project, view.state, view.editor.toPlainText()
    replacements = _record_replacements(monkeypatch)
    monkeypatch.setattr(chooser, 'choose_target', lambda *_: None if cancel_at == 'chooser' else get_target('pico2'))
    monkeypatch.setattr(view, 'confirm_unsaved', lambda: cancel_at != 'unsaved')
    continuations = []
    def confirm_flash(continuation):
        continuations.append(continuation)
        if cancel_at != 'flash':
            continuation()
    monkeypatch.setattr(view, 'confirm_flash', confirm_flash)
    view.change_board()
    app.processEvents()
    assert view.project is project and view.project.board == 'pico'
    assert view.editor.toPlainText() == source
    assert view.state == state and not view.busy
    assert replacements == []
    assert bool(continuations) == (cancel_at == 'flash')


def test_invalid_board_properties_preserve_the_running_session(window, monkeypatch):
    from dataclasses import replace
    from rp2040_sim.gui import targets as chooser
    app, view = window
    project = view.project
    source = view.editor.toPlainText() + '\n/* retain this authored source on failure */\n'
    view.editor.setPlainText(source)
    old_state = view.state
    replacements = _record_replacements(monkeypatch)
    invalid = replace(get_target('pico2'), arm_profile='rp2040-arm')
    monkeypatch.setattr(chooser, 'choose_target', lambda *_: invalid)
    monkeypatch.setattr(view, 'confirm_unsaved', lambda: True)
    monkeypatch.setattr(view, 'confirm_flash', lambda continuation: continuation())
    view.change_board()
    _wait(app, lambda: not view.busy and 'requires Arm profile' in view.logs.toPlainText())
    assert view.project is project and view.project.target is get_target('pico')
    assert view.editor.toPlainText() == source
    assert view.state == old_state and view.state.available
    assert replacements == []
    # The original engine remains usable after rejecting the invalid metadata.
    view.send('step')
    _wait(app, lambda: view.state.instructions == old_state.instructions + 1)


def test_live_pico2_pio2_dma15_and_two_core_inspectors(application,tmp_path):
    from rp2040_sim.engine import Engine, Stop
    from test_rp2350_multicore import direct, finish
    image=direct(tmp_path,r'''
void core1(void){R(0xd0000188)=128;for(;;)__asm volatile("wfe");}
void reset_handler(void){launch();R(0x50400168)=16;
 R(0x500003c0)=0x20080000;R(0x500003c4)=0x20080100;R(0x500003c8)=8;
 R(0x500003d0)=1|(2u<<2)|(15u<<13)|(23u<<17);
 R(0x50000450)=32768;R(0xd000017c);
 for(unsigned i=0;i<20;i++)__asm volatile("nop");__asm volatile("bkpt #0");for(;;){}}
''')
    views=[PioInspector(),DmaInspector(),CoresInspector()]
    try:
        with Engine(board='pico2') as engine:
            engine.load(image);assert finish(engine)==Stop.BREAKPOINT
            pio,dma,cores=views
            pio.display(tuple(engine.pio(i) for i in range(3)),engine.snapshot().clock_hz)
            pio.block.setCurrentIndex(2);pio.machine.setCurrentIndex(3)
            assert 'GPIOBASE 16' in pio.summary.text()
            dma.display(engine.dma());dma.channels.setCurrentCell(15,0)
            assert dma.channels.item(15,1).text()=='Waiting'
            assert dma.channels.item(15,4).text()=='PIO2 RX3'
            assert 'Channel 15 · word' in dma.details.toPlainText()
            cores.display(engine.cores());cores.selected.setCurrentIndex(1)
            assert cores.cores.item(1,1).text()=='WFE'
            details=cores.details.toPlainText()
            assert 'FIFO status=' in details and '31: core 0' in details
            assert 'core 1=80' in details and 'MSPLIM=' in details
    finally:
        for view in views:view.close()


def test_pico2_secure_mpu_inspector_tracks_selected_core(application,tmp_path):
    from rp2040_sim.engine import Engine,Stop
    from test_rp2350_mpu import image,finish
    elf=image(tmp_path,'R(0xe000edc0)=0xff;region(7,0x20080005,0x20080001);R(0xe000ed94)=5;')
    view=CoresInspector()
    try:
        with Engine(board='pico2') as engine:
            engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
            view.display(engine.cores())
            text=view.details.toPlainText()
            assert 'MPU: enabled · 8 regions' in text
            assert 'Region 7: 20080000–2008001f enabled RO XN' in text
            assert 'CFSR=00000000 MMFAR=00000000' in text
            view.selected.setCurrentIndex(1)
            assert 'MPU: disabled · 8 regions' in view.details.toPlainText()
            assert 'MAIR0=00000000' in view.details.toPlainText()
    finally:view.close()


def test_pico2_inspector_shows_user_mode_and_per_core_bus_fault(application,tmp_path):
    from rp2040_sim.engine import Engine,Stop
    from test_rp2350_unprivileged import image,finish
    body='''R(0xe000ed24)=1u<<17;
 __asm volatile("msr control,%0;isb"::"r"(1):"memory");
 R(0x20081030)=R(0xe000ed00);
 __asm volatile("msr control,%0;isb"::"r"(1):"memory");'''
    view=CoresInspector()
    try:
        with Engine(board='pico2') as engine:
            engine.load(image(tmp_path,body));assert finish(engine)==Stop.BREAKPOINT
            view.display(engine.cores());text=view.details.toPlainText()
            assert 'Mode: Thread · unprivileged · Secure' in text
            assert 'CFSR=00008200' in text and 'BFAR=e000ed00' in text
            view.selected.setCurrentIndex(1);text=view.details.toPlainText()
            assert 'Mode: Thread · privileged · Secure' in text and 'BFAR=00000000' in text
    finally:view.close()
