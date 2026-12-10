"""Runtime help explains observation controls without sending simulator commands."""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')
from PySide6.QtWidgets import QApplication, QToolButton, QWidget

from rp2040_sim.gui.cores import CoresInspector
from rp2040_sim.gui.dma import DmaInspector
from rp2040_sim.gui.files import FilesPanel
from rp2040_sim.gui.help import TEXT_PROPERTY
from rp2040_sim.gui.pio import PioInspector
from rp2040_sim.gui.runtime import BusInspector, SerialPlotter
from rp2040_sim.gui.waveform import Waveform


@pytest.fixture
def owner():
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.commands = []
    window.send = lambda command, **fields: window.commands.append((command, fields))
    yield app, window
    window.close()
    window.deleteLater()
    app.processEvents()


@pytest.mark.parametrize('kind', ['plot', 'bus', 'waveform', 'pio', 'dma', 'cores', 'files'])
def test_runtime_question_buttons_open_help_without_changing_execution(owner, kind):
    app, window = owner
    panel = {'plot': lambda: SerialPlotter(window.send, window),
             'bus': lambda: BusInspector(window.send, window),
             'waveform': Waveform, 'pio': PioInspector, 'dma': DmaInspector,
             'cores': CoresInspector, 'files': lambda: FilesPanel(window)}[kind]()
    if panel.parentWidget() is None:
        panel.setParent(window)
    buttons = [button for button in panel.findChildren(QToolButton) if button.property('contextHelpButton')]
    assert buttons
    before_commands = list(window.commands)
    for button in buttons:
        text = button.property(TEXT_PROPERTY)
        assert text and '\n\n' in text
        button.click()
        app.processEvents()
        dialog = window._context_help_dialog
        assert dialog.isVisible() and not dialog.isModal()
        assert text.split('\n\n')[0] in dialog.browser.toPlainText()
        dialog.close()
    assert window.commands == before_commands


def test_runtime_field_help_explains_units_and_export_scope(owner):
    _, window = owner
    waveform = Waveform()
    waveform.setParent(window)
    plot = SerialPlotter(window.send, window)
    bus = BusInspector(window.send, window)
    files = FilesPanel(window)
    assert 'nanoseconds' in waveform.cursor_a.property(TEXT_PROPERTY)
    assert 'first channel' in waveform.channels.property(TEXT_PROPERTY)
    assert 'clears' in plot.uart.property(TEXT_PROPERTY)
    assert 'all retained exchanges' in bus.filter.property(TEXT_PROPERTY)
    assert 'device path' in files.path.property(TEXT_PROPERTY)
    assert 'Ctrl+S' in files.actions['Save to Pico…'].property(TEXT_PROPERTY)
